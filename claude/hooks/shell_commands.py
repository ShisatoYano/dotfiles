"""Split a bash command line into simple commands the way bash does.

Shared by the PreToolUse hooks and git-ops-journal.py, which also share
is_pr_create and how rm, find, truncate and shred read their arguments.
They are started as `python3 <path>`, so this file's directory
is on sys.path and `import shell_commands` finds it.
"""
import os
import re
import time
from typing import NamedTuple

MAX_DEPTH = 8
# A hook that times out lets the command through, so running out of time blocks.
TIME_LIMIT = 2.0
# gh's value-taking short flags, here only because Word's flag marks depend on them.
ANY_SHORT = {c: c for c in "XfFHpqtbAR"}
NEEDS_PARSE = re.compile(r"[\s;&|()<>$`'\"\\{}#]")
SHELL_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|[0-9@*#?$!-]")
FD_VARIABLE = re.compile(r"\{[A-Za-z_][A-Za-z0-9_]*\}")
ASSIGNMENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:\[[^\]]*\])?\+?=")
RESERVED = {"!", "if", "then", "else", "elif", "while", "until", "do", "coproc"}
# Commands that run the command after them, with their options that take a value.
WRAPPERS = {"env": "uCS", "command": "", "exec": "a", "nohup": "", "nice": "n",
            "timeout": "sk", "stdbuf": "ioe", "time": "fo", "sudo": "ugCDhprtUT",
            "setsid": "", "ionice": "cnp"}
# xargs/parallel options that take the next word as their value.
XARGS_SHORT = set("adEILnPsj")
XARGS_LONG = {"arg-file", "delimiter", "eof", "replace", "max-lines", "max-args",
              "max-procs", "max-chars", "process-slot-var", "jobs"}
FIND_EXEC = {"-exec", "-execdir", "-ok", "-okdir"}
REDIRECTS = ("<<<", "<<-", "<<", "<>", "<&", "<", ">>", ">&", ">|", ">")
ANSI_C_ESCAPE = re.compile(r"\\(x[0-9A-Fa-f]{1,2}|u[0-9A-Fa-f]{1,4}|U[0-9A-Fa-f]{1,8}|[0-7]{1,3}|c.|.)", re.S)
ANSI_C_SIMPLE = {"n": "\n", "t": "\t", "r": "\r", "a": "\a", "b": "\b", "f": "\f",
                 "v": "\v", "e": "\x1b", "E": "\x1b"}


class OutOfTime(Exception):
    pass


class Clock:
    """Deadline for one hook run; split_commands checks it as it goes."""
    deadline = float("inf")

    @classmethod
    def check_time(cls) -> None:
        if time.monotonic() > cls.deadline:
            raise OutOfTime


class Word:
    def __init__(self) -> None:
        self.chars: list[str] = []
        self.quoted = False
        self.expands = False  # parameter expansion or substitution, quoted or not
        self.splits = False  # one outside quotes: word splitting may turn it into several words
        self.brace = False  # brace expansion: {a,b} or {1..3}
        self.brace_flag = False  # ...with an alternative starting with "-", which can inject a flag
        self.glob = False  # unquoted * ? [
        self.starts_expanded = False  # begins with an expansion, quoted or not: "$M" may be -XPUT
        self.flag_expanded = False  # an expansion among a "-" word's flag letters: -"$M"
        self.braces: list[list[bool]] = []  # open unquoted "{": [has "," or "..", has "-" alternative]
        self.bare: set[int] = set()  # indices of chars outside quotes and backslashes
        self.expanding: set[int] = set()  # indices of chars that are an expansion
        self._lead = ""

    def pieces(self) -> list[tuple[str, bool, bool]]:
        """(text, unquoted, is an expansion) for each of chars."""
        return [(c, i in self.bare, i in self.expanding) for i, c in enumerate(self.chars)]

    @property
    def lead(self) -> str:
        """First character of the word; cached since it can't change once set."""
        if not self._lead:
            self._lead = next((c[0] for c in self.chars if c), "")
        return self._lead

    def brace_among_flag_letters(self) -> bool:
        """Whether the first "{" of a "-" word sits among flag letters, where its
        expansion can make a flag (-{p,X}PUT -> -XPUT), rather than in a flag's
        value (-H{a,b} is the value of -H)."""
        return self.lead == "-" and among_flag_letters(self.head().split("{", 1)[0])

    def head(self) -> str:
        prefix, size = [], 0
        for chunk in self.chars:  # bounded so a long word stays linear
            prefix.append(chunk)
            size += len(chunk)
            if size > 64:
                break
        return "".join(prefix)[:64]

    @property
    def value(self) -> str:
        return "".join(self.chars)

    @property
    def unsafe(self) -> bool:
        """bash may turn this word into something other than its text."""
        return self.expands or self.brace or self.glob

    @property
    def injects(self) -> bool:
        """bash may turn this word into extra words, flags included."""
        return self.splits or self.brace_flag

    def mark_expansion(self, in_quotes: bool) -> None:
        # Called before the expansion's text is added, so no text yet means it leads.
        self.starts_expanded = self.starts_expanded or not self.lead
        # -"$M" with M=XPUT is -XPUT: an expansion among flag letters builds a flag.
        if not self.flag_expanded and self.lead == "-":
            self.flag_expanded = among_flag_letters(self.head())
        self.expands = True
        self.expanding.add(len(self.chars))
        if not in_quotes:
            self.bare.add(len(self.chars))
        self.splits = self.splits or not in_quotes


