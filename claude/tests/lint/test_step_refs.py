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
from .test_readme_refs import unit
from .test_skill_lint import REPO

# A number followed by one of these counts something (「…」の5列, 手順1回); it is not a step's.
COUNTERS = (
    "つ(?!目)", "個", "件", "列", "行", "回", "度", "本", "枚", "点", "項目", "種類", "種", "通り", "段", "分", "秒", "時", "日", "週",
    "か月", "ヶ月", "月", "年", "人", "名", "台", "文", "字", "語", "桁", "割", "倍", "章", "節", "ページ", "か所", "ヶ所", "カ所", "箇所",
    "周", "軸", "層", "者", "条件", "工程", "パターン", "区分",
    "案", "組", "例", "セクション", "タスク", "ファイル", "ステップ", "手順", "[A-Za-z%]",
)
# One or two digits: a skill has no step 100, and a longer number is a value.
NUMBER = rf"\d{{1,2}}(?:[〜~・-]\d{{1,2}})*(?!\d|[〜~・./:-]\d| ?(?:{'|'.join(COUNTERS)}))"
TEXT_FILES = (".md", ".py", ".sh", ".json")


def step_number(files: list[str]) -> re.Pattern:
    """Matches 「作成」の7, `<skill, agent or .md file>`の5〜7, 手順3, 3番目の手順, step 4; not a value such as `timeout`の10."""
    names = [u[1] for u in map(unit, files) if u and u[0] in ("skill", "agent")]
    documents = "|".join([*map(re.escape, sorted(set(names))), r"[^`]*\.md"])
    return re.compile(
        rf"(?:」|`(?:{documents})`)の ?{NUMBER}|(?:手順|ステップ)の? ?{NUMBER}"
        rf"|(?<!\d)\d{{1,2}}(?:番|つ)目の(?:手順|ステップ)|\b[Ss]teps? \d{{1,2}}(?!\d)"
    )


def step_number_problems(repo: str) -> list[str]:
    problems = []
    files = tracked(repo)
    pattern = step_number(files)
    for f in files:
        if f.startswith("tests/") or not f.endswith(TEXT_FILES):
            continue
        with open(os.path.join(repo, "claude", f), encoding="utf-8") as fh:
            for i, line in enumerate(fh, 1):
                for m in pattern.finditer(line):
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
            ("「作成」の7は最後に行う。", True),
            ("「作成」の7が終わったら戻る。", True),
            ("「作成」の7・8に従う。", True),
            ("「作成」の7番目を行う。", True),
            ("`a`の7に従う。", True),
            ("`task-workflow`の手順2に戻る。", True),
            ("3番目の手順に戻る。", True),
            ("See step 3 of the skill.", True),
            ("`pull-request`の「作成」で画像を貼る。", False),
            ("`reflect`の「拾うもの」を読む。", False),
            ("各行は「日付 / 状態」の5列。", False),
            ("「状態」の10〜12列を読む。", False),
            ("`verification`の「返すもの」の2周目を見る。", False),
            ("`timeout`の10を変える。", False),
            ("手順1回につき1件を記録する。", False),
            ("Save at training step 100.", False),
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
