"""Tests that the git hooks stop a command they could not judge, unless it has no git
in it and the failure is a bug rather than the depth or time limit.

Each case copies a hook into a temporary directory next to a broken
shell_commands.py (or none), so the failure is real but the repository's
files stay untouched.

Run from the repository root:
    python3 -m unittest discover -s claude/hooks/tests -v
"""
import os
import shutil
import tempfile
import unittest

from hook_runner import HOOKS_DIR, bash, run_hook

# (hook, verdict for a git command it could not judge)
HOOKS = [
    ("block-git-push.py", "block"),
    ("block-discard-changes.py", "block"),
    ("ask-branch-checkout.py", "ask"),
    ("ask-worktree-creation.py", "ask"),
]
GIT_COMMANDS = ["git status", "cd repo && git log"]
OTHER_COMMANDS = ["ls", "echo hi"]

RAISING = '''
from shell_commands_real import *  # noqa: F401,F403


def runnable_commands(src, depth=0, seen=None):
    raise RuntimeError("judging failed")
'''


class FailClosedTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def check(self, why, others_pass=True):
        for hook, verdict in HOOKS:
            copy = shutil.copy(os.path.join(HOOKS_DIR, hook), self.dir)
            for command in GIT_COMMANDS:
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
        for hook, verdict in HOOKS:
            with self.subTest(hook=hook):
                self.assertEqual(run_hook(os.path.join(HOOKS_DIR, hook), bash(command, self.dir), self.dir), verdict)

    def test_unencodable_reason_still_asks(self):
        # $'\ud800' decodes to a lone surrogate, which a non-ASCII-escaping print can't write.
        for hook, command in [
            ("block-git-push.py", "git -c a.b=$'\\ud800' push origin feat"),
            ("ask-branch-checkout.py", "git -c a.b=$'\\ud800' switch feat"),
            ("ask-worktree-creation.py", "git -c a.b=$'\\ud800' worktree add ../wt"),
        ]:
            with self.subTest(hook=hook):
                self.assertEqual(run_hook(os.path.join(HOOKS_DIR, hook), bash(command, self.dir), self.dir), "ask")

    def test_missing_shared_module(self):
        self.check("shell_commands.py is missing")


if __name__ == "__main__":
    unittest.main()
