#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that keeps the reviewer agent's commands in
the foreground.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Root cause this guards against: a reviewer started its tests with
run_in_background and returned while they were still running. The reviewer
has no Monitor tool, so it could not wait for the result, and its report
never came back. A foreground command is moved to the background as well
when it outlives its timeout (seen with the 120000 ms default), so a
reviewer's command has to ask for the longest one. The worker waits for
background work with Monitor, and the main session is told when it ends, so
only the reviewer is stopped.

Blocked: agent_type is "reviewer" and either tool_input.run_in_background is
true, or tool_input.timeout is not a number of at least 600000 (the Bash
tool's maximum; a missing timeout, a string or a boolean is blocked). A
missing run_in_background counts as false, and a call with no agent_type
(the main session) passes.

Exit 2 blocks the tool call and feeds stderr back to the model (Claude Code
PreToolUse hook contract). Any unexpected error passes (exit 0): a reviewer
left waiting can be resumed, while a bug that blocked every Bash call could
not be worked around.
"""
import json
import sys

REVIEWER = "reviewer"
MAX_TIMEOUT_MS = 600000

BLOCK_GUIDANCE = (
    "レビュー役は Monitor を持たず、裏で流した結果を待てないため、run_in_background は使えません。"
    "前景のコマンドも timeout(省略時 120000 ミリ秒)を過ぎると裏に回ります。\n"
    "run_in_background を外し、timeout に 600000 を付けて前景で流し直してください。"
)


def long_enough(timeout) -> bool:
    return isinstance(timeout, (int, float)) and timeout >= MAX_TIMEOUT_MS


def main() -> int:
    try:
        data = json.load(sys.stdin)
        tool_input = data.get("tool_input") or {}
        if data.get("agent_type") == REVIEWER and (
            tool_input.get("run_in_background") is True or not long_enough(tool_input.get("timeout"))
        ):
            print(BLOCK_GUIDANCE, file=sys.stderr)
            return 2
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
