"""State shared by git-ops-journal.py and report-git-ops.py.

Changes are diffed from repository snapshots taken before and after a Bash
call, not parsed from the command, so a failed push or a refused switch leaves
no entry.
"""
import json
import os
import re
import subprocess
import time

STATE_DIR = os.path.expanduser("~/.local/state/claude-code/git-ops")
PENDING_DIR = os.path.join(STATE_DIR, "pending")
PENDING_MAX_AGE = 24 * 3600
GIT_TIMEOUT = 2.0
LS_REMOTE_TIMEOUT = 15.0
PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")


def git(cwd: str, *args: str, timeout: float = GIT_TIMEOUT) -> str | None:
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def repo_root(cwd: str) -> str | None:
    if not cwd or not os.path.isdir(cwd):
        return None
    top = git(cwd, "rev-parse", "--show-toplevel")
    return os.path.realpath(top) if top else None


def snapshot(root: str) -> dict:
    refs = {}
    for line in (git(root, "for-each-ref", "--format=%(refname) %(objectname)", "refs/heads", "refs/remotes") or "").splitlines():
        name, _, sha = line.partition(" ")
        refs[name] = sha
    worktrees = [
        os.path.realpath(line[len("worktree ") :])
        for line in (git(root, "worktree", "list", "--porcelain") or "").splitlines()
        if line.startswith("worktree ")
    ]
    return {
        "branch": git(root, "symbolic-ref", "--quiet", "--short", "HEAD"),
        "head": git(root, "rev-parse", "HEAD"),
        "refs": refs,
        "worktrees": worktrees,
    }


def push_remote(root: str, branch: str | None) -> str:
    """The remote a push without a remote argument goes to, resolved the way git does."""
    for key in ([f"branch.{branch}.pushRemote"] if branch else []) + ["remote.pushDefault"] + ([f"branch.{branch}.remote"] if branch else []):
        value = git(root, "config", "--get", key)
        if value:
            return value
    return "origin"


def remote_heads(root: str, remote: str) -> dict | None:
    """Branches on the remote itself; the remote-tracking refs are only as fresh as the last fetch."""
    out = git(root, "ls-remote", "--heads", remote, timeout=LS_REMOTE_TIMEOUT)
    if out is None:
        return None
    heads = {}
    for line in out.splitlines():
        sha, _, ref = line.partition("\t")
        if ref.startswith("refs/heads/"):
            heads[ref[len("refs/heads/") :]] = sha
    return heads


def is_local_commit(root: str, sha: str) -> bool:
    return git(root, "cat-file", "-e", f"{sha}^{{commit}}") is not None


def local_changes(root: str, before: dict, after: dict) -> list[dict]:
    """Worktrees, branches and switches, in the order their undo commands must run."""
    entries = []
    for path in after["worktrees"]:
        if path not in before["worktrees"]:
            entries.append({"op": "worktree_add", "path": path})
    b_refs, a_refs = before["refs"], after["refs"]
    created = set()
    for ref, sha in a_refs.items():
        if ref.startswith("refs/heads/") and ref not in b_refs:
            name = ref[len("refs/heads/") :]
            created.add(name)
            entries.append({
                "op": "create_branch", "branch": name, "head": sha, "checked_out": after["branch"] == name,
                "from_branch": before["branch"], "from_head": before["head"],
            })
    if after["branch"] != before["branch"] and after["branch"] not in created:
        entries.append({"op": "switch", "from": before["branch"], "to": after["branch"], "from_head": before["head"]})
    for e in entries:
        e["repo"] = root
    return entries


def push_changes(root: str, remote: str, before: dict | None, after: dict | None, b_refs: dict, a_refs: dict) -> list[dict]:
    """Branches the remote moved to a commit we have; someone else's push in the meantime isn't local."""
    entries = []
    if before is not None and after is not None:
        for branch, sha in after.items():
            if before.get(branch) != sha and is_local_commit(root, sha):
                entries.append({"op": "push", "remote": remote, "branch": branch, "before": before.get(branch), "after": sha, "verified": True})
    else:
        # The remote couldn't be asked; a reflog line written by push still tells pushes from fetches.
        prefix = f"refs/remotes/{remote}/"
        for ref, sha in a_refs.items():
            if ref.startswith(prefix) and b_refs.get(ref) != sha:
                last = git(root, "reflog", "show", "-1", "--format=%gs", ref) or ""
                if last.startswith("update by push"):
                    entries.append({"op": "push", "remote": remote, "branch": ref[len(prefix) :], "before": b_refs.get(ref), "after": sha, "verified": False})
    for e in entries:
        e["repo"] = root
    return entries


def _safe(name: str) -> str:
    return re.sub(r"[^\w.-]", "_", name)


def journal_path(session: str) -> str:
    return os.path.join(STATE_DIR, f"{_safe(session)}.jsonl")


def meta_path(session: str) -> str:
    return os.path.join(STATE_DIR, f"{_safe(session)}.meta.json")


def pending_path(session: str, tool_use_id: str) -> str:
    return os.path.join(PENDING_DIR, f"{_safe(session)}-{_safe(tool_use_id)}.json")


def load_json(path: str, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path: str, value) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(value, f)
    os.replace(tmp, path)


def append_journal(session: str, entries: list[dict]) -> None:
    if not entries:
        return
    os.makedirs(STATE_DIR, exist_ok=True)
    with open(journal_path(session), "a") as f:
        for e in entries:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")


def read_journal(session: str) -> list[dict]:
    try:
        with open(journal_path(session)) as f:
            return [json.loads(line) for line in f if line.strip()]
    except OSError:
        return []


def drop_orphaned_pending() -> None:
    try:
        names = os.listdir(PENDING_DIR)
    except OSError:
        return
    cutoff = time.time() - PENDING_MAX_AGE
    for name in names:
        path = os.path.join(PENDING_DIR, name)
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass
