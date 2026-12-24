"""State and checks shared by git-ops-journal.py, report-git-ops.py and the
hooks that allow git operations without a prompt.

Changes are diffed from repository snapshots taken before and after a Bash
call, not parsed from the command, so a failed push or a refused switch leaves
no entry. A parallel session's changes show up too, so a push is told by the
tracking refs and their reflogs, and the command decides whether a new branch,
a switch or a new worktree may be the call's own.
"""
import collections
import json
import os
import re
import shlex
import subprocess
import time
from typing import NamedTuple

STATE_DIR = os.path.expanduser("~/.local/state/claude-code/git-ops")
PENDING_DIR = os.path.join(STATE_DIR, "pending")
PENDING_MAX_AGE = 24 * 3600
GIT_TIMEOUT = 2.0
LS_REMOTE_TIMEOUT = 15.0
CLAUDE_TRAILER = "noreply@anthropic.com"
SHELL_OPERATOR = re.compile(r"^[();<>|&]+$")
GIT_GLOBAL_OPTS_TAKING_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix", "--config-env"}
PR_URL = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")


def git(cwd: str, *args: str, timeout: float = GIT_TIMEOUT, env: dict | None = None) -> str | None:
    try:
        r = subprocess.run(["git", "-C", cwd, *args], capture_output=True, text=True, timeout=timeout, env=env)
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


def common_dir(git_dir_or_cwd: str, explicit: bool = False) -> str | None:
    """The repository's shared git directory; explicit takes the path as the git directory without searching upward."""
    args = ["--git-dir", git_dir_or_cwd] if explicit else ["-C", git_dir_or_cwd]
    try:
        r = subprocess.run(["git", *args, "rev-parse", "--path-format=absolute", "--git-common-dir"], capture_output=True, text=True, timeout=GIT_TIMEOUT)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return os.path.realpath(r.stdout.strip()) if r.returncode == 0 else None


def remote_urls(cwd: str, remote: str) -> tuple[str, list[str]]:
    """Where a fetch from remote, a remote's name or a URL, reads and a push to it writes, as git resolves
    them: after url.<base>.insteadOf and pushInsteadOf. When git can't tell, the configured URLs or remote itself."""
    shown = git(cwd, "remote", "show", "-n", "--", remote, env=dict(os.environ, LC_ALL="C"))  # -n: no network; C: untranslated
    fetch, push = (
        [line[len(label) :] for line in (shown or "").splitlines() if line.startswith(label)]
        for label in ("  Fetch URL: ", "  Push  URL: ")
    )
    if not (fetch and push):
        configured = (git(cwd, "config", "--get-all", f"remote.{remote}.url") or remote).splitlines()
        fetch, push = configured, (git(cwd, "config", "--get-all", f"remote.{remote}.pushurl") or "").splitlines() or configured
    return fetch[0], push


def push_urls(cwd: str, remote: str) -> list[str]:
    return remote_urls(cwd, remote)[1]


def push_destinations(fetch: str, push: list[str]) -> list[str] | None:
    """remote_urls()' push URLs when they are not the one a fetch reads; None when they are."""
    return None if push == [fetch] else push


def reads_as_written(root: str, url: str) -> bool:
    """Whether ls-remote and fetch go to url itself; an insteadOf may rewrite a resolved push URL once more."""
    return remote_urls(root, url)[0] == url


def pushes_into_itself(cwd: str, remote: str) -> bool:
    """Whether a push from cwd to remote, a path, URL or remote name, writes to cwd's own repository."""
    own = common_dir(cwd)
    if own is None:
        return True  # cwd is no repository, so where it runs is unknown (a cd before it, say)
    base = git(cwd, "rev-parse", "--show-toplevel") or cwd  # git runs from the top of a worktree, from cwd elsewhere (bare)
    for url in push_urls(cwd, remote):
        if url.startswith("file://"):
            rest = url[len("file://") :]
            path = rest[rest.find("/") :] if "/" in rest else rest  # git drops the host
        elif "://" in url or ":" in url.split("/", 1)[0]:
            continue  # a network URL, host:path or <helper>::<address>
        else:
            path = url
        path = os.path.join(base, os.path.expanduser(path))
        for suffix in ("/.git", "", ".git/.git", ".git"):  # the order receive-pack tries
            if os.path.exists(path + suffix):
                found = common_dir(path + suffix, explicit=True)
                if found:
                    if found == own:
                        return True
                    break
    return False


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


def rebase_dirs(root: str) -> list[str]:
    paths = (git(root, "rev-parse", "--path-format=absolute", "--git-path", "rebase-merge", "--git-path", "rebase-apply") or "").splitlines()
    return [p for p in paths if os.path.isdir(p)]


def is_rebasing(root: str) -> bool:
    return bool(rebase_dirs(root))


