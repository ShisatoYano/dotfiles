#!/usr/bin/env python3
"""PreToolUse hook (matcher: Write|Edit|Bash, and Monitor through Bash) that
blocks a write or a deletion outside every git working tree and the scratchpad
root /tmp/claude-<uid>/, a write directly into a scratchpad folder under that
root, and a deletion of such a folder, of what lies directly in it, or of
another session's scratchpad. It is wired from subagent definitions'
frontmatter (worker, reviewer), so it runs only inside those subagents.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Root cause this guards against: a worker overwrote
~/.local/state/claude-code/token-eff/report.md, a file outside the work it was
given. Also, workers and reviewers wrote into the scratchpad folder itself
instead of the temporary directory under it that they were given, and nothing
stopped their rm outside the places they were given.

Judged: the file_path of Write and Edit, and in a Bash or Monitor command the
targets of output redirections, tee's files and the destination of cp and mv
(the last operand, or -t's directory), where the command is read as bash would
run it (shell_commands.runnable_words). Symlinks and .. are resolved first
(realpath), so ~/.claude/... may lie in the dotfiles working tree. Allowed: a
path under the scratchpad root, a path with a folder holding .git above it
(.git's own contents included: a commit message file goes there), and the
pseudo devices such as /dev/null. A relative path is read from the hook
input's cwd. Under the scratchpad root, blocked: a target whose parent folder
is named scratchpad and that is not an existing directory, and an existing
directory named scratchpad as the target (cp or mv into it), even inside a
working tree. Its subdirectories and .git are allowed.

Deletions judged: the targets of rm and rmdir, the starting points of a find
with -delete or -rm, and the files of truncate and shred, after brace
expansion, the variables the command assigns one literal value (and $HOME) and
word splitting. Blocked: a target outside every working tree and the scratchpad
root, another session's scratchpad (by the hook input's scratchpad_dir), a
scratchpad folder or one holding such folders (named or matched by a glob), and
directly in one, a glob, a file or a link, and a name that does not exist if
braces spelled it out or truncate or shred is given it. Directories directly in
it and what lies under them pass, so braces naming only existing directories
there do too. Under the session's own scratchpad (when known), a folder merely
named scratchpad is not taken for one.

Known limits, which pass: a written path bash expands ($VAR, globs, braces), a
relative path in a command that changes directory, mv's source (only where mv
writes is judged), writes by other commands (sed -i, dd, python -c, a script,
including one given as a string such as trap's), a heredoc no shell reads, and
any write or deletion inside a working tree, asked for or not. For deletions
also: a variable not read as above (a loop's, $PWD, $(...)), a changed IFS,
what find -exec or xargs fills in, unlink and other commands that delete,
another worker's temporary directory in the session's scratchpad, and, when the
input has no scratchpad_dir (claude -p), another session's scratchpad below its
direct level. A sequence ({1..3}) is judged as written, not expanded. Known
false blocks: a ">" comparison in $(( )) or [[ ]] reads as a redirection, so it
stops outside a working tree; and, as directories are seen before the command
runs, cp or mv to a directory directly in a scratchpad that the command makes
(mkdir first, or cp -r to a new name) stops.

Exit 2 blocks the tool call and feeds stderr back to the model (Claude Code
PreToolUse hook contract). As in block-worker-git-init-outside.py, running
past shell_commands.MAX_DEPTH or TIME_LIMIT blocks, and so does an unexpected
error when the command may write or delete (>, tee, cp, mv, rm, rmdir,
truncate, shred or -delete).
"""
import glob
import json
import os
import re
import sys

BLOCK_GUIDANCE = (
    "git の作業ツリーとスクラッチパッド ({root}/) の外への書き込みは止めています。 (matched: {path})\n"
    "そこへは書かず、ほかの方法でも書き換えずに、「状態: 相談」で呼び出し元に返してください。"
    "一時ファイルなら、渡された一時ディレクトリの下に作ってください。"
)

SCRATCHPAD_GUIDANCE = (
    "スクラッチパッド直下への書き込みは止めています。 (matched: {path})\n"
    "渡された一時ディレクトリの下に書いてください。"
    "渡されていなければ、ほかの方法でも直下に書かずに、「状態: 相談」で呼び出し元に返してください。"
)

DELETE_GUIDANCE = (
    "git の作業ツリーと自分のセッションのスクラッチパッドの外の削除は止めています。 (matched: {path})\n"
    "そこは消さず、ほかの方法でも消したり空にしたりせずに、「状態: 相談」で呼び出し元に返してください。"
)

