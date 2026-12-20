#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that blocks the reviewer agent from
running a command in the background.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Root cause this guards against: a reviewer started its tests with
run_in_background and returned while they were still running. The reviewer
has no Monitor tool, so it could not wait for the result, and its report
never came back. The worker waits for background work with Monitor, and the
main session is told when it ends, so only the reviewer is stopped.

Blocked: agent_type is "reviewer" and tool_input.run_in_background is true.
A missing run_in_background counts as false, and a call with no agent_type
(the main session) passes.

Exit 2 blocks the tool call and feeds stderr back to the model (Claude Code
PreToolUse hook contract). Any unexpected error passes (exit 0): a reviewer
left waiting can be resumed, while a bug that blocked every Bash call could
not be worked around.
"""
import json
import sys

REVIEWER = "reviewer"

BLOCK_GUIDANCE = (
    "レビュー役は Monitor を持たず、裏で流した結果を待てないため、run_in_background は使えません。\n"
    "前景で、timeout を長めに取って(最大 600000 ミリ秒)流してください。"
)


def main() -> int:
    try:
        data = json.load(sys.stdin)
        tool_input = data.get("tool_input") or {}
        if data.get("agent_type") == REVIEWER and tool_input.get("run_in_background") is True:
            print(BLOCK_GUIDANCE, file=sys.stderr)
            return 2
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