def among_flag_letters(head: str) -> bool:
    """Whether the end of head, the start of a "-" word, is still among flag
    letters rather than in the value of a flag that takes one."""
    if head.startswith("--"):
        return "=" not in head
    return not any(c in ANY_SHORT for c in head[1:])


def ansi_c(text: str) -> str:
    def decode(m: re.Match) -> str:
        e = m.group(1)
        if e[0] in "xuU":
            return chr(min(int(e[1:], 16), 0x10FFFF))
        if e[0] in "01234567":
            return chr(int(e, 8))
        if e[0] == "c":
            return chr(ord(e[1]) & 0x1F)
        return ANSI_C_SIMPLE.get(e, e)
    return ANSI_C_ESCAPE.sub(decode, text)


def skip_quoted(src: str, i: int) -> int:
    quote, j = src[i], i + 1
    while j < len(src):
        if quote == '"' and src[j] == "\\":
            j += 2
            continue
        if src[j] == quote:
            return j + 1
        j += 1
    return len(src)


def heredoc_delimiter(src: str, i: int) -> tuple[str, int]:
    """The delimiter word after << or <<- (quotes removed) and the index after it."""
    while i < len(src) and src[i] in " \t":
        i += 1
    chars = []
    while i < len(src) and src[i] not in " \t\n;&|()<>":
        if src[i] in "'\"":
            j = skip_quoted(src, i)
            chars.append(src[i + 1 : j - 1])
            i = j
        elif src[i] == "\\":
            chars.append(src[i + 1 : i + 2])
            i += 2
        else:
            chars.append(src[i])
            i += 1
    return "".join(chars), i


def skip_heredoc_bodies(src: str, i: int, heredocs: list[tuple[str, bool]]) -> int:
    """Index after the bodies that start at i, one per (delimiter, strip_tabs)."""
    for delimiter, strip_tabs in heredocs:
        while i < len(src):
            Clock.check_time()
            end = src.find("\n", i)
            end = len(src) if end < 0 else end
            line = src[i:end]
            i = end + 1
            if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                break
    return min(i, len(src))


def find_close(src: str, i: int, opener: str, closer: str, arith: bool = False) -> int:
    """Index of the closer matching an opener just before i (len(src) if none).
    Inside $( ) and <( ), heredoc bodies and comments are skipped so their quotes don't count."""
    depth = 1
    heredocs: list[tuple[str, bool]] = []
    while i < len(src):
        c = src[i]
        if c == "\\":
            i += 2
            continue
        if c in "'\"":
            i = skip_quoted(src, i)
            continue
        if opener == "(" and not arith:
            if c == "\n" and heredocs:
                i = skip_heredoc_bodies(src, i + 1, heredocs)
                heredocs = []
                continue
            if c == "#" and (i == 0 or src[i - 1] in " \t\n;&|()"):
                j = src.find("\n", i)
                i = len(src) if j < 0 else j
                continue
            if src.startswith("<<", i) and not src.startswith("<<<", i):
                strip_tabs = src.startswith("<<-", i)
                delimiter, i = heredoc_delimiter(src, i + (3 if strip_tabs else 2))
                heredocs.append((delimiter, strip_tabs))
                continue
        if c == opener:
            depth += 1
        elif c == closer:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return len(src)


