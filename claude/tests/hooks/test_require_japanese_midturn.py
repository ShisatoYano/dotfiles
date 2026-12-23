"""Tests for require-japanese-midturn.py and its wiring in settings.json.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Expected verdicts come from the hook's docstring: after a message with no
hiragana, katakana or kanji, the next PostToolBatch of the same prompt adds
the instruction once, unless a later message with some of them came in that
session; MessageDisplay never prints anything.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from .hook_runner import hook_path, run_hook_process
from .test_hook_wiring import HOOK_PATH, SETTINGS

NAME = "require-japanese-midturn.py"
HOOK = hook_path(NAME, "REQUIRE_JAPANESE_MIDTURN_HOOK")
REPLY_HOOK = hook_path("require-japanese-reply.py", "REQUIRE_JAPANESE_REPLY_HOOK")
SKIP_ENV = "CLAUDE_SKIP_REPLY_LANGUAGE"
ENGLISH = "I'll read the file.\n"

# (why, the deltas of one message, told)
MESSAGES = [
    ("English", [ENGLISH], True),
    ("English in several deltas", ["First.\n", "Second.\n", ""], True),
    ("Japanese", ["ファイルを読みます。"], False),
    ("English and Japanese", ["Read で読みます"], False),
    ("Japanese only in a later delta", ["First.\n", "Second.\n", "読みます。"], False),
    ("Japanese only in the first delta", ["読みます。\n", "Then this.\n", ""], False),
    ("empty", [""], False),
    ("whitespace", [" \n", "\n"], False),
]


class RequireJapaneseMidturnTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = tmp.name
        self.state = os.path.join(self.home, ".local", "state", "claude-code", "japanese-midturn")
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop(SKIP_ENV, None)

    def run_event(self, event, session="s", prompt="p", **fields) -> str:
        data = {"hook_event_name": event, "session_id": session, "prompt_id": prompt, "cwd": "/tmp", **fields}
        r = run_hook_process(HOOK, data, self.home)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return r.stdout

    def display(self, deltas, message="m", **fields):
        for index, delta in enumerate(deltas):
            out = self.run_event("MessageDisplay", message_id=message, index=index, delta=delta,
                                 final=index == len(deltas) - 1, **fields)
            self.assertEqual(out, "", "MessageDisplay output would replace the text on screen")

    def told(self, **fields) -> bool:
        out = self.run_event("PostToolBatch", tool_calls=[], **fields)
        if not out:
            return False
        output = json.loads(out)
        self.assertEqual(set(output), {"hookSpecificOutput"})  # nothing that would stop the loop
        self.assertEqual(output["hookSpecificOutput"]["hookEventName"], "PostToolBatch")
        self.assertIn("日本語で伝え直して", output["hookSpecificOutput"]["additionalContext"])
        return True

    def files(self) -> list[str]:
        return sorted(os.listdir(self.state)) if os.path.isdir(self.state) else []

    def test_messages(self):
        for number, (why, deltas, told) in enumerate(MESSAGES):
            with self.subTest(why):
                session = f"s{number}"
                self.display(deltas, session=session)
                self.assertEqual(self.told(session=session), told)
                self.assertFalse(self.told(session=session), "told a second time")
        self.assertEqual(self.files(), [])

    def test_the_final_call_overtaking_an_earlier_one(self):
        # Claude Code starts a message's next call while the previous one still runs.
        for number, (first, told) in enumerate([("読みます。\n", False), ("First.\n", True)]):
            with self.subTest(first):
                session = f"s{number}"
                data = {"hook_event_name": "MessageDisplay", "session_id": session, "prompt_id": "p",
                        "message_id": "m", "index": 1, "final": True, "delta": "alpha"}
                with subprocess.Popen([sys.executable, HOOK], stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                      env=dict(os.environ, HOME=self.home), text=True) as last:
                    last.stdin.write(json.dumps(data))
                    last.stdin.close()
                    time.sleep(0.5)
                    self.run_event("MessageDisplay", session=session, message_id="m", index=0, delta=first, final=False)
                self.assertEqual(last.returncode, 0)
                self.assertEqual(self.told(session=session), told)
        self.assertEqual(self.files(), [])

    def test_a_message_with_a_lost_delta_is_not_judged(self):
        self.run_event("MessageDisplay", message_id="m", index=1, delta=ENGLISH, final=True)
        self.assertFalse(self.told())
        self.assertEqual(self.files(), [])

    def test_no_message(self):
        self.assertFalse(self.told())

    def test_a_later_japanese_message_drops_the_record(self):
        self.display([ENGLISH], message="m1")
        self.display(["First.\n", "読みます。"], message="m2")
        self.assertFalse(self.told())
        self.assertEqual(self.files(), [])

    def test_an_english_reply_the_stop_hook_had_rewritten(self):
        # No tool follows the reply; the rewrite shares its prompt_id and then uses a tool.
        self.display([ENGLISH], message="reply")
        r = run_hook_process(REPLY_HOOK, {"hook_event_name": "Stop", "last_assistant_message": ENGLISH,
                                          "stop_hook_active": False}, self.home)
        self.assertEqual(json.loads(r.stdout)["decision"], "block")
        self.display(["読みます。"], message="rewrite")
        self.assertFalse(self.told())

    def test_an_unfinished_message_is_not_merged_into_the_next(self):
        self.run_event("MessageDisplay", message_id="cut", index=0, delta="読みます。\n", final=False)
        self.display([ENGLISH], message="next")
        self.assertTrue(self.told())

    def test_record_of_an_earlier_prompt(self):
        self.display([ENGLISH], prompt="p1")
        self.assertFalse(self.told(prompt="p2"))
        self.assertEqual(self.files(), [])

    def test_another_session_keeps_its_record(self):
        self.display([ENGLISH], session="a")
        self.display(["読みます。"], session="b")
        self.assertFalse(self.told(session="b"))
        self.assertTrue(self.told(session="a"))

    def test_subagent(self):
        self.display([ENGLISH], agent_id="a1", agent_type="worker")
        self.assertEqual(self.files(), [])
        self.display([ENGLISH])
        self.assertFalse(self.told(agent_id="a1", agent_type="worker"))
        self.assertTrue(self.told(), "a subagent's batch took the main session's record")

    def test_main_session_started_with_an_agent(self):
        self.display([ENGLISH], agent_type="worker")
        self.assertTrue(self.told(agent_type="worker"))

    def test_skip_env(self):
        for skip, told in [("1", False), ("", True), ("0", True)]:
            with self.subTest(skip=skip), mock.patch.dict(os.environ, {SKIP_ENV: skip}):
                self.display([ENGLISH], session=f"s{skip}")
                self.assertEqual(self.told(session=f"s{skip}"), told)

    def test_broken_input(self):
        message = {"hook_event_name": "MessageDisplay", "session_id": "s", "prompt_id": "p",
                   "message_id": "m", "index": 0, "final": True, "delta": ENGLISH}
        broken = ["{", "[]", '"x"', "{}"]
        broken += [json.dumps({**message, **change}) for change in [
            {"session_id": None}, {"session_id": ""}, {"prompt_id": 1}, {"delta": ["x"]},
            {"final": "true"}, {"message_id": None}, {"index": None}, {"index": -1}, {"hook_event_name": "Stop"},
        ]]
        broken += [json.dumps({k: v for k, v in message.items() if k != key})
                   for key in ["session_id", "prompt_id", "message_id", "index", "delta", "final"]]
        env = dict(os.environ, HOME=self.home)
        for stdin in broken:
            with self.subTest(stdin=stdin):
                r = subprocess.run([sys.executable, HOOK], input=stdin, capture_output=True, text=True, env=env, timeout=30)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertEqual(self.files(), [])

    def test_broken_state(self):
        self.display([ENGLISH])
        with open(os.path.join(self.state, "s.pending.json"), "w") as f:
            f.write("{")
        self.assertFalse(self.told())
        self.assertEqual(self.files(), [])

    def test_old_state_is_removed(self):
        self.display([ENGLISH], session="old")
        path = os.path.join(self.state, "old.pending.json")
        long_ago = time.time() - 2 * 24 * 60 * 60
        os.utime(path, (long_ago, long_ago))
        self.display(["読みます。"], session="new")
        self.assertEqual(self.files(), [])

    def test_wiring(self):
        with open(SETTINGS, encoding="utf-8") as f:
            hooks = json.load(f)["hooks"]
        wired = [
            (event, g.get("matcher", "*")) for event, groups in hooks.items() for g in groups for h in g.get("hooks", [])
            if NAME in HOOK_PATH.findall(h.get("command", ""))
        ]
        # Neither event takes a matcher.
        self.assertEqual(sorted(wired), [("MessageDisplay", "*"), ("PostToolBatch", "*")])
