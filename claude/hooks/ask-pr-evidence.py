#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that blocks `gh pr create` when the body
shows neither a figure nor a stated reason for having none, the PR is not a
draft, or the body claims a behavior is unchanged without stating what was
compared. Claude fixes the command and runs it again, without the user. The
file keeps its "ask-" name, which settings.json wires; it still asks when it
can't judge a command.

Principles: 原則1「完了と判断できる十分な証拠を出す」, 原則5「失敗はルールではなく仕組みで防ぐ」

Root cause this guards against: PRs went out with only prose about the effect
of a change, because the figure was never planned, so nothing at PR time
reminded anyone it was missing. The pull-request skill decides the evidence
before the plan is agreed; this hook catches the PR that still lacks it.

A body passes when it has an image (`![...](...)` or `<img`) or the marker
`<!-- no-figure: <reason> -->`. The body is the --body/-b value or the
--body-file/-F file, read relative to the cwd after any plain `cd`. For
--body-file - (a heredoc) the whole command text stands in for the body.
`gh pr new` is `gh pr create`. A PR created any other way (gh api, the web
UI) is not seen. --web and --fill add no evidence, so without a body that
passes they are blocked, as is a body built from $(...) or a body file that
does not exist yet when the command starts.
A creation that is not a draft (--draft or -d, --draft=false) is blocked even
with evidence, since a ready PR can request reviews (CODEOWNERS) at once; gh
pr ready asks the user later. A
heredoc is read as commands only when a shell gets it, so one given to python
or cat is data.

A body that claims a behavior is unchanged (as before, same as main,
unchanged, 従来どおり, main と同じ, ... as COMPARISON lists them) is blocked unless it
also has the marker `<!-- compared: <what was compared> -->`, which states
that the claim rests on a table of verdicts run on both sides, such as the
output of ~/dotfiles/claude/scripts/compare_hooks.py. Bodies are read as
above; this check comes after the two above, so it blocks only a draft
with evidence.