def find_backtick(src: str, i: int) -> int:
    while i < len(src):
        if src[i] == "\\":
            i += 2
            continue
        if src[i] == "`":
            return i
        i += 1
    return len(src)


def read_dollar(src: str, i: int, word: Word, nested: list[str], in_quotes: bool) -> int:
    """Read a $-form at src[i] into word; return the index after it."""
    nxt = src[i + 1] if i + 1 < len(src) else ""
    if nxt == "(":
        # $(( )) is arithmetic: its << is a shift.
        j = find_close(src, i + 2, "(", ")", arith=src.startswith("(", i + 2))
        nested.append(src[i + 2 : j])
    elif nxt == "{":
        j = find_close(src, i + 2, "{", "}")
        nested.append(src[i + 2 : j])
    elif nxt == "'" and not in_quotes:
        j = i + 2
        while j < len(src) and src[j] != "'":
            j += 2 if src[j] == "\\" else 1
        word.quoted = True
        word.chars.append(ansi_c(src[i + 2 : j]))
        return j + 1
    elif nxt == '"' and not in_quotes:
        return read_double(src, i + 2, word, nested)
    else:
        m = SHELL_NAME.match(src, i + 1)
        if not m:
            word.chars.append("$")
            return i + 1
        j = m.end() - 1
    word.mark_expansion(in_quotes)
    word.chars.append(src[i : j + 1])
    return j + 1


def read_double(src: str, i: int, word: Word, nested: list[str]) -> int:
    """Read a double-quoted span starting after its opening quote."""
    word.quoted = True
    while i < len(src):
        c = src[i]
        if c == '"':
            return i + 1
        if c == "\\":
            nxt = src[i + 1] if i + 1 < len(src) else ""
            if nxt == "\n":
                i += 2
            elif nxt in ("$", "`", '"', "\\"):
                word.chars.append(nxt)
                i += 2
            else:
                word.chars.append("\\")
                i += 1
        elif c == "$":
            i = read_dollar(src, i, word, nested, in_quotes=True)
        elif c == "`":
            j = find_backtick(src, i + 1)
            nested.append(src[i + 1 : j])
            word.mark_expansion(in_quotes=True)
            word.chars.append(src[i : j + 1])
            i = j + 1
        else:
            word.chars.append(c)
            i += 1
    return len(src)


class Piece(NamedTuple):
    text: str
    kind: str  # "substitution", "heredoc", "herestring", "input" (target of <) or "target"
    owner: int  # index of the command it belongs to
    quoted: bool = False  # heredoc with a quoted delimiter: no expansion in the body
    takes_stdout: bool = False  # target of an output redirection other than stderr's


class Pieces(list):
    """Nested texts; append() is how the readers add a substitution."""

    def __init__(self, owner) -> None:
        super().__init__()
        self.owner = owner

    def append(self, text: str) -> None:
        super().append(Piece(text, "substitution", self.owner()))

    def add(self, text: str, kind: str, owner: int | None = None, quoted: bool = False,
            takes_stdout: bool = False) -> None:
        super().append(Piece(text, kind, self.owner() if owner is None else owner, quoted, takes_stdout))


def split_commands(src: str) -> tuple[list[list[Word]], list[str]]:
    """Split src into simple commands the way bash does. Also return texts
    bash may run as commands: substitutions, heredoc and here-string bodies,
    and redirection targets. Unclosed quotes or substitutions run to the end."""
    commands, pieces, _ = split_commands_detailed(src)
    return commands, [piece.text for piece in pieces]