def stopped_rebase(root: str) -> tuple[str | None, str | None] | None:
    """Where `git rebase --abort` would return to: the branch (None for a detached HEAD) and the commit.
    None when no rebase is stopped; a stopped `git am` has no head-name."""
    for path in rebase_dirs(root):
        try:
            with open(os.path.join(path, "head-name")) as f:
                name = f.read().strip()
            with open(os.path.join(path, "orig-head")) as f:
                head = f.read().strip()
        except OSError:
            continue
        return name[len("refs/heads/") :] if name.startswith("refs/heads/") else None, head
    return None


def logs_no_push(root: str, ref: str) -> bool:
    """Whether a push would leave no reflog line on ref: logging is off and ref has no reflog to go on with."""
    return git(root, "config", "--type=bool", "--get", "core.logAllRefUpdates") == "false" and git(root, "reflog", "exists", ref) is None


def reflog(root: str, remote: str) -> list[str] | None:
    """The reflog lines of remote's tracking refs, newest first for each ref; None when git couldn't tell,
    as old pushes would look new against an empty log."""
    out = git(root, "log", "-g", "--date=unix", "--format=%gD%x09%H%x09%gs", f"--remotes={remote}")
    if out is None:
        return None
    return [line.rstrip("\t") for line in out.splitlines()]  # git() strips the last line's empty message


def pushed_since(remote: str, before: list[str] | None, after: list[str] | None) -> tuple[dict[str, str], dict[str, str]]:
    """(sent, taken_in) between two reflog() of remote: each branch pushed, with the commit its last push sent;
    and, of those, the ones fetched or pulled before that push, with the commit last taken in then."""
    sent, taken_in, fetched = {}, {}, {}
    if before is None or after is None:
        return sent, taken_in
    old = collections.Counter(before)
    prefix = f"refs/remotes/{remote}/"
    for line in reversed(after):  # oldest first
        if old[line]:
            old[line] -= 1
            continue
        selector, _, rest = line.partition("\t")
        sha, _, message = rest.partition("\t")
        ref = selector.rsplit("@{", 1)[0]
        if not ref.startswith(prefix):
            continue
        branch = ref[len(prefix) :]
        if not message.startswith("update by push"):
            fetched[branch] = sha
            continue
        sent[branch] = sha
        if branch in fetched:
            taken_in[branch] = fetched[branch]
    return sent, taken_in


def local_changes(
    root: str, before: dict, after: dict, creates_branch: bool = True, switches: bool = True, adds_worktree: bool = True
) -> list[dict]:
    """Worktrees, branches and switches, in the order their undo commands must run.

    creates_branch, switches, adds_worktree: whether the command may do each. Without it, a new branch,
    a changed HEAD or a new worktree is taken for another session's, not this call's."""
    entries = []
    for path in after["worktrees"]:
        if adds_worktree and path not in before["worktrees"]:
            entries.append({"op": "worktree_add", "path": path})
    b_refs, a_refs = before["refs"], after["refs"]
    created = set()
    for ref, sha in a_refs.items():
        if creates_branch and ref.startswith("refs/heads/") and ref not in b_refs:
            name = ref[len("refs/heads/") :]
            created.add(name)
            entries.append({
                "op": "create_branch", "branch": name, "head": sha, "checked_out": after["branch"] == name,
                "from_branch": before["branch"], "from_head": before["head"],
            })
    if switches and after["branch"] != before["branch"] and after["branch"] not in created:
        entries.append({"op": "switch", "from": before["branch"], "to": after["branch"], "from_head": before["head"]})
    for e in entries:
        e["repo"] = root
    return entries


def push_changes(
    root: str, remote: str, before: dict | None, after: dict | None, b_refs: dict, a_refs: dict, sent: dict[str, str] | None,
    taken_in: dict[str, str],
) -> list[dict]:
    """The call's pushes: those sent, pushed_since() of the call, and branches the remote moved without a
    reflog line, to a tracking ref that already held that commit or, with no tracking ref, to a commit we
    have. sent is None when the pre hook took no reflog(). What a push replaced is taken_in's commit if the
    branch has one, as others may have pushed after the pre hook looked."""
    prefix = f"refs/remotes/{remote}/"
    entries = []
    if before is not None and after is not None:
        for branch, sha in (sent or {}).items():
            replaced = taken_in.get(branch, before.get(branch))
            if replaced != sha:
                entries.append({"op": "push", "remote": remote, "branch": branch, "before": replaced, "after": sha, "verified": True})
        for branch, sha in after.items():
            if branch in (sent or {}) or before.get(branch) == sha:
                continue
            ref = prefix + branch
            tracked = a_refs.get(ref)
            if sent is None or logs_no_push(root, ref):
                ours = is_local_commit(root, sha)
            else:  # a tracking ref that changed without a push's line was fetched
                ours = b_refs.get(ref) == tracked and (sha == tracked if tracked else is_local_commit(root, sha))
            if ours:
                entries.append({"op": "push", "remote": remote, "branch": branch, "before": before.get(branch), "after": sha, "verified": True})
    else:
        # The remote couldn't be asked; the reflog still tells pushes from fetches.
        if sent is None:
            sent = {
                ref[len(prefix) :]: sha for ref, sha in a_refs.items()
                if ref.startswith(prefix) and (git(root, "reflog", "show", "-1", "--format=%gs", ref) or "").startswith("update by push")
            }
        for branch, sha in sent.items():
            replaced = taken_in.get(branch, b_refs.get(prefix + branch))
            if replaced != sha:
                entries.append({"op": "push", "remote": remote, "branch": branch, "before": replaced, "after": sha, "verified": False})
    for e in entries:
        e["repo"] = root
    return entries


