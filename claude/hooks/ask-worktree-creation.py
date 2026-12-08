#!/usr/bin/env python3
"""PreToolUse hook (matchers: Bash, EnterWorktree) that asks the user for
approval before Claude creates a git worktree (`git worktree add` via Bash, or
the EnterWorktree tool).

Root cause this guards against: Claude was creating worktrees on its own
initiative during implementation work without the user asking for isolation,
and leaving them behind afterwards. Commands are read the way bash runs them
(shell_commands.runnable_commands), so env, subshells and sh -c don't hide one.

EnterWorktree, and a call that is nothing but `git worktree add <path>
<commit-ish>` (and `git fetch`) with the path under
git_ops_state.WORKTREE_ROOTS, are allowed without a prompt; the Stop hooks
still remind about cleanup and report the worktree.

Emits permissionDecision "ask" on stdout (Claude Code PreToolUse hook
contract), so the permission prompt appears even in auto mode. Paths passed to
`git worktree add` are recorded per session so remind-worktree-cleanup.py
(Stop hook) can push Claude to remove them before ending its turn. Running past
shell_commands.MAX_DEPTH or TIME_LIMIT asks too, and so does an unexpected
error when the command contains "git" (others pass, so a bug in this script
can't break every Bash call).
"""
import json
import os
import sys


STATE_DIR = os.path.expanduser("~/.local/state/claude-code/worktrees")

GUIDANCE_GIT_WORKTREE_ADD = (
    "worktree の作成(git worktree add)にはユーザーの承認が必要です。 (matched: {reason})\n"
    "作業が終わったら `git worktree remove <path>` で削除してください。"
    "置き場所を ~/.cache/claude-code/worktrees/ の下にし、起点を明示した `git worktree add <path> <commit-ish>` を単独で実行すると、確認なしで進みます。"
    "残す必要がある場合は、その旨をユーザーに確認してください。"
)

ALLOW_REASON = "決めた置き場所へのworktree作成のため、確認なしで実行します(ターンの終わりに報告されます)。"

UNPARSED_GUIDANCE = "Hookがこのコマンドを解析できなかったため、git を実行しうるコマンドとして承認を求めます。 (error: {error})"

# git global options that consume the following token as their argument
OPTS_WITH_ARG = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--exec-path",
    "--super-prefix",
    "--config-env",
}

# `git worktree add` options that consume the following token as their argument
ADD_OPTS_WITH_ARG = {"-b", "-B", "--reason"}

def worktree_add_path(tokens: list[str], cwd: str) -> str | None:
    """Return the absolute target path if tokens are `git ... worktree add`,
    "" if it is one but the path can't be determined, else None."""
    if not tokens or tokens[0] != "git":
        return None
    base = cwd
    i = 1
    while i < len(tokens) and tokens[i].startswith("-"):
        tok = tokens[i]
        if tok == "-C" and i + 1 < len(tokens):
            base = os.path.join(base, os.path.expanduser(tokens[i + 1]))
        i += 2 if ("=" not in tok and tok in OPTS_WITH_ARG) else 1
    if tokens[i : i + 2] != ["worktree", "add"]:
        return None
    i += 2
    while i < len(tokens):
        tok = tokens[i]
        if tok == "--":
            i += 1
            break
        if not tok.startswith("-"):
            break
        i += 2 if ("=" not in tok and tok in ADD_OPTS_WITH_ARG) else 1
    if i >= len(tokens):
        return ""
    return os.path.normpath(os.path.join(base, os.path.expanduser(tokens[i])))


def find_worktree_adds(command: str, cwd: str) -> list[tuple[str, str]]:
    """Return (command, absolute path or "") for each `git worktree add` bash may run."""
    found = []
    for tokens in shell_commands.runnable_commands(command):
        segment = " ".join(tokens)
        # Follow plain `cd <dir>` so relative paths resolve like the shell would.
        if len(tokens) == 2 and tokens[0] == "cd":
            cwd = os.path.join(cwd, os.path.expanduser(tokens[1]))
            continue
        path = worktree_add_path(tokens, cwd)
        if path is not None:
            found.append((segment, path))
    return found


def names_start_point(args: list[str]) -> bool:
    """Whether `worktree add` args give a commit-ish after the path."""
    positional, i = [], 1
    while i < len(args):
        tok = args[i]
        if tok == "--":
            positional += args[i + 1 :]
            break
        if tok.startswith("-"):
            i += 2 if ("=" not in tok and tok in ADD_OPTS_WITH_ARG) else 1
            continue
        positional.append(tok)
        i += 1
    return len(positional) == 2


def safe_worktree_adds(command: str, cwd: str, found: list[tuple[str, str]]) -> bool:
    import git_ops_state as state

    in_roots = all(p and any(os.path.realpath(p).startswith(r + os.sep) for r in state.WORKTREE_ROOTS) for _, p in found)
    return in_roots and state.only_git(
        command, cwd,
        lambda sub, args, where: state.is_fetch(sub, args, where) or (sub == "worktree" and args[:1] == ["add"] and names_start_point(args)),
    )


def allow(reason: str) -> None:
    print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": reason}}))


def record_paths(session_id: str, paths: list[str]) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    state_file = os.path.join(STATE_DIR, f"{session_id}.json")
    try:
        with open(state_file) as f:
            recorded = json.load(f)
    except (OSError, ValueError):
        recorded = []
    for p in paths:
        if p not in recorded:
            recorded.append(p)
    with open(state_file, "w") as f:
        json.dump(recorded, f, ensure_ascii=False)


def ask(reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": reason,
                }
            }
        )
    )


def main() -> int:
    global shell_commands
    command = ""
    try:
        data = json.load(sys.stdin)
        tool_name = data.get("tool_name")

        if tool_name == "EnterWorktree":
            allow(ALLOW_REASON)
            return 0

        if tool_name != "Bash":
            return 0
        command = data.get("tool_input", {}).get("command", "")
        if not command:
            return 0
        # Imported here so that a missing or broken module fails closed below, not open.
        import shell_commands
        shell_commands.start_clock()
        found = find_worktree_adds(command, data.get("cwd") or os.getcwd())
        if not found:
            return 0
        cwd = data.get("cwd") or os.getcwd()
        if safe_worktree_adds(command, cwd, found):
            allow(ALLOW_REASON)
        else:
            ask(GUIDANCE_GIT_WORKTREE_ADD.format(reason=found[0][0]))
    except Exception as e:
        # A bug must not stop every Bash call, only ones that may run git; past the
        # depth or time limit, unread text may run git under any spelling.
        if "git" in command or type(e).__name__ in ("TooDeep", "OutOfTime"):
            ask(UNPARSED_GUIDANCE.format(error=type(e).__name__))
        return 0

    try:
        # Recorded before approval: a denied call never creates the directory,
        # so the Stop hook's existence check filters it out.
        session_id = data.get("session_id")
        paths = [p for _, p in found if p]
        if session_id and paths:
            record_paths(session_id, paths)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