def split_commands_detailed(src: str) -> tuple[list[list[Word]], list[Piece], set[int]]:
    """split_commands, with each nested text's kind and the command it belongs to,
    and the indices of commands whose output a | sends to the next one."""
    commands: list[list[Word]] = []
    pipes: set[int] = set()
    nested = Pieces(lambda: len(commands))
    state = {"cmd": [], "word": None, "expect": None}
    heredocs: list[tuple[str, bool, bool, int]] = []

    def cur() -> Word:
        if state["word"] is None:
            state["word"] = Word()
        return state["word"]

    def end_word() -> None:
        word, expect = state["word"], state["expect"]
        if word is None:
            return
        state["word"] = state["expect"] = None
        if expect and expect[0] == "heredoc":
            heredocs.append((word.value, expect[1], word.quoted, len(commands)))
        elif expect:
            nested.add(word.value, expect[0], takes_stdout=expect[1:] == (True,))
        elif word.value in ("{", "}") and not word.quoted:
            end_command()
        else:
            state["cmd"].append(word)

    def end_command(piped: bool = False) -> None:
        end_word()
        if state["cmd"]:
            if piped:
                pipes.add(len(commands))
            commands.append(state["cmd"])
        elif piped and commands:
            pipes.add(len(commands) - 1)  # ( ... ) | sh: the group's last command feeds it
        state["cmd"], state["expect"] = [], None

    def read_heredoc_bodies(i: int) -> int:
        for delimiter, strip_tabs, quoted, owner in heredocs:
            lines = []
            while i < len(src):
                Clock.check_time()
                end = src.find("\n", i)
                end = len(src) if end < 0 else end
                line = src[i:end]
                i = end + 1
                # bash ends a heredoc only on a line that is exactly the delimiter.
                if (line.lstrip("\t") if strip_tabs else line) == delimiter:
                    break
                lines.append(line)
            nested.add("\n".join(lines), "heredoc", owner, quoted)
        heredocs.clear()
        return i

    i, n = 0, len(src)
    while i < n:
        Clock.check_time()
        c = src[i]
        if c == "\\":
            if src.startswith("\\\n", i):
                i += 2
                continue
            word = cur()
            word.quoted = True
            word.chars.append(src[i + 1 : i + 2])
            i += 2
        elif c == "'":
            j = src.find("'", i + 1)
            j = n if j < 0 else j
            word = cur()
            word.quoted = True
            word.chars.append(src[i + 1 : j])
            i = j + 1
        elif c == '"':
            i = read_double(src, i + 1, cur(), nested)
        elif c == "$":
            i = read_dollar(src, i, cur(), nested, in_quotes=False)
        elif c == "`":
            j = find_backtick(src, i + 1)
            nested.append(src[i + 1 : j])
            word = cur()
            word.mark_expansion(in_quotes=False)
            word.chars.append(src[i : j + 1])
            i = j + 1
        elif c in " \t":
            end_word()
            i += 1
        elif c == "#" and state["word"] is None:
            j = src.find("\n", i)
            i = n if j < 0 else j
        elif c == "\n":
            end_command()
            i = read_heredoc_bodies(i + 1)
        elif c in "<>" and src.startswith("(", i + 1):
            j = find_close(src, i + 2, "(", ")")
            nested.append(src[i + 2 : j])
            word = cur()
            word.mark_expansion(in_quotes=False)
            word.chars.append(src[i : j + 1])
            i = j + 1
        elif c in "<>" or src.startswith("&>", i):
            word, fd = state["word"], ""
            if word is not None and not word.quoted and (
                word.value.isdigit() or FD_VARIABLE.fullmatch(word.value)
            ):
                state["word"], fd = None, word.value  # fd number or {varname}, e.g. 2>&1, {fd}>file
            else:
                end_word()
            op = "&>>" if src.startswith("&>>", i) else "&>" if c == "&" else next(
                r for r in REDIRECTS if src.startswith(r, i)
            )
            i += len(op)
            if op in ("<<", "<<-"):
                state["expect"] = ("heredoc", op == "<<-")
            else:
                state["expect"] = ({"<<<": "herestring", "<": "input"}.get(op, "target"), ">" in op and fd != "2")
        elif c == "(" and state["word"] is None and (k := arithmetic_end(src, i, state["cmd"])):
            for text in substitutions_in(src[i + 2 : k - 2]):
                nested.append(text)
            i = k
        elif c in ";&|()":
            end_command(c == "|" and not src.startswith("||", i) and not src.startswith("||", i - 1))
            i += 1
        else:
            word = cur()
            word.bare.add(len(word.chars))
            word.chars.append(c)
            # Brace expansion is tracked in this one pass; a look-ahead per "{"
            # made a run of them quadratic.
            dash_next = src.startswith("-", i + 1)
            if c == "{":
                word.braces.append([False, dash_next or word.brace_among_flag_letters()])
            elif word.braces and c == ",":
                word.braces[-1][0] = True
                word.braces[-1][1] = word.braces[-1][1] or dash_next
            elif word.braces and src.startswith("..", i):
                word.braces[-1][0] = True
            elif c == "}" and word.braces:
                has_separator, injects = word.braces.pop()
                if has_separator:
                    word.brace = True
                    word.brace_flag = word.brace_flag or injects
            elif c in "*?[":
                word.glob = True
            i += 1
    end_command()
    return commands, nested, pipes


