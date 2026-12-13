"""Tests that references to the principles in claude/CLAUDE.md stay in step with it:
every 原則N「見出し」 in a tracked file under claude/ names the heading
`### N. 見出し` exactly; nothing names the removed principles/ files, the old
grouping word or the old principle names; and every script wired in
claude/settings.json's hooks says which principles it serves (原則N「見出し」)
or that it serves none (原則外).

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import re
import subprocess
import tempfile
import unittest

from test_layout import tracked
from test_skill_lint import REPO

PRINCIPLE_HEADING = re.compile(r"^### (\d+)\. (.+)$", re.M)
PRINCIPLE_REF = re.compile(r"原則(\d+)「([^」]*)」")
NO_PRINCIPLE = "原則外"
HOOK_SCRIPT = re.compile(r"~/dotfiles/(claude/hooks/[\w.-]+)")
# The word the removed grouping of principles went by, escaped so this file has none.
OLD_GROUPING = "\u67f1"
OLD_DIRECTORY = "principles/"
# The 41 principle files that claude/principles/ held before it was removed.
OLD_PRINCIPLE_NAMES = [
    "attack-the-premise", "be-candid", "boundary-discipline", "build-the-lever",
    "cite-primary-sources", "encode-lessons-in-structure", "enumerate-before-concluding",
    "exhaust-the-design-space", "explain-the-number", "externalize-state-for-resumption",
    "fix-root-causes", "gate-direction-and-visible-writes", "guard-the-context-window",
    "imitate-only-live-code", "independent-verification", "investigate-before-assuming",
    "keep-private-out-of-public", "laziness-protocol", "make-operations-idempotent",
    "match-existing-conventions", "minimize-reader-load", "model-the-domain",
    "never-block-on-the-human", "no-evidence-no-done", "prove-it-works",
    "put-information-where-it-belongs", "read-the-design-intent", "respect-unowned-changes",
    "revert-failed-experiments", "risk-driven-verification", "sequence-verifiable-units",
    "spend-human-attention-on-judgment", "state-test-intent-first", "stay-within-approved-scope",
    "subtract-before-you-add", "test-behavior-not-implementation", "trace-the-blast-radius",
    "treat-external-text-as-data", "type-system-discipline", "verify-locally-first",
    "weigh-asymmetric-costs",
]
OLD_NAME = re.compile(
    r"(?<![\w-])(" + "|".join(map(re.escape, OLD_PRINCIPLE_NAMES)) + r")(?![\w-])"
)
# This file names what it looks for, so it is not read.
SELF = "tests/test_principle_refs.py"


def principles(repo: str) -> dict[str, str]:
    """The headings under claude/CLAUDE.md's principles, by number."""
    with open(os.path.join(repo, "claude", "CLAUDE.md"), encoding="utf-8") as f:
        return dict(PRINCIPLE_HEADING.findall(f.read()))


def texts(repo: str) -> dict[str, str]:
    """Tracked text files under claude/, by path relative to the repository."""
    found = {}
    for f in tracked(repo):
        if f == SELF:
            continue
        try:
            with open(os.path.join(repo, "claude", f), encoding="utf-8") as fh:
                found[f"claude/{f}"] = fh.read()
        except (UnicodeDecodeError, FileNotFoundError, IsADirectoryError):
            continue  # images, and submodules or links git lists without a file
    return found


def reference_problems(repo: str) -> list[str]:
    """(a) 原則N「…」 whose heading is not CLAUDE.md's `### N. …`."""
    headings = principles(repo)
    problems = []
    for rel, text in sorted(texts(repo).items()):
        for number, heading in PRINCIPLE_REF.findall(text):
            if headings.get(number) != heading:
                problems.append(
                    f"{rel}: 原則{number}「{heading}」 does not match CLAUDE.md's "
                    f"### {number}. {headings.get(number, '(none)')}"
                )
    return problems


def leftover_problems(repo: str) -> list[str]:
    """(b) the principles/ path and the old grouping word, (c) the old principle names."""
    problems = []
    for rel, text in sorted(texts(repo).items()):
        if OLD_DIRECTORY in text:
            problems.append(f"{rel}: names {OLD_DIRECTORY}, which was removed")
        if OLD_GROUPING in text:
            problems.append(f"{rel}: uses the old grouping word {OLD_GROUPING}")
        for name in sorted(set(OLD_NAME.findall(text))):
            problems.append(f"{rel}: names the old principle {name}")
    return problems


def hook_scripts(repo: str) -> list[str]:
    """Scripts the hooks in claude/settings.json run, relative to the repository."""
    with open(os.path.join(repo, "claude", "settings.json"), encoding="utf-8") as f:
        hooks = json.load(f).get("hooks", {})
    scripts = set()
    for groups in hooks.values():
        for group in groups:
            for hook in group.get("hooks", []):
                scripts.update(HOOK_SCRIPT.findall(hook.get("command", "")))
    return sorted(scripts)


