"""Tests that claude/hooks and the hooks in claude/settings.json match: every
script there is called from settings.json, and every script settings.json
calls exists.

Run from the repository root:
    python3 -m unittest discover -s claude/hooks/tests -v
"""
import json
import os
import re
import unittest

from hook_runner import HOOKS_DIR

SETTINGS = os.environ.get("CLAUDE_SETTINGS_UNDER_TEST") or os.path.join(HOOKS_DIR, os.pardir, "settings.json")

# settings.json names hooks by their ~/dotfiles path, so a repo-relative pattern would match nothing.
HOOK_PATH = re.compile(r"~/dotfiles/claude/hooks/([^\s\"']+)")


def called_scripts(settings_path: str) -> set[str]:
    with open(settings_path, encoding="utf-8") as f:
        hooks = json.load(f).get("hooks", {})
    names = set()
    for groups in hooks.values():
        for group in groups:
            for hook in group.get("hooks", []):
                names.update(HOOK_PATH.findall(hook.get("command", "")))
    return names


# Modules the hooks import; settings.json never runs them itself.
SHARED_MODULES = {"shell_commands.py", "git_ops_state.py"}


def hook_scripts() -> set[str]:
    return {
        name
        for name in os.listdir(HOOKS_DIR)
        if os.path.isfile(os.path.join(HOOKS_DIR, name)) and name.endswith((".py", ".sh"))
    } - SHARED_MODULES


class HookWiringTest(unittest.TestCase):
    def test_every_hook_script_is_called(self):
        self.assertEqual(hook_scripts() - called_scripts(SETTINGS), set())

    def test_every_called_script_exists(self):
        self.assertEqual(called_scripts(SETTINGS) - hook_scripts(), set())


if __name__ == "__main__":
    unittest.main()
