#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that asks the user before `gh pr create`
runs with a body that shows neither a figure nor a stated reason for having
none.

Root cause this guards against: PRs went out with only prose about the effect
of a change, because the figure was never planned, so nothing at PR time
reminded anyone it was missing. task-workflow decides the evidence when the
plan is approved; this hook catches the PR that still lacks it.

A body passes when it has an image (`![...](...)` or `<img`) or the marker
`<!-- no-figure: <reason> -->`. The body is looked for in the whole command
text (--body, a heredoc fed to --body-file -) and in a --body-file/-F file,
read relative to the hook's cwd. A PR created any other way (gh api, the web
UI, --web, --fill) is not seen or asks.

Emits permissionDecision "ask" on stdout (Claude Code PreToolUse hook
contract), so the prompt appears even in auto mode. An unexpected error asks
when the command mentions `pr create`, and passes otherwise, so a bug in this
script can't break every Bash call.
"""
import json
import os
import re
import sys

EVIDENCE = re.compile(r"!\[[^\]]*\]\([^)\s]+|<img\b|<!--\s*no-figure:\s*(?!-->)\S", re.IGNORECASE)

GUIDANCE = (
    "PR本文に、変更の効果を示す図(画像)も、図を載せない理由の宣言も見つかりません。 (matched: {reason})\n"
    "承認した「PRに載せる証拠」の画像を本文に入れてください(手順は ~/.claude/skills/task-workflow/references/pr-submission.md の3)。"
    "図が要らない変更なら、本文に `<!-- no-figure: <理由> -->` を書いてください。"
)

UNPARSED_GUIDANCE = "Hookがこのコマンドを解析できなかったため、PR作成として承認を求めます。 (error: {error})"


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


def pr_creates(command: str) -> list[list[str]]:
    """The `gh pr create` commands bash may run from command, as word lists."""
    found = []
    for tokens in shell_commands.runnable_commands(command):
        if not tokens or os.path.basename(tokens[0]) != "gh":
            continue
        positional = [t for t in tokens[1:] if not t.startswith("-")]
        if positional[:2] == ["pr", "create"]:
            found.append(tokens)
    return found


def body_files(tokens: list[str]) -> list[str]:
    files = []
    for i, tok in enumerate(tokens):
        if tok in ("--body-file", "-F") and i + 1 < len(tokens):
            files.append(tokens[i + 1])
        elif tok.startswith("--body-file="):
            files.append(tok.split("=", 1)[1])
    return [f for f in files if f != "-"]


def has_evidence(command: str, tokens: list[str], cwd: str) -> bool:
    texts = [command]
    for path in body_files(tokens):
        try:
            with open(os.path.join(cwd, os.path.expanduser(path)), encoding="utf-8") as f:
                texts.append(f.read())
        except (OSError, UnicodeDecodeError):
            pass  # an unreadable body counts as one without evidence
    return any(EVIDENCE.search(t) for t in texts)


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
        for tokens in pr_creates(command):
            if not has_evidence(command, tokens, cwd):
                ask(GUIDANCE.format(reason=" ".join(tokens)))
                return 0
    except Exception as e:
        if re.search(r"\bpr\s+create\b", command):
            ask(UNPARSED_GUIDANCE.format(error=type(e).__name__))
    return 0


if __name__ == "__main__":
    sys.exit(main())
