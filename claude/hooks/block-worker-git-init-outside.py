#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that blocks a `git init` or `git clone`
that would make a repository outside the scratchpad root /tmp/claude-<uid>/.
It is wired from a subagent definition's frontmatter, so it runs only inside
that subagent.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Root cause this guards against: a subagent whose `mktemp -d` failed went on
with `cd ""`, landed in the home directory and made test repositories there
(~/r, ~/o.git). A subagent makes repositories only for trying things out, so
every place git init or git clone writes must be under the scratchpad root,
after symlinks and .. are resolved (realpath).

Where it writes is read from the hook input's cwd, git's -C (each one in
turn), --git-dir and --work-tree, the directory and --separate-git-dir of
init (and of init-db, its other name),
and clone's directory, which defaults to the last part of the repository
URL or path without .git (with .git for --bare and --mirror). Each must be
known: blocked are an empty path (`cd ""`, `-C ""`), a word bash expands
($VAR, globs, braces), a relative path after a cd, pushd or popd in the
same command (or env -C, sudo -D, find -execdir), git run by xargs,
parallel or find (they add words), GIT_DIR or GIT_WORK_TREE anywhere in the
command, a command name bash expands that gets init or clone, and a git
alias that runs init or clone. One exception: after a cd, a relative -C is
let through for the commands in BUILTINS: none is init or clone, and no alias
shadows them (any other name may be an alias of the repository cd leads to,
which can't be read). A ~ is read both ways (expanded and as a
folder named ~), since quoting decides which bash does.

