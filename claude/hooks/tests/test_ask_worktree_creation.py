"""Tests for ask-worktree-creation.py.

Expected verdicts come from the hook's docstring and guides/write-approval.md,
not from its code. HOME points at a temporary directory so the recorded
worktree paths stay out of the real ~/.local/state.

Run from the repository root:
    python3 -m unittest discover -s claude/hooks/tests -v
"""
import json
import os
import tempfile
import unittest

from hook_runner import bash, hook_path, run_hook

HOOK = hook_path("ask-worktree-creation.py", "ASK_WORKTREE_CREATION_HOOK")

# Commands that create a worktree. (why, command)
ASKED = [
    ("worktree add", "git worktree add ../wt"),
    ("worktree add with a new branch", "git worktree add -b topic ../wt"),
    ("worktree add through git -C", "git -C repo worktree add ../wt"),
    ("worktree add after cd", "cd repo && git worktree add ../wt"),
    ("git -c takes a value before worktree", "git -c core.x=1 worktree add ../wt"),
    ("a global flag without a value before worktree", "git --no-pager worktree add ../wt"),
    ("worktree add after env", "env git worktree add ../wt"),
    ("worktree add in a subshell", "(git worktree add ../wt)"),
    ("worktree add after a substitution whose heredoc has a lone (", 'git commit -m "$(cat <<\'EOF\'\nfix (wip\nEOF\n)" && git worktree add ../wt'),
    ("worktree add in a heredoc piped to bash with --rcfile's value", "cat <<'EOF' | bash --rcfile /dev/null\ngit worktree add ../wt\nEOF"),
    ("worktree add in a heredoc fish reads", "fish <<'EOF'\ngit worktree add ../wt\nEOF"),
    ("worktree add in a heredoc busybox sh reads", "busybox sh <<'EOF'\ngit worktree add ../wt\nEOF"),
]

# Commands that do not create one. (why, command)
PASSED = [
    ("worktree list", "git worktree list"),
    ("the words after echo, not git", "echo worktree add ../x"),
    ("worktree remove", "git worktree remove ../wt"),
    ("worktree add only inside a commit message", "git commit -m 'git worktree add ../wt'"),
    ("worktree add after ; inside a commit message", "git commit -m 'wip; git worktree add ../wt'"),
]


class AskWorktreeCreationTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def test_worktree_creation_asks(self):
        for why, command in ASKED:
            with self.subTest(why):
                self.assertEqual(run_hook(HOOK, bash(command, self.home), self.home), "ask")

    def test_enter_worktree_tool_is_allowed(self):
        payload = {"tool_name": "EnterWorktree", "tool_input": {}}
        self.assertEqual(run_hook(HOOK, payload, self.home), "allow")

    def test_other_commands_pass(self):
        for why, command in PASSED:
            with self.subTest(why):
                self.assertEqual(run_hook(HOOK, bash(command, self.home), self.home), "pass")

    def test_added_paths_are_recorded_for_the_cleanup_reminder(self):
        repo = os.path.join(self.home, "repo")
        for command, cwd in [
            ("git worktree add ../wt1", repo),
            ("cd repo && git worktree add ../wt2", self.home),
            ("git worktree add -b topic ../wt3", repo),
            # A path through a subdirectory, so dropping -C lands somewhere else.
            ("git -C repo/sub worktree add ../wt4", self.home),
            ("git worktree add ../wt5 && git worktree add ../wt6", repo),
            # After --, a path that starts with - is still the path.
            ("git worktree add -- -wt7", self.home),
            ("env git worktree add ../wt8", repo),
        ]:
            payload = dict(bash(command, cwd), session_id="s1")
            self.assertEqual(run_hook(HOOK, payload, self.home), "ask")
        state = os.path.join(self.home, ".local", "state", "claude-code", "worktrees", "s1.json")
        with open(state) as f:
            expected = [os.path.join(self.home, f"wt{i}") for i in (1, 2, 3)] + [os.path.join(repo, "wt4")]
            expected += [os.path.join(self.home, f"wt{i}") for i in (5, 6)] + [os.path.join(self.home, "-wt7")]
            expected.append(os.path.join(self.home, "wt8"))
            self.assertEqual(json.load(f), expected)


if __name__ == "__main__":
    unittest.main()
