#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that asks the user for approval before
commands creating/switching the current git branch (git checkout <ref>,
git checkout -b, git switch, gh pr checkout).

Root cause this guards against: a Claude-driven Bash call (main agent or a
skill's subagent) checked out a PR under a local branch name and never
switched back, leaving the user's working tree on an unexpected branch with
no notice. Requiring approval per call keeps the user aware of every switch.
Commands are read the way bash runs them (shell_commands.runnable_commands),
and -b/-B/--orphan count in every spelling git accepts (-qb, -bnew, --orphan=x).

Allows without a prompt when every command in the call is one of these and
git-ops-journal.py records it for report-git-ops.py: `git switch -c <name>
<start>` (or `git checkout -b`) with the start point origin's default branch
or a branch created this session and the name new locally and on origin, and
`git switch <branch>` (or checkout) back to a branch created this session or
the one the session started on, with no uncommitted changes to tracked files.
`git fetch` may sit beside them. Anything else asks.

Emits permissionDecision "ask" on stdout (Claude Code PreToolUse hook
contract), so the permission prompt appears even in auto mode. Running past
shell_commands.MAX_DEPTH or TIME_LIMIT asks too, and so does an unexpected
error when the command contains "git" (others pass, so a bug in this script
can't break every Bash call).
"""
import json
import os
import subprocess
import sys


GUIDANCE = (
    "ブランチの作成・切替(git checkout/switch, gh pr checkout)にはユーザーの承認が必要です。 "
    "(matched: {reason})\n"
    "既存ブランチへ切り替えた場合は、作業後に元のブランチへ戻してください。\n"
    "起点を明示した `git switch -c <name> origin/<本流>` を単独で実行すると、確認なしで進みます。"
)

ALLOW_REASON = "セッションの記録と照らして安全なブランチ操作のため、確認なしで実行します(ターンの終わりに報告されます)。"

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

def git_subcommand(tokens: list[str], cwd: str) -> tuple[str, list[str], str] | None:
    """Return (subcommand, its args, directory git runs in)."""
    if not tokens or tokens[0] != "git":
        return None
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if not tok.startswith("-"):
            return tok, tokens[i + 1 :], cwd
        if tok == "-C" and i + 1 < len(tokens):
            cwd = os.path.join(cwd, os.path.expanduser(tokens[i + 1]))
        if "=" not in tok and tok in OPTS_WITH_ARG:
            i += 2
        else:
            i += 1
    return None


def is_commit(rev: str, cwd: str) -> bool:
    try:
        return (
            subprocess.run(
                ["git", "rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"],
                cwd=cwd,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=5,
            ).returncode
            == 0
        )
    except (OSError, subprocess.SubprocessError):
        return False


def creates_branch(args: list[str]) -> bool:
    """Whether `git checkout` args create a branch (-b/-B/--orphan in any spelling)."""
    for a in args:
        if a == "--":
            break
        if a == "--orphan" or a.startswith("--orphan="):
            return True
        # -b/-B take a value, so they may sit inside a cluster (-qb) or carry it (-bnew).
        if a.startswith("-") and not a.startswith("--") and any(c in "bB" for c in a[1:]):
            return True
    return False


def switch_reason(tokens: list[str], cwd: str) -> str | None:
    if tokens[:3] == ["gh", "pr", "checkout"]:
        return "gh pr checkout"

    parsed = git_subcommand(tokens, cwd)
    if not parsed:
        return None
    sub, args, cwd = parsed
    if sub == "switch":
        return "git switch"
    if sub != "checkout":
        return None

    # Classified the same way as block-discard-changes.py (and git itself).
    if creates_branch(args):
        return "git checkout -b/-B/--orphan (creates+switches branch)"
    if "-" in args:
        return "git checkout - (previous branch)"
    if "--" in args or any(a.startswith("--pathspec-from-file") for a in args):
        return None  # file-restore form: blocked separately by block-discard-changes.py
    nonflags = [t for t in args if not t.startswith("-")]
    if len(nonflags) != 1:
        return None  # bare `git checkout` (no-op) or <tree-ish> <pathspec>
    if not is_commit(nonflags[0], cwd):
        return None  # pathspec, not a ref
    return "git checkout <ref>"


def remote_has_branch(root: str, name: str) -> bool | None:
    try:
        r = subprocess.run(
            ["git", "-C", root, "ls-remote", "--exit-code", "--heads", "origin", name],
            capture_output=True, timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return {0: True, 2: False}.get(r.returncode)


def safe_branch_op(sub: str, args: list[str], where: str, session: str | None) -> bool:
    if state.is_fetch(sub, args, where):
        return True
    root = state.repo_root(where)
    create_flags = {"switch": {"-c", "--create"}, "checkout": {"-b"}}.get(sub)
    if not root or create_flags is None:
        return False
    words = [a for a in args if a not in ("-q", "--quiet", "--no-track")]
    mine = state.session_branches(session, root)
    if words and words[0] in create_flags:
        if len(words) != 3 or any(w.startswith("-") for w in words[1:]):
            return False
        name, start = words[1], words[2]
        return (
            (start == state.default_remote_branch(root) or start in mine)
            and is_commit(start, root)
            and not is_commit(f"refs/heads/{name}", root)
            and remote_has_branch(root, name) is False
        )
    if len(words) != 1 or words[0].startswith("-"):
        return False
    name = words[0]
    return (
        name in mine | {state.start_branch(session, root)}
        and is_commit(f"refs/heads/{name}", root)
        and state.git(root, "status", "--porcelain", "--untracked-files=no") == ""
    )


def find_branch_switch(command: str, cwd: str) -> str | None:
    for tokens in shell_commands.runnable_commands(command):
        segment = " ".join(tokens)
        reason = switch_reason(tokens, cwd)
        if reason:
            return f"{reason}: {segment}"

    return None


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
    global shell_commands, state
    command = ""
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") != "Bash":
            return 0
        command = data.get("tool_input", {}).get("command", "")
        if not command:
            return 0
        # Imported here so that a missing or broken module fails closed below, not open.
        import shell_commands
        shell_commands.start_clock()
        cwd = data.get("cwd") or os.getcwd()
        reason = find_branch_switch(command, cwd)
        if reason:
            import git_ops_state as state
            session = data.get("session_id")
            if state.only_git(command, cwd, lambda sub, args, where: safe_branch_op(sub, args, where, session)):
                state.allow(ALLOW_REASON)
            else:
                ask(GUIDANCE.format(reason=reason))
    except Exception as e:
        # A bug must not stop every Bash call, only ones that may run git; past the
        # depth or time limit, unread text may run git under any spelling.
        if "git" in command or type(e).__name__ in ("TooDeep", "OutOfTime"):
            ask(UNPARSED_GUIDANCE.format(error=type(e).__name__))
    return 0


if __name__ == "__main__":
    sys.exit(main())
