#!/usr/bin/env python3
"""PreToolUse hook (matcher: AskUserQuestion) that sends a question with no
Japanese in it back to be asked in Japanese.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Root cause this guards against: the main session asked the user a question in
English, though CLAUDE.md's 「ルール」 says conversations are in Japanese.
require-japanese-reply.py, a Stop hook, sees only the reply that ends a turn,
not what AskUserQuestion shows.

Blocked: one of tool_input's questions has no hiragana, katakana or kanji in
its question and its options' labels and descriptions taken together. They are
judged together so that a label that is only a proper noun ("Notion") passes;
so an English question with a Japanese option passes too. headers are not
read, and text written before the tool call is outside this hook. Input of any
other shape passes, and so does everything when the environment variable
CLAUDE_SKIP_REPLY_LANGUAGE is "1", as in require-japanese-reply.py.

Exit 2 blocks the tool call and feeds stderr back to the model (Claude Code
PreToolUse hook contract). Any unexpected error passes (exit 0).
"""
import json
import os
import re
import sys

SKIP_ENV = "CLAUDE_SKIP_REPLY_LANGUAGE"
JAPANESE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]")

REASON = (
    "日本語の無い質問があります。CLAUDE.md の「ルール」により、AskUserQuestion の質問と選択肢は日本語で書きます。"
    "日本語で聞き直してください(コード・コマンド・固有名はそのままで構いません)。"
)


def texts(question: dict) -> list[str]:
    options = question.get("options")
    values = [question.get("question")]
    for option in options if isinstance(options, list) else []:
        if isinstance(option, dict):
            values += [option.get("label"), option.get("description")]
    return [v for v in values if isinstance(v, str) and v.strip()]


def main() -> int:
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") != "AskUserQuestion" or os.environ.get(SKIP_ENV) == "1":
            return 0
        for question in data["tool_input"]["questions"]:
            found = texts(question) if isinstance(question, dict) else []
            if found and not JAPANESE.search(" ".join(found)):
                print(REASON, file=sys.stderr)
                return 2
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
