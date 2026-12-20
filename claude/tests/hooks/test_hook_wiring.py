"""Tests that claude/hooks and the hooks in claude/settings.json and in the
frontmatter of claude/agents/*.md match: every script there is called from one
of them, every script they call exists, each PreToolUse hook runs for the tools
it judges, no timeout is short enough to let a command through one of them,
and hooks are not turned off.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import re
import unittest

import yaml

from .hook_runner import HOOKS_DIR

SETTINGS = os.environ.get("CLAUDE_SETTINGS_UNDER_TEST") or os.path.join(HOOKS_DIR, os.pardir, "settings.json")
AGENTS_DIR = os.environ.get("CLAUDE_AGENTS_UNDER_TEST") or os.path.join(HOOKS_DIR, os.pardir, "agents")

# settings.json names hooks by their ~/dotfiles path, so a repo-relative pattern would match nothing.
HOOK_PATH = re.compile(r"~/dotfiles/claude/hooks/([^\s\"']+)")


def configured_hooks(path: str) -> dict:
    """The hooks field of settings.json, or of an agent definition's frontmatter (a .md file)."""
    with open(path, encoding="utf-8") as f:
        if not path.endswith(".md"):
            return json.load(f).get("hooks", {})
        lines = f.read().split("\n")
    end = lines.index("---", 1) if lines[:1] == ["---"] and "---" in lines[1:] else 0
    return (yaml.safe_load("\n".join(lines[1:end])) or {}).get("hooks", {}) if end else {}


def hook_sources() -> list[str]:
    """settings.json and the agent definitions, whose frontmatter hooks run only inside that subagent
    (https://code.claude.com/docs/en/sub-agents, Hooks in subagent frontmatter)."""
    return [SETTINGS] + sorted(
        os.path.join(AGENTS_DIR, name) for name in os.listdir(AGENTS_DIR) if name.endswith(".md")
    )


def called_scripts(settings_path: str) -> set[str]:
    hooks = configured_hooks(settings_path)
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
    "block-worker-git-init-outside.py": ["Bash"],
}


MIN_GATE_TIMEOUT_SECONDS = 60


def gate_timeouts(settings_path: str) -> list[tuple[str, float]]:
    groups = configured_hooks(settings_path).get("PreToolUse", [])
    return [
        (script, hook["timeout"])
        for group in groups
        for hook in group.get("hooks", [])
        if "timeout" in hook
        for script in HOOK_PATH.findall(hook.get("command", ""))
        if script in PRE_TOOL_USE
    ]


def tools_reaching(settings_path: str, script: str, tools: list[str]) -> set[str]:
    groups = configured_hooks(settings_path).get("PreToolUse", [])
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
                reached = set().union(*(tools_reaching(source, script, tools) for source in hook_sources()))
                self.assertEqual(reached, set(tools))

    def test_no_gate_hook_times_out_early(self):
        # A timed-out PreToolUse hook lets the call through: https://code.claude.com/docs/en/hooks (Timeouts)
        short = [(s, t) for source in hook_sources() for s, t in gate_timeouts(source) if t < MIN_GATE_TIMEOUT_SECONDS]
        self.assertEqual(short, [])

    def test_hooks_are_not_disabled(self):
        with open(SETTINGS, encoding="utf-8") as f:
            self.assertIsNot(json.load(f).get("disableAllHooks"), True)

    def test_every_hook_script_is_called(self):
        self.assertEqual(hook_scripts() - set().union(*map(called_scripts, hook_sources())), set())

    def test_every_called_script_exists(self):
        self.assertEqual(set().union(*map(called_scripts, hook_sources())) - hook_scripts(), set())
