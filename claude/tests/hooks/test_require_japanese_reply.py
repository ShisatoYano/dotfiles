"""Tests for require-japanese-reply.py and its wiring in settings.json.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Expected verdicts come from the hook's docstring: a non-empty reply with no
hiragana, katakana or kanji is sent back, unless stop_hook_active is true
or CLAUDE_SKIP_REPLY_LANGUAGE is "1".

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import unittest
from unittest import mock

from .hook_runner import HOOKS_DIR, hook_path, run_hook_process
from .test_hook_wiring import HOOK_PATH, SETTINGS

NAME = "require-japanese-reply.py"
HOOK = hook_path(NAME, "REQUIRE_JAPANESE_REPLY_HOOK")

SKIP_ENV = "CLAUDE_SKIP_REPLY_LANGUAGE"
AI_COMMIT_MSG = os.path.join(HOOKS_DIR, os.pardir, os.pardir, "scripts", "ai-commit-msg.sh")

MISSING = object()

# (why, last_assistant_message, sent back)
CASES = [
    ("hiragana", "テストが通りました。", False),
    ("kanji only", "完了", False),
    ("half-width katakana", "ﾃｽﾄ OK", False),
    ("Japanese after English", "Done. 全件通りました", False),
    ("English", "All tests passed.", True),
    ("code only", "```\nok\n```", True),
    ("empty", "", False),
    ("whitespace", " \n", False),
    ("missing", MISSING, False),
    ("not a string", ["All tests passed."], False),
]


def payload(message, active) -> dict:
    data = {"hook_event_name": "Stop", "session_id": "s", "cwd": "/tmp"}
    if active is not MISSING:
        data["stop_hook_active"] = active
    if message is not MISSING:
        data["last_assistant_message"] = message
    return data


def run(message, active, skip=MISSING):
    """Run the hook with SKIP_ENV set to skip, or unset when skip is MISSING."""
    with mock.patch.dict(os.environ):
        os.environ.pop(SKIP_ENV, None)
        if skip is not MISSING:
            os.environ[SKIP_ENV] = skip
        return run_hook_process(HOOK, payload(message, active))


class RequireJapaneseReplyTest(unittest.TestCase):
    def test_verdicts(self):
        for why, message, sent_back in CASES:
            for active in [False, MISSING, True]:
                with self.subTest(why, stop_hook_active=active):
                    r = run(message, active)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    if sent_back and active is not True:
                        out = json.loads(r.stdout)
                        self.assertEqual(out["decision"], "block")
                        self.assertIn("日本語で書き直して", out["reason"])
                    else:
                        self.assertEqual(r.stdout, "")

    def test_skip_env(self):
        for skip, skipped in [("1", True), (MISSING, False), ("", False), ("0", False), ("true", False)]:
            with self.subTest(skip=skip):
                r = run("All tests passed.", False, skip)
                self.assertEqual(r.returncode, 0, r.stderr)
                if skipped:
                    self.assertEqual(r.stdout, "")
                else:
                    self.assertEqual(json.loads(r.stdout)["decision"], "block")

    def test_ai_commit_msg_sets_skip_env(self):
        with open(AI_COMMIT_MSG, encoding="utf-8") as f:
            self.assertIn(f"| {SKIP_ENV}=1 claude -p", f.read())

    def test_wired_to_stop_only(self):
        with open(SETTINGS, encoding="utf-8") as f:
            hooks = json.load(f)["hooks"]
        wired = {
            event for event, groups in hooks.items() for g in groups for h in g.get("hooks", [])
            if NAME in HOOK_PATH.findall(h.get("command", ""))
        }
        self.assertEqual(wired, {"Stop"})