SCRATCHPAD_DELETE_GUIDANCE = (
    "スクラッチパッドそのものと、直下のファイル・glob の削除は止めています。 (matched: {path})\n"
    "消してよいのは渡された一時ディレクトリの中です。"
    "ほかの方法でも消さずに、要るなら「状態: 相談」で呼び出し元に返してください。"
)

UNPARSED_GUIDANCE = (
    "Hookがこのコマンドを解析できなかったため、書き込みや削除をしうるコマンドとして止めました。 (error: {error})\n"
    "コマンドを短く分けて実行し直してください。それでも止まる場合は、「状態: 相談」で呼び出し元に返してください。"
)

DEVICES = {"/dev/null", "/dev/zero", "/dev/full", "/dev/tty", "/dev/stdin", "/dev/stdout", "/dev/stderr"}
DEVICE_PREFIXES = ("/dev/fd/", "/proc/self/fd/")
MAY_WRITE = re.compile(r">|\b(?:tee|cp|mv|rm|rmdir|truncate|shred)\b|-delete\b")
VARIABLE = re.compile(r"\$(?:\{([A-Za-z_][A-Za-z0-9_]*)\}|([A-Za-z_][A-Za-z0-9_]*))")
DECLARES = {"export", "local", "declare", "typeset", "readonly"}
# A redirection target that bash turns into something else; >&2 and >&- name a file descriptor.
NOT_A_PATH = re.compile(r"[$`*?\[{]|^[<>]\(|^(?:\d+|-)?$")
GLOB = re.compile(r"[*?\[]")
CP_LONG_WITH_ARG = {"--suffix", "--target-directory"}


def scratch_root() -> str:
    return os.path.realpath(f"/tmp/claude-{os.getuid()}")


def in_working_tree(path: str) -> bool:
    while True:
        dot_git = os.path.join(path, ".git")
        if os.path.isfile(dot_git) or os.path.isfile(os.path.join(dot_git, "HEAD")):
            return True
        parent = os.path.dirname(path)
        if parent == path:
            return False
        path = parent


def outside(target: str, base: str | None) -> str | None:
    """The resolved path target names, if it may not be written; base is None when relative paths can't be read."""
    path = os.path.expanduser(target)
    if not path or path.startswith("~"):
        return None
    if not os.path.isabs(path):
        if base is None:
            return None
        path = os.path.join(base, path)
    plain = os.path.normpath(path)
    if plain in DEVICES or plain.startswith(DEVICE_PREFIXES):
        return None
    real = os.path.realpath(path)
    root = scratch_root()
    if real.startswith(root + "/"):
        # cp and mv write inside an existing directory; anything else lands in the parent.
        into = real if os.path.isdir(real) else os.path.dirname(real)
        return real if os.path.basename(into) == "scratchpad" else None
    if real == root or in_working_tree(real):
        return None
    return real


def resolved(path: str, writes: bool) -> str:
    # rm removes a link itself, so only the folders above it are followed.
    if writes or os.path.basename(path) in ("", ".", ".."):
        return os.path.realpath(path)
    return os.path.join(os.path.realpath(os.path.dirname(path)), os.path.basename(path))


def in_scratchpad_itself(path: str, pad: str | None) -> bool:
    parent = os.path.dirname(path)
    # Under the session's own scratchpad, a folder merely named scratchpad is an ordinary one.
    if pad and path.startswith(pad + "/"):
        return parent == pad
    return os.path.basename(parent) == "scratchpad"


def refused(real: str, pad: str | None, writes: bool, listed: bool) -> str | None:
    """real if it may not be deleted, taking a glob in it as text."""
    root = scratch_root()
    if real != root and not real.startswith(root + "/"):
        return None if in_working_tree(real) else real
    parent, name = os.path.split(real)
    folders = real[len(root) :].split("/")
    if pad and (real == pad or real.startswith(pad + "/")):
        if real == pad:
            return real
        direct = parent == pad
    else:
        if name == "scratchpad" or (pad and "scratchpad" in folders):
            return real
        direct = os.path.basename(parent) == "scratchpad"
    if direct:
        if re.search(r"[*?\[{]", name):
            return real
        if os.path.isdir(real) and not os.path.islink(real):
            return None
        return real if writes or listed or os.path.lexists(real) else None
    if "scratchpad" not in folders and any(glob.glob(real + "/*" * depth + "/scratchpad") for depth in range(3)):
        return real
    return None


