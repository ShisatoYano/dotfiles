"""Split a bash command line into the commands bash runs.

Shared by the PreToolUse hooks, which also share how git, gh, rm, find,
truncate and shred read their arguments. They are started as
`python3 <path>`, so this file's directory is on sys.path and
`import shell_commands` finds it.

Read: quotes, escapes, comments, line continuations, redirections, heredocs,
$(...) and `...`, the string of sh -c and eval, a heredoc or here-string given
to a shell, a few wrappers (env, timeout...), xargs and find -exec. Nothing is
expanded. Rare shapes are not read, so what they run is not judged.
"""
import os
import re

# Commands that run the command after them, with their options that take a value.
WRAPPERS = {"env": "uCS", "command": "", "exec": "a", "nohup": "", "nice": "n",
            "timeout": "sk", "stdbuf": "ioe", "time": "fo", "sudo": "ugCDhprtUT",
            "setsid": "", "ionice": "cnp"}
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
RESERVED = {"!", "if", "then", "else", "elif", "while", "until", "do", "coproc"}
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")
VARIABLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9@*#?$!-]")
BRACE = re.compile(r"\{[^{}]*(?:,|\.\.)[^{}]*\}")
GLOB = re.compile(r"[*?\[]")
REDIRECTS = ("&>>", "<<<", "<<-", "&>", "<<", "<>", "<&", ">>", ">&", ">|", "<", ">")


class Word:
    def __init__(self) -> None:
        self.chars: list[str] = []
        self.bare: list[str] = []  # chars with what is quoted or expanded blanked out
        self.quoted = False
        self.expands = False  # holds a parameter expansion or substitution, quoted or not

    def add(self, text: str, quoted: bool = False, expansion: bool = False) -> None:
        self.chars.append(text)
        self.bare.append("_" if quoted or expansion else text)
        self.quoted = self.quoted or quoted
        self.expands = self.expands or expansion

    @property
    def value(self) -> str:
        return "".join(self.chars)

    @property
    def unsafe(self) -> bool:
        """bash may turn this word into something other than its text."""
        bare = "".join(self.bare)
        return self.expands or bool(GLOB.search(bare) or BRACE.search(bare))


def plain_name(word: Word) -> str:
    """The command a word names when bash runs it, or "" when an expansion decides that."""
    if word.value == "[":
        return "["
    return "" if word.unsafe else word.value.rsplit("/", 1)[-1]