def brace_expansions(pieces: list, start: int = 0) -> list[list]:
    """Word.pieces() of each word bash's brace expansion makes of pieces, at
    unquoted {a,b} only: a sequence ({1..3}) stays as written."""
    for i in range(start, len(pieces)):
        Clock.check_time()
        if pieces[i] != ("{", True, False):
            continue
        depth, cuts = 1, [i]
        for j in range(i + 1, len(pieces)):
            text, bare, _ = pieces[j]
            if not bare:
                continue
            if text == "," and depth == 1:
                cuts.append(j)
            depth += (text == "{") - (text == "}")
            if not depth:
                break
        if depth or len(cuts) == 1:
            continue
        head, tail = pieces[:i], pieces[j + 1 :]
        return [
            word
            for a, b in zip(cuts, cuts[1:] + [j])
            for word in brace_expansions(head + pieces[a + 1 : b] + tail, i)
        ]
    return [pieces]


def arithmetic_end(src: str, i: int, cmd: list[Word]) -> int:
    """Index after the (( ... )) arithmetic command at src[i], or 0 if it isn't one."""
    if not src.startswith("((", i) or any(w.value not in RESERVED and w.value != "for" for w in cmd):
        return 0
    # Like bash: arithmetic only if the first ) closing the inner ( is followed by another.
    j = find_close(src, i + 2, "(", ")", arith=True)
    return j + 2 if src.startswith(")", j + 1) else 0


def xargs_command(argv: list[Word], k: int) -> int:
    """Index of the command xargs/parallel at argv[k] runs (-1 if none)."""
    j = k + 1
    while j < len(argv):
        arg = argv[j].value
        if arg == "--":
            return j + 1
        if arg == "-" or not arg.startswith("-"):
            return j
        if arg.startswith("--"):
            j += 2 if "=" not in arg and arg[2:] in XARGS_LONG else 1
        else:
            j += 2 if len(arg) == 2 and arg[1] in XARGS_SHORT else 1
    return -1


def find_commands(argv: list[Word], k: int, end: int) -> list[tuple[int, int]]:
    """Start and end of each command the find at argv[k] runs with -exec, -execdir,
    -ok or -okdir, up to argv[end]; a command ends before its ; or the + after {}.
    Each such word starts one, even inside another's command or as a test's value
    (-name -exec), and one with no end runs nothing, since find rejects it."""
    found = []
    for i in range(k + 1, end):
        if argv[i].value not in FIND_EXEC:
            continue
        j = start = i + 1
        while j < end and argv[j].value != ";" and not (
            argv[j].value == "+" and j > start and argv[j - 1].value == "{}"
        ):
            j += 1
        if j < end:
            found.append((start, j))
    return found


def after_wrapper(argv: list[Word], k: int) -> int:
    """Index of the command a wrapper (env, nice, timeout...) at argv[k] runs."""
    wrapper = argv[k].value.rsplit("/", 1)[-1]
    takes_value = WRAPPERS[wrapper]
    j = k + 1
    while j < len(argv):
        arg = argv[j].value
        if arg == "--":
            return j + 1
        if (wrapper == "env" and ASSIGNMENT.match(arg)) or arg == "!":
            j += 1  # time ! gh ...
        elif arg.startswith("-") and arg != "-":
            j += 2 if len(arg) == 2 and arg[1] in takes_value else 1
        elif wrapper == "timeout":
            wrapper = ""  # the duration comes before the command
            j += 1
        else:
            return j
    return -1


def command_positions(argv: list[Word], k: int) -> list[int]:
    """Where commands start from argv[k] on, following wrappers (env gh ...)."""
    positions = []
    while 0 <= k < len(argv):
        positions.append(k)
        word = argv[k]
        if word.unsafe or word.value.rsplit("/", 1)[-1] not in WRAPPERS:
            break
        k = after_wrapper(argv, k)
    return positions


