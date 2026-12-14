"""Tests that claude/hooks and the hooks in claude/settings.json match: every
script there is called from settings.json, every script settings.json calls
exists, each PreToolUse hook runs for the tools it judges, no timeout is short
enough to let a command through one of them, and hooks are not turned off.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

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


# PreToolUse hooks and tools each must run for (a matcher is a regex on the tool name).
PRE_TOOL_USE = {
    "block-pr-write-actions.py": ["Bash"],
    "block-git-push.py": ["Bash"],
    "block-discard-changes.py": ["Bash"],
    "ask-irreversible-commands.py": ["Bash"],
    "ask-pr-evidence.py": ["Bash"],
    "ask-mcp-writes.py": ["mcp__claude_ai_Gmail__send_message", "mcp__notion__notion-update-page", "mcp__newsrv__do_thing"],
}


# Shortest timeout (seconds) allowed on the PreToolUse hooks above.
MIN_GATE_TIMEOUT = 60


def gate_timeouts(settings_path: str) -> dict[str, float]:
    """The timeouts set on the PreToolUse hooks in PRE_TOOL_USE, by script."""
    with open(settings_path, encoding="utf-8") as f:
        groups = json.load(f).get("hooks", {}).get("PreToolUse", [])
    return {
        script: hook["timeout"]
        for group in groups
        for hook in group.get("hooks", [])
        if "timeout" in hook
        for script in HOOK_PATH.findall(hook.get("command", ""))
        if script in PRE_TOOL_USE
    }


def tools_reaching(settings_path: str, script: str, tools: list[str]) -> set[str]:
    with open(settings_path, encoding="utf-8") as f:
        groups = json.load(f).get("hooks", {}).get("PreToolUse", [])
    reached = set()
    for group in groups:
        if any(script in HOOK_PATH.findall(h.get("command", "")) for h in group.get("hooks", [])):
            matcher = group.get("matcher", "*")
            reached.update(t for t in tools if matcher in ("", "*") or re.fullmatch(matcher, t))
    return reached


class HookWiringTest(unittest.TestCase):
    def test_pre_tool_use_hooks_run_for_their_tools(self):
        for script, tools in PRE_TOOL_USE.items():
            with self.subTest(script=script):
                self.assertEqual(tools_reaching(SETTINGS, script, tools), set(tools))

    def test_no_gate_hook_times_out_early(self):
        """Timed out, these hooks let the command through; Claude Code's default is 600 s, settings.json sets none, and 60 s leaves room over their own 2 s parse and 5 s git limits."""
        short = {s: t for s, t in gate_timeouts(SETTINGS).items() if t < MIN_GATE_TIMEOUT}
        self.assertEqual(short, {})

    def test_hooks_are_not_disabled(self):
        # disableAllHooks: true turns every hook off, the gates included.
        with open(SETTINGS, encoding="utf-8") as f:
            self.assertIsNot(json.load(f).get("disableAllHooks"), True)

    def test_every_hook_script_is_called(self):
        self.assertEqual(hook_scripts() - called_scripts(SETTINGS), set())

    def test_every_called_script_exists(self):
        self.assertEqual(called_scripts(SETTINGS) - hook_scripts(), set())


if __name__ == "__main__":
    unittest.main()
