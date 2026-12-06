"""Tests for claude/skills/task-workflow/scripts/check_prose.py.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import subprocess
import sys
import unittest

SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, "skills", "task-workflow", "scripts", "check_prose.py"
)
sys.path.insert(0, os.path.dirname(SCRIPT))
from check_prose import check  # noqa: E402

VIOLATIONS = """# 導入
🚀 速くなった
## 次の手順 →
## SLAMとは?
[詳しくはこちら →](https://example.com)

FEATURES
## 機能

<p class="eyebrow">OVERVIEW</p><h2>概要</h2>
We delve into the planner.
The planner runs fast — then it stops.

- **速度**: 速い
- **精度**: 高い
  折り返した続き
Slidevでは`<style>`を末尾に書く。
<a href="/next">次へ <span aria-hidden="true">&rarr;</span></a>
<h2>
  Slidevとは?
</h2>
<ul>
<li><strong>速度</strong>: 速い</li>
<li><strong>精度</strong>: 高い</li>
</ul>
Setup comes first – read it.
---
title: 🚀 入門
---
"""

LEGITIMATE = """# 凡例

下表の★印がカスタマイズ箇所。

| 変更 | 内容 |
| --- | --- |
| ✓ | 速度ではなく精度を優先する |
| GPU | — |

The controller is robust to noise, and the **look-ahead distance** and **gain** are its only parameters.
Pages 10–20 cover the showcase folder.
日本語の文の中の——ダッシュは対象外。
詳しくは[ブログ](https://example.com/leveraging-cache)を参照。

feat: 🎸 Add the planner
* fix: 🐛 Fix the path
fixup! docs: ✏️ Reword
BREAKING CHANGE: 🧨 Drop the flag

````md
```md
## 次へ →
```
🚀 code is not prose — delve
````

`🚀` in inline code.

    🚀 indented code

- **速度**: 速い
- 精度は高い
---
layout: cover
# Slidevとは? (YAML comment)
---
"""


class CheckProseTest(unittest.TestCase):
    def test_each_rule_finds_its_pattern(self):
        # One sample per rule and per form seen in review (wrapped items, HTML, entities, a line after an inline
        # `<style>`, YAML), so a form that stops matching shows up as a missing pair.
        found = {(no, rule.split(" '")[0]) for no, rule, _ in check(VIOLATIONS)}
        self.assertEqual(
            found,
            {
                (2, "emoji"),
                (3, "arrow at the end of a heading"),
                (4, "「〜とは?」heading"),
                (5, "arrow at the end of a link or button"),
                (7, "capital label above a heading"),
                (10, "capital label above a heading"),
                (11, "AI vocabulary"),
                (12, "dash in English text"),
                (14, "every list item is a bold label"),
                (18, "arrow at the end of a link or button"),
                (19, "「〜とは?」heading"),
                (23, "every list item is a bold label"),
                (26, "dash in English text"),
                (28, "emoji"),
            },
        )

    def test_legitimate_uses_pass(self):
        # Each line is a use seen in the existing docs, commits or review that an earlier draft flagged.
        self.assertEqual(check(LEGITIMATE), [])

    def test_line_numbers_follow_newlines_only(self):
        # Editors and grep count only \n, so a BOM or U+2028 must not shift or hide a hit.
        self.assertEqual(check("\ufeff# Aとは?\na\u2028b\n🚀\n")[1][0], 3)
        self.assertEqual(check("\ufeff# Aとは?\n")[0][1], "「〜とは?」heading")

    def test_stdin_and_exit_codes(self):
        # Commit messages come in on stdin, and acceptance reads the exit code.
        hit = subprocess.run([sys.executable, SCRIPT, "-"], input="🚀 done\n", capture_output=True, text=True)
        self.assertEqual(hit.returncode, 1)
        self.assertEqual(hit.stdout, "-:1: emoji: 🚀 done\n")
        clean = subprocess.run([sys.executable, SCRIPT, "-"], input="done\n", capture_output=True, text=True)
        self.assertEqual((clean.returncode, clean.stdout), (0, ""))
        missing = subprocess.run([sys.executable, SCRIPT, "/nonexistent.md"], capture_output=True, text=True)
        self.assertEqual(missing.returncode, 2)


if __name__ == "__main__":
    unittest.main()