def env_split_strings(argv: list[Word]) -> list[str]:
    """Values of env -S / --split-string, which env splits and runs as a command."""
    texts = []
    for k, word in enumerate(argv):
        if word.unsafe or word.value.rsplit("/", 1)[-1] != "env":
            continue
        for j in range(k + 1, len(argv)):
            arg = argv[j].value
            if not arg.startswith("-"):
                break
            nxt = argv[j + 1].value if j + 1 < len(argv) else ""
            if arg.startswith("--split-string"):
                _, eq, text = arg.partition("=")
                texts.append(text if eq else nxt)
            elif not arg.startswith("--") and "S" in arg:
                texts.append(arg[arg.index("S") + 1 :] or nxt)
    return texts


# --- Commands bash runs ------------------------------------------------------

SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
SHELL_OPTIONS_WITH_VALUE = {"-o", "+o", "-O", "+O", "--rcfile", "--init-file"}
# Commands that read stdin only as data and never run it, so a heredoc or
# here-string given to them is not read as commands. Any other receiver's is.
DATA_ONLY = {"cat", "tee", "git", "gh", "grep", "egrep", "fgrep", "rg", "head", "tail",
             "wc", "sort", "uniq", "jq", "base64"}


class TooDeep(Exception):
    pass


def start_clock() -> None:
    Clock.deadline = time.monotonic() + TIME_LIMIT


def plain_name(word: Word) -> str:
    """The command a word names when bash runs it, or "" when an expansion decides that."""
    return "" if word.unsafe else word.value.rsplit("/", 1)[-1]


def run_positions(argv: list[Word]) -> list[tuple[int, int]]:
    """Where commands start in argv and where they end: after assignments and
    reserved words, through wrappers (env, timeout...), what xargs/parallel run,
    and what find runs with -exec and the like, which ends at its ; or +."""
    name = next(
        (k for k, w in enumerate(argv) if not (ASSIGNMENT.match(w.value) or w.value in RESERVED)),
        len(argv),
    )
    runs = [(k, len(argv)) for k in command_positions(argv, name)]
    for k, word in enumerate(argv):
        if word.value.rsplit("/", 1)[-1] in ("xargs", "parallel"):
            runs += [(j, len(argv)) for j in command_positions(argv, xargs_command(argv, k))]
    for k, end in runs:  # runs grows here, so a find that find -exec runs is read too
        if k < end and plain_name(argv[k]) == "find":
            for start, stop in find_commands(argv, k, end):
                runs += [(j, stop) for j in command_positions(argv[:stop], start)]
    return runs


def shell_operands(argv: list[Word], k: int) -> tuple[str, int]:
    """Short option letters given to the shell at argv[k], and where its operands start."""
    letters, j = "", k + 1
    while j < len(argv):
        arg = argv[j].value
        if arg in ("--", "-"):
            return letters, j + 1
        if arg in SHELL_OPTIONS_WITH_VALUE:
            j += 2
        elif arg.startswith("--"):
            j += 1
        elif arg.startswith(("-", "+")) and len(arg) > 1:
            letters += arg[1:] if arg[0] == "-" else ""
            j += 1
        else:
            break
    return letters, j


def shell_script(argv: list[Word], k: int) -> str | None:
    """The command string of `sh -c <string>` (-lc and the like too) at argv[k]."""
    letters, j = shell_operands(argv, k)
    return argv[j].value if "c" in letters and j < len(argv) else None


def reads_stdin(argv: list[Word], k: int) -> bool:
    """Whether the shell at argv[k] reads its commands from stdin (no -c, no script file, or -s)."""
    letters, j = shell_operands(argv, k)
    return "c" not in letters and ("s" in letters or j >= len(argv))


def printed_text(name: str, args: list[str]) -> str:
    """What echo or printf writes, escapes decoded (dash's echo decodes them too)."""
    if name == "printf":
        if args[:1] == ["-v"]:
            args = args[2:]
    else:
        while args and args[0] in ("-n", "-e", "-E", "-ne", "-en"):
            args = args[1:]
    return ansi_c(" ".join(args))


def substitutions_in(text: str) -> list[str]:
    """$(...), ${...} and `...` in an unquoted heredoc body, which bash expands."""
    found = Pieces(lambda: 0)
    i = 0
    while i < len(text):
        Clock.check_time()
        c = text[i]
        if c == "\\":
            i += 2
        elif c == "$":
            i = read_dollar(text, i, Word(), found, in_quotes=True)
        elif c == "`":
            j = find_backtick(text, i + 1)
            found.append(text[i + 1 : j])
            i = j + 1
        else:
            i += 1
    return [piece.text for piece in found]


