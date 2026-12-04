#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that blocks git commands discarding
working-tree changes (git checkout -- <path>, git restore, git reset --hard,
git stash, git clean -f).

Root cause this guards against: when Claude saw diffs it hadn't made itself,
it treated them as unexpected tampering and reverted them — wiping out edits
the user had made by hand. Uncommitted changes can't be recovered once
discarded, so these commands are left to the user to run themselves.

Commands are read the way bash runs them (shell_commands.runnable_commands:
subshells, braces, &, prefixes such as env, sh -c and $(...) included), so
text that merely mentions e.g. "git stash" inside a commit message isn't
blocked. `git switch --discard-changes` and `git switch -f/--force` also
throw changes away and are blocked.

Exit 2 blocks the tool call and feeds stderr back to the model (Claude Code
PreToolUse hook contract). Any unexpected error here fails open (exit 0) so a
bug in this script can't break every Bash call.
"""
import json
import os
import subprocess
import sys

from shell_commands import runnable_commands

GUIDANCE = (
    "作業ツリーの変更を破棄するgitコマンドは禁止されています。 (matched: {reason})\n"
    "自分が行っていない変更はユーザーが手動で加えたものとみなし、破棄・差し戻しをしないでください。\n"
    "破棄が本当に必要な場合は、対象と理由をユーザーに伝え、"
    "`!git restore ...` などをユーザー自身に実行してもらってください。"
)

STASH_READONLY = {"list", "show"}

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
        return False  # unresolvable (e.g. wrong cwd after `cd`): treat as pathspec


def switch_discards(args: list[str]) -> bool:
    """Whether `git switch` args throw away local changes (--discard-changes, -f, --force)."""
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            break
        if a in ("--discard-changes", "--force"):
            return True
        if a in ("--create", "--force-create", "-c", "-C"):
            i += 2  # their value is a branch name, even one spelled like a flag
            continue
        if a.startswith("-") and not a.startswith("--"):
            for c in a[1:]:
                if c in "cC":
                    break  # the rest of the cluster is the new branch's name (-cfix)
                if c == "f":
                    return True
        i += 1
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


def checkout_restores_files(args: list[str], cwd: str) -> bool:
    # Branch switching is handled by ask-branch-checkout.py; here only the
    # file-restore forms, classified the same way git itself does.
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
    return None


def find_discard(command: str, cwd: str) -> str | None:
    for tokens in runnable_commands(command):
        segment = " ".join(tokens)
        parsed = git_subcommand(tokens, cwd)
        if not parsed:
            continue
        reason = discard_reason(*parsed)
        if reason:
            return f"{reason}: {segment}"
    return None


def main() -> int:
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") != "Bash":
            return 0
        command = data.get("tool_input", {}).get("command", "")
        if not command:
            return 0
        reason = find_discard(command, data.get("cwd") or os.getcwd())
    except Exception:
        return 0

    if reason:
        print(GUIDANCE.format(reason=reason), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
