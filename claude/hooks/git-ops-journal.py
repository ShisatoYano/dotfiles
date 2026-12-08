#!/usr/bin/env python3
"""PreToolUse ("pre") and PostToolUse / PostToolUseFailure ("post") hook
(matcher: Bash) that journals what a Bash call changed in git: branches
created or switched, pushes, worktrees added and PRs opened.

Root cause this guards against: branch switches, pushes and PR creation are
moving from per-call approval to running on their own, and a wrong one must
still be noticed and undone. Each entry keeps what an undo needs (the branch
the repository was on, the remote's sha before the push), and
report-git-ops.py shows them to the user at the end of the turn.

Also runs on PostToolUseFailure: a failed call may still have changed git.
Never prints a decision and always exits 0, so journaling never changes
whether a call runs.
"""
import json
import os
import sys
import time
from typing import NamedTuple

import git_ops_state as state


# git global options that take the next word as their value
GIT_OPTS_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix", "--config-env"}
# git push options that take the next word as their value
PUSH_OPTS_WITH_ARG = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}


class Scan(NamedTuple):
    dirs: list[str]
    pushes: list[tuple[str, str | None]]  # (directory, remote named on the command line)
    opens_pr: bool
    runs_git: bool


def git_subcommand(tokens: list[str], cwd: str) -> tuple[str, list[str], str] | None:
    """(subcommand, its arguments, directory it runs in) of a git command."""
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if not tok.startswith("-"):
            return tok, tokens[i + 1 :], cwd
        if tok == "-C" and i + 1 < len(tokens):
            cwd = os.path.join(cwd, os.path.expanduser(tokens[i + 1]))
        i += 2 if tok in GIT_OPTS_WITH_ARG else 1
    return None


def push_remote_arg(args: list[str]) -> str | None:
    i = 0
    while i < len(args):
        if args[i] == "--":
            return args[i + 1] if i + 1 < len(args) else None
        if args[i].startswith("--repo="):
            return args[i][len("--repo=") :]
        if not args[i].startswith("-"):
            return args[i]
        i += 2 if args[i] in PUSH_OPTS_WITH_ARG else 1
    return None


def scan_command(command: str, cwd: str) -> Scan:
    import shell_commands

    shell_commands.start_clock()
    dirs, pushes, opens_pr, runs_git = [cwd], [], False, False
    for tokens in shell_commands.runnable_commands(command):
        name = os.path.basename(tokens[0]) if tokens else ""
        if name not in ("git", "gh"):
            continue
        runs_git = True
        if name == "gh":
            opens_pr = opens_pr or tokens[1:3] == ["pr", "create"]
            continue
        parsed = git_subcommand(tokens, cwd)
        if not parsed:
            continue
        sub, args, where = parsed
        dirs.append(where)
        if sub == "push":
            pushes.append((where, push_remote_arg(args)))
    return Scan(dirs, pushes, opens_pr, runs_git)


def pre(data: dict) -> None:
    session, tool_use_id = data.get("session_id"), data.get("tool_use_id")
    command = data.get("tool_input", {}).get("command", "")
    if not (session and tool_use_id and command):
        return
    cwd = data.get("cwd") or os.getcwd()
    scan = scan_command(command, cwd)
    if not scan.runs_git:
        return
    state.drop_orphaned_pending()
    snaps = {}
    for d in scan.dirs:
        root = state.repo_root(d)
        if root and root not in snaps:
            snaps[root] = state.snapshot(root)
    remotes = {}
    for d, remote in scan.pushes:
        root = state.repo_root(d)
        if root in snaps:
            remote = remote or state.push_remote(root, snaps[root]["branch"])
            remotes.setdefault(root, {})[remote] = state.remote_heads(root, remote)
    meta = state.load_json(state.meta_path(session), {})
    start = meta.setdefault("start", {})
    for root, snap in snaps.items():
        start.setdefault(root, {"branch": snap["branch"], "head": snap["head"]})
    state.save_json(state.meta_path(session), meta)
    state.save_json(
        state.pending_path(session, tool_use_id),
        {"command": command, "opens_pr": scan.opens_pr, "snapshots": snaps, "remotes": remotes},
    )


def post(data: dict) -> None:
    session, tool_use_id = data.get("session_id"), data.get("tool_use_id")
    if not (session and tool_use_id):
        return
    path = state.pending_path(session, tool_use_id)
    pending = state.load_json(path, None)
    if pending is None:
        return
    os.remove(path)
    entries = []
    for root, before in pending["snapshots"].items():
        if not os.path.isdir(root):
            continue
        after = state.snapshot(root)
        entries += state.local_changes(root, before, after)
        for remote, heads in pending["remotes"].get(root, {}).items():
            now = state.remote_heads(root, remote) if heads is not None else None
            entries += state.push_changes(root, remote, heads, now, before["refs"], after["refs"])
    if pending["opens_pr"]:
        output = json.dumps([data.get("tool_response"), data.get("error")])
        repo = next(iter(pending["snapshots"]), None)
        entries += [{"op": "pr_create", "url": url, "repo": repo} for url in dict.fromkeys(state.PR_URL.findall(output))]
    ts = time.strftime("%Y-%m-%dT%H:%M:%S")
    for e in entries:
        e.update(ts=ts, command=pending["command"][:300])
    state.append_journal(session, entries)


def main() -> int:
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") != "Bash":
            return 0
        {"pre": pre, "post": post}[sys.argv[1]](data)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
