"""Tests that claude/hooks and the hooks in claude/settings.json and in the
frontmatter of claude/agents/*.md match: every script there is called from one
of them, every script they call exists, each PreToolUse hook runs for the tools
it judges from where it is wired, no timeout is short enough to let a command through one of them,
and hooks are not turned off.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import re
import shutil
import tempfile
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
SHARED_MODULES = {"shell_commands.py", "temp_dirs.py"}


def hook_scripts() -> set[str]:
    return {
        name
        for name in os.listdir(HOOKS_DIR)
        if os.path.isfile(os.path.join(HOOKS_DIR, name)) and name.endswith((".py", ".sh"))
    } - SHARED_MODULES


# PreToolUse hooks, where each is wired (settings.json, or an agent definition whose frontmatter hooks
# run only inside that subagent), and the tools each must run for there (a matcher is a regex on the tool name).
PRE_TOOL_USE = {
    "block-pr-write-actions.py": ("settings.json", ["Bash"]),
    "block-git-push.py": ("settings.json", ["Bash"]),
    "block-discard-changes.py": ("settings.json", ["Bash"]),
    "ask-irreversible-commands.py": ("settings.json", ["Bash"]),
    "ask-pr-evidence.py": ("settings.json", ["Bash"]),
    "ask-mcp-writes.py": ("settings.json", ["mcp__claude_ai_Gmail__send_message", "mcp__notion__notion-update-page",
                                            "mcp__newsrv__do_thing"]),
    "block-worker-write-outside.py": ("agents/worker.md", ["Bash", "Write", "Edit"]),
    "require-japanese-question.py": ("settings.json", ["AskUserQuestion"]),
    "block-artifact-without-background.py": ("settings.json", ["mcp__claude-artifacts__publish_files",
                                                               "mcp__claude-artifacts__publish_version"]),
}
ALSO_WIRED = [("block-worker-write-outside.py", "agents/reviewer.md", ["Bash"])]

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


def unreached(settings_path: str, agents_dir: str) -> dict[str, set[str]]:
    """The tools each PreToolUse hook misses where PRE_TOOL_USE says it is wired."""
    missed = {}
    for script, source, tools in [(s, *wired) for s, wired in PRE_TOOL_USE.items()] + ALSO_WIRED:
        path = settings_path if source == "settings.json" else os.path.join(agents_dir, os.path.basename(source))
        missing = set(tools) - tools_reaching(path, script, tools)
        if missing:
            missed.setdefault(script, set()).update(missing)
    return missed


class HookWiringTest(unittest.TestCase):
    def test_pre_tool_use_hooks_run_for_their_tools(self):
        self.assertEqual(unreached(SETTINGS, AGENTS_DIR), {})

    def test_a_subagent_wiring_does_not_count_for_settings(self):
        # A hook settings.json wires for fewer tools stays caught when an agent wires it for the rest.
        with tempfile.TemporaryDirectory() as tmp:
            with open(SETTINGS, encoding="utf-8") as f:
                settings = json.load(f)
            for group in settings["hooks"]["PreToolUse"]:
                if any("ask-mcp-writes.py" in h["command"] for h in group["hooks"]):
                    group["matcher"] = "mcp__(notion|claude_ai_).*"
            settings_path = os.path.join(tmp, "settings.json")
            with open(settings_path, "w", encoding="utf-8") as f:
                json.dump(settings, f)
            agents = os.path.join(tmp, "agents")
            shutil.copytree(AGENTS_DIR, agents)
            with open(os.path.join(agents, "other.md"), "w", encoding="utf-8") as f:
                f.write(
                    "---\nname: other\nhooks:\n  PreToolUse:\n    - matcher: \"mcp__.*\"\n      hooks:\n"
                    "        - type: command\n          command: \"python3 ~/dotfiles/claude/hooks/ask-mcp-writes.py\"\n---\n"
                )
            self.assertEqual(unreached(settings_path, agents).get("ask-mcp-writes.py"), {"mcp__newsrv__do_thing"})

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
