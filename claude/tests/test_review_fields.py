"""Tests that every part and field of the review block that a Markdown file under
claude/ refers to exists in the output format of
skills/pr-workflow/references/review-criteria.md: 【部】, 【部】の「欄」「欄」 and the
kinds written as 【人に見てほしい箇所】に「種類」 (or にも, の). The display, the payload and
the brief read the block by these names, so renaming one in the format alone
would leave them pointing at nothing.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import re
import unittest

from test_layout import tracked
from test_skill_lint import REPO

CRITERIA = "skills/pr-workflow/references/review-criteria.md"
PART = re.compile(r"【[^】]+】")
FIELD = re.compile(r"(【[^】]+】)の((?:「[^」]+」)+)")
NAMES = re.compile(r"「([^」]+)」")
KIND = re.compile(r"【人に見てほしい箇所】(?:にも|に|の)((?:「[^」]+」)+)")


def output_format(criteria: str) -> tuple[set[str], set[str], set[str]]:
    """The parts, the field names and the kinds of 【人に見てほしい箇所】 the format block defines."""
    block = criteria.split("## 出力形式", 1)[1].split("```")[1]
    fields = set(re.findall(r"^([^\s:<\-【(][^:\n]*?):", block, re.M))
    item = re.search(r"^- (\S+) ", block.partition("【人に見てほしい箇所】")[2], re.M)
    kinds = set(item.group(1).split("|")) if item else set()
    return set(PART.findall(block)), fields, kinds


def dangling(files: dict[str, str], criteria: str) -> list[str]:
    parts, fields, kinds = output_format(criteria)
    found = []
    for path, text in sorted(files.items()):
        found += [f"{path}: {p}" for p in sorted(set(PART.findall(text)) - parts)]
        found += [f"{path}: {m.group(1)}の「{f}」" for m in FIELD.finditer(text)
                  if m.group(1) != "【人に見てほしい箇所】" for f in NAMES.findall(m.group(2)) if f not in fields]
        found += [f"{path}: 【人に見てほしい箇所】に「{k}」" for m in KIND.finditer(text)
                  for k in NAMES.findall(m.group(1)) if k not in kinds]
    return found


def markdown(repo: str) -> dict[str, str]:
    files = {}
    for path in tracked(repo):
        if path.endswith(".md"):
            with open(os.path.join(repo, "claude", path), encoding="utf-8") as f:
                files[path] = f.read()
    return files


class ReviewFieldsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.files = markdown(REPO)
        self.criteria = self.files[CRITERIA]

    def test_format_is_read(self):
        parts, fields, kinds = output_format(self.criteria)
        self.assertEqual(parts, {"【人に見てほしい箇所】", "【投稿用】", "【確かめた事実】"})
        self.assertLessEqual({"未確認", "見送ったもの", "確かめた懸念", "添付", "読んだ記載", "Mustの根拠"}, fields)
        self.assertEqual(kinds, {"前提", "添付", "設計"})

    def test_every_reference_exists(self):
        self.assertEqual(dangling(self.files, self.criteria), [])

    def test_a_misspelled_reference_is_caught(self):
        path = "skills/pr-workflow/references/review-display.md"
        files = dict(self.files)
        files[path] = files[path].replace("」「見送ったもの」", "」「見送り」", 1)
        self.assertNotEqual(files[path], self.files[path])
        self.assertIn(f"{path}: 【確かめた事実】の「見送り」", dangling(files, self.criteria))

    def test_a_renamed_field_is_caught(self):
        for old, new, expected in (
            ("未確認: <", "読めなかったもの: <", "【確かめた事実】の「未確認」"),
            ("【確かめた事実】(投稿しない)\n", "【事実】(投稿しない)\n", "【確かめた事実】"),
            ("- 前提|添付|設計 ", "- 前提|画像|設計 ", "【人に見てほしい箇所】に「添付」"),
            ("- 前提|添付|設計 ", "- 前提|添付|方針 ", "【人に見てほしい箇所】に「設計」"),
            ("【人に見てほしい箇所】(投稿しない)\n", "【判断】(投稿しない)\n", "【人に見てほしい箇所】"),
        ):
            with self.subTest(expected):
                head, fmt = self.criteria.split("## 出力形式", 1)
                self.assertIn(old, fmt)
                renamed = head + "## 出力形式" + fmt.replace(old, new, 1)
                self.assertTrue(any(expected in d for d in dangling(self.files, renamed)), expected)


if __name__ == "__main__":
    unittest.main()
