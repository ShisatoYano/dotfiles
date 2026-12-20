#!/usr/bin/env python3
"""Stop hook that sends the main session back to rewrite its last reply in
Japanese when the reply has no Japanese in it.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Root cause this guards against: after reading a subagent's report or a
hook's output in English, the main session kept replying in English, though
CLAUDE.md's 「ルール」 says conversations and reports are in Japanese.

Blocked: last_assistant_message is a non-empty string with no hiragana,
katakana or kanji in it. An empty or missing message passes, since there is
no reply to judge. When stop_hook_active is true (the reply already comes
from a Stop hook's block) it passes, so the turn can't loop. It also passes
when the environment variable CLAUDE_SKIP_REPLY_LANGUAGE is "1", which
~/dotfiles/scripts/ai-commit-msg.sh sets for its `claude -p` that has to
answer in English; any other value is checked as usual. Only Stop is wired;
SubagentStop is outside what was agreed for this hook.

Printing decision "block" with a reason on stdout keeps Claude going with
the reason as its next instruction (Claude Code Stop hook contract). Any
unexpected error passes (exit 0).
"""
import json
import os
import re
import sys

SKIP_ENV = "CLAUDE_SKIP_REPLY_LANGUAGE"
JAPANESE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]")

REASON = (
    "最後の返答に日本語がありません。CLAUDE.md の「ルール」により、会話と報告は日本語で書きます。"
    "同じ内容を日本語で書き直してください(コード・コマンド・固有名はそのままで構いません)。"
)


def main() -> int:
    try:
        data = json.load(sys.stdin)
        if data.get("stop_hook_active") is True or os.environ.get(SKIP_ENV) == "1":
            return 0
        message = data.get("last_assistant_message")
        if not isinstance(message, str) or not message.strip() or JAPANESE.search(message):
            return 0
        print(json.dumps({"decision": "block", "reason": REASON}, ensure_ascii=True))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
