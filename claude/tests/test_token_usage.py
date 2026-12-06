"""Tests for claude/scripts/token_usage.py against a fake ~/.claude/projects tree.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import datetime as dt
import importlib.util
import json
import os
import tempfile
import unittest

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, "scripts", "token_usage.py")
spec = importlib.util.spec_from_file_location("token_usage", SCRIPT)
assert spec and spec.loader
token_usage = importlib.util.module_from_spec(spec)
spec.loader.exec_module(token_usage)

NOW = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")


def assistant(msg_id, model="claude-opus-5-5", cache_read=0, output=0, content=()):
    return {"type": "assistant", "timestamp": NOW, "message": {
        "id": msg_id, "model": model, "content": list(content),
        "usage": {"input_tokens": 0, "cache_read_input_tokens": cache_read, "output_tokens": output,
                  "cache_creation": {"ephemeral_5m_input_tokens": 0, "ephemeral_1h_input_tokens": 0}}}}


def user(text):
    return {"type": "user", "message": {"role": "user", "content": text}}


def skill_call(name):
    return {"type": "tool_use", "name": "Skill", "input": {"skill": name}}


class TokenUsageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = os.path.join(self.tmp.name, "-home-u-repo")
        os.makedirs(os.path.join(self.proj, "s1", "subagents"))

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, rel, rows):
        with open(os.path.join(self.proj, rel), "w") as f:
            f.writelines(json.dumps(r) + "\n" for r in rows)

    def test_counts_a_split_response_once_and_weights_by_model(self):
        # One response is logged once per content block; counting each row would multiply the total.
        self.write("s1.jsonl", [assistant("m1", cache_read=1000), assistant("m1", cache_read=1000)])
        self.write("s1/subagents/agent-a.jsonl", [assistant("m2", model="claude-haiku-5-5", output=100)])
        json.dump({"agentType": "general-purpose", "description": "PRのレビュー"},
                  open(os.path.join(self.proj, "s1", "subagents", "agent-a.meta.json"), "w"))
        r = token_usage.collect(self.tmp.name, 1)
        self.assertEqual(r.by["スレッド"]["main"]["calls"], 1)
        self.assertAlmostEqual(r.by["スレッド"]["main"]["cost"], 0.1 * 1000)
        self.assertAlmostEqual(r.by["サブエージェント(用途)"]["レビュー・反証"]["cost"], 0.2 * 5 * 100)

    def test_a_builtin_command_keeps_the_current_skill(self):
        # /context or /compact mid-task would otherwise take every later turn away from the running skill.
        os.makedirs(os.path.join(self.tmp.name, "skills", "pr-watch"))
        self.write("s1.jsonl", [
            user("<command-name>/pr-watch</command-name>"),
            assistant("m1", output=1),
            user("<command-name>/context</command-name>"),
            assistant("m2", output=1),
        ])
        skills = token_usage.collect(self.tmp.name, 1, os.path.join(self.tmp.name, "skills")).by["スキル(メインのみ)"]
        self.assertEqual(dict((k, v["calls"]) for k, v in skills.items()), {"/pr-watch": 2})

    def test_attributes_turns_to_the_last_skill_until_clear(self):
        # The Skill call sits in a later row of a split response, so it must be read from duplicate rows too.
        # Turns after /clear belong to no skill, otherwise one skill absorbs every later task.
        self.write("s1.jsonl", [
            assistant("m1", output=1),
            assistant("m1", output=1, content=[skill_call("task-workflow")]),
            assistant("m2", output=1),
            user("<command-name>/clear</command-name>"),
            assistant("m3", output=1),
        ])
        skills = token_usage.collect(self.tmp.name, 1).by["スキル(メインのみ)"]
        # m1 itself is counted before its Skill call is seen; only m2 runs under the skill.
        self.assertEqual(skills["task-workflow"]["calls"], 1)
        self.assertEqual(skills["(なし)"]["calls"], 2)


if __name__ == "__main__":
    unittest.main()
