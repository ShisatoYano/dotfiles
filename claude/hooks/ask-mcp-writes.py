#!/usr/bin/env python3
"""PreToolUse hook (matcher: mcp__.*) that asks the user before every MCP
tool that is not a read.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Root cause this guards against: settings.json listed the MCP writes to ask
about (Notion, Slack, Gmail sending), so the writes of every other server
(Google Drive trash_file and share_file, Calendar events, Sheets, a server
added later) and the unlisted ones of those three (Gmail trash_message)
went through without a prompt. CLAUDE.md's 「人間をボトルネックにさせない」 asks
the user before writes others see or that can't be taken back, so the list
is turned around: only reads pass, and a new tool asks until it is known.

A tool is mcp__<server>__<name>. It passes when the first word of <name>
(split at - and _), after the words of the server's name (notion-, slack_)
and the namespaces calendar, db and memory, is a read verb: get, list,
search, read, fetch, query, view, download, describe, find, export or guide.

Two kinds of writes pass as well, since they start private to the user and
can be edited or deleted again: publishing and editing an artifact
(claude-artifacts publish_version, publish_files, edit_version) and creating
and editing a Claude Doc (Claude_Docs create, batch, update). Deleting either
asks. claude-in-chrome is left to the extension's own site permissions.

Printing permissionDecision "ask" on stdout prompts the user even in auto
mode (Claude Code PreToolUse hook contract). Any unexpected error asks, since
only MCP tools reach this hook.
"""
import json
import re
import sys

ASK_GUIDANCE = (
    "外部サービスへの書き込みになりうるMCPツールのため、ユーザーの承認が必要です。 (matched: {tool})\n"
    "送る内容と宛先を確認してから承認してください。"
)

UNPARSED_GUIDANCE = "Hookがこのツール呼び出しを解析できなかったため、書き込みになりうるとして承認を求めます。 (error: {error})"

READ_VERBS = {"get", "list", "search", "read", "fetch", "query", "view", "download",
              "describe", "find", "export", "guide"}
# Words between the server's name and the verb (notion-calendar-list-events, db_get).
NAMESPACES = {"calendar", "db", "memory"}
PRIVATE_WRITES = {
    "mcp__claude-artifacts__publish_version",
    "mcp__claude-artifacts__publish_files",
    "mcp__claude-artifacts__edit_version",
    "mcp__claude_ai_Claude_Docs__create",
    "mcp__claude_ai_Claude_Docs__batch",
    "mcp__claude_ai_Claude_Docs__update",
}
LEFT_TO_OTHERS = {"claude-in-chrome"}
WORDS = re.compile(r"[-_]")


def is_read(tool: str) -> bool:
    _, server, name = tool.split("__", 2)
    if server in LEFT_TO_OTHERS:
        return True
    skip = {w.lower() for w in WORDS.split(server)} | NAMESPACES
    words = [w.lower() for w in WORDS.split(name)]
    while words and words[0] in skip:
        words.pop(0)
    return bool(words) and words[0] in READ_VERBS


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


def main() -> int:
    try:
        tool = json.load(sys.stdin).get("tool_name", "")
        if not tool.startswith("mcp__"):
            return 0
        if tool in PRIVATE_WRITES or is_read(tool):
            return 0
        ask(ASK_GUIDANCE.format(tool=tool))
    except Exception as e:
        ask(UNPARSED_GUIDANCE.format(error=type(e).__name__))
    return 0


if __name__ == "__main__":
    sys.exit(main())
