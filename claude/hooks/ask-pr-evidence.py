#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that asks the user before `gh pr create`
runs with a body that shows neither a figure nor a stated reason for having
none, creates a PR that is not a draft, or claims a behavior is unchanged
without stating what was compared.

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
passes they ask, as does a body built from $(...).
A quoted heredoc given to python, python3 or node is read as data only when
the command has no pipe, no output redirection other than stderr's (2>...), no
$(...), `...`, ${...}, <(...) or >(...) and no coproc anywhere outside quoted
heredoc bodies (an unquoted heredoc's body counts); otherwise it is read as shell text, which may ask although no PR is
created (python3 - <<'EOF' | tee log). Read as data, a `gh pr create` that the
script itself hands to a shell is not seen.

A PR is a draft when gh reads --draft/-d as true, the way pflag does: the
last one wins, --draft=<bool> and -d=<bool> set the value, -d may lead a group
of short flags (-df), and a flag that takes a value takes the next word even
when it starts with "-" (--title -d is not a draft). A creation that is not a
draft asks even with evidence, since a ready PR can request reviews (CODEOWNERS)
at once.

A body that claims a behavior is unchanged (as before, same as main,
unchanged, 従来どおり, main と同じ, ... as COMPARISON lists them) asks unless it
also has the marker `<!-- compared: <what was compared> -->`, which states
that the claim rests on a table of verdicts run on both sides, such as the
output of ~/dotfiles/claude/scripts/compare_hooks.py. Bodies are read as
above; this check comes after the two above, so it asks only for a draft
with evidence.

A lone, literal draft `gh pr create` with evidence, with no word starting with
-R, --repo, -w or --web (one inside a group of short flags, -dw, is not seen),
from a session branch (--head, else the current one) is allowed without a
prompt.

Emits permissionDecision "ask" on stdout (Claude Code PreToolUse hook
contract), so the prompt appears even in auto mode. An unexpected error asks
when the command mentions `pr create` or `pr new`, and passes otherwise, so a bug in this
script can't break every Bash call.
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
    "PR本文に、変更の効果を示す図(画像)も、図を載せない理由の宣言も見つかりません。 (matched: {reason})\n"
    "合意した「載せる証拠」の画像を本文に入れてください(手順は `pull-request` スキルの「作成」)。"
    "図が要らない変更なら、本文に `<!-- no-figure: <理由> -->` を書いてください。"
)

UNPARSED_GUIDANCE = "Hookがこのコマンドを解析できなかったため、PR作成として承認を求めます。 (error: {error})"

READY_GUIDANCE = (
    "ドラフトでないPRの作成は、作った時点でレビュー依頼(CODEOWNERSなど)が届きうるため、ユーザーの承認が必要です。 (matched: {reason})\n"
    "このセッションで作ったブランチから証拠付きで作るなら、`--draft` を付けると確認なしで作成でき、レビューを頼む時点で `gh pr ready` の承認を求めます。"
)

COMPARISON_GUIDANCE = (
    "PR本文に既存の挙動との比較の主張がありますが、比べたものの宣言が見つかりません。 (matched: {reason})\n"
    "本文に `<!-- compared: <比べたもの> -->` を書いてください(手順は `pull-request` スキルの「作成」)。"
)

ALLOW_REASON = "このセッションで作ったブランチからの、証拠付きのドラフトPR作成のため、確認なしで実行します(ターンの終わりに報告されます)。"

# gh pr create's flags that take a value; every other flag is a boolean.
VALUE_SHORT = set("aBbFHlmprRTt")
VALUE_LONG = {"assignee", "base", "body", "body-file", "head", "label", "milestone",
              "project", "recover", "repo", "reviewer", "template", "title"}
# strconv.ParseBool, which pflag uses for a boolean's value.
TRUE = {"1", "t", "T", "true", "TRUE", "True"}
# Their quoted heredoc is a script in their own language, where a backquote is not a substitution.
SCRIPT_READERS = frozenset({"python", "python3", "node"})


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
    words = iter(tokens[1:])
    for tok in words:
        if tok == "--":
            break
        if tok.startswith("--"):
            name, eq, value = tok[2:].partition("=")
            if name == "draft":
                draft = value in TRUE if eq else True
            elif name in VALUE_LONG and not eq:
                next(words, None)
        elif tok.startswith("-") and tok != "-":
            rest = tok[1:]
            while rest:
                if rest[0] == "d":
                    if rest[1:2] == "=":
                        draft = rest[2:] in TRUE
                        break
                    draft, rest = True, rest[1:]
                elif rest[0] in VALUE_SHORT:
                    if len(rest) == 1:
                        next(words, None)
                    break
                else:
                    rest = rest[1:]
    return draft


def commands_in(command: str) -> list[list[str]]:
    return shell_commands.runnable_commands(command, data_receivers=SCRIPT_READERS)


def creates_ready(command: str) -> str | None:
    """The first `gh pr create` bash may run from command that is not a draft."""
    for tokens in commands_in(command):
        if shell_commands.is_pr_create(tokens) and not is_draft(tokens):
            return " ".join(tokens)
    return None


def creates_without_evidence(command: str, cwd: str) -> str | None:
    """The first `gh pr create` bash may run from command whose body has no evidence."""
    for tokens in commands_in(command):
        # Follow plain `cd <dir>` so a relative body file resolves like the shell would.
        if len(tokens) == 2 and tokens[0] == "cd":
            cwd = os.path.join(cwd, os.path.expanduser(tokens[1]))
        elif shell_commands.is_pr_create(tokens) and not has_evidence(command, tokens, cwd):
            return " ".join(tokens)
    return None


def compares_without_table(command: str, cwd: str) -> str | None:
    """The first comparison claim in a `gh pr create` body that has no `compared` marker."""
    for tokens in commands_in(command):
        if len(tokens) == 2 and tokens[0] == "cd":
            cwd = os.path.join(cwd, os.path.expanduser(tokens[1]))
        elif shell_commands.is_pr_create(tokens):
            text = "\n".join(body_texts(command, tokens, cwd))
            claim = COMPARISON.search(text)
            if claim and not COMPARED.search(text):
                return claim.group()
    return None


def safe_pr_create(command: str, cwd: str, session: str | None) -> bool:
    import git_ops_state as state

    commands = state.plain_segments(command)
    root = state.repo_root(cwd)
    if not commands or not root:
        return False
    mine = state.session_branches(session, root)
    current = state.git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    for tokens in commands:
        if tokens[0] != "gh" or not shell_commands.is_pr_create(tokens) or not has_evidence(command, tokens, cwd):
            return False
        if any(t.startswith(("-R", "--repo", "-w", "--web")) for t in tokens):
            return False
        heads = flag_values(tokens, "-H", "--head") or [current]
        if any(not h or h not in mine for h in heads):
            return False
    return True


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
        shell_commands.start_clock()
        cwd = data.get("cwd") or os.getcwd()
        reason = creates_without_evidence(command, cwd)
        ready = None if reason else creates_ready(command)
        claim = None if reason or ready else compares_without_table(command, cwd)
        if reason:
            ask(GUIDANCE.format(reason=reason))
        elif ready:
            ask(READY_GUIDANCE.format(reason=ready))
        elif claim:
            ask(COMPARISON_GUIDANCE.format(reason=claim))
        elif safe_pr_create(command, cwd, data.get("session_id")):
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": ALLOW_REASON}}))
    except Exception as e:
        if re.search(r"\bpr\b.*\b(?:create|new)\b", command, re.S):
            ask(UNPARSED_GUIDANCE.format(error=type(e).__name__))
    return 0


if __name__ == "__main__":
    sys.exit(main())