class Script:
    """One pass over a command line. Substitutions are read where they stand and
    their commands collected apart, to come after the ones around them."""

    def __init__(self, src: str) -> None:
        self.src = src
        self.commands: list[list[Word]] = []
        self.nested: list[list[Word]] = []
        self.targets: list[str] = []  # what output redirections write to
        self.stdin: list[tuple[list[Word], str]] = []  # (command, heredoc or here-string it gets)

    def scan(self, i: int, closer: str = "") -> int:
        """Read commands from src[i]; return the index after closer."""
        src, n = self.src, len(self.src)
        argv: list[Word] = []
        word, expect, heredocs, depth = None, None, [], 0

        def end_word() -> None:
            nonlocal word, expect
            if word is None:
                return
            done, word = word, None
            op, expect = expect, None
            if op in ("<<", "<<-"):
                heredocs.append((argv, done.value, op == "<<-", done.quoted))
            elif op == "<<<":
                self.stdin.append((argv, done.value))
            elif op:
                if ">" in op:
                    self.targets.append(done.value)
            elif done.value in ("{", "}") and not done.quoted:
                end_command()
            else:
                argv.append(done)

        def end_command() -> None:
            nonlocal argv, expect
            end_word()
            if argv:
                self.commands.append(argv)
            argv, expect = [], None

        while i < n:
            c = src[i]
            if c == closer and depth == 0:
                end_command()
                return i + 1
            if c in " \t":
                end_word()
                i += 1
                continue
            if c == "#" and word is None:
                end = src.find("\n", i)
                i = n if end < 0 else end
                continue
            if c == "\n":
                end_command()
                i = self.heredoc_bodies(i + 1, heredocs)
                continue
            if src.startswith("\\\n", i):
                i += 2
                continue
            if c in "<>" or src.startswith("&>", i):
                if word is not None and not word.quoted and word.value.isdigit():
                    word = None  # a file descriptor number, as in 2>&1
                end_word()
                expect = next(op for op in REDIRECTS if src.startswith(op, i))
                i += len(expect)
                continue
            if c in ";&|()":
                depth += (c == "(") - (c == ")")
                end_command()
                i += 1
                continue
            word = word or Word()
            if c == "\\":
                word.add(src[i + 1 : i + 2], quoted=True)
                i += 2
            elif c == "'":
                end = src.find("'", i + 1)
                end = n if end < 0 else end
                word.add(src[i + 1 : end], quoted=True)
                i = end + 1
            elif c == '"':
                i = self.expansions(i + 1, word, '"')
            elif c == "$":
                i = self.dollar(i, word, quoted=False)
            elif c == "`":
                i = self.substitution(i, i + 1, "`", word)
            else:
                word.add(c)
                i += 1
        end_command()
        return n

    def heredoc_bodies(self, i: int, heredocs: list) -> int:
        """Read the bodies starting at i; return the index after them."""
        src = self.src
        for argv, delimiter, strip_tabs, quoted in heredocs:
            lines = []
            while i < len(src):
                end = src.find("\n", i)
                end = len(src) if end < 0 else end
                line = src[i:end]
                i = end + 1
                # bash ends a heredoc only on a line that is exactly the delimiter.
                if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                    break
                lines.append(line)
            body = "\n".join(lines)
            self.stdin.append((argv, body))
            if not quoted:  # bash runs the substitutions in it, whoever reads it
                inner = Script(body)
                inner.expansions(0, Word(), "")
                self.nested += inner.commands + inner.nested
        heredocs.clear()
        return i

    def expansions(self, i: int, word: Word, closer: str) -> int:
        """Read text in which only \\, $ and ` are special, up to closer."""
        src = self.src
        word.quoted = True
        while i < len(src):
            c = src[i]
            if c == closer:
                return i + 1
            if c == "\\":
                nxt = src[i + 1 : i + 2]
                if nxt != "\n":
                    word.add(nxt if nxt in ("$", "`", '"', "\\") else c + nxt, quoted=True)
                i += 2
            elif c == "$":
                i = self.dollar(i, word, quoted=True)
            elif c == "`":
                i = self.substitution(i, i + 1, "`", word)
            else:
                word.add(c, quoted=True)
                i += 1
        return len(src)

    def substitution(self, start: int, i: int, closer: str, word: Word) -> int:
        """Read the commands of a $( or ` that began at start; its text joins word."""
        outer, self.commands = self.commands, []
        end = self.scan(i, closer)
        self.nested += self.commands
        self.commands = outer
        word.add(self.src[start:end], expansion=True)
        return end

    def dollar(self, i: int, word: Word, quoted: bool) -> int:
        """Read a $-form at src[i] into word; return the index after it."""
        src = self.src
        nxt = src[i + 1 : i + 2]
        if nxt == "(" and not src.startswith("((", i + 1):
            return self.substitution(i, i + 2, ")", word)
        if nxt in ("(", "{"):  # arithmetic or ${...}: skipped to the matching bracket
            closer, depth, end = ")" if nxt == "(" else "}", 0, i + 1
            while end < len(src):
                depth += (src[end] == nxt) - (src[end] == closer)
                end += 1
                if not depth:
                    break
        elif nxt == "'" and not quoted:
            end = i + 2
            while end < len(src) and src[end] != "'":
                end += 2 if src[end] == "\\" else 1
            word.add(src[i + 2 : end], quoted=True)
            return end + 1
        else:
            name = VARIABLE_NAME.match(src, i + 1)
            if not name:
                word.add("$", quoted=quoted)
                return i + 1
            end = name.end()
        word.add(src[i:end], expansion=True)
        return end


def after_options(argv: list[Word], k: int, takes_value: str) -> int:
    """Index of the first word after argv[k] that is no option or option value."""
    j = k + 1
    while j < len(argv):
        arg = argv[j].value
        if arg == "--":
            return j + 1
        if not (arg.startswith("-") and arg != "-"):
            return j
        j += 2 if len(arg) == 2 and arg[1] in takes_value else 1
    return j


def command_positions(argv: list[Word], k: int) -> list[int]:
    """Where commands start from argv[k] on, following wrappers (env gh ...)."""
    positions = []
    while k < len(argv):
        positions.append(k)
        wrapper = plain_name(argv[k])
        if wrapper not in WRAPPERS:
            break
        k = after_options(argv, k, WRAPPERS[wrapper])
        if wrapper == "env":
            while k < len(argv) and ASSIGNMENT.match(argv[k].value):
                k += 1
        elif wrapper == "timeout":
            k += 1  # the duration comes before the command
    return positions