def undeletable(target: str, base: str | None, pad: str | None, writes: bool, listed: bool = False) -> str | None:
    """The resolved path target names, or a glob in it matches, if it may not be
    deleted; pad is the session's scratchpad (None when unknown), writes is for
    truncate and shred, listed for a target that braces spelled out."""
    path = os.path.expanduser(target)
    if not path or path.startswith("~"):
        return None
    if not os.path.isabs(path):
        if base is None:
            return None
        path = os.path.join(base, path)
    plain = os.path.normpath(path)
    if plain in DEVICES or plain.startswith(DEVICE_PREFIXES):
        return None
    real = resolved(path, writes)
    found = refused(real, pad, writes, listed)
    if found or not real.startswith(scratch_root() + "/") or not GLOB.search(real):
        return found
    for match in glob.iglob(real):
        shell_commands.Clock.check_time()
        match = resolved(match, writes)
        # A glob that names what lies directly in a scratchpad, directories too.
        if GLOB.search(os.path.basename(real)) and in_scratchpad_itself(match, pad):
            return match
        found = refused(match, pad, writes, listed)
        if found:
            return found
    return None


def expanded(text: str, expands: bool, values: dict) -> str | None:
    """text with the known variables filled in, or None if an expansion is left."""
    if not expands:
        return text

    def value(m: re.Match) -> str:
        known = values.get(m.group(1) or m.group(2))
        return m.group(0) if known is None else known

    text = VARIABLE.sub(value, text)
    return None if "$" in text or "`" in text else text


def known_variables(assigned: list, commands: list) -> dict:
    """Variables the command gives one literal value, and $HOME; None for the unreadable."""
    words, unread = list(assigned), []
    for argv in commands:
        name = shell_commands.plain_name(argv[0])
        if name in DECLARES:
            words += [w for w in argv[1:] if shell_commands.ASSIGNMENT.match(w.value)]
        elif name in ("for", "select"):
            unread += [w.value for w in argv[1:2]]
        elif name == "read":
            unread += [w.value for w in argv[1:]]
    given: dict = {}
    for word in words:
        name, _, text = word.value.partition("=")
        if name.endswith("+") or "[" in name:
            unread.append(name.rstrip("+").split("[")[0])
        else:
            given.setdefault(name, []).append((text, word.expands))
    values = {"HOME": os.environ.get("HOME")}
    for name, texts in given.items():
        found = {expanded(text, expands, values) for text, expands in texts}
        value = found.pop() if len(found) == 1 else None
        values[name] = value or None
    values.update(dict.fromkeys(unread))
    return values


def deleted_paths(word, values: dict) -> list[tuple[str, bool]]:
    """(path, spelled out by braces) for what bash makes of word, globs left as
    text; one with an expansion that can't be read is left out."""
    words = shell_commands.brace_expansions(word.pieces())
    paths = []
    for pieces in words:
        fields = [""]
        for text, unquoted, expands in pieces:
            if not expands:
                fields[-1] += text
                continue
            m = VARIABLE.fullmatch(text)
            value = m and values.get(m.group(1) or m.group(2))
            if value is None:
                break
            first, *rest = re.split(r"[ \t\n]+", value) if unquoted else [value]
            fields[-1] += first
            fields += rest
        else:
            paths += [(path, len(words) > 1) for path in fields]
    return paths


def deletion_words(name: str, args: list) -> list:
    """The words naming what the command deletes or writes over."""
    if name in ("rm", "rmdir"):
        return shell_commands.rm_words(args)[2]
    if name in shell_commands.FILE_OPTIONS_WITH_VALUE:
        return shell_commands.file_operands(name, args) or []
    if name != "find":
        return []
    deletes, paths = shell_commands.find_deletion(args)
    if deletes and not paths:
        dot = shell_commands.Word()
        dot.chars.append(".")
        paths = [dot]
    return paths if deletes else []


def tee_files(args: list) -> list:
    files, options = [], True
    for word in args:
        if options and word.value == "--":
            options = False
        elif not (options and word.value.startswith("-")):
            files.append(word)
    return files