def destination_changes(
    root: str, remote: str, urls: list[str] | None, befores: list[dict | None], b_refs: dict, a_refs: dict,
    sent: dict[str, str] | None, taken_in: dict[str, str], moved: bool,
) -> list[dict]:
    """push_changes() over each URL in urls, push_destinations() before the call. moved: the call changed
    where a push goes, so what it replaced is unknown. The entries go to a file kept for good: no URL in them."""
    places = list(zip(urls or [remote], befores))
    if moved:
        places.append((remote, None))  # the reflog tells a push the old place doesn't show
    entries = {}
    for target, heads in places:
        now = remote_heads(root, target) if heads is not None else None
        for e in push_changes(root, remote, heads, now, b_refs, a_refs, sent, {} if urls or moved else taken_in):
            if moved:
                e["moved"] = True
            elif urls:
                e["destinations"] = len(urls)
                # Only noted: a destination spelled differently may still be the fetch source.
                if taken_in.get(e["branch"], e["before"]) != e["before"]:
                    e["fetched"] = taken_in[e["branch"]]
            entries.setdefault(e["branch"], e)
    return list(entries.values())


class GitCall(NamedTuple):
    sub: str
    args: list[str]
    cwd: str


def git_subcommand(tokens: list[str], cwd: str) -> GitCall | None:
    if not tokens or tokens[0] != "git":
        return None
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if not tok.startswith("-"):
            return GitCall(tok, tokens[i + 1 :], cwd)
        if tok == "-C" and i + 1 < len(tokens):
            cwd = os.path.join(cwd, os.path.expanduser(tokens[i + 1]))
        i += 2 if tok in GIT_GLOBAL_OPTS_TAKING_VALUE else 1
    return None


def literal_only(command: str) -> bool:
    """No expansion, glob, comment or line break bash would act on, and no "~" kept literal by quotes."""
    quote = ""
    for ch in command:
        if quote == "'":
            if ch == "'":
                quote = ""
            elif ch == "~":
                return False
        elif quote == '"':
            if ch == '"':
                quote = ""
            elif ch in "$`\\!~":
                return False
        elif ch in "'\"":
            quote = ch
        elif ch in "$`\\#\n!*?[]{}":
            return False
    return not quote


def plain_segments(command: str) -> list[list[str]] | None:
    """The simple commands of command when it is nothing but literal words joined by &&."""
    if not literal_only(command):
        return None
    lexer = shlex.shlex(command, posix=True, punctuation_chars=True)
    lexer.whitespace_split, lexer.commenters = True, ""
    try:
        words = list(lexer)
    except ValueError:
        return None
    segments = [[]]
    for w in words:
        if w == "&&":
            segments.append([])
        elif SHELL_OPERATOR.match(w):
            return None
        else:
            segments[-1].append(w)
    return segments if all(segments) else None


def only_git(command: str, cwd: str, ok) -> bool:
    """Whether command is plain `git -C <dir>... <sub>` calls passing ok(sub, args, dir), with plain cds between.

    A hook's allow covers the whole Bash call, so nothing else may ride along: no other command, prefix,
    redirection or git option that changes what runs (-c, --git-dir, ...)."""
    segments = plain_segments(command)
    if segments is None:
        return False
    ran_git = False
    for seg in segments:
        if seg[0] == "cd" and len(seg) == 2 and seg[1].startswith(("/", "~/")):
            # bash's cd is logical ("link/.." stays put); relative paths are refused because CDPATH may redirect them.
            cwd = os.path.normpath(os.path.expanduser(seg[1]))
            continue
        if seg[0] != "git":
            return False
        where, i = cwd, 1
        while i < len(seg) and seg[i].startswith("-"):
            if seg[i] != "-C" or i + 1 >= len(seg):
                return False
            where = os.path.join(where, os.path.expanduser(seg[i + 1]))
            i += 2
        if i >= len(seg) or not ok(seg[i], seg[i + 1 :], where):
            return False
        ran_git = True
    return ran_git


def is_fetch(sub: str, args: list[str], where: str) -> bool:
    """`git fetch [-q] [<remote>]`: options such as --upload-pack run commands, refspecs move local branches."""
    if sub != "fetch":
        return False
    names = [a for a in args if a not in ("-q", "--quiet")]
    return len(names) <= 1 and all(n in (git(where, "remote") or "").split() for n in names)


def session_branches(session: str | None, root: str) -> set[str]:
    if not session:
        return set()
    return {e["branch"] for e in read_journal(session) if e.get("op") == "create_branch" and e.get("repo") == root}


def allow(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": reason}}))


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
