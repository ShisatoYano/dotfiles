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

A call made from a temporary directory is not journaled (temp_dirs.py).
"""
import json
import os
import sys
import time
from typing import NamedTuple

import git_ops_state as state
import temp_dirs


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
# git commands that leave a worktree on the branch it was on (post() covers a rebase pull stopped on a
# conflict, which detaches HEAD until it is finished or aborted); branch, stash and submodule depend on their words
NO_SWITCH_COMMANDS = NO_BRANCH_COMMANDS | {"fetch", "pull", "push", "remote", "worktree"}
# git commands that add or move no worktree
NO_WORKTREE_COMMANDS = NO_BRANCH_COMMANDS | {"branch", "checkout", "fetch", "pull", "push", "remote", "stash", "switch"}
# git branch options under which it lists, deletes or sets upstream and creates nothing, whatever else is
# given (not -a, -r or -v: `git branch -v x` creates x)
BRANCH_NO_CREATE_OPTS = {
    "-l", "--list", "--show-current", "-d", "-D", "--delete", "--contains", "--no-contains", "--merged",
    "--no-merged", "--points-at", "-u", "--set-upstream-to", "--unset-upstream", "--edit-description",
}
# programs and shell words that neither switch branches nor add worktrees, as they run no other command; any other
# program next to git may, and so may one named by a path or an expansion
NO_SWITCH_PROGRAMS = {
    "[", "basename", "cat", "cd", "cmp", "cut", "date", "df", "diff", "dirname", "du", "echo", "egrep", "exit",
    "export", "false", "fgrep", "grep", "head", "jq", "ls", "mkdir", "printf", "pwd", "readlink", "realpath",
    "set", "sleep", "stat", "tail", "test", "touch", "tr", "true", "uniq", "unset", "wc", "which", "done", "fi", "for",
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
    switches: bool
    adds_worktree: bool
    pulls: bool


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


def bash_decides(args: list[str]) -> bool:
    """Whether bash, not the text, decides some of the words."""
    return any(ch in a for a in args for ch in "$`*?[{\\")


def first_name(args: list[str]) -> str | None:
    return next((a for a in args if not a.startswith("-")), None)


def creates_branch(sub: str, args: list[str], where: str) -> bool:
    """Whether `git <sub> <args>` run in where may create a local branch, not a parallel session's meanwhile.
    A branch another program in the same call creates (a script, python) is not seen."""
    if bash_decides(args):
        return True
    if sub == "branch":
        names = [a for a in args if not a.startswith("-")]
        return bool(names) and not any(a.split("=", 1)[0] in BRANCH_NO_CREATE_OPTS for a in args)
    if sub == "worktree":
        return first_name(args) == "add"
    if sub == "stash":
        return first_name(args) == "branch"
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


def may_switch(sub: str, args: list[str]) -> bool:
    """Whether `git <sub> <args>` may change the branch a worktree is on, as creates_branch() reads it."""
    if sub in NO_SWITCH_COMMANDS:
        return False
    if sub in ("branch", "stash", "submodule") and bash_decides(args):
        return True
    if sub == "branch":  # -m renames, perhaps the current branch; git takes --move by --mo or longer
        return any(
            "--move".startswith(a) and len(a) >= 4 if a.startswith("--") else a.startswith("-") and ("m" in a or "M" in a)
            for a in args
        )
    if sub == "stash":
        return first_name(args) == "branch"
    if sub == "submodule":
        return "foreach" in args
    return True


def may_add_worktree(sub: str, args: list[str]) -> bool:
    """Whether `git <sub> <args>` may add or move a worktree."""
    if sub in NO_WORKTREE_COMMANDS:
        return False
    if sub in ("bisect", "rebase", "submodule", "worktree") and bash_decides(args):
        return True
    if sub == "worktree":
        return first_name(args) in ("add", "move", "repair")
    if sub in ("bisect", "submodule"):
        return any(a in ("run", "foreach") for a in args)
    if sub == "rebase":
        return rebase_runs_commands(args)
    return True


def scan_command(command: str, cwd: str) -> Scan:
    import shell_commands

    shell_commands.start_clock()
    dirs, pushes, opens_pr, runs_git = [cwd], [], False, False
    creates = switches = adds_worktree = pulls = False
    for words in shell_commands.runnable_words(command):
        name = shell_commands.plain_name(words[0])
        tokens = [name] + [w.value for w in words[1:]]
        if name not in ("git", "gh"):
            if words[0].value not in NO_SWITCH_PROGRAMS:
                switches = adds_worktree = True
            continue
        runs_git = True
        if name == "gh":
            pr_create = shell_commands.is_pr_create(tokens)
            opens_pr = opens_pr or pr_create
            if not pr_create:  # gh pr checkout and gh aliases may
                creates = switches = adds_worktree = True
            continue
        parsed = state.git_subcommand(tokens, cwd)
        if not parsed:
            continue
        sub, args, where = parsed
        dirs.append(where)
        creates = creates or creates_branch(sub, args, where)
        switches = switches or may_switch(sub, args)
        adds_worktree = adds_worktree or may_add_worktree(sub, args)
        pulls = pulls or sub == "pull"
        if sub == "push":
            pushes.append((where, push_remote_arg(args)))
    return Scan(dirs, pushes, opens_pr, runs_git, creates, switches, adds_worktree, pulls)


def pre(data: dict) -> None:
    session, tool_use_id = data.get("session_id"), data.get("tool_use_id")
    command = data.get("tool_input", {}).get("command", "")
    if not (session and tool_use_id and command) or temp_dirs.is_temp_trial(data.get("cwd"), state.STATE_DIR):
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
    remotes, destinations, reflogs = {}, {}, {}
    for d, remote in scan.pushes:
        root = state.repo_root(d)
        if root in snaps:
            remote = remote or state.push_remote(root, snaps[root]["branch"])
            pair = state.remote_urls(root, remote)
            destinations.setdefault(root, {})[remote] = pair
            urls = state.push_destinations(*pair)
            remotes.setdefault(root, {})[remote] = [
                state.remote_heads(root, t) if urls is None or state.reads_as_written(root, t) else None for t in urls or [remote]
            ]
            reflogs.setdefault(root, {})[remote] = state.reflog(root, remote)
    meta = state.load_json(state.meta_path(session), {})
    start = meta.setdefault("start", {})
    for root, snap in snaps.items():
        if root not in start:
            start[root] = {"branch": snap["branch"], "head": snap["head"], "rebasing": state.is_rebasing(root)}
    state.save_json(state.meta_path(session), meta)
    state.save_json(
        state.pending_path(session, tool_use_id),
        {
            "command": command, "opens_pr": scan.opens_pr, "creates_branch": scan.creates_branch, "switches": scan.switches,
            "adds_worktree": scan.adds_worktree, "pulls": scan.pulls, "snapshots": snaps, "remotes": remotes,
            "destinations": destinations, "reflogs": reflogs,
        },
    )


def post(data: dict) -> None:
    # Why: no temp_dirs check. pre() already judged the cwd the call started in, and the cwd here follows a cd
    # inside the command, which would drop the entry of `git switch x && cd /tmp`.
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
        # A pending file an older pre hook wrote has not every key; it is then judged as that version did.
        switches = pending.get("switches", True) or (pending.get("pulls", False) and state.is_rebasing(root))
        entries += state.local_changes(
            root, before, after, pending.get("creates_branch", True), switches, pending.get("adds_worktree", True)
        )
        for remote, heads in pending["remotes"].get(root, {}).items():
            pair = pending.get("destinations", {}).get(root, {}).get(remote)
            urls = state.push_destinations(*pair) if pair else None
            moved = bool(pair) and state.push_urls(root, remote) != pair[1]
            befores = heads if isinstance(heads, list) else [heads]  # a pending file an older pre hook wrote
            logs = pending.get("reflogs") or pending.get("push_logs")
            sent, taken_in = state.pushed_since(remote, logs[root][remote], state.reflog(root, remote)) if logs else (None, {})
            if "reflogs" not in pending:  # push_logs holds pushes only, so every earlier fetch would look new
                taken_in = {}
            entries += state.destination_changes(root, remote, urls, befores, before["refs"], after["refs"], sent, taken_in, moved)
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
