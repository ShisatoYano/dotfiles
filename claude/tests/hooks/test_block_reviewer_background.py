"""Tests for block-reviewer-background.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Expected verdicts come from the hook's docstring: only the reviewer is
blocked, when run_in_background is true or timeout is not a number of at
least 600000; the worker waits with Monitor and the main session (no
agent_type) is told when the command ends.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import unittest

from .hook_runner import hook_path, run_hook_process

HOOK = hook_path("block-reviewer-background.py", "BLOCK_REVIEWER_BACKGROUND_HOOK")

MISSING = object()


# (timeout, long enough)
TIMEOUTS = [(MISSING, False), (120000, False), (599999, False), (600000, True), (600000.0, True),
            ("600000", False), (True, False), (None, False)]


def payload(agent_type, background, timeout) -> dict:
    tool_input = {"command": "python3 -m unittest discover -s claude/tests"}
    if background is not MISSING:
        tool_input["run_in_background"] = background
    if timeout is not MISSING:
        tool_input["timeout"] = timeout
    data = {"tool_name": "Bash", "tool_input": tool_input, "session_id": "s", "cwd": "/tmp"}
    if agent_type is not MISSING:
        data["agent_id"] = "a1"
        data["agent_type"] = agent_type
    return data


class BlockReviewerBackgroundTest(unittest.TestCase):
    def test_verdicts(self):
        for agent_type in ["reviewer", "worker", MISSING]:
            for background in [True, False, MISSING]:
                for timeout, long_enough in TIMEOUTS:
                    blocked = agent_type == "reviewer" and (background is True or not long_enough)
                    with self.subTest(agent_type=agent_type, background=background, timeout=timeout):
                        r = run_hook_process(HOOK, payload(agent_type, background, timeout))
                        self.assertEqual(r.returncode, 2 if blocked else 0, r.stderr)
                        self.assertEqual(r.stdout, "")
                        if blocked:
                            self.assertIn("timeout に 600000 を付けて前景で流し直して", r.stderr)
                        else:
                            self.assertEqual(r.stderr, "")
