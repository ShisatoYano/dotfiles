#!/usr/bin/env python3
"""MessageDisplay and PostToolBatch hook that has the main session say again in
Japanese what it wrote with no Japanese in it before a tool call.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Root cause this guards against: the text the main session writes before a tool
call came out in English, though CLAUDE.md's 「ルール」 says conversations and
reports are in Japanese. require-japanese-reply.py, a Stop hook, sees only the
reply that ends a turn, and require-japanese-question.py only AskUserQuestion.

MessageDisplay records a message with no hiragana, katakana or kanji in it,
judged over all of its deltas; the next PostToolBatch of the same prompt adds
the instruction to Claude's context, once. The text is already on screen and
the tools have run, so nothing is blocked. A message no tool batch follows is
left to require-japanese-reply.py, and its record is ignored in a later prompt.
So is one whose tool call the user turned down with Esc at the permission
dialog: that interrupts the turn with no PostToolBatch. A failed call, and one
a hook, a deny rule or -p's missing permission refused, still ends in one.
Subagents (input with agent_id) are outside, and so is everything when the
environment variable CLAUDE_SKIP_REPLY_LANGUAGE is "1", as in
require-japanese-reply.py.

Why PostToolBatch and not PreToolUse: in an interactive session (Claude Code
2.1.357) a message's final MessageDisplay mostly arrived a few ms after
PreToolUse had started, and about 80 ms or more before PostToolBatch. The order
is measured, not promised; a record that comes too late waits for the next
batch.

The MessageDisplay calls of one message can overlap (in an interactive session
a call started 1-31 ms after the previous one, and the final one was seen
ahead of it), so none of them can build on what an earlier one saved: each delta's result goes to
a file of its own, and the final call waits up to PART_WAIT_SECONDS for all the earlier ones. A message
with one of them still missing is not judged.

MessageDisplay must print nothing: its stdout can replace the text on screen.
Any unexpected input or error passes silently (exit 0).
"""
import json
import os
import re
import sys
import time

SKIP_ENV = "CLAUDE_SKIP_REPLY_LANGUAGE"
JAPANESE = re.compile(r"[\u3040-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uff66-\uff9f]")
STATE_DIR = os.path.expanduser("~/.local/state/claude-code/japanese-midturn")
RETENTION_SECONDS = 24 * 60 * 60
# Under MessageDisplay's 10-second timeout; one call of this hook took 36-88 ms.
PART_WAIT_SECONDS = 2.0

REASON = (
    "このツール実行より前に書いた本文に、日本語がありませんでした。CLAUDE.md の「ルール」では、会話と報告は日本語です。"
    "ツールは止めていません。その本文の内容を日本語で伝え直してから、作業を続けてください"
    "(コード・コマンド・固有名はそのままで構いません)。"
)


def state_path(*names: str) -> str:
    return os.path.join(STATE_DIR, ".".join(re.sub(r"[^A-Za-z0-9_-]", "_", n) for n in names) + ".json")


def load(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            value = json.load(f)
    except (OSError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def save(path: str, value: dict) -> None:
    os.makedirs(STATE_DIR, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(value, f)
    os.replace(tmp, path)


def remove(path: str) -> bool:
    try:
        os.remove(path)
    except OSError:
        return False
    return True


def prune_old_state() -> None:
    """Records no batch took, and deltas of messages cut off before their end."""
    try:
        names = os.listdir(STATE_DIR)
    except OSError:
        return
    cutoff = time.time() - RETENTION_SECONDS
    for name in names:
        path = os.path.join(STATE_DIR, name)
        try:
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
        except OSError:
            pass


def take_parts(paths: list[str]) -> list[dict] | None:
    """Wait for every path, then read and remove them; None when one never came."""
    deadline = time.monotonic() + PART_WAIT_SECONDS
    while not all(map(os.path.exists, paths)) and time.monotonic() < deadline:
        time.sleep(0.01)
    parts = [load(p) for p in paths]
    for p in paths:
        remove(p)
    return parts if all(parts) else None


def record(data: dict, session: str, prompt: str) -> None:
    """Save what one delta holds; on the final one, judge the message over all of them."""
    message, index, delta, final = data["message_id"], data["index"], data["delta"], data["final"]
    if not (isinstance(message, str) and type(index) is int and index >= 0
            and isinstance(delta, str) and isinstance(final, bool)):
        return
    part = {"japanese": bool(JAPANESE.search(delta)), "text": bool(delta.strip())}
    if not final:
        save(state_path(session, message, str(index)), part)
        return
    earlier = take_parts([state_path(session, message, str(i)) for i in range(index)])
    if earlier is not None:
        parts = [*earlier, part]
        if any(p.get("text") for p in parts) and not any(p.get("japanese") for p in parts):
            save(state_path(session, "pending"), {"prompt_id": prompt})
    prune_old_state()


def instruct(session: str, prompt: str) -> None:
    pending = state_path(session, "pending")
    found = load(pending)
    # Removing first claims the record, so it is told once; one of another prompt is only dropped.
    if remove(pending) and found.get("prompt_id") == prompt:
        output = {"hookEventName": "PostToolBatch", "additionalContext": REASON}
        print(json.dumps({"hookSpecificOutput": output}, ensure_ascii=True))


def main() -> int:
    try:
        data = json.load(sys.stdin)
        if "agent_id" in data or os.environ.get(SKIP_ENV) == "1":
            return 0
        session, prompt = data["session_id"], data["prompt_id"]
        if not isinstance(session, str) or not isinstance(prompt, str) or not session or not prompt:
            return 0
        if data["hook_event_name"] == "MessageDisplay":
            record(data, session, prompt)
        elif data["hook_event_name"] == "PostToolBatch":
            instruct(session, prompt)
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
