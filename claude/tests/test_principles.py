"""Tests that the principle index in claude/CLAUDE.md and the files under
claude/principles/ agree: every indexed principle has a file, every file is
indexed, and each file names the pillar it is indexed under. Outside its
手順 line, a principle's text points at no other layer (README.md's 参照の向き).

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import glob
import os
import re
import tempfile
import unittest

from test_skill_lint import REPO

PILLAR_HEADING = re.compile(r"^### (\d+)\. (.+)$")
INDEX_ENTRY = re.compile(r"^- `([a-z0-9-]+)`: ")
PILLAR_LINE = re.compile(r"^- 柱: (\d+)\. (.+)$", re.M)
PROCEDURE_LINE = "- 手順: "
OTHER_LAYER = re.compile(r"/|\.(md|py|sh|json)$")
CODE_SPAN = re.compile(r"`([^`]+)`")
INDEX_SECTION = "## 柱と原則"


def read_index(claude_md: str) -> dict[str, tuple[int, str]]:
    """Principle name -> (pillar number, pillar name), from the index section only."""
    with open(claude_md, encoding="utf-8") as f:
        lines = f.read().splitlines()
    start = lines.index(INDEX_SECTION) + 1
    index, pillar = {}, None
    for line in lines[start:]:
        if line.startswith("## "):
            break
        if m := PILLAR_HEADING.match(line):
            pillar = (int(m.group(1)), m.group(2))
        elif (m := INDEX_ENTRY.match(line)) and pillar:
            if m.group(1) in index:
                raise ValueError(f"{m.group(1)} is indexed twice")
            index[m.group(1)] = pillar
    return index


def check(repo: str) -> list[str]:
    index = read_index(os.path.join(repo, "claude", "CLAUDE.md"))
    files = {
        os.path.splitext(os.path.basename(p))[0]: p
        for p in glob.glob(os.path.join(repo, "claude", "principles", "*.md"))
    }
    problems = [f"{name} is indexed but claude/principles/{name}.md is missing" for name in sorted(index.keys() - files.keys())]
    problems += [f"claude/principles/{name}.md is not in the CLAUDE.md index" for name in sorted(files.keys() - index.keys())]
    for name in sorted(index.keys() & files.keys()):
        with open(files[name], encoding="utf-8") as f:
            m = PILLAR_LINE.search(f.read())
        found = (int(m.group(1)), m.group(2)) if m else None
        if found != index[name]:
            problems.append(f"claude/principles/{name}.md names pillar {found}, indexed under {index[name]}")
    return problems


def layer_references(repo: str) -> list[str]:
    """Lines of principle texts, outside the 手順 line at the top, whose code spans name a path, a skill or an agent.
    Plain words such as CLAUDE.md name the target repository's files and are left alone."""
    names = {os.path.basename(d) for d in glob.glob(os.path.join(repo, "claude", "skills", "*"))}
    names |= {os.path.splitext(os.path.basename(a))[0] for a in glob.glob(os.path.join(repo, "claude", "agents", "*.md"))}
    problems = []
    for path in sorted(glob.glob(os.path.join(repo, "claude", "principles", "*.md"))):
        with open(path, encoding="utf-8") as f:
            header, in_list = True, False
            for number, line in enumerate(f, 1):
                in_list = in_list or line.startswith("- ")
                if in_list and not line.strip():
                    header = False  # the 柱・使う場面・手順 list at the top has ended
                if header and line.startswith(PROCEDURE_LINE):
                    continue
                if any(span in names or OTHER_LAYER.search(span) for span in CODE_SPAN.findall(line)):
                    problems.append(f"{os.path.relpath(path, repo)}:{number} points at another layer outside the 手順 line")
    return problems


class PrinciplesTest(unittest.TestCase):
    def test_current_principles_pass(self):
        self.assertEqual(check(REPO), [])

    def test_current_principles_point_at_other_layers_only_from_the_procedure_line(self):
        self.assertEqual(layer_references(REPO), [])

    def test_layer_references_outside_the_procedure_line_are_reported(self):
        root = self._repo(["- `a`: x"], {"a": "1. 決めるのは人"})
        os.makedirs(os.path.join(root, "claude", "skills", "some-skill"))
        os.makedirs(os.path.join(root, "claude", "agents"))
        open(os.path.join(root, "claude", "agents", "some-agent.md"), "w").close()
        path = os.path.join(root, "claude", "principles", "a.md")
        with open(path, "a", encoding="utf-8") as f:
            f.write("- 手順: `~/dotfiles/claude/guides/x.md`、`some-skill`\n\n"
                    "本文は`some-skill`を指す。\n"
                    "本文は`~/dotfiles/claude/guides/y.md`を指す。\n"
                    "本文は`hooks/x.sh`を指す。\n"
                    "本文は`some-agent`を指す。\n"
                    "- 手順: `writing-style.md`\n"
                    "`a`は原則なので指してよい。CLAUDE.mdのような地の文も指してよい。\n")
        self.assertEqual(layer_references(root), [
            f"claude/principles/a.md:{n} points at another layer outside the 手順 line" for n in (6, 7, 8, 9, 10)
        ])

    def _repo(self, index_lines: list[str], files: dict[str, str]) -> str:
        root = tempfile.mkdtemp()
        os.makedirs(os.path.join(root, "claude", "principles"))
        with open(os.path.join(root, "claude", "CLAUDE.md"), "w", encoding="utf-8") as f:
            f.write("\n".join(["# CLAUDE.md", "", INDEX_SECTION, "", "### 1. 決めるのは人", "", *index_lines, "", "## 運用", "- `not-a-principle`: x", ""]))
        for name, pillar in files.items():
            with open(os.path.join(root, "claude", "principles", f"{name}.md"), "w", encoding="utf-8") as f:
                f.write(f"# {name}\n\n- 柱: {pillar}\n")
        return root

    def test_each_mismatch_is_reported(self):
        # Why each case: the three ways the index and the files drift apart when one side is edited alone.
        cases = {
            "missing file": (["- `a`: x", "- `b`: y"], {"a": "1. 決めるのは人"}, "b is indexed"),
            "unindexed file": (["- `a`: x"], {"a": "1. 決めるのは人", "c": "1. 決めるのは人"}, "c.md is not in"),
            "wrong pillar": (["- `a`: x"], {"a": "2. もともとの意図から外れない"}, "names pillar (2"),
        }
        for label, (lines, files, expected) in cases.items():
            with self.subTest(label):
                problems = check(self._repo(lines, files))
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(expected, problems[0])

    def test_entries_outside_the_index_section_are_ignored(self):
        # The 運用 section's `not-a-principle` line must not count as an indexed principle.
        self.assertEqual(check(self._repo(["- `a`: x"], {"a": "1. 決めるのは人"})), [])


if __name__ == "__main__":
    unittest.main()
