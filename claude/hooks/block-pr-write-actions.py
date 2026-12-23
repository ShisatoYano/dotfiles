#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that blocks PR state-changing operations:
`gh pr merge`, `gh pr review` (any form), `gh pr comment`, plus their raw-API
equivalents (non-GET `gh api` to repos/*/pulls|issues, GraphQL mutations).

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Exception: these are not blocked but ask the user (permissionDecision "ask",
which prompts even in auto mode): these POSTs, each run alone (submitting a
review, replying to review comments, replying in the conversation at
issues/<n>/comments), `gh pr ready` and
`gh pr merge --match-head-commit <sha>`. Without that flag a merge is blocked
so a push after the merge check can't slip into the merge. `gh pr ready` whose
last --undo is true (back to draft, which can be undone) passes; when the
argument check can't run, every `gh pr ready` asks.
The ask for one of these POSTs shows what it sends: the review's event, the
start and length of the body, and the inline comments' path:line, read from
the --input JSON or the body/event fields (-F body=@file read from the file,
relative paths from the hook input's cwd). When that can't be read (no such
file, broken JSON, an expansion in a field or path, stdin, inline comments
given as fields, not a regular file (a pipe, /dev/stdin), gh not at a command
position or behind a wrapper that changes its directory (env -C, sudo -i, ssh host gh,
docker exec -w), or no argument check) the POST is blocked instead.
Every other write through gh api to a pull request or issue (API merge,
dismiss, edit, close, ...) and every GraphQL mutation (resolve thread, ...)
is blocked and stays with the user; this hook makes that boundary a hard
system-level guarantee instead of relying solely on Skill prose. The other gh
writes (gh pr edit/close, gh issue, gh release, gh api to other paths, ...)
are not judged here: ask-irreversible-commands.py asks before every gh
command that is not a read, and ask-pr-evidence.py judges gh pr create.

Two checks run and the stricter verdict wins, so adding the second can't
weaken the first; it only runs when the regex check hasn't already blocked.
The regex check matches the raw command text (it also blocks text that only
mentions these commands). The argument-level check splits the command the
way bash does (quotes, $'...', escapes, comments, line continuations,
heredocs, {var}> redirections, &, newlines) and reads gh's flags the way
pflag does (-iXPUT, -fX=GET, last value wins). gh is gh wherever it
appears. A path ending in /gh is gh where a command runs (after assignments
and wrappers such as env, nice or timeout, or as what xargs runs) and a
possible gh elsewhere. A word built from an expansion or glob ($X, $(...),
{gh,}, g[h]) where a command runs or followed (flags skipped) by a gh
subcommand is a possible gh too; when a possible gh's subcommand is an
expansion as well, a literal merge/review/comment/alias after it, or the
name spelling gh, still blocks. The one exception: in a simple command
named grep, egrep, fgrep, rg (without --pre) or git grep/log/show/diff
(without -c/--config-env/--exec-path, or grep -O), gh among the arguments
is a search word. Not when the name is quoted or a path, follows a PATH=
or quoted prefix word, or the command anywhere redefines a name (function,
alias, hash, eval, source, ., enable, BASH_FUNC_ in the environment).

On top of the above it blocks `gh alias set/import`, a GraphQL query
(including one sent to an absolute .../graphql URL) read from a file or an
expansion, a decisive word built from an expansion, word splitting or
braces before gh's subcommand or action (--repo $X), a merge whose last
--match-head-commit is not a literal hex sha, gh run by xargs without its
subcommand, gh api with two or more positional words of which one starts
with an expansion (even quoted, "$M" may be -XPUT), gh api with an
expansion among a flag's letters (-"$M"), and, for writes only (gh api to a
PR path or graphql, gh pr merge), an argument that word splitting or a
brace starting with "-" could turn into extra flags; reads such as
`gh pr view $N` are left alone. Quoted text, substitutions, heredoc bodies
and env -S values are checked again as commands (trap, -c, rebase -x,
git ! aliases), up to MAX_DEPTH levels; deeper nesting blocks. Running past
TIME_LIMIT blocks; any other exception leaves the regex verdict alone.

Exit 2 blocks the tool call and feeds stderr back to the model (Claude Code
PreToolUse hook contract). Any unexpected error here fails open (exit 0) so a
bug in this script can't break every Bash call.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
from typing import Callable

try:
    from shell_commands import (
        ANY_SHORT, ASSIGNMENT, MAX_DEPTH, NEEDS_PARSE, RESERVED, TIME_LIMIT, WRAPPERS, Clock, OutOfTime,
        Word, command_positions, env_split_strings, split_commands, xargs_command,
    )
    PARSER_LOADED = True
except Exception:
    PARSER_LOADED = False

GUIDANCE = (
    "PRの状態を変更する操作(gh pr merge/review/comment、およびgh api経由の同等操作)は禁止されています。 "
    "(matched: {reason})\n"
    "レビュー送信・返信は gh api -X POST の reviews / comments/<id>/replies / issues/<n>/comments のみ、ユーザー承認つきで許可されています。"
    "マージは gh pr merge <n> --repo <owner/repo> <方式> --match-head-commit <マージ可否チェック時のhead> の形でのみ、ユーザー承認つきで許可されています。"
    "--match-head-commit の値は変数ではなく16進の値をそのまま書いてください。最後に指定した値で判定され、フラグがあっても値が変数だと「without --match-head-commit」の理由で止まります。"
    "gh pr のアクション(view など)より前の引数に引用符の外の変数を書くとブロックされるので、引用符で囲むかアクションの後ろに置いてください。"
    "それ以外の操作は、判断材料を提示してユーザー自身に行ってもらってください。"
    "コマンドの文字列として含むだけ(コミットメッセージ・本文など)でもブロックされるので、本文はWriteツールでファイルに書き、`git commit -F <file>` などファイルで渡してください。"
    "gh を検索語にして止まった場合は、grep・rg・git grep/log/show/diff をコマンドの先頭に置く(ラッパーを挟まない)か `git ls-files | xargs grep -lw gh` の形にし、gh api のエンドポイントの変数は \"repos/$R/...\" のように引用符で囲んでください。"
)

CHAINED_GUIDANCE = (
    "許可されたPR書き込み(gh api -X POST の reviews / replies / issues comments)が他のコマンドとつながっています。 "
    "承認の確認で送る内容をそのまま見せられるよう、単独のコマンドだけを許可しています。"
    "本文ファイルはWriteツールで作成し、gh api -X POST ... の1コマンドだけを単独で実行し直してください。"
)

MERGE_ASK ="PRのマージにはユーザーの承認が必要です。マージ可否チェックの結果を確認してから承認してください。 (matched: {reason})"
WRITE_ASK = "PRへの書き込み(レビュー送信・返信・コメント投稿・ドラフトの解除)にはユーザーの承認が必要です。送る内容を確認してから承認してください。 (matched: {reason})"
UNREADABLE_GUIDANCE = (
    "許可されたPR書き込み(gh api -X POST の reviews / replies / issues comments)の送る内容を読み取れないため止めました。 "
    "({reason})\n"
    "承認の確認で送る内容を見せるため、本文はWriteツールでファイルに書き、--input <JSONファイル> か -F body=@<ファイル> で渡してください。"
    "パスや値に $・`・$( などの展開を使わず、標準入力(-)も使わないでください。インラインコメントは --input の JSON の comments に書いてください。"
)
PREVIEW_CHARS = 200

GH_PR_MERGE = re.compile(r"\bgh\s+pr\s+merge\b")
GH_PR_READY = re.compile(r"\bgh\s+pr\s+ready\b")
MATCH_HEAD = re.compile(r"\s--match-head-commit[\s=]+['\"]?[0-9a-f]{7,40}\b")

PATTERNS = [
    (re.compile(r"\bgh\s+pr\s+review\b"), "gh pr review"),
    (re.compile(r"\bgh\s+pr\s+comment\b"), "gh pr comment"),
]

GH_API = re.compile(r"\bgh\s+api\b")
GRAPHQL = re.compile(r"\bgh\s+api\s+graphql\b")
MUTATION = re.compile(r"\bmutation\b")
METHOD = re.compile(r"\s(?:-X|--method)[\s=]*['\"]?([A-Za-z]+)")
# gh api switches to POST implicitly when any field/input is given.
FIELD = re.compile(r"\s(?:-f|-F|--field|--raw-field|--input)[\s=]")
PR_PATH = re.compile(r"repos/[^/\s]+/[^/\s]+/(?:pulls|issues)\b")
ALLOWED_POST = re.compile(
    r"repos/[^/\s]+/[^/\s]+/"
    r"(?:pulls/\d+/reviews|pulls/\d+/comments/\d+/replies|issues/\d+/comments)"
    r"(?=[\s'\"]|$)"
)
QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")
CHAIN = re.compile(r"&&|\|\||[;|\n]")


def api_method(segment: str) -> str:
    m = METHOD.search(segment)
    return m.group(1).upper() if m else ("POST" if FIELD.search(segment) else "GET")


def is_allowed_post(segment: str) -> bool:
    return bool(
        GH_API.search(segment)
        and ALLOWED_POST.search(segment)
        and api_method(segment) == "POST"
    )


def is_gh_api_write(segment: str) -> bool:
    if not GH_API.search(segment):
        return False
    if GRAPHQL.search(segment):
        return bool(MUTATION.search(segment))
    if not PR_PATH.search(segment):
        return False
    if is_allowed_post(segment):
        return False
    return api_method(segment) != "GET"


def is_chained_allowed_post(command: str) -> bool:
    # Strip quoted text first so `--jq '.a | .b'` isn't mistaken for a pipe.
    if not CHAIN.search(QUOTED.sub("''", command.strip())):
        return False
    return any(is_allowed_post(s) for s in CHAIN.split(command))


def find_pr_write_action(command: str) -> str | None:
    for segment in re.split(r"&&|\|\||;|\|", command):
        segment = segment.strip()
        if not segment:
            continue
        if GH_PR_MERGE.search(segment) and not MATCH_HEAD.search(segment):
            return f"gh pr merge without --match-head-commit: {segment}"
        for pattern, label in PATTERNS:
            if pattern.search(segment):
                return f"{label}: {segment}"
        if is_gh_api_write(segment):
            return f"gh api (write): {segment}"
    return None


# --- Argument-level check -------------------------------------------------
# Splits the command into words the way bash does and inspects gh's
# arguments. It only ever adds blocks/asks to the regex checks above.

PASS, ASK, BLOCK = 0, 1, 2

# pflag value-taking flags. -i is gh api's --include (a boolean), so it is not here.
API_SHORT = {"X": "method", "f": "raw-field", "F": "field", "H": "header",
             "p": "preview", "q": "jq", "t": "template", "R": "repo"}
API_LONG = {"method", "raw-field", "field", "header", "input", "preview", "jq",
            "template", "cache", "hostname", "repo"}
MERGE_SHORT = {"t": "subject", "b": "body", "F": "body-file", "A": "author-email", "R": "repo"}
MERGE_LONG = {"subject", "body", "body-file", "author-email", "match-head-commit", "repo"}
ANY_LONG = API_LONG | MERGE_LONG | {"json", "color", "interval"}

HEX_SHA = re.compile(r"[0-9a-f]{7,40}")
# Values strconv.ParseBool reads as true, which pflag uses for --undo=<value>.
TRUE_VALUES = {"1", "t", "T", "true", "TRUE", "True"}
PR_SEGMENT = re.compile(r"(?:^|/)(?:pulls|issues)(?:[/?#]|$)")
ALLOWED_ENDPOINT = re.compile(
    r"repos/[^/]+/[^/]+/"
    r"(?:pulls/\d+/reviews|pulls/\d+/comments/\d+/replies|issues/\d+/comments)"
)
# gh api uses an endpoint containing "://" as an absolute URL.
URL_PREFIX = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*://[^/]*")
# Commands that only search text, so a gh among their arguments is a search
# word (grep -lw gh $(git ls-files)). Not when they can run a command.
GIT_SEARCHES = {"grep", "log", "show", "diff"}
GIT_VALUE_OPTIONS = {"-C", "--git-dir", "--work-tree", "--namespace", "--super-prefix"}
# Commands that can make a search tool's name run something else (alias grep=eval,
# hash -p, eval "grep() {...}", sourcing either); one anywhere voids the exception.
SHADOWERS = {"alias", "hash", "eval", "source", ".", "enable"}
PATH_ASSIGNMENT = re.compile(r"PATH\+?=")
REDEFINED_SEARCHER = re.compile(
    r"\bfunction\s+(?:grep|egrep|fgrep|rg|git)\b|(?<![\w-])(?:grep|egrep|fgrep|rg|git)\s*\(\s*\)"
)
# gh as a word of its own: ${x:-gh}, $(which gh), not ghq or highlight.
GH_TOKEN = re.compile(r"(?<![A-Za-z0-9_])gh(?![A-Za-z0-9_-])")
GH_SUBCOMMANDS = {"pr", "api", "alias"}
GH_ACTIONS = {"merge", "review", "comment", "alias"}


class Run:
    searchers_trusted = True  # false when the command may make a search tool's name run something else
    searched = False  # the search exception was applied somewhere
    cwd = ""  # the hook input's cwd: where gh runs when it is at a command position with no directory-changing wrapper
    post_preview = None
    unreadable_reason = ""


def parse_flags(args: list[Word], start: int, short: dict, long: set,
                stop_after: int = 0) -> tuple[list, list[Word]]:
    """Read args[start:] as pflag does: (name, value text, word holding it)
    for each flag, and the positional words (up to stop_after if given)."""
    flags, positional = [], []
    i = start
    while i < len(args):
        Clock.check_time()
        word, arg = args[i], args[i].value
        i += 1
        if arg == "--":
            end = i + stop_after - len(positional) if stop_after else len(args)
            positional.extend(args[i:end])
            break
        if arg == "-" or not arg.startswith("-"):
            positional.append(word)
            if stop_after and len(positional) >= stop_after:
                break
            continue
        if arg.startswith("--"):
            name, eq, value = arg[2:].partition("=")
            if name not in long:
                flags.append((name, None, word))
            elif eq:
                flags.append((name, value, word))
            elif i < len(args):
                flags.append((name, args[i].value, args[i]))
                i += 1
            else:
                flags.append((name, None, None))
            continue
        rest = arg[1:]
        while rest:
            name = short.get(rest[0])
            if name is None:
                rest = rest[1:]
                continue
            # pflag: -X=PUT drops the "=", -fX=GET gives -f the value "X=GET".
            if len(rest) > 2 and rest[1] == "=":
                flags.append((name, rest[2:], word))
            elif len(rest) > 1:
                flags.append((name, rest[1:], word))
            elif i < len(args):
                flags.append((name, args[i].value, args[i]))
                i += 1
            else:
                flags.append((name, None, None))
            break
    return flags, positional


def endpoint_path(value: str) -> str:
    path = URL_PREFIX.sub("", value)
    return re.split(r"[?#]", path, 1)[0].strip("/")


def judge_api(args: list[Word], start: int, injects: bool, alone: bool,
              moved: Callable[[], bool] = lambda: False) -> tuple[int, str]:
    flags, positional = parse_flags(args, start, API_SHORT, API_LONG)
    if len(positional) < 2:
        return (BLOCK, "gh api endpoint may come from an expansion") if injects else (PASS, "")
    endpoint = positional[1]
    path = endpoint_path(endpoint.value)
    # A word starting with an expansion can be a whole flag even when quoted
    # ("$M" with M=-XPUT). A lone such word only loses gh its endpoint, and as an
    # endpoint it is blocked below for anything but GET, so it needs a second one.
    if len(positional) > 2 and any(w.starts_expanded for w in positional[1:]):
        return BLOCK, "gh api argument may be a flag taken from an expansion"
    if any(args[k].flag_expanded for k in range(start, len(args))):
        return BLOCK, "gh api flag built from an expansion"
    if injects:
        # Injected words (e.g. -X PUT) only matter if they can reach the
        # endpoint or the endpoint is one a write could change a PR through.
        end = next(k for k in range(start, len(args)) if args[k] is endpoint)
        if any(args[k].injects for k in range(start, end + 1)):
            return BLOCK, "gh api endpoint may come from an expansion"
        if PR_SEGMENT.search(path) or path == "graphql" or path.endswith("/graphql"):
            return BLOCK, "gh api argument expanded outside quotes"
    methods = [(text, word) for name, text, word in flags if name == "method"]
    fields = [(text, word) for name, text, word in flags if name in ("field", "raw-field")]
    has_input = any(name == "input" for name, _, _ in flags)
    if methods:
        text, word = methods[-1]
        if text is None or word.expands or word.brace:
            return BLOCK, "gh api method not fixed"
        method = text.upper()
    else:
        method = "POST" if fields or has_input else "GET"

    if path == "graphql" or path.endswith("/graphql"):
        if has_input:
            return BLOCK, "gh api graphql --input"
        for text, word in fields:
            if text is not None and text.startswith("query="):
                query = text[len("query="):]
                if word.expands or word.brace or query.startswith("@") or MUTATION.search(query):
                    return BLOCK, "gh api graphql query is a mutation or can't be read"
        return PASS, ""
    if method == "GET":
        return PASS, ""
    if endpoint.expands or endpoint.brace:
        return BLOCK, "gh api write to an endpoint built from an expansion"
    if PR_SEGMENT.search(path):
        if method == "POST" and ALLOWED_ENDPOINT.fullmatch(path):
            if alone:
                if moved():
                    Run.unreadable_reason = "gh may run in another directory (not at a command position, or behind a wrapper that changes it)"
                    return BLOCK, f"content can't be read: {Run.unreadable_reason}"
                try:
                    Run.post_preview = describe_post(path, flags)
                except Unreadable as e:
                    Run.unreadable_reason = str(e)
                    return BLOCK, f"content can't be read: {e}"
                return ASK, ""
            return BLOCK, "allowed POST combined with other commands"
        return BLOCK, f"gh api {method} {endpoint.value}"
    return PASS, ""


class Unreadable(Exception):
    """What an allowed POST sends can't be told from the command."""


def read_file(path: str, word: Word) -> str:
    if word.unsafe:
        raise Unreadable(f"path built from an expansion: {path}")
    if path == "-":
        raise Unreadable("read from standard input")
    if not path or path.startswith("~"):
        raise Unreadable(f"path can't be resolved: {path}")
    if not os.path.isabs(path):
        if not Run.cwd:
            raise Unreadable(f"relative path without the hook input's cwd: {path}")
        path = os.path.join(Run.cwd, path)
    if not os.path.isfile(path):
        raise Unreadable(f"not a regular file: {path}")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise Unreadable(f"can't read {path}: {e.__class__.__name__}") from None


def describe_post(path: str, flags: list) -> str:
    """What the POST to path sends, from its --input JSON or its fields."""
    inputs = [(text, word) for name, text, word in flags if name == "input"]
    fields = [(name, text, word) for name, text, word in flags if name in ("field", "raw-field")]
    if inputs:
        if fields:
            raise Unreadable("--input together with fields")
        text, word = inputs[-1]
        if text is None:
            raise Unreadable("--input without a file")
        try:
            data = json.loads(read_file(text, word))
        except json.JSONDecodeError:
            raise Unreadable(f"{text} is not valid JSON") from None
        if not isinstance(data, dict):
            raise Unreadable(f"{text} is not a JSON object")
    else:
        data = {}
        for name, text, word in fields:
            if text is None or word.unsafe:
                raise Unreadable(f"field built from an expansion: {text}")
            key, eq, value = text.partition("=")
            if not eq:
                raise Unreadable(f"field without a value: {text}")
            if key.startswith("comments"):
                raise Unreadable("inline comments given as fields")
            if name == "field" and value.startswith("@"):
                value = read_file(value[1:], word)
            data[key] = value
    lines = ["送る内容:"]
    if path.endswith("/reviews"):
        event = data.get("event")
        lines.append(f"- 判定(event): {event}" if event else "- 判定(event): event なし")
    body = data.get("body")
    body = "" if body is None else str(body)
    if body:
        head = body[:PREVIEW_CHARS].replace("\n", "⏎")
        more = "…" if len(body) > PREVIEW_CHARS else ""
        lines.append(f"- 本文({len(body)}字): {head}{more}")
    else:
        lines.append("- 本文: 本文なし")
    if path.endswith("/reviews"):
        comments = data.get("comments") or []
        if not isinstance(comments, list) or not all(isinstance(c, dict) for c in comments):
            raise Unreadable("comments is not a list of objects")
        lines.append(f"- インライン: {len(comments)}件")
        for c in comments:
            line, start = c.get("line"), c.get("start_line")
            if line is None:
                place = f"position {c['position']}" if "position" in c else "?"
            elif start is not None:
                place = f"{start}-{line}"
            else:
                place = str(line)
            lines.append(f"  - {c.get('path', '?')}:{place}")
    return "\n".join(lines)


def judge_gh(args: list[Word], start: int, injects: bool, alone: bool, via_xargs: bool,
             inferred: bool = False, moved: Callable[[], bool] = lambda: False) -> tuple[int, str]:
    """Verdict for gh run with args[start:]. injects: one of them may expand
    into extra words; via_xargs: xargs may append more from its input;
    inferred: the command word was only possibly gh (an expansion);
    moved: whether a wrapper before gh changes its working directory (asked only
    when needed: scanning for it at every gh word would be quadratic)."""
    _, positional = parse_flags(args, start, ANY_SHORT, ANY_LONG, stop_after=2)
    undecided = (BLOCK if via_xargs else PASS, "gh subcommand left to xargs input")
    if not positional:
        return undecided
    sub = positional[0]
    if sub.unsafe:
        if not inferred:
            return BLOCK, "gh subcommand built from an expansion"
        # A guessed gh with a guessed subcommand: `$EDITOR $FILE` passes, but a
        # literal action later on (`$G $P merge 1`) or an expansion spelling gh
        # (`${x:-gh} "$@"`) does not. A path such as ~/.config/gh $HOME passes.
        name = args[start - 1]
        if (name.unsafe and GH_TOKEN.search(name.value)) or any(
            args[k].value in GH_ACTIONS for k in range(start, len(args))
        ):
            return BLOCK, "gh and its subcommand both built from expansions"
        return PASS, ""
    if sub.value not in GH_SUBCOMMANDS:
        return PASS, ""
    # Word splitting or braces before the subcommand or action can add one
    # (X='o/r merge'; gh pr --repo $X 1); with no action, any word can.
    if sub.value == "api":
        last = sub
    else:
        last = positional[1] if len(positional) > 1 else None
    for k in range(start, len(args)):
        if args[k].splits or args[k].brace:
            return BLOCK, f"gh {sub.value} subcommand may come from an expansion"
        if args[k] is last:
            break
    # Expansions only matter where they can turn into a write; a read such as
    # `gh pr view $N` (also mentioned in commit messages) is left alone.
    if sub.value == "api":
        if via_xargs:
            return BLOCK, "gh api arguments added by xargs"
        return judge_api(args, start, injects, alone, moved)
    if len(positional) < 2:
        return undecided
    action = positional[1]
    if action.unsafe:
        return BLOCK, f"gh {sub.value} subcommand built from an expansion"
    if sub.value == "alias":
        if action.value in ("set", "import"):
            return BLOCK, f"gh alias {action.value}"
        return PASS, ""
    if action.value in ("review", "comment"):
        return BLOCK, f"gh pr {action.value}"
    if action.value == "ready":
        return (PASS, "") if undoes_ready(args, start, injects or via_xargs) else (ASK, "")
    if action.value == "merge":
        if injects or via_xargs:
            return BLOCK, "gh pr merge argument expanded outside quotes or added by xargs"
        flags, _ = parse_flags(args, start, MERGE_SHORT, MERGE_LONG)
        pins = [(text, word) for name, text, word in flags if name == "match-head-commit"]
        if pins:
            text, word = pins[-1]
            if text is not None and not word.expands and HEX_SHA.fullmatch(text):
                return ASK, ""
        return BLOCK, "gh pr merge without a usable --match-head-commit"
    return PASS, ""


def undoes_ready(args: list[Word], start: int, injects: bool) -> bool:
    """Whether gh pr ready's last --undo is true. Any expansion, glob or brace
    among the arguments leaves it unknown: even quoted, "$U" or "$@" may be a
    later --undo=false."""
    if injects or any(args[k].unsafe for k in range(start, len(args))):
        return False
    flags, _ = parse_flags(args, start, ANY_SHORT, ANY_LONG)
    undos = [word for name, _, word in flags if name == "undo"]
    if not undos:
        return False
    _, eq, value = undos[-1].value.partition("=")
    return not eq or value in TRUE_VALUES


def only_searches(argv: list[Word], name: int) -> bool:
    """Whether the command named at argv[name] is a search that runs nothing:
    grep/egrep/fgrep, rg without --pre, git grep/log/show/diff without global
    -c/--config-env/--exec-path (which can set a pager) or grep -O (pager)."""
    if not Run.searchers_trusted or name >= len(argv):
        return False
    word = argv[name]
    # The name must be the plain word: ./grep may be anything, and "X=1" grep is
    # not an assignment but a command named X=1. PATH=... picks another grep.
    if word.unsafe or word.quoted or "/" in word.value:
        return False
    if any(w.quoted or PATH_ASSIGNMENT.match(w.value) for w in argv[:name]):
        return False
    tool = word.value
    rest = argv[name + 1 :]
    if tool in ("grep", "egrep", "fgrep"):
        return True
    if tool == "rg":
        return not any(w.value == "--pre" or w.value.startswith("--pre=") for w in rest)
    if tool != "git":
        return False
    j = name + 1
    while j < len(argv) and argv[j].value.startswith("-"):
        arg = argv[j].value
        if argv[j].splits or arg.startswith(("-c", "--config-env", "--exec-path")):
            return False
        j += 2 if arg in GIT_VALUE_OPTIONS else 1
    if j >= len(argv) or argv[j].unsafe or argv[j].value not in GIT_SEARCHES:
        return False
    if argv[j].value == "grep":
        for w in argv[j + 1 :]:
            arg = w.value
            if arg == "--":
                break
            if arg.startswith("--open-files-in-pager") or (
                arg.startswith("-") and not arg.startswith("--") and "O" in arg
            ):
                return False
    return True


def judge_command(argv: list[Word], alone: bool) -> tuple[int, str]:
    n = len(argv)
    injects_from = [False] * (n + 1)
    for k in range(n - 1, -1, -1):
        injects_from[k] = injects_from[k + 1] or argv[k].injects
    name = next(
        (k for k, w in enumerate(argv) if not (ASSIGNMENT.match(w.value) or w.value in RESERVED)),
        n,
    )
    positions = command_positions(argv, name)
    runs = set(positions)
    if any(not argv[k].unsafe and argv[k].value in SHADOWERS for k in runs):
        Run.searchers_trusted = False
    if only_searches(argv, name):
        Run.searched = True
        return PASS, ""
    best, xargs_runs = (PASS, ""), set()
    for k, word in enumerate(argv):
        Clock.check_time()
        value = word.value
        path_gh = value.endswith("/gh") and not word.unsafe
        # A /gh path is gh where a command runs (/usr/bin/gh $P $A, xargs env
        # ./gh). Elsewhere it, and an expanded word in the command position or
        # before a gh subcommand (flags skipped), may be gh: ls ~/.config/gh
        # $HOME, X=gh; $X pr merge, env $G -R o/r pr merge.
        literal = value == "gh" or (path_gh and (k in runs or k in xargs_runs))
        inferred = not literal and (
            path_gh
            or (word.unsafe and (k in runs or first_positional_is_subcommand(argv, k + 1)))
        )
        if literal or inferred:
            verdict = judge_gh(
                argv, k + 1, injects_from[k + 1], alone, k in xargs_runs, inferred=inferred,
                moved=lambda k=k: moves_cwd(argv, positions, k),
            )
            if verdict[0] > best[0]:
                best = verdict
            if best[0] == BLOCK:
                return best
        if value.rsplit("/", 1)[-1] in ("xargs", "parallel"):
            xargs_runs.update(command_positions(argv, xargs_command(argv, k)))
    return best


def moves_cwd(argv: list[Word], positions: list[int], end: int) -> bool:
    """Whether gh at argv[end] may run in a directory other than the hook's
    cwd. False only when gh is where a command runs (positions: the command
    position and each one after a wrapper) and no wrapper before it has an
    option that changes the directory (env -C/--chdir, sudo -D/--chdir,
    sudo -i/--login). gh anywhere else (ssh host gh, docker exec -w d c gh,
    nsenter --wd=d gh) counts as moved. Any short option cluster with C or D
    (and i for sudo), or a long option that abbreviates --chdir or --login,
    counts, which can only over-block. One pass over argv up to end."""
    if end not in positions:
        return True
    for i, k in enumerate(positions):
        if k >= end:
            break
        word = argv[k]
        tool = word.value.rsplit("/", 1)[-1]
        if word.unsafe or tool not in WRAPPERS:
            return True
        for w in argv[k + 1 : positions[i + 1]]:
            arg = w.value
            if arg.startswith("--"):
                name = arg[2:].partition("=")[0]
                if arg != "--" and ("chdir".startswith(name) or (tool == "sudo" and "login".startswith(name))):
                    return True
            elif arg.startswith("-") and arg != "-" and ("C" in arg or "D" in arg or (tool == "sudo" and "i" in arg)):
                return True
    return False


def first_positional_is_subcommand(argv: list[Word], start: int) -> bool:
    _, positional = parse_flags(argv, start, ANY_SHORT, ANY_LONG, stop_after=1)
    return bool(positional) and positional[0].value in GH_SUBCOMMANDS


def analyze(src: str, depth: int, seen: set) -> tuple[int, str]:
    """Verdict for src and for every text bash may run from it."""
    Clock.check_time()
    if depth > MAX_DEPTH:
        return BLOCK, "nested too deeply to inspect"
    if src in seen:
        return PASS, ""
    seen.add(src)
    commands, nested = split_commands(src)
    alone = depth == 0 and len(commands) == 1
    best = (PASS, "")
    texts = list(nested)
    for argv in commands:
        verdict = judge_command(argv, alone)
        if verdict[0] > best[0]:
            best = verdict
        if best[0] == BLOCK:
            return best
        texts.extend(env_split_strings(argv))
        for word in argv:
            text = word.value[1:] if word.value.startswith("!") else word.value
            if NEEDS_PARSE.search(text):
                texts.append(text)  # quoted text that trap, -c, -x, env -S... may run
    for text in texts:
        verdict = analyze(text, depth + 1, seen)
        if verdict[0] > best[0]:
            best = verdict
        if best[0] == BLOCK:
            return best
    return best


def argv_check(command: str) -> tuple[int, str]:
    Clock.deadline = time.monotonic() + TIME_LIMIT
    Run.searchers_trusted = not (REDEFINED_SEARCHER.search(command) or "BASH_FUNC" in command)
    Run.searched = False
    Run.post_preview = None
    Run.unreadable_reason = ""
    try:
        verdict = analyze(command, 0, set())
        # An alias/hash/eval... found after a search was exempted voids that
        # exemption too, so run again with the exception off.
        if Run.searched and not Run.searchers_trusted:
            verdict = analyze(command, 0, set())
        return verdict
    except OutOfTime:
        return BLOCK, "argument check ran out of time"


def main() -> int:
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") != "Bash":
            return 0
        command = data.get("tool_input", {}).get("command", "")
        if not command:
            return 0
        reason = find_pr_write_action(command)
        chained = is_chained_allowed_post(command)
        merge = GH_PR_MERGE.search(command)
        post = is_allowed_post(command)
        write = post
        ready = GH_PR_READY.search(command)
        Run.cwd = data.get("cwd") or ""
    except Exception:
        return 0

    if chained and not reason:
        print(CHAINED_GUIDANCE, file=sys.stderr)
        return 2
    if reason:
        print(GUIDANCE.format(reason=reason), file=sys.stderr)
        return 2
    try:
        if not PARSER_LOADED:
            raise RuntimeError("parser not loaded")
        argv_level, argv_reason = argv_check(command)
    except Exception:
        # Fall back to the regex checks alone; without the argument check
        # --undo can't be read, so every gh pr ready asks, and what an
        # allowed POST sends can't be shown, so it is blocked.
        if post:
            print(UNREADABLE_GUIDANCE.format(reason=f"argument check unavailable: {command}"), file=sys.stderr)
            return 2
        argv_level, argv_reason = PASS, ""
        write = write or ready
    if argv_level == BLOCK:
        if Run.unreadable_reason:
            print(UNREADABLE_GUIDANCE.format(reason=f"{Run.unreadable_reason}: {command}"), file=sys.stderr)
        else:
            print(GUIDANCE.format(reason=f"{argv_reason}: {command}"), file=sys.stderr)
        return 2
    if post and Run.post_preview is None:
        # The regex sees an allowed POST the argument check found no content for.
        print(UNREADABLE_GUIDANCE.format(reason=f"content not found: {command}"), file=sys.stderr)
        return 2
    if merge or write or argv_level == ASK:
        message = MERGE_ASK if merge else WRITE_ASK
        reason = message.format(reason=command)
        if Run.post_preview:
            reason += "\n" + Run.post_preview
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "ask",
                        "permissionDecisionReason": reason,
                    }
                },
                ensure_ascii=False,
            )
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