def output_may_be_taken(commands: list[list[Word]], pieces: list[Piece], pipes: set[int]) -> bool:
    """Whether a command line has anything that can hand a command's stdout to
    something else: a pipe, an output redirection other than stderr's, a
    substitution (also one in an unquoted heredoc body) or coproc. Not narrowed
    to the command it belongs to, so groups, loops and exec are covered."""
    return (bool(pipes) or any(p.kind == "substitution" or p.takes_stdout for p in pieces)
            or any(p.kind == "heredoc" and not p.quoted and substitutions_in(p.text) for p in pieces)
            or any(w.value == "coproc" for argv in commands for w in argv))


def runnable_commands(src: str, depth: int = 0, seen: set | None = None, feeds: bool = False,
                      data_receivers: frozenset[str] = frozenset()) -> list[list[str]]:
    """Every simple command bash may run from src, as words starting at the command
    name (plain_name of it), in order, nested ones after. See runnable_words."""
    return [[plain_name(argv[0])] + [w.value for w in argv[1:]]
            for argv in runnable_words(src, depth, seen, feeds, data_receivers=data_receivers)]


def runnable_words(src: str, depth: int = 0, seen: set | None = None, feeds: bool = False,
                   redirects: list[str] | None = None, assigned: list[Word] | None = None,
                   data_receivers: frozenset[str] = frozenset()) -> list[list[Word]]:
    """Every simple command bash may run from src, as Words starting at the command
    name (through wrappers, xargs and find -exec), in order, nested ones after; a
    command find -exec runs ends before its ; or +. The Words keep what bash may
    do to them (expansion, word splitting, braces, globs). Nested text is read only
    where bash runs it: substitutions, the string of sh -c / eval / env -S, a heredoc
    or here-string unless a DATA_ONLY command gets it, and what a shell reads down a
    pipeline. Quoted text other commands get (a commit message, grep's pattern)
    stays text. feeds: src's output is what a shell reads, as in `sh < <(src)`.
    redirects: when given, gets the targets of output redirections (a >
    comparison in [[ ]] reads as one too), and a heredoc or here-string is read
    only when a shell reads it.
    assigned: when given, gets the words of the commands that only assign
    variables (A=x), which are not in the result.
    data_receivers: commands whose quoted heredoc is also read as data, unless
    src, or a text it is nested in, may hand their output to something else
    (output_may_be_taken)."""
    Clock.check_time()
    if depth > MAX_DEPTH:
        raise TooDeep
    seen = set() if seen is None else seen
    if (src, feeds, data_receivers) in seen:
        return []
    seen.add((src, feeds, data_receivers))
    commands, pieces, pipes = split_commands_detailed(src)
    if data_receivers and output_may_be_taken(commands, pieces, pipes):
        data_receivers = frozenset()
    if redirects is not None:
        redirects.extend(p.text for p in pieces if p.kind == "target")
    result: list[list[Word]] = []
    texts = [(p.text, False) for p in pieces if p.kind == "substitution"]
    runs = [[argv[k:end] for k, end in run_positions(argv) if k < end] for argv in commands]

    def stdin_shell(index: int) -> bool:
        return any(plain_name(words[0]) in SHELLS and reads_stdin(words, 0) for words in runs[index])

    # A command feeds a shell when a later stage of its pipeline reads commands from stdin.
    feeds_shell = [False] * len(commands)
    if commands:
        feeds_shell[-1] = feeds
    for index in range(len(commands) - 2, -1, -1):
        if index in pipes:
            feeds_shell[index] = feeds_shell[index + 1] or stdin_shell(index + 1)
    owned: dict[int, list[Piece]] = {}
    for piece in pieces:
        owned.setdefault(piece.owner, []).append(piece)
    for index, argv in enumerate(commands):
        Clock.check_time()
        if assigned is not None and all(ASSIGNMENT.match(w.value) or w.value in RESERVED for w in argv):
            assigned.extend(w for w in argv if ASSIGNMENT.match(w.value))
        receiver = ""
        for words in runs[index]:
            name = plain_name(words[0])
            if words[-1] is argv[-1]:  # find stays the receiver of what its -exec commands share
                receiver = name
            args = [w.value for w in words[1:]]
            result.append(words)
            if name in SHELLS:
                script = shell_script(words, 0)
                if script is not None:
                    texts.append((script, False))
            elif name == "eval":
                texts.append((" ".join(args), False))
            elif name in ("echo", "printf") and feeds_shell[index]:
                texts.append((printed_text(name, args), False))
        texts.extend((text, False) for text in env_split_strings(argv))
        for piece in owned.get(index, []):
            if piece.kind == "input" and piece.text.startswith("<(") and stdin_shell(index):
                texts.append((piece.text[2:-1] if piece.text.endswith(")") else piece.text[2:], True))
            elif piece.kind not in ("heredoc", "herestring"):
                continue
            elif feeds_shell[index] or (receiver not in DATA_ONLY and not (piece.quoted and receiver in data_receivers)
                                        and (redirects is None or receiver in SHELLS)):
                texts.append((piece.text, False))
            elif piece.kind == "heredoc" and not piece.quoted:
                texts.extend((text, False) for text in substitutions_in(piece.text))
    for text, feeds_text in texts:
        result.extend(runnable_words(text, depth + 1, seen, feeds_text, redirects, assigned, data_receivers))
    return result


