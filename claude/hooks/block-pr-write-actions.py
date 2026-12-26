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
last --undo is true (back to draft, which can be undone) passes.
A POST must run alone so that the file it sends exists, unchanged, when the
user approves it. Its ask shows what it sends, in the reason and in the call's
description (updatedInput; an approval screen on a phone shows only the command
and the description): the review's event, the length and first 200 characters
of the body, and the inline comments' path:line, read
from the --input JSON or the -f/-F fields (-F key=@file from the file; relative
paths from the hook input's cwd). When that can't be read (no such or not a
regular file, broken JSON, an expansion in a path or field, stdin, --input with
fields, inline comments given as fields) the POST is blocked.
Every other write through gh api to a pull request or issue (API merge,
dismiss, edit, close, ...) and every GraphQL mutation (resolve thread, ...)
is blocked and stays with the user; this hook makes that boundary a hard
system-level guarantee instead of relying solely on Skill prose. The other gh
writes are not judged here: ask-irreversible-commands.py asks before the gh
commands that are not reads, except the writes it lists as undoable, and
ask-pr-evidence.py judges gh pr create.
ask-irreversible-commands.py leaves the allowed POSTs (shell_commands.is_pr_post)
to this hook, so the only prompt for one is the ask that shows what it sends.

gh is judged where bash runs it (shell_commands.parse), so text that only
mentions these commands passes. Rare shapes pass too: gh or its subcommand
named by a variable, gh aliases, and gh behind ssh or an unknown wrapper.

Exit 2 blocks the tool call and feeds stderr back to the model (Claude Code
PreToolUse hook contract). An unexpected error blocks when the command
contains "gh" (others pass, so a bug in this script can't break every Bash
call).
"""
import json
import os
import re
import sys

GUIDANCE = (
    "PRの状態を変更する操作(gh pr merge/review/comment、およびgh api経由の同等操作)は禁止されています。 "
    "(matched: {reason})\n"
    "レビュー送信・返信は gh api -X POST の reviews / comments/<id>/replies / issues/<n>/comments のみ、ユーザー承認つきで許可されています。"
    "マージは gh pr merge <n> --repo <owner/repo> <方式> --match-head-commit <マージ可否チェック時のhead> の形でのみ、ユーザー承認つきで許可されています。"
    "--match-head-commit の値は変数ではなく16進の値をそのまま書いてください。最後に指定した値で判定され、フラグがあっても値が変数だと「without --match-head-commit」の理由で止まります。"
    "それ以外の操作は、判断材料を提示してユーザー自身に行ってもらってください。"
)

CHAINED_GUIDANCE = (
    "許可されたPR書き込み(gh api -X POST の reviews / replies / issues comments)が他のコマンドとつながっています。 "
    "承認の時点で送るファイルを確かめられるよう、単独のコマンドだけを許可しています。"
    "本文ファイルはWriteツールで作成し、gh api -X POST ... の1コマンドだけを単独で実行し直してください。"
)

UNPARSED_GUIDANCE = (
    "Hookがこのコマンドを解析できなかったため、gh を実行しうるコマンドとして止めました。 (error: {error})\n"
    "コマンドを短く分けて実行し直してください。それでも止まる場合は、対象と理由をユーザーに伝え、"
    "`!<コマンド>` をユーザー自身に実行してもらってください。"
)

UNREADABLE_GUIDANCE = (
    "送る中身を読み取れないため、このPOSTを止めました。 ({error})\n"
    "本文はWriteツールでファイルに書き、--input <JSONファイル> か -F body=@<ファイル> で渡して、単独で実行し直してください。"
    "インラインコメントは --input のJSONの comments に入れてください。パスは展開や ~ を使わずに書いてください。"
)

MERGE_ASK = "PRのマージにはユーザーの承認が必要です。マージ可否チェックの結果を確認してから承認してください。 (matched: {reason})"
WRITE_ASK = "PRへの書き込み(レビュー送信・返信・コメント投稿・ドラフトの解除)にはユーザーの承認が必要です。送る内容を確認してから承認してください。 (matched: {reason})"

HEX_SHA = re.compile(r"[0-9a-f]{7,40}")
# Values strconv.ParseBool reads as true, which pflag uses for --undo=<value>.
TRUE_VALUES = {"1", "t", "T", "true", "TRUE", "True"}
PR_SEGMENT = re.compile(r"(?:^|/)(?:pulls|issues)(?:/|$)")

PASS, ASK, BLOCK = 0, 1, 2


class Unreadable(ValueError):
    """What a POST sends can't be told from the command."""


def read_file(path: str, word, cwd: str) -> str:
    """The text of a file that gh, run in cwd, will send."""
    if word.unsafe or path == "-" or path.startswith("~"):
        raise Unreadable(f"ファイルのパスが展開か標準入力: {path}")
    if not os.path.isabs(path):
        if not cwd:
            raise Unreadable(f"cwd が無いので相対パスを読めない: {path}")
        path = os.path.join(cwd, path)
    if not os.path.isfile(path):
        raise Unreadable(f"ファイルが無いか、通常ファイルでない: {path}")
    with open(path, encoding="utf-8") as f:
        return f.read()


def describe_post(path: str, args: list, cwd: str) -> str:
    """What the allowed POST to path sends, from its --input JSON or its fields."""
    _, _, fields, inputs = shell_commands.gh_api_words(args)
    if inputs:
        if fields:
            raise Unreadable("--input とフィールドの併用")
        data = json.loads(read_file(*inputs[-1], cwd))
    else:
        data = {}
        for typed, text, word in fields:
            key, _, value = text.partition("=")
            if word.unsafe:
                raise Unreadable(f"フィールドに展開がある: {text}")
            if key.startswith("comments"):
                raise Unreadable("インラインコメントをフィールドで指定")
            data[key] = read_file(value[1:], word, cwd) if typed and value.startswith("@") else value
    review = path.endswith("/reviews")
    body = str(data.get("body") or "")
    head = body[:200].replace("\n", "⏎") + ("…" if len(body) > 200 else "")
    lines = ["送る内容:"]
    if review:
        lines.append(f"判定(event): {data.get('event') or 'なし(保留の下書き)'}")
    lines.append(f"本文({len(body)}字): {head}" if body else "本文: なし")
    if review:
        comments = data.get("comments") or []
        lines.append(f"インライン: {len(comments)}件")
        lines += [f"  {c.get('path')}:{c.get('line') or 'position %s' % c.get('position')}" for c in comments]
    return "\n".join(lines)


def judge_api(args: list, alone: bool, cwd: str) -> tuple[int, str]:
    path, method, endpoint = shell_commands.gh_api(args)
    if method == "GET":
        return PASS, ""
    if method == "MUTATION":
        return BLOCK, "gh api graphql query is a mutation or can't be read"
    if endpoint.expands:
        return BLOCK, "gh api write to an endpoint built from an expansion"
    if not PR_SEGMENT.search(path):
        return PASS, ""
    if shell_commands.is_pr_post(path, method):
        if not alone:
            return BLOCK, "chained"
        try:
            return ASK, describe_post(path, args, cwd)
        except Unreadable:
            raise
        except (OSError, ValueError, TypeError, AttributeError) as e:
            raise Unreadable(f"{type(e).__name__}: {e}") from None
    return BLOCK, f"gh api {method} {path}"


def undoes_ready(args: list) -> bool:
    """Whether gh pr ready's last --undo is true. An expansion among the
    arguments leaves it unknown: even quoted, "$U" may be --undo=false."""
    if any(word.unsafe for word in args):
        return False
    undos = [word.value for word in args if word.value == "--undo" or word.value.startswith("--undo=")]
    return bool(undos) and (undos[-1] == "--undo" or undos[-1].partition("=")[2] in TRUE_VALUES)


def pinned(args: list) -> bool:
    """Whether the last --match-head-commit is a literal hex sha."""
    pin = None
    for k, word in enumerate(args):
        flag, eq, value = word.value.partition("=")
        if flag != "--match-head-commit":
            continue
        if not eq:
            word = args[k + 1] if k + 1 < len(args) else word
            value = word.value
        pin = not word.expands and bool(HEX_SHA.fullmatch(value))
    return bool(pin)


def judge_gh(argv: list, alone: bool, cwd: str) -> tuple[int, str]:
    args = argv[1:]
    at = shell_commands.gh_positionals([w.value for w in args])
    if not at:
        return PASS, ""
    if args[at[0]].value == "api":
        return judge_api(args[at[0] + 1 :], alone, cwd)
    if args[at[0]].value != "pr" or len(at) < 2:
        return PASS, ""
    action = args[at[1]].value
    if action in ("review", "comment"):
        return BLOCK, f"gh pr {action}"
    if action == "ready":
        return (PASS, "") if undoes_ready(args) else (ASK, "")
    if action == "merge":
        return (ASK, "merge") if pinned(args) else (BLOCK, "gh pr merge without --match-head-commit")
    return PASS, ""


def judge(command: str, cwd: str) -> tuple[int, str]:
    commands = shell_commands.parse(command)[0]
    # A command behind wrappers is listed once per wrapper, each ending at the same word.
    alone = len({id(argv[-1]) for argv in commands}) == 1
    best = (PASS, "")
    for argv in commands:
        if shell_commands.plain_name(argv[0]) == "gh":
            verdict = judge_gh(argv, alone, cwd)
            if verdict[0] > best[0]:
                best = verdict
    return best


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
        level, reason = judge(command, data.get("cwd") or "")
    except Exception as e:
        if type(e).__name__ == "Unreadable":
            print(UNREADABLE_GUIDANCE.format(error=e), file=sys.stderr)
            return 2
        # A bug must not stop every Bash call, only ones that may run gh.
        if "gh" not in command:
            return 0
        print(UNPARSED_GUIDANCE.format(error=type(e).__name__), file=sys.stderr)
        return 2
    if level == BLOCK:
        message = CHAINED_GUIDANCE if reason == "chained" else GUIDANCE.format(reason=f"{reason}: {command}")
        print(message, file=sys.stderr)
        return 2
    if level == ASK:
        message = (MERGE_ASK if reason == "merge" else WRITE_ASK).format(reason=command)
        output = {"hookEventName": "PreToolUse", "permissionDecision": "ask"}
        if reason not in ("", "merge"):
            message += "\n" + reason
            # updatedInput replaces the whole tool_input.
            output["updatedInput"] = {**data["tool_input"], "description": reason}
        output["permissionDecisionReason"] = message
        print(json.dumps({"hookSpecificOutput": output}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
