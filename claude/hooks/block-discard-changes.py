#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that blocks git commands discarding
working-tree changes (git checkout -- <path>, git restore, git reset --hard,
git stash, git clean -f, git worktree remove --force).

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Root cause this guards against: when Claude saw diffs it hadn't made itself,
it treated them as unexpected tampering and reverted them — wiping out edits
the user had made by hand. Uncommitted changes can't be recovered once
discarded, so these commands are left to the user to run themselves.

Commands are read the way bash runs them (shell_commands.runnable_commands),
so text that merely mentions e.g. "git stash" inside a commit message isn't
blocked. `git switch --discard-changes` and `git switch -f/--force` also
throw changes away and are blocked, as is `git worktree remove -f/--force`,
which removes a worktree with uncommitted or untracked changes in it.

`git checkout <commit>` passes when it names a commit in the hook's cwd, or in
the directory the last `cd <dir>` before it leads to. Short options are read
inside a bundle for `clean` (-xdf) and checkout's -b/-B (-qb), but not for a
bundled -f of `switch` (-qf) or `worktree remove` (-ff). Abbreviated long
options and what git itself runs (submodule foreach, rebase -x, an alias) are
not read either.

Exit 2 blocks the tool call and feeds stderr back to the model (Claude Code
PreToolUse hook contract). An unexpected error blocks when the command
contains "git" (others pass, so a bug in this script can't break every Bash
call).
"""
import json
import os
import re
import subprocess
import sys


GUIDANCE = (
    "作業ツリーの変更を破棄するgitコマンドは禁止されています。 (matched: {reason})\n"
    "自分が行っていない変更はユーザーが手動で加えたものとみなし、破棄・差し戻しをしないでください。\n"
    "破棄が本当に必要な場合は、対象と理由をユーザーに伝え、"
    "`!git restore ...` などをユーザー自身に実行してもらってください。"
)

CHECKOUT_GUIDANCE = (
    "\nブランチに切り替えるなら `git switch <ブランチ>`、コミットを取り出すなら"
    " `git switch --detach <コミット>` で書き直せば止まりません。"
)

UNPARSED_GUIDANCE = (
    "Hookがこのコマンドを解析できなかったため、git を実行しうるコマンドとして止めました。 (error: {error})\n"
    "コマンドを短く分けて実行し直してください。それでも止まる場合は、対象と理由をユーザーに伝え、"
    "`!<コマンド>` をユーザー自身に実行してもらってください。"
)

STASH_READONLY = {"list", "show"}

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
        return False  # can't tell (no such directory, git missing or slow): treat as pathspec


def switch_discards(args: list[str]) -> bool:
    """Whether `git switch` args throw away local changes."""
    args = args[: args.index("--")] if "--" in args else args
    return any(a in ("--discard-changes", "--force", "-f") for a in args)


def creates_branch(args: list[str]) -> bool:
    args = args[: args.index("--")] if "--" in args else args
    # -b/-B may sit inside a group of short options (-qb).
    return any(re.fullmatch(r"-[^-]*[bB].*|--orphan.*", a) for a in args)


def checkout_restores_files(args: list[str], cwd: str) -> bool:
    # Only the file-restore forms, classified the same way git itself does.
    if creates_branch(args):
        return False  # git rejects -b/-B/--orphan combined with paths
    if "--" in args or any(a.startswith("--pathspec-from-file") for a in args):
        return True
    nonflags = [a for a in args if not a.startswith("-")]
    if len(nonflags) >= 2:
        return True  # git checkout <tree-ish> <pathspec>
    # A lone argument is a ref if git can resolve it, otherwise a pathspec.
    return len(nonflags) == 1 and not is_commit(nonflags[0], cwd)


def discard_reason(sub: str, args: list[str], cwd: str) -> str | None:
    flags = [a for a in args if a.startswith("-")]
    nonflags = [a for a in args if not a.startswith("-")]

    if sub == "checkout":
        if checkout_restores_files(args, cwd):
            return "git checkout <pathspec>"
    elif sub == "restore":
        staged_only = any(f in ("--staged", "-S") for f in flags) and not any(
            f in ("--worktree", "-W") for f in flags
        )
        if not staged_only:  # --staged alone only unstages; worktree is untouched
            return "git restore"
    elif sub == "reset":
        if "--hard" in flags:
            return "git reset --hard"
    elif sub == "stash":
        if not nonflags or nonflags[0] not in STASH_READONLY:
            return "git stash"
    elif sub == "switch":
        if switch_discards(args):
            return "git switch --discard-changes/--force"
    elif sub == "clean":
        short = "".join(f[1:] for f in flags if not f.startswith("--"))
        forced = "f" in short or "--force" in flags
        dry_run = "n" in short or "--dry-run" in flags
        if forced and not dry_run:
            return "git clean -f"
    elif sub == "worktree":
        if nonflags[:1] == ["remove"] and ("-f" in flags or "--force" in flags):
            return "git worktree remove --force"
    return None


def find_discard(command: str, cwd: str) -> str | None:
    moved = cwd
    for tokens in shell_commands.runnable_commands(command):
        if tokens[0] == "cd" and len(tokens) == 2:
            moved = os.path.join(moved, os.path.expanduser(tokens[1]))
        call = shell_commands.git_call(tokens, cwd)
        if not call:
            continue
        reason = discard_reason(*call)
        # A checkout may name a commit of the repository a cd leads to.
        if reason and call[0] == "checkout" and moved != cwd and not {"-f", "--force", "-p", "--patch"} & set(call[1]):
            reason = discard_reason(*shell_commands.git_call(tokens, moved))
        if reason:
            return f"{reason}: {' '.join(tokens)}"
    return None


def main() -> int:
    global shell_commands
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
        reason = find_discard(command, data.get("cwd") or os.getcwd())
        if reason:
            hint = CHECKOUT_GUIDANCE if reason.startswith("git checkout") else ""
            print(GUIDANCE.format(reason=reason) + hint, file=sys.stderr)
            return 2
        return 0
    except Exception as e:
        # A bug must not stop every Bash call, only ones that may run git.
        if "git" not in command:
            return 0
        print(UNPARSED_GUIDANCE.format(error=type(e).__name__), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