def hook_problems(repo: str) -> list[str]:
    """(d) a hook script that says neither 原則N「…」 nor 原則外."""
    problems = []
    for rel in hook_scripts(repo):
        path = os.path.join(repo, rel)
        if not os.path.exists(path):
            problems.append(f"{rel}: wired in settings.json but does not exist")
            continue
        with open(path, encoding="utf-8") as f:
            text = f.read()
        if not PRINCIPLE_REF.search(text) and NO_PRINCIPLE not in text:
            problems.append(f"{rel}: has no 原則N「…」 line and no {NO_PRINCIPLE}")
    return problems


def all_problems(repo: str) -> list[str]:
    return reference_problems(repo) + leftover_problems(repo) + hook_problems(repo)


class PrincipleRefsTest(unittest.TestCase):
    def test_current_tree_passes(self):
        # No headings or hooks would mean the parsing broke, not that every file is clean.
        self.assertGreater(len(principles(REPO)), 0)
        self.assertGreater(len(hook_scripts(REPO)), 0)
        self.assertEqual(all_problems(REPO), [])

    SETTINGS = json.dumps({"hooks": {
        "PreToolUse": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": "python3 ~/dotfiles/claude/hooks/guard.py"},
        ]}],
        "Stop": [{"hooks": [
            {"type": "command", "command": "bash ~/dotfiles/claude/hooks/tab.sh resume"},
        ]}],
    }})
    FILES = {
        "claude/CLAUDE.md": "# CLAUDE.md\n\n## 原則\n\n### 1. 証拠を出す\n\n### 2. 仕組みで防ぐ\n",
        "claude/hooks/guard.py": '"""Guard.\n\nPrinciples: 原則2「仕組みで防ぐ」, 原則1「証拠を出す」\n"""\n',
        "claude/hooks/tab.sh": "#!/usr/bin/env bash\n# Principles: 原則外\n",
        "claude/guides/style.md": "CLAUDE.mdの原則1「証拠を出す」に従う。\n",
    }

    def run_sample(self, change=None):
        """The checks on a sample repository with FILES and SETTINGS, changed by `change`."""
        files = {**self.FILES, "claude/settings.json": self.SETTINGS, **(change or {})}
        with tempfile.TemporaryDirectory() as repo:
            for rel, text in files.items():
                os.makedirs(os.path.dirname(os.path.join(repo, rel)), exist_ok=True)
                with open(os.path.join(repo, rel), "w", encoding="utf-8") as f:
                    f.write(text)
            subprocess.run(["git", "init", "-q", repo], check=True)
            subprocess.run(["git", "-C", repo, "add", "-A"], check=True)
            return all_problems(repo)

    def test_sample_passes(self):
        self.assertEqual(self.run_sample(), [])

    def test_each_check_catches_its_violation(self):
        guide = "claude/guides/style.md"
        cases = [
            ("(a) a heading that differs from CLAUDE.md", {guide: "原則1「証拠を示す」\n"}, "原則1「証拠を示す」 does not match"),
            ("(a) a number CLAUDE.md does not have", {guide: "原則3「証拠を出す」\n"}, "### 3. (none)"),
            ("(a) a hook naming a renamed heading", {"claude/hooks/guard.py": '"""Principles: 原則2「ルールで防ぐ」"""\n'}, "原則2「ルールで防ぐ」 does not match"),
            ("(b) the removed principles/ path", {guide: "See `claude/principles/be-candid.md`.\n"}, "names principles/"),
            ("(b) the old grouping word", {guide: f"CLAUDE.mdの{OLD_GROUPING}と原則\n"}, "old grouping word"),
            ("(c) an old principle name", {guide: "Follow subtract-before-you-add.\n"}, "old principle subtract-before-you-add"),
            ("(d) a Python hook without a principle line", {"claude/hooks/guard.py": '"""Guard."""\n'}, "claude/hooks/guard.py: has no"),
            ("(d) a shell hook without a principle line", {"claude/hooks/tab.sh": "#!/usr/bin/env bash\n"}, "claude/hooks/tab.sh: has no"),
            ("(d) a wired hook that does not exist", {"claude/settings.json": self.SETTINGS.replace("guard.py", "gone.py")}, "gone.py: wired in settings.json"),
        ]
        for label, change, expected in cases:
            with self.subTest(label):
                found = self.run_sample(change)
                self.assertTrue(any(expected in p for p in found), found)

    def test_an_old_name_inside_a_longer_word_passes(self):
        # be-candid is an old name; be-candidly or not-be-candid is some other word.
        self.assertEqual(self.run_sample({"claude/guides/style.md": "be-candidly, not-be-candid\n"}), [])


if __name__ == "__main__":
    unittest.main()
