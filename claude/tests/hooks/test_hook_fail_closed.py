"""Tests that the hooks stop a command they could not judge, unless it has none
of the commands they judge in it and the failure is a bug rather than the depth
or time limit. ask-mcp-writes.py, which sees MCP tools only, asks on any error.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Each case copies a hook into a temporary directory next to a broken
shell_commands.py (or none), so the failure is real but the repository's
files stay untouched.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from .hook_runner import HOOKS_DIR, bash, run_hook

GIT_COMMANDS = ["git status", "cd repo && git log"]
# Reads as well as writes: a hook that could not judge can't tell them apart.
IRREVERSIBLE_COMMANDS = GIT_COMMANDS + [
    "gh issue close 1", "gh pr view 1", "gh api -X DELETE repos/o/r", "rm -rf /tmp/claude-1000/s/x",
]
# (hook, verdict for a command it could not judge, commands it judges)
HOOKS = [
    ("block-git-push.py", "block", GIT_COMMANDS),
    ("block-discard-changes.py", "block", GIT_COMMANDS),
    ("ask-irreversible-commands.py", "ask", IRREVERSIBLE_COMMANDS),
    ("block-worker-write-outside.py", "block", ["cp a b", "git log > out", "rm a", "find . -delete"]),
]
OTHER_COMMANDS = ["ls", "echo hi"]

RAISING = '''
from shell_commands_real import *  # noqa: F401,F403


def runnable_commands(src, depth=0, seen=None):
    raise RuntimeError("judging failed")


def runnable_words(src, depth=0, seen=None, feeds=False, redirects=None, assigned=None):
    raise RuntimeError("judging failed")
'''


class FailClosedTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def check(self, why, others_pass=True):
        for hook, verdict, commands in HOOKS:
            copy = shutil.copy(os.path.join(HOOKS_DIR, hook), self.dir)
            for command in commands:
                with self.subTest(why, hook=hook, command=command):
                    self.assertEqual(run_hook(copy, bash(command, self.dir), self.dir), verdict)
            for command in OTHER_COMMANDS:
                with self.subTest(why, hook=hook, command=command):
                    expected = "pass" if others_pass else verdict
                    self.assertEqual(run_hook(copy, bash(command, self.dir), self.dir), expected)

    def test_judging_error(self):
        shutil.copy(os.path.join(HOOKS_DIR, "shell_commands.py"), os.path.join(self.dir, "shell_commands_real.py"))
        with open(os.path.join(self.dir, "shell_commands.py"), "w") as f:
            f.write(RAISING)
        self.check("the judging raises")

    def test_time_limit(self):
        with open(os.path.join(HOOKS_DIR, "shell_commands.py")) as f:
            src = f.read()
        self.assertIn("TIME_LIMIT = 2.0", src)
        with open(os.path.join(self.dir, "shell_commands.py"), "w") as f:
            f.write(src.replace("TIME_LIMIT = 2.0", "TIME_LIMIT = -1.0"))
        self.check("time runs out", others_pass=False)

    def test_too_deep_without_git_spelled_out(self):
        # gi''t runs git, but past the depth limit the hook can't know what the rest runs.
        command = "gi''t push --force origin feat; echo " + "$(echo " * 10 + "x" + ")" * 10
        for hook, verdict, _ in HOOKS:
            with self.subTest(hook=hook):
                self.assertEqual(run_hook(os.path.join(HOOKS_DIR, hook), bash(command, self.dir), self.dir), verdict)

    def test_unencodable_reason_still_asks(self):
        # $'\ud800' decodes to a lone surrogate, which a non-ASCII-escaping print can't write.
        for hook, command in [
            ("block-git-push.py", "cd . && git -c a.b=$'\\ud800' push origin feat"),
        ]:
            with self.subTest(hook=hook):
                self.assertEqual(run_hook(os.path.join(HOOKS_DIR, hook), bash(command, self.dir), self.dir), "ask")

    def test_missing_shared_module(self):
        self.check("shell_commands.py is missing")

    def test_mcp_hook_asks_when_judging_fails(self):
        hook = os.path.join(HOOKS_DIR, "ask-mcp-writes.py")
        for why, stdin in [
            ("the tool name is not a string", json.dumps({"tool_name": ["mcp__claude_ai_Gmail__send_message"]})),
            ("the tool name has no tool part", json.dumps({"tool_name": "mcp__claude_ai_Gmail"})),
            ("the input is not JSON", "{"),
        ]:
            with self.subTest(why):
                r = subprocess.run([sys.executable, hook], input=stdin, capture_output=True, text=True, timeout=30)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual(json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"], "ask")