# --- What rm, find, truncate and shred delete ---------------------------------

# find's words that take the next one as their value (GNU find and bfs; -fprintf takes two).
FIND_VALUE = re.compile(
    r"-([aBcm](min|newer|since|time)|newer[aBcm][aBcmt]|newer|samefile|i?(name|path|regex|wholename|lname)"
    r"|type|xtype|size|user|group|uid|gid|perm|inum|links|used|fstype|context|flags|xattrname|regextype"
    r"|maxdepth|mindepth|limit|printf|fls|fprint0?|D|S)"
)
FIND_OPERATORS = {"(", ")", "!", ","}
FILE_OPTIONS_WITH_VALUE = {
    "truncate": ("sr", ("size", "reference")),
    "shred": ("ns", ("iterations", "size", "random-source")),
}


def rm_words(args: list) -> tuple[list, list, list]:
    """rm's words before --, its options (GNU rm reads them anywhere before --) and its targets."""
    end = next((k for k, word in enumerate(args) if word.value == "--"), len(args))
    options = [word for word in args[:end] if word.value.startswith("-") and word.value != "-"]
    return args[:end], options, [word for word in args[:end] if word not in options] + args[end + 1 :]


def find_deletion(args: list) -> tuple[bool, list]:
    """Whether find deletes, and its starting points."""
    deletes, paths, i = False, [], 0
    while i < len(args):
        value = args[i].value
        i += 1
        if value in FIND_EXEC:  # its command ends at ; or at the + after {}
            start = i
            while i < len(args) and args[i].value != ";" and not (
                args[i].value == "+" and i > start and args[i - 1].value == "{}"
            ):
                i += 1
            i += 1
        elif value == "-f":
            paths += args[i : i + 1]
            i += 1
        elif value == "-fprintf":
            i += 2
        elif FIND_VALUE.fullmatch(value):
            i += 1
        elif value in ("-delete", "-rm"):
            deletes = True
        elif not value.startswith("-") and value not in FIND_OPERATORS:
            paths.append(args[i - 1])
    return deletes, paths


def file_operands(name: str, args: list) -> list | None:
    """The files truncate or shred writes over, or None when it only prints help or its version."""
    short, longs = FILE_OPTIONS_WITH_VALUE[name]
    files, i = [], 0
    while i < len(args):
        value = args[i].value
        i += 1
        if value == "--":
            return files + args[i:]
        if value.startswith("--"):
            option, eq, _ = value[2:].partition("=")
            if "help".startswith(option) or (len(option) >= 4 and "version".startswith(option)):
                return None
            if not eq and any(long.startswith(option) for long in longs):
                i += 1
        elif value.startswith("-") and value != "-":
            for k, c in enumerate(value[1:], 1):
                if c in short:
                    i += k == len(value) - 1  # else the rest of the group is the value
                    break
        else:
            files.append(args[i - 1])
    return files


def is_pr_create(tokens: list[str]) -> bool:
    if not tokens or os.path.basename(tokens[0]) != "gh" or "--help" in tokens or "-h" in tokens:
        return False
    words = iter(tokens[1:])
    expected = ["pr", ("create", "new")]
    for tok in words:
        if tok in ("-R", "--repo"):
            next(words, None)  # the repository, which gh accepts before pr or create
        elif tok.startswith("-"):
            continue
        elif tok == expected[0] or (isinstance(expected[0], tuple) and tok in expected[0]):
            expected.pop(0)
            if not expected:
                return True
        else:
            return False
    return False
