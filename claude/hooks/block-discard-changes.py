#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that blocks git commands discarding
working-tree changes (git checkout -- <path>, git restore, git reset --hard,
git stash, git clean -f, git worktree remove --force).

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Root cause this guards against: when Claude saw diffs it hadn't made itself,
it treated them as unexpected tampering and reverted them — wiping out edits
the user had made by hand. Uncommitted changes can't be recovered once
discarded, so these commands are left to the user to run themselves.

Commands are read the way bash runs them (shell_commands.runnable_commands:
subshells, braces, &, prefixes such as env, sh -c and $(...) included), so
text that merely mentions e.g. "git stash" inside a commit message isn't
blocked. `git switch --discard-changes` and `git switch -f/--force` also
throw changes away and are blocked, as is `git worktree remove -f/--force`,
which removes a worktree with uncommitted or untracked changes in it (in
any prefix git takes, such as --forc).

The hook does not follow `cd`, except to let `git checkout <commit>` through,
and only when the whole command is plain: every simple command is literally cd,
git, echo, head or tail (no assignment, reserved word or wrapper), there are at
most MAX_CDS cds, each taking one fixed directory, git takes no global option
but -C and --no-pager, and there is no "(" or backtick (substitutions,
subshells, functions), "<<", "${", "$[", "}<" or "}>" anywhere, quoted or not.
<commit> must then resolve in the hook's cwd or where some cd may lead, and
match a tracked path in none of them (any cd may fail, leaving git where it
was). A relative cd keeps the command blocked when the environment has CDPATH.

Limit: the repositories are read as they are before the command runs, so what
an earlier git command or redirect in it changes is not seen. Nor is what git
itself runs (submodule foreach, rebase -x, an alias), here as everywhere in
this hook.

Exit 2 blocks the tool call and feeds stderr back to the model (Claude Code
PreToolUse hook contract). Running past shell_commands.MAX_DEPTH or TIME_LIMIT
blocks too, and so does an unexpected error when the command contains "git"
(others pass, so a bug in this script can't break every Bash call).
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

# The only commands a line may run for a checkout after cd to pass.
PLAIN_COMMANDS = {"cd", "git", "echo", "head", "tail"}
# Substitutions, subshells and functions, heredocs, and ways to assign a variable (CDPATH).
NOT_PLAIN = re.compile(r"[(`]|<<|\$[{\[]|\}[<>]")
# Each cd can triple the places to check.
MAX_CDS = 4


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
        return False  # can't tell (no such directory, git missing or slow): treat as pathspec


def may_be_tracked(path: str, cwd: str) -> bool:
    """Whether path may match a tracked file in cwd, deleted ones included."""
    if not os.path.isdir(cwd):
        return False  # git can't run there
    try:
        result = subprocess.run(
            ["git", "ls-files", "--error-unmatch", "--", path],
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            env={**os.environ, "LC_ALL": "C"},  # for the message below
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return True
    # 1: no match. Any other failure leaves it unknown, except outside a repository.
    return result.returncode != 1 and b"not a git repository" not in result.stderr


def cd_target(word) -> str | None:
    """The directory `cd <word>` names, or None when the text doesn't fix it."""
    value = word.value
    if word.unsafe or value.startswith("-"):
        return None
    pieces = word.pieces()
    if not value.startswith("~") or not pieces[0][1]:
        return value  # a quoted or escaped ~ is a plain name
    if value == "~" or (value.startswith("~/") and pieces[1][1]):
        return os.path.expanduser(value)
    return None  # ~user, ~+, ~-


def points_git_elsewhere(argv) -> bool:
    """Whether a git command has a global option other than -C and --no-pager,
    such as --git-dir, --work-tree or -c core.worktree=..."""
    i = 1
    while i < len(argv) and argv[i].value in ("-C", "--no-pager"):
        i += 2 if argv[i].value == "-C" else 1
    return i < len(argv) and argv[i].value.startswith("-")


def cd_places(command: str, cwd: str) -> list[str] | None:
    """cwd and every directory the cds of a plain command (see above) may lead to, or None if it isn't one."""
    if NOT_PLAIN.search(command.replace("\\\n", "")):
        return None
    places, count = [cwd], 0
    for argv in shell_commands.split_commands(command)[0]:
        name = argv[0].value
        if name not in PLAIN_COMMANDS or (name == "git" and points_git_elsewhere(argv)):
            return None
        if name != "cd":
            continue
        target = cd_target(argv[1]) if len(argv) == 2 else None
        count += 1
        if target is None or count > MAX_CDS:
            return None
        if not os.path.isabs(target) and os.environ.get("CDPATH"):
            return None
        # Any earlier cd may have failed, so build on every place so far. bash takes ".." off the
        # path's text (normpath), but follows symlinks instead when that names no directory.
        joined = [os.path.join(place, target) for place in places]
        places = list(dict.fromkeys(places + joined + [os.path.normpath(path) for path in joined]))
    return places


def switches_after_cd(tokens: list[str], command: str, cwd: str) -> bool:
    """Whether a `git checkout <word>` blocked in cwd can only switch, given the command's cds."""
    runs = [run for place in cd_places(command, cwd) or [] if (run := git_subcommand(tokens, place))]
    if not runs or len(runs[0][1]) != 1:
        return False  # not a plain command, or more than the one word (-f <commit> discards)
    rev = runs[0][1][0]
    # -C is relative to the place. realpath is where git ends up, and merges spellings of one place.
    dirs = list(dict.fromkeys(os.path.realpath(run[2]) for run in runs))
    return any(is_commit(rev, d) for d in dirs) and not any(may_be_tracked(rev, d) for d in dirs)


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
        if nonflags[:1] == ["remove"] and worktree_forced(args):
            return "git worktree remove --force"
    return None


def worktree_forced(args: list[str]) -> bool:
    """Whether `git worktree remove` args force it (--force or a prefix of it such
    as --forc, which parse-options takes as force is its only option; -f in any group)."""
    for a in args:
        if a == "--":
            break
        if (len(a) > 2 and "--force".startswith(a)) or (a.startswith("-") and not a.startswith("--") and "f" in a[1:]):
            return True
    return False


def find_discard(command: str, cwd: str) -> str | None:
    for tokens in shell_commands.runnable_commands(command):
        segment = " ".join(tokens)
        parsed = git_subcommand(tokens, cwd)
        if not parsed:
            continue
        reason = discard_reason(*parsed)
        if reason and not (parsed[0] == "checkout" and switches_after_cd(tokens, command, cwd)):
            return f"{reason}: {segment}"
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
        shell_commands.start_clock()
        reason = find_discard(command, data.get("cwd") or os.getcwd())
        if reason:
            hint = CHECKOUT_GUIDANCE if reason.startswith("git checkout") else ""
            print(GUIDANCE.format(reason=reason) + hint, file=sys.stderr)
            return 2
        return 0
    except Exception as e:
        # A bug must not stop every Bash call, only ones that may run git; past the
        # depth or time limit, unread text may run git under any spelling.
        if "git" not in command and type(e).__name__ not in ("TooDeep", "OutOfTime"):
            return 0
        print(UNPARSED_GUIDANCE.format(error=type(e).__name__), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