def run_positions(argv: list[Word]) -> list[tuple[int, int]]:
    """Where commands start in argv and where they end: after assignments and
    reserved words, through wrappers, what xargs runs, and what find runs with
    -exec and the like, which ends at its ; or +."""
    name = next(
        (k for k, w in enumerate(argv) if not (ASSIGNMENT.match(w.value) or w.value in RESERVED)),
        len(argv),
    )
    runs = [(k, len(argv)) for k in command_positions(argv, name)]
    for k, word in enumerate(argv):
        if plain_name(word) in ("xargs", "parallel"):
            runs += [(j, len(argv)) for j in command_positions(argv, after_options(argv, k, "adEILnPs"))]
        elif word.value in ("-exec", "-execdir", "-ok", "-okdir") and any(plain_name(argv[j]) == "find" for j, _ in runs):
            end = next((j for j in range(k + 1, len(argv)) if argv[j].value in (";", "+")), len(argv))
            runs += [(j, end) for j in command_positions(argv[:end], k + 1)]
    return runs


def shell_reads(argv: list[Word]) -> tuple[str | None, bool]:
    """For a shell: the string of -c, and whether it reads commands from stdin."""
    letters, j = "", 1
    while j < len(argv):
        arg = argv[j].value
        if len(arg) < 2 or arg[0] not in "-+":
            break
        if arg == "--":
            j += 1
            break
        letters += "" if arg.startswith("--") else arg[1:]
        j += 2 if arg in ("-o", "+o", "-O", "+O", "--rcfile", "--init-file") else 1
    if "c" in letters:
        return argv[j].value if j < len(argv) else None, False
    return None, "s" in letters or j >= len(argv)


def parse(src: str) -> tuple[list[list[Word]], list[str]]:
    """Every command bash may run from src, as Words starting at the command
    name, nested ones after; and the targets of its output redirections."""
    script = Script(src)
    script.scan(0)
    commands: list[list[Word]] = []
    targets, texts = script.targets, []
    for argv in script.commands + script.nested:
        for start, end in run_positions(argv):
            words = argv[start:end]
            if not words:
                continue
            commands.append(words)
            name = plain_name(words[0])
            if name in SHELLS:
                string = shell_reads(words)[0]
                if string is not None:
                    texts.append(string)
            elif name == "eval":
                texts.append(" ".join(w.value for w in words[1:]))
    for argv, text in script.stdin:
        for start, end in run_positions(argv):
            words = argv[start:end]
            if words and plain_name(words[0]) in SHELLS and shell_reads(words)[1]:
                texts.append(text)
    for text in texts:
        inner, inner_targets = parse(text)
        commands += inner
        targets += inner_targets
    return commands, targets


def runnable_commands(src: str) -> list[list[str]]:
    """parse's commands as strings, the first one the command's plain_name."""
    return [[plain_name(argv[0])] + [w.value for w in argv[1:]] for argv in parse(src)[0]]


# git global options that consume the following token as their argument
GIT_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path",
             "--super-prefix", "--config-env"}

# gh api's flags that take a value, by what they give.
API_FLAGS = {"-X": "method", "--method": "method", "-f": "field", "--raw-field": "field",
             "-F": "field", "--field": "field", "--input": "input", "-H": "", "--header": "",
             "-q": "", "--jq": "", "-t": "", "--template": "", "-p": "", "--preview": "",
             "--cache": "", "--hostname": "", "-R": "", "--repo": ""}
MUTATION = re.compile(r"\bmutation\b")
# The POSTs to a pull request that block-pr-write-actions.py asks about, showing what they send.
PR_POST_PATH = re.compile(
    r"repos/[^/]+/[^/]+/"
    r"(?:pulls/\d+/reviews|pulls/\d+/comments/\d+/replies|issues/\d+/comments)"
)


def git_call(tokens: list[str], cwd: str) -> tuple[str, list[str], str] | None:
    """(subcommand, its args, the directory git runs in) if tokens run git."""
    if not tokens or tokens[0] != "git":
        return None
    i = 1
    while i < len(tokens):
        token = tokens[i]
        if not token.startswith("-"):
            return token, tokens[i + 1 :], cwd
        if token == "-C" and i + 1 < len(tokens):
            cwd = os.path.join(cwd, os.path.expanduser(tokens[i + 1]))
        i += 2 if token in GIT_VALUE else 1
    return None


