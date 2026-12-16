"""Lint that no file under claude/ points at a step by its number.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

A step's number moves when a step is added above it, and a reference such
as `pull-request`の「作成」の7 then points at another step without any error.
So a file names the section (`pull-request`の「作成」) or the step's label
(the text before the colon in "3. 拾うもの: ...") instead. tests/ is not read,
as the tests hold sample references.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import re
import subprocess
import tempfile
import unittest

from .test_layout import tracked
from .test_skill_lint import REPO

# 「作成」の7で, `x`の5〜7, 手順3, ステップ2, step 4. A count after the number (「…」の5列) is not a step.
STEP_NUMBER = re.compile(
    r"[」`]の ?\d+(?:[〜~-]\d+)?(?=[〜~、。,.)）]|で|を|に|へ|と|の|から|まで|$)"
    r"|(?:手順|ステップ) ?\d|\b[Ss]teps? \d"
)
TEXT_FILES = (".md", ".py", ".sh", ".json")


def step_number_problems(repo: str) -> list[str]:
    problems = []
    for f in tracked(repo):
        if f.startswith("tests/") or not f.endswith(TEXT_FILES):
            continue
        with open(os.path.join(repo, "claude", f), encoding="utf-8") as fh:
            for i, line in enumerate(fh, 1):
                for m in STEP_NUMBER.finditer(line):
                    problems.append(f"claude/{f}:{i}: {m.group(0)!r} points at a step by its number; name the section or the step's label")
    return problems


class StepRefsTest(unittest.TestCase):
    def test_current_tree_passes(self):
        self.assertGreater(len(tracked(REPO)), 0)
        self.assertEqual(step_number_problems(REPO), [])

    def test_a_number_fails_and_a_name_passes(self):
        cases = [
            ("`pull-request`の「作成」の7で画像を貼る。", True),
            ("`pull-request`の「作成」の5〜7に従う。", True),
            ("`task-workflow`の手順2に戻る。", True),
            ("See step 3 of the skill.", True),
            ("`pull-request`の「作成」で画像を貼る。", False),
            ("`reflect`の「拾うもの」を読む。", False),
            ("各行は「日付 / 状態」の5列。", False),
        ]
        for text, fails in cases:
            with self.subTest(text):
                with tempfile.TemporaryDirectory() as repo:
                    os.makedirs(os.path.join(repo, "claude", "skills", "a"))
                    with open(os.path.join(repo, "claude", "skills", "a", "SKILL.md"), "w", encoding="utf-8") as fh:
                        fh.write(text + "\n")
                    subprocess.run(["git", "init", "-q", repo], check=True)
                    subprocess.run(["git", "-C", repo, "add", "-A"], check=True)
                    self.assertEqual(bool(step_number_problems(repo)), fails)