def copy_destinations(args: list) -> list[tuple]:
    """(word, path) for where cp or mv with args writes."""
    operands, targets, i = [], [], 0
    while i < len(args):
        word = args[i]
        tok = word.value
        if tok == "--":
            operands += args[i + 1 :]
            break
        if tok.startswith("--"):
            opt, eq, val = tok.partition("=")
            if opt in CP_LONG_WITH_ARG and not eq:
                i += 1
                if i >= len(args):
                    break
                word, val = args[i], args[i].value
            if opt == "--target-directory":
                targets.append((word, val))
        elif tok.startswith("-") and len(tok) > 1:
            for k, letter in enumerate(tok[1:]):
                if letter in "tS":
                    val = tok[k + 2 :]
                    if not val and i + 1 < len(args):
                        i += 1
                        word, val = args[i], args[i].value
                    if letter == "t":
                        targets.append((word, val))
                    break
        else:
            operands.append(word)
        i += 1
    if targets:
        return targets
    return [(operands[-1], operands[-1].value)] if len(operands) > 1 else []


def changes_dir(tokens: list[str]) -> bool:
    name = tokens[0]
    if name == "builtin":
        name, tokens = (tokens[1] if tokens[1:] else ""), tokens[1:]
    if name in ("cd", "pushd", "popd"):
        return True
    flags = {"env": ("--chdir", "-C"), "sudo": ("--chdir", "-D")}.get(name)
    if flags:
        return any(t.startswith(flags) for t in tokens[1:])
    return name == "find" and any(t in ("-execdir", "-okdir") for t in tokens[1:])


def bash_targets(command: str, cwd: str) -> tuple[list, list]:
    """(target, base) for each literal path command writes, and (target, base,
    writes, listed) for each it deletes (see undeletable)."""
    redirects: list[str] = []
    assigned: list = []
    commands = shell_commands.runnable_words(command, redirects=redirects, assigned=assigned)
    values = known_variables(assigned, commands)
    base: str | None = cwd
    targets, deletions = [], []
    for words in commands:
        name = shell_commands.plain_name(words[0])
        if changes_dir([name] + [w.value for w in words[1:]]):
            base = None
        for word in deletion_words(name, words[1:]):
            # find -exec and xargs -I{} fill {} in.
            if "{}" not in word.value:
                writes = name in shell_commands.FILE_OPTIONS_WITH_VALUE
                deletions += [(path, base, writes, listed) for path, listed in deleted_paths(word, values)]
        if name == "tee":
            targets += [w.value for w in tee_files(words[1:]) if not w.unsafe and w.value != "-"]
        elif name in ("cp", "mv"):
            targets += [path for word, path in copy_destinations(words[1:]) if not word.unsafe]
    targets += [t for t in redirects if not NOT_A_PATH.search(t)]
    return [(t, base) for t in targets], deletions


def main() -> int:
    global shell_commands
    command = ""
    try:
        data = json.load(sys.stdin)
        tool, tool_input = data.get("tool_name"), data.get("tool_input") or {}
        cwd = data.get("cwd") or os.getcwd()
        deletions = []
        if tool in ("Write", "Edit"):
            targets = [(tool_input["file_path"], cwd)]
        elif tool in ("Bash", "Monitor"):
            command = tool_input.get("command", "")
            if not command:
                return 0
            # Imported here so that a missing or broken module fails closed below, not open.
            import shell_commands
            shell_commands.start_clock()
            targets, deletions = bash_targets(command, cwd)
        else:
            return 0
        for target, base in targets:
            path = outside(target, base)
            if path:
                root = scratch_root()
                # Under the root, outside() stops only writes directly into a scratchpad.
                guidance = SCRATCHPAD_GUIDANCE if path.startswith(root + "/") else BLOCK_GUIDANCE
                print(guidance.format(root=root, path=path), file=sys.stderr)
                return 2
        if deletions:
            # Absent in claude -p: then other sessions' scratchpads aren't told apart.
            pad = data.get("scratchpad_dir")
            pad = os.path.realpath(pad) if pad else None
            for target, base, writes, listed in deletions:
                path = undeletable(target, base, pad, writes, listed)
                if path:
                    directly_in_pad = path.startswith(scratch_root() + "/") and (
                        pad in (path, os.path.dirname(path)) if pad
                        else "scratchpad" in path.split("/")[-2:])
                    guidance = SCRATCHPAD_DELETE_GUIDANCE if directly_in_pad else DELETE_GUIDANCE
                    print(guidance.format(path=path), file=sys.stderr)
                    return 2
        return 0
    except Exception as e:
        # A bug must not stop every call, only commands that may write or delete; past
        # the depth or time limit, unread text may do so under any spelling.
        if not command or (not MAY_WRITE.search(command) and type(e).__name__ not in ("TooDeep", "OutOfTime")):
            return 0
        print(UNPARSED_GUIDANCE.format(error=type(e).__name__), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