Exit 2 blocks the tool call and feeds stderr back to the model (Claude Code
PreToolUse hook contract). An unexpected error prints permissionDecision "ask"
on stdout, which prompts even in auto mode, when the command mentions
`pr create` or `pr new`, and passes otherwise, so a bug in this script can't
break every Bash call.
"""
import json
import os
import re
import sys

EVIDENCE = re.compile(r"!\[[^\]]*\]\([^)\s]+|<img\b|<!--\s*no-figure:\s*(?!-->)\S", re.IGNORECASE)

COMPARISON = re.compile(
    r"\bas before\b|\bsame as (?:main|before)\b|\bunchanged\b|(?:従来|これまで|今まで)(?:どおり|通り)|"
    r"(?:main|以前|今)\s*と同じ|変わらない|変わりません",
    re.IGNORECASE,
)
COMPARED = re.compile(r"<!--\s*compared:\s*(?!-->)\S", re.IGNORECASE)

GUIDANCE = (
    "PR本文に、変更の効果を示す図(画像)も、図を載せない理由の宣言も見つからないため、このPR作成を止めました。 (matched: {reason})\n"
    "合意した「載せる証拠」の画像を本文に入れて(手順は `pull-request` スキルの「作成」)、実行し直してください。"
    "図が要らない変更なら、本文に `<!-- no-figure: <理由> -->` を書いてください。"
    "本文は --body に直接書くか、先に Write で作ったファイルを変数を使わないパスで --body-file に渡してください"
    "($(...)・--fill・--web の本文や、同じコマンドで作るファイルは読めません)。"
)

UNPARSED_GUIDANCE = "Hookがこのコマンドを解析できなかったため、PR作成として承認を求めます。 (error: {error})"

READY_GUIDANCE = (
    "ドラフトでないPRは、作った時点でレビュー依頼(CODEOWNERSなど)が届きうるため、作成を止めました。 (matched: {reason})\n"
    "`--draft` を付けて実行し直してください。レビューを頼む時点で `gh pr ready` を実行すると、そこでユーザーの承認を求めます。"
)

COMPARISON_GUIDANCE = (
    "PR本文に既存の挙動との比較の主張がありますが、比べたものの宣言が無いため、このPR作成を止めました。 (matched: {reason})\n"
    "変更前と後を比べた結果から本文を書いて `<!-- compared: <比べたもの> -->` を足すか(手順は `pull-request` スキルの「作成」)、"
    "比べていないなら主張を消して、実行し直してください。"
)

# strconv.ParseBool, which pflag uses for a boolean's value.
TRUE = {"1", "t", "T", "true", "TRUE", "True"}


def ask(reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": reason,
                }
            },
            ensure_ascii=True,
        )
    )


def flag_values(tokens: list[str], short: str, long: str) -> list[str]:
    values = []
    for i, tok in enumerate(tokens):
        if tok in (short, long) and i + 1 < len(tokens):
            values.append(tokens[i + 1])
        elif tok.startswith(long + "="):
            values.append(tok.split("=", 1)[1])
        elif tok.startswith(short) and len(tok) > 2 and not tok.startswith("--"):
            values.append(tok[2:])
    return values


def body_texts(command: str, tokens: list[str], cwd: str) -> list[str]:
    texts = flag_values(tokens, "-b", "--body")
    for path in flag_values(tokens, "-F", "--body-file"):
        if path in ("-", "/dev/stdin"):
            texts.append(command)  # the heredoc is not among the words
            continue
        path = os.path.join(cwd, os.path.expanduser(path))
        if not os.path.isfile(path):
            continue  # a FIFO or device would block the hook; it counts as a body without evidence
        try:
            with open(path, encoding="utf-8") as f:
                texts.append(f.read())
        except (OSError, UnicodeDecodeError):
            pass  # an unreadable body counts as one without evidence
    return texts


def has_evidence(command: str, tokens: list[str], cwd: str) -> bool:
    return any(EVIDENCE.search(t) for t in body_texts(command, tokens, cwd))


def is_draft(tokens: list[str]) -> bool:
    draft = False
    for tok in tokens[: tokens.index("--") if "--" in tokens else None]:
        name, eq, value = tok.partition("=")
        if name in ("--draft", "-d"):
            draft = value in TRUE if eq else True
    return draft


def is_pr_create(tokens: list[str]) -> bool:
    if tokens[:1] != ["gh"] or "--help" in tokens or "-h" in tokens:
        return False
    words = tokens[1:]
    found = [words[i] for i in shell_commands.gh_positionals(words)[:2]]
    return found in (["pr", "create"], ["pr", "new"])


def creates_ready(command: str) -> str | None:
    """The first `gh pr create` bash may run from command that is not a draft."""
    for tokens in shell_commands.runnable_commands(command):
        if is_pr_create(tokens) and not is_draft(tokens):
            return " ".join(tokens)
    return None


def creates_without_evidence(command: str, cwd: str) -> str | None:
    """The first `gh pr create` bash may run from command whose body has no evidence."""
    for tokens in shell_commands.runnable_commands(command):
        # Follow plain `cd <dir>` so a relative body file resolves like the shell would.
        if len(tokens) == 2 and tokens[0] == "cd":
            cwd = os.path.join(cwd, os.path.expanduser(tokens[1]))
        elif is_pr_create(tokens) and not has_evidence(command, tokens, cwd):
            return " ".join(tokens)
    return None


def compares_without_table(command: str, cwd: str) -> str | None:
    """The first comparison claim in a `gh pr create` body that has no `compared` marker."""
    for tokens in shell_commands.runnable_commands(command):
        if len(tokens) == 2 and tokens[0] == "cd":
            cwd = os.path.join(cwd, os.path.expanduser(tokens[1]))
        elif is_pr_create(tokens):
            text = "\n".join(body_texts(command, tokens, cwd))
            claim = COMPARISON.search(text)
            if claim and not COMPARED.search(text):
                return claim.group()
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
        # Imported here so that a missing or broken module asks below instead of passing.
        import shell_commands
        cwd = data.get("cwd") or os.getcwd()
        reason = creates_without_evidence(command, cwd)
        ready = None if reason else creates_ready(command)
        claim = None if reason or ready else compares_without_table(command, cwd)
        if reason:
            message = GUIDANCE.format(reason=reason)
        elif ready:
            message = READY_GUIDANCE.format(reason=ready)
        elif claim:
            message = COMPARISON_GUIDANCE.format(reason=claim)
        else:
            return 0
        print(message, file=sys.stderr)
        return 2
    except Exception as e:
        if re.search(r"\bpr\b.*\b(?:create|new)\b", command, re.S):
            ask(UNPARSED_GUIDANCE.format(error=type(e).__name__))
    return 0


if __name__ == "__main__":
    sys.exit(main())