def gh_positionals(words: list[str]) -> list[int]:
    """Indices of the words after gh that are no flag and not -R/--repo's value."""
    found, i = [], 0
    while i < len(words):
        if words[i] in ("-R", "--repo"):
            i += 2
            continue
        if not words[i].startswith("-"):
            found.append(i)
        i += 1
    return found


def gh_api_words(args: list[Word]) -> tuple[Word | None, str, list, list]:
    """(endpoint, -X's method or "", fields, --input values) of `gh api args`. A field is
    (whether -F/--field, value, word holding it), an input (value, word holding it)."""
    endpoint, method, fields, inputs, i = None, "", [], [], 0
    while i < len(args):
        word, arg = args[i], args[i].value
        i += 1
        if arg.startswith("--"):
            flag, eq, value = arg.partition("=")
        elif arg.startswith("-"):
            flag, value = arg[:2], arg[2:].removeprefix("=")
            eq = value
        else:
            endpoint = endpoint or word
            continue
        kind = API_FLAGS.get(flag)
        if kind is None:
            continue
        if not eq and i < len(args):
            word, value = args[i], args[i].value
            i += 1
        if kind == "method":
            method = value.upper()
        elif kind == "field":
            fields.append((flag in ("-F", "--field"), value, word))
        elif kind == "input":
            inputs.append((value, word))
    return endpoint, method, fields, inputs


def gh_api(args: list[Word]) -> tuple[str, str, Word | None]:
    """(path, method, endpoint) of `gh api args`. A graphql request is "GET" when
    it is a query written out, and "MUTATION" otherwise."""
    endpoint, method, fields, inputs = gh_api_words(args)
    if endpoint is None:
        return "", "GET", None
    path = re.sub(r"^[A-Za-z][A-Za-z0-9+.-]*://[^/]*", "", endpoint.value)
    path = re.split(r"[?#]", path, maxsplit=1)[0].strip("/")
    if path in ("graphql", "api/graphql"):
        unread = bool(inputs) or any(
            text.startswith("query=") and (word.expands or text[6:].startswith("@") or MUTATION.search(text))
            for _, text, word in fields
        )
        return path, "MUTATION" if unread else "GET", endpoint
    return path, method or ("POST" if fields or inputs else "GET"), endpoint


def is_pr_post(path: str, method: str) -> bool:
    """Whether gh_api's path and method submit a review, reply to a review comment
    or comment in a pull request's conversation."""
    return method == "POST" and bool(PR_POST_PATH.fullmatch(path))


# --- What rm, find, truncate and shred delete ---------------------------------

FILE_COMMANDS = {"truncate", "shred"}


def rm_words(args: list[Word]) -> tuple[list[Word], list[Word]]:
    """rm's options (GNU rm reads them anywhere before --) and its targets."""
    end = next((k for k, word in enumerate(args) if word.value == "--"), len(args))
    options = [word for word in args[:end] if word.value.startswith("-") and word.value != "-"]
    return options, [word for word in args[:end] if word not in options] + args[end + 1 :]


def find_deletion(args: list[Word]) -> tuple[bool, list[Word]]:
    """Whether find deletes, and its starting points ("." without one)."""
    deletes = any(word.value in ("-delete", "-rm") for word in args)
    paths, i = [], 0
    while i < len(args) and args[i].value in ("-H", "-L", "-P"):
        i += 1
    while i < len(args) and not args[i].value.startswith(("-", "(", "!")):
        paths.append(args[i])
        i += 1
    if not paths:
        dot = Word()
        dot.add(".")
        paths = [dot]
    return deletes, paths


def file_operands(args: list[Word]) -> list[Word] | None:
    """The files truncate or shred writes over, or None when it only prints help or its version."""
    if any(word.value in ("--help", "--version") for word in args):
        return None
    files, value_next = [], False
    for k, word in enumerate(args):
        arg = word.value
        if value_next:
            value_next = False
        elif arg == "--":
            return files + args[k + 1 :]
        elif arg.startswith("-") and arg != "-":
            value_next = bool(re.fullmatch(r"-[a-z]*[nrs]|--(?:size|reference|iterations|random-source)", arg))
        else:
            files.append(word)
    return files