Commands are read as bash would run them (shell_commands.runnable_words:
subshells, wrappers such as env or timeout, sh -c and $(...) included), so
text that only mentions git init (a commit message) passes. Exit 2 blocks
the tool call and feeds stderr back to the model (Claude Code PreToolUse
hook contract). Running past shell_commands.MAX_DEPTH or TIME_LIMIT blocks
too, and so does an unexpected error when the command contains "git"
(others pass, so a bug in this script can't break every Bash call).
"""
import json
import os
import re
import subprocess
import sys

BLOCK_GUIDANCE = (
    "スクラッチパッド ({root}/) の外に git リポジトリを作る git init / git clone は止めています。 (matched: {reason})\n"
    "試験用のリポジトリは、渡された一時ディレクトリの下に絶対パスで作ってください(例: `git init <一時ディレクトリ>/r`)。"
    "cd とつながず、絶対パスか `git -C <絶対パス>` で場所を書いてください。\n"
    "mktemp -d などで一時ディレクトリを作れなかったときは、先へ進まず原因を確かめてください。"
    "スクラッチパッドの外に作る必要があるなら、作らずに「状態: 相談」で呼び出し元に返してください。"
)

UNPARSED_GUIDANCE = (
    "Hookがこのコマンドを解析できなかったため、git を実行しうるコマンドとして止めました。 (error: {error})\n"
    "コマンドを短く分けて実行し直してください。それでも止まる場合は、「状態: 相談」で呼び出し元に返してください。"
)

# Options of each subcommand that take a value: long ones (the next word unless given with =) and short letters.
SUB_LONG_WITH_ARG = {
    "init": {"--template", "--separate-git-dir", "--initial-branch", "--object-format", "--ref-format"},
    "clone": {"--template", "--separate-git-dir", "--origin", "--branch", "--upload-pack", "--reference",
              "--reference-if-able", "--depth", "--shallow-since", "--shallow-exclude", "--config", "--jobs",
              "--filter", "--server-option", "--bundle-uri", "--ref-format", "--revision"},
}
SUB_SHORT_WITH_ARG = {"init": set("b"), "clone": set("obucj")}
# Where a subcommand's options say it writes.
SUB_LOCATION_OPTS = {"--separate-git-dir"}
MAX_OPERANDS = {"init": 1, "clone": 2}

# Common subcommands git ships; git lets no alias shadow them, so they need no alias lookup.
BUILTINS = {
    "add", "am", "apply", "bisect", "blame", "branch", "cat-file", "check-ignore", "checkout", "cherry-pick",
    "clean", "commit", "config", "describe", "diff", "fetch", "for-each-ref", "format-patch", "grep", "help",
    "log", "ls-files", "ls-remote", "ls-tree", "merge", "merge-base", "mv", "notes", "pull", "push", "rebase",
    "reflog", "remote", "reset", "restore", "rev-list", "rev-parse", "revert", "rm", "shortlog", "show",
    "show-ref", "stash", "status", "submodule", "switch", "symbolic-ref", "tag", "update-ref", "version",
    "worktree",
}
CREATES = {"init", "init-db", "clone"}
GIT_ENV = re.compile(r"\bGIT_(?:DIR|WORK_TREE)\b")
# Commands that change the directory the commands after them run in.
CHDIRS = {"cd", "pushd", "popd"}
# Commands that add words of their own to the command they run.
ADDS_WORDS = {"xargs", "parallel", "find"}


class Unknown(Exception):
    """Where git would write can't be told from the command."""


class RelativeAfterCd(Unknown):
    """A relative path after a cd, which for -C matters only outside BUILTINS."""


def scratch_root() -> str:
    return os.path.realpath(f"/tmp/claude-{os.getuid()}")


def candidates(word, base: str | None, value: str | None = None) -> list[str]:
    """The absolute paths word (or the value part of it) may name, relative to base."""
    text = word.value if value is None else value
    if not text:
        raise Unknown("empty path")
    if word.unsafe:
        raise Unknown(f"path bash expands: {word.value}")
    names = {text, os.path.expanduser(text)} if text.startswith("~") else {text}
    paths = []
    for name in names:
        if not os.path.isabs(name) and base is None:
            raise RelativeAfterCd(f"relative path after cd: {text}")
        paths.append(os.path.join(base or "/", name))
    return paths


def alias_of(name: str, configs: list[str], cwd: str | None) -> str:
    for config in configs:
        key, _, value = config.partition("=")
        if key.lower() == f"alias.{name}".lower():
            return value
    try:
        r = subprocess.run(["git", "-C", cwd or os.getcwd(), "config", "--get", f"alias.{name}"],
                           capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def clone_name(source: str, bare: bool) -> str:
    """The directory git clone makes for source when none is given."""
    name = source.rstrip("/")
    if name.endswith("/.git"):
        name = name[: -len("/.git")]
    name = re.split(r"[/:]", name.rstrip("/"))[-1]
    if name.endswith(".git"):
        name = name[: -len(".git")]
    if name in ("", ".", ".."):
        raise Unknown(f"directory clone would name from {source}")
    return name + ".git" if bare else name


def git_locations(words: list, cwd: str | None) -> list[str] | None:
    """Every path a git init or clone in words writes, or None for other git commands."""
    i, base, configs, places, lost = 1, cwd, [], [], None
    while i < len(words):
        tok = words[i].value
        if not tok.startswith("-") or words[i].unsafe:
            break
        opt, eq, val = tok.partition("=")
        if opt in git_ops_state.GIT_GLOBAL_OPTS_TAKING_VALUE:
            if not eq:
                i += 1
                if i >= len(words):
                    break
            word = words[i]
            value = val if eq else word.value
            if opt == "-C":
                try:
                    paths = candidates(word, base, value)
                    if len(paths) > 1:
                        raise Unknown(f"-C {value}")
                    base = paths[0]
                except RelativeAfterCd as e:
                    lost, base = e, None
            elif opt in ("--git-dir", "--work-tree"):
                places.append((word, value))
            elif opt == "-c":
                configs.append(value)
        i += 1
    # Where git runs is unknown: only git's own commands other than init and clone may go on.
    if lost and (i >= len(words) or words[i].value not in BUILTINS):
        raise lost
    if i >= len(words):
        return None
    sub = words[i]
    if sub.unsafe:
        raise Unknown(f"git subcommand bash expands: {sub.value}")
    name = sub.value
    if name not in CREATES:
        if name in BUILTINS or name.startswith("-"):
            return None
        expansion = alias_of(name, configs, base)
        if expansion.startswith("!") or CREATES & set(re.split(r"[\s'\"]+", expansion)):
            raise Unknown(f"git alias {name} = {expansion}")
        return None
    name = "init" if name == "init-db" else name
    operands, bare = [], False
    j = i + 1
    while j < len(words):
        word = words[j]
        tok = word.value
        if tok == "--":
            operands += words[j + 1 :]
            break
        if tok.startswith("--") and not word.unsafe:
            opt, eq, val = tok.partition("=")
            bare = bare or opt in ("--bare", "--mirror")
            if opt in SUB_LONG_WITH_ARG[name] and not eq:
                j += 1
                if j >= len(words):
                    break
                val, word = words[j].value, words[j]
            if opt in SUB_LOCATION_OPTS:
                places.append((word, val))
        elif tok.startswith("-") and len(tok) > 1 and not word.unsafe:
            for k, letter in enumerate(tok[1:]):
                if letter in SUB_SHORT_WITH_ARG[name]:
                    if k == len(tok) - 2:
                        j += 1
                    break
        else:
            operands.append(word)
        j += 1
    if len(operands) > MAX_OPERANDS[name]:
        raise Unknown(f"more operands than git {name} takes")
    if name == "init":
        target = operands[0] if operands else None
    elif len(operands) == 2:
        target = operands[1]
    elif operands:
        if operands[0].unsafe:
            raise Unknown(f"repository bash expands: {operands[0].value}")
        target = None
        places.append((operands[0], clone_name(operands[0].value, bare)))
    else:
        raise Unknown("git clone without a repository")
    if target is not None:
        places.append((target, None))
    elif name == "init":
        if base is None:
            raise Unknown("current directory after cd")
        places.append((None, base))
    return [path for word, value in places for path in ([value] if word is None else candidates(word, base, value))]


def changes_dir(tokens: list[str]) -> bool:
    name = tokens[0]
    if name in CHDIRS or (name == "builtin" and tokens[1:2] and tokens[1] in CHDIRS):
        return True
    if name == "env":
        return any(t.startswith(("--chdir", "-C")) for t in tokens[1:])
    if name == "sudo":
        return any(t.startswith(("--chdir", "-D")) for t in tokens[1:])
    return name == "find" and any(t in ("-execdir", "-okdir") for t in tokens[1:])


def find_outside(command: str, cwd: str) -> str | None:
    """The reason to block, if a git init or clone in command writes outside the scratchpad."""
    root = scratch_root()
    base: str | None = cwd
    runners = False
    for words in shell_commands.runnable_words(command):
        tokens = [shell_commands.plain_name(words[0])] + [w.value for w in words[1:]]
        segment = " ".join(w.value for w in words)
        if changes_dir(tokens):
            base = None
        if tokens[0] in ADDS_WORDS:
            runners = True
        if not tokens[0]:
            if CREATES & set(tokens[1:]):
                return f"command name bash expands: {segment}"
            continue
        if tokens[0] != "git":
            continue
        try:
            paths = git_locations(words, base)
            if paths is None:
                continue
            if runners:
                raise Unknown("git run by xargs, parallel or find, which add words")
            if GIT_ENV.search(command):
                raise Unknown("GIT_DIR or GIT_WORK_TREE in the command")
        except Unknown as e:
            return f"{e}: {segment}"
        for path in paths:
            if not os.path.realpath(path).startswith(root + "/"):
                return f"{path}: {segment}"
    return None


def main() -> int:
    global shell_commands, git_ops_state
    command = ""
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") != "Bash":
            return 0
        command = data.get("tool_input", {}).get("command", "")
        if not command:
            return 0
        # Imported here so that a missing or broken module fails closed below, not open.
        import git_ops_state
        import shell_commands
        shell_commands.start_clock()
        reason = find_outside(command, data.get("cwd") or os.getcwd())
        if reason:
            print(BLOCK_GUIDANCE.format(root=scratch_root(), reason=reason), file=sys.stderr)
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
