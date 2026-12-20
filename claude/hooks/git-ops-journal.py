#!/usr/bin/env python3
"""PreToolUse ("pre") and PostToolUse / PostToolUseFailure ("post") hook
(matcher: Bash) that journals what a Bash call changed in git: branches
created or switched, pushes, worktrees added and PRs opened.

Principles: 原則4「人間をボトルネックにさせない」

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


# git push options that take the next word as their value
PUSH_OPTS_WITH_ARG = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
# git commands that create no local branch themselves (their hooks and configured tools aside); an alias
# or a git-<name> program may, as may the rest
NO_BRANCH_COMMANDS = {
    "add", "am", "annotate", "apply", "archive", "blame", "cat-file", "check-ignore", "cherry",
    "cherry-pick", "clean", "clone", "commit", "config", "count-objects", "describe", "diff", "difftool",
    "format-patch", "fsck", "gc", "grep", "help", "init", "log", "ls-files", "ls-remote", "ls-tree",
    "maintenance", "merge", "merge-base", "mergetool", "mv", "notes", "prune", "range-diff",
    "reflog", "repack", "reset", "restore", "rev-list", "rev-parse", "revert", "rm", "shortlog",
    "show", "show-ref", "sparse-checkout", "status", "tag", "version",
}
# git branch options under which it lists, deletes or sets upstream and creates nothing, whatever else is
# given (not -a, -r or -v: `git branch -v x` creates x)
BRANCH_NO_CREATE_OPTS = {
    "-l", "--list", "--show-current", "-d", "-D", "--delete", "--contains", "--no-contains", "--merged",
    "--no-merged", "--points-at", "-u", "--set-upstream-to", "--unset-upstream", "--edit-description",
}
# git rebase short options taking a value; the rest of the word, if any, is that value
REBASE_SHORT_OPTS_WITH_ARG = "CSXrsx"
# git rebase long options that may run a command: their own, an exec line of the todo list or its editor
REBASE_TODO_OPTS = ("exec", "interactive", "continue", "skip", "edit-todo")


class Scan(NamedTuple):
    dirs: list[str]
    pushes: list[tuple[str, str | None]]  # (directory, remote named on the command line)
    opens_pr: bool
    runs_git: bool
    creates_branch: bool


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


def rebase_runs_commands(args: list[str]) -> bool:
    """--exec runs a command and -i a todo list an editor may add exec lines to; --continue and --skip go on
    with a stopped rebase's todo, and --edit-todo opens it in that editor. git takes a long option by any
    unambiguous prefix (--ex, --in, --cont)."""
    for a in args:
        if a == "--":
            break
        if a.startswith("--"):
            name = a[2:].split("=", 1)[0]
            if len(name) >= 2 and any(o.startswith(name) for o in REBASE_TODO_OPTS):
                return True
        elif a.startswith("-"):
            for ch in a[1:]:
                if ch in "ix":
                    return True
                if ch in REBASE_SHORT_OPTS_WITH_ARG:
                    break
    return False


def creates_branch(sub: str, args: list[str], where: str) -> bool:
    """Whether `git <sub> <args>` run in where may create a local branch, not a parallel session's meanwhile.
    A branch another program in the same call creates (a script, python) is not seen."""
    if any(ch in a for a in args for ch in "$`*?[{\\"):
        return True  # bash decides the words, not the text
    if sub == "branch":
        names = [a for a in args if not a.startswith("-")]
        return bool(names) and not any(a.split("=", 1)[0] in BRANCH_NO_CREATE_OPTS for a in args)
    if sub == "worktree":
        return next((a for a in args if not a.startswith("-")), None) == "add"
    if sub == "stash":
        return next((a for a in args if not a.startswith("-")), None) == "branch"
    if sub in ("bisect", "submodule"):  # bisect run and submodule foreach run any command
        return any(a in ("run", "foreach") for a in args)
    if sub == "remote":  # a fetch, whose configured refspec may write local branches
        return any(a in ("update", "-f", "--fetch") for a in args)
    if sub == "rebase":
        return rebase_runs_commands(args)
    if sub == "push":  # into this repository, by path, URL or a remote's
        remote = push_remote_arg(args) or state.push_remote(where, state.git(where, "symbolic-ref", "--quiet", "--short", "HEAD"))
        return state.pushes_into_itself(where, remote)
    return sub not in NO_BRANCH_COMMANDS


def scan_command(command: str, cwd: str) -> Scan:
    import shell_commands

    shell_commands.start_clock()
    dirs, pushes, opens_pr, runs_git, creates = [cwd], [], False, False, False
    for tokens in shell_commands.runnable_commands(command):
        name = os.path.basename(tokens[0]) if tokens else ""
        if name not in ("git", "gh"):
            continue
        runs_git = True
        if name == "gh":
            pr_create = shell_commands.is_pr_create(tokens)
            opens_pr = opens_pr or pr_create
            creates = creates or not pr_create  # gh pr checkout and gh aliases may
            continue
        parsed = state.git_subcommand(tokens, cwd)
        if not parsed:
            continue
        sub, args, where = parsed
        dirs.append(where)
        creates = creates or creates_branch(sub, args, where)
        if sub == "push":
            pushes.append((where, push_remote_arg(args)))
    return Scan(dirs, pushes, opens_pr, runs_git, creates)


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
        {"command": command, "opens_pr": scan.opens_pr, "creates_branch": scan.creates_branch, "snapshots": snaps, "remotes": remotes},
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
        entries += state.local_changes(root, before, after, pending.get("creates_branch", True))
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
