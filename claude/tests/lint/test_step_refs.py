"""Lint that no file under claude/ points at a step by its number.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

A step's number moves when a step is added above it, and a reference such
as "`pull-request`の「作成」の7" or "3に戻る" then points at another step without any error.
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
# What is done with a step: go to it (3へ進む, 1からやり直す) or use its outcome (3で求めた). A value is set (10に戻す,
# 3で固定), counted from (1から始める), divided by (3で割る), judged enough (4で十分) or stopped at (5で打ち切る).
STEP_VERBS = r"[へに](?:進[まみむもん]|[戻移][らりるれっ]|従)|から(?:続け|やり直|洗い出し直)|で(?!割|固定|統一|十分|打ち切)[一-龠]"
TEXT_FILES = (".md", ".py", ".sh", ".json")


def step_number(files: list[str]) -> re.Pattern:
    """Matches 「作成」の7, 「作成」7, `<skill, agent or .md file>`の5〜7, 手順3, 3番目の手順, 3に戻る, 1・2で確認した, step 4; not a value such as `timeout`の10."""
    names = [u[1] for u in map(unit, files) if u and u[0] in ("skill", "agent")]
    documents = "|".join([*map(re.escape, sorted(set(names))), r"[^`]*\.md"])
    return re.compile(
        rf"(?:」の?|`(?:{documents})`の) ?{NUMBER}|(?:手順|ステップ)の? ?{NUMBER}"
        rf"|(?<!\d)\d{{1,2}}(?:番|つ)目の(?:手順|ステップ)|\b[Ss]teps? \d{{1,2}}(?!\d)"
        rf"|(?<![A-Za-z] )(?<![^\s、。(（:：ぁ-ん])(?!0)\d{{1,2}}(?:[〜~・-]\d{{1,2}})*(?:{STEP_VERBS})"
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
            ("worktreeを「準備」2で取り出し直す。", True),
            ("スクリプトが失敗したら3へ進む。", True),
            ("3に戻る。", True),
            ("確かめたら、4に移る。", True),
            ("結果を記録する(1に従う)。", True),
            ("直ったとき: 2から続ける。", True),
            ("反映して1からやり直す。", True),
            ("結果を踏まえて2から洗い出し直す。", True),
            ("3で求めた予算で実行する。", True),
            ("1・2で確認した範囲を書く。", True),
            ("`pull-request`の「作成」で画像を貼る。", False),
            ("`reflect`の「拾うもの」を読む。", False),
            ("各行は「日付 / 状態」の5列。", False),
            ("「状態」の10〜12列を読む。", False),
            ("`verification`の「返すもの」の2周目を見る。", False),
            ("`timeout`の10を変える。", False),
            ("手順1回につき1件を記録する。", False),
            ("Save at training step 100.", False),
            ("「準備」2回で終える。", False),
            ("`timeout`を10に戻す。", False),
            ("番号は1から始める。", False),
            ("合計を3で割る。", False),
            ("バージョン1.2に戻る。", False),
            ("ROS 2で動作を確かめる。", False),
            ("フックは exit 2で止める。", False),
            ("失敗数が0に戻る。", False),
            ("合計は3で固定。", False),
            ("並列数は4で十分。", False),
            ("上限は5で打ち切る。", False),
            ("幅は2で統一する。", False),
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
