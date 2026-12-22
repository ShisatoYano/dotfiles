"""Tests for require-japanese-question.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Expected verdicts come from the hook's docstring: a question with no hiragana,
katakana or kanji in its text and options together is blocked, unless
CLAUDE_SKIP_REPLY_LANGUAGE is "1".

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import unittest
from unittest import mock

from .hook_runner import hook_path, run_hook, run_hook_process

HOOK = hook_path("require-japanese-question.py", "REQUIRE_JAPANESE_QUESTION_HOOK")
SKIP_ENV = "CLAUDE_SKIP_REPLY_LANGUAGE"


def question(text, *options):
    return {"question": text, "header": "h", "multiSelect": False,
            "options": [{"label": label, "description": description} for label, description in options]}


ENGLISH = question("Which one?", ("Notion", "Use Notion"), ("None", "No tracking"))
JAPANESE = question("どれにしますか?", ("Notion", "Notion で管理する"), ("GitHub Issues", "Issue で管理する"))

# (why, tool_input, verdict)
CASES = [
    ("English only", {"questions": [ENGLISH]}, "block"),
    ("English with no options", {"questions": [{"question": "Proceed?"}]}, "block"),
    ("one English question among Japanese ones", {"questions": [JAPANESE, ENGLISH]}, "block"),
    ("Japanese", {"questions": [JAPANESE]}, "pass"),
    ("labels that are only proper nouns", {"questions": [question("出どころは?", ("Notion", ""), ("GitHub", ""))]}, "pass"),
    ("Japanese only in a description", {"questions": [question("Notion?", ("Yes", "使う"))]}, "pass"),
    ("no questions", {}, "pass"),
    ("questions not a list", {"questions": "Which one?"}, "pass"),
    ("a question not an object", {"questions": ["Which one?"]}, "pass"),
    ("a question with no text", {"questions": [{"options": None}]}, "pass"),
]


class RequireJapaneseQuestionTest(unittest.TestCase):
    def setUp(self):
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(SKIP_ENV, None)

    def test_verdicts(self):
        for why, tool_input, verdict in CASES:
            with self.subTest(why):
                payload = {"tool_name": "AskUserQuestion", "tool_input": tool_input}
                self.assertEqual(run_hook(HOOK, payload), verdict)

    def test_message_asks_for_japanese(self):
        r = run_hook_process(HOOK, {"tool_name": "AskUserQuestion", "tool_input": {"questions": [ENGLISH]}})
        self.assertIn("日本語で聞き直して", r.stderr)

    def test_skip_env(self):
        payload = {"tool_name": "AskUserQuestion", "tool_input": {"questions": [ENGLISH]}}
        for value, verdict in [("1", "pass"), ("0", "block")]:
            with self.subTest(value=value):
                os.environ[SKIP_ENV] = value
                self.assertEqual(run_hook(HOOK, payload), verdict)
