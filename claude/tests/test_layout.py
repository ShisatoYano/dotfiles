"""Tests that claude/ stays as claude/README.md maps it: every tracked top-level
entry and every kind of folder inside a skill has a row in the README's table, and
every top-level row exists; the paths written in the Markdown files other than
SKILL.md exist (SKILL.md has its own lint); and every file under a skill's
references/ or tasks/ is referred to from some Markdown file.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import re
import subprocess
import tempfile
import unittest

from test_skill_lint import CODE_SPAN, CROSS_REFERENCE, PLACEHOLDER, REPO, SKILL_FOLDERS, resolve

README_SECTION = "## 置き場所"


def tracked(repo: str) -> list[str]:
    """Files git tracks under claude/, as paths relative to claude/."""
    # -z keeps a non-ASCII name (tasks/検証.md) as it is; without it git quotes the path.
    out = subprocess.run(
        ["git", "-C", repo, "ls-files", "-z", "claude"], capture_output=True, text=True, check=True
    ).stdout
    return [p[len("claude/"):] for p in out.split("\0") if p]


def readme_entries(repo: str) -> list[str]:
    """The code spans in the first column of the table under README_SECTION."""
    with open(os.path.join(repo, "claude", "README.md"), encoding="utf-8") as f:
        text = f.read()
    section = text.split(README_SECTION, 1)[1].split("\n## ", 1)[0]
    rows = [line.strip().strip("|").split("|") for line in section.splitlines() if line.lstrip().startswith("|")]
    return [span for row in rows[2:] for span in CODE_SPAN.findall(row[0])]


def layout_problems(repo: str) -> list[str]:
    files = tracked(repo)
    entries = readme_entries(repo)
    problems = []
    # Top level: a file by its name, a directory by its name and a slash.
    top = {f.split("/", 1)[0] + ("/" if "/" in f else "") for f in files}
    for item in sorted(top):
        # A directory is mapped by its own row or by rows inside it (skills/<名前>/SKILL.md).
        if not any(e == item or (item.endswith("/") and e.startswith(item)) for e in entries):
            problems.append(f"claude/{item} has no row in claude/README.md")
    for entry in entries:
        if "/" not in entry.rstrip("/") and not os.path.exists(os.path.join(repo, "claude", entry)):
            problems.append(f"claude/README.md has a row for {entry}, which does not exist")
    # Inside a skill: SKILL.md and each folder, written as skills/<名前>/<folder>/.
    kinds = {
        "skills/<名前>/" + (rest.split("/", 1)[0] + "/" if "/" in rest else rest)
        for f in files if f.startswith("skills/")
        for rest in [f.split("/", 2)[2]] if f.count("/") >= 2
    }
    for kind in sorted(kinds - set(entries)):
        problems.append(f"claude/{kind} has no row in claude/README.md")
    return problems


def doc_files(repo: str) -> list[str]:
    """Markdown files under claude/ that the skill lint does not read."""
    return sorted(
        os.path.join(repo, "claude", f) for f in tracked(repo)
        if f.endswith(".md") and os.path.basename(f) != "SKILL.md"
    )


def path_problems(path: str, repo: str) -> list[str]:
    with open(path, encoding="utf-8") as f:
        text = f.read()
    rel = os.path.relpath(path, repo)
    parts = os.path.relpath(path, os.path.join(repo, "claude")).split(os.sep)
    # Only a file inside a skill can mean that skill's references/; guides name the folder in general.
    skill_dir = os.path.join(repo, "claude", *parts[:2]) if parts[0] == "skills" else None
    problems = []
    for skill, ref in CROSS_REFERENCE.findall(text):
        if not os.path.exists(os.path.join(repo, "claude", "skills", skill, ref)):
            problems.append(f"{rel}: `{skill}`の`{ref}` does not exist")
    for span in CODE_SPAN.findall(CROSS_REFERENCE.sub("", text)):
        for word in span.split():
            if PLACEHOLDER.search(word) or not word.startswith(("~/",) + SKILL_FOLDERS):
                continue
            if word.startswith(SKILL_FOLDERS) and skill_dir is None:
                continue
            target = resolve(word, skill_dir or "", repo)
            if target and not os.path.exists(target):
                problems.append(f"{rel}: {word} does not exist ({os.path.relpath(target, repo)})")
    return problems


# A path into some skill's references/ or tasks/, so that skill's file is not taken for this one's.
SKILL_REFERENCE_PATH = re.compile(r"skills/[\w-]+/(?:references|tasks)/[^\s`'\")]+")


def orphan_references(repo: str) -> list[str]:
    """Files under skills/<名前>/references/ or tasks/ that no Markdown file in claude/ refers to."""
    files = tracked(repo)
    texts = {}
    for f in files:
        if f.endswith(".md"):
            with open(os.path.join(repo, "claude", f), encoding="utf-8") as fh:
                texts[f] = fh.read()
    problems = []
    for f in sorted(files):
        parts = f.split("/")
        if len(parts) < 4 or parts[0] != "skills" or parts[2] not in ("references", "tasks"):
            continue
        skill, name = parts[1], "/".join(parts[3:])
        own = f"{parts[2]}/{name}"
        ways = (f"skills/{skill}/{own}", f"`{skill}`の`{own}`")
        if not any(
            other != f and (
                any(w in text for w in ways)
                or (other.startswith(f"skills/{skill}/")
                    and own in SKILL_REFERENCE_PATH.sub("", CROSS_REFERENCE.sub("", text)))
            )
            for other, text in texts.items()
        ):
            problems.append(f"claude/{f} is referred to from nowhere")
    return problems


class LayoutTest(unittest.TestCase):
    def test_current_tree_passes(self):
        self.assertEqual(layout_problems(REPO), [])
        files = doc_files(REPO)
        # No files would mean git ls-files broke, not that every file is clean.
        self.assertGreater(len(files), 0)
        for path in files:
            with self.subTest(os.path.relpath(path, REPO)):
                self.assertEqual(path_problems(path, REPO), [])
        self.assertEqual(orphan_references(REPO), [])

    README = (
        "# claude/\n\n## 置き場所\n\n| 置き場所 | 置くもの |\n| --- | --- |\n"
        "| `README.md` | 地図 |\n| `CLAUDE.md` | 指示 |\n| `guides/` | 規定 |\n| `skills/<名前>/SKILL.md` | 手順 |\n"
        "| `skills/<名前>/references/` | 具体 |\n\n## 次の節\n\n| `ignored/` | x |\n"
    )
    FILES = {
        "claude/CLAUDE.md": "See `~/dotfiles/claude/guides/style.md`.\n",
        "claude/guides/style.md": "Name `references/anything.md` in general.\n",
        "claude/skills/a/SKILL.md": "Read `references/x.md`.\n",
        "claude/skills/a/references/x.md": "Then `references/y.md`.\n",
        "claude/skills/a/references/y.md": "Done.\n",
        "claude/skills/b/SKILL.md": "Use `a`の`references/x.md`.\n",
    }

    def run_sample(self, change=None, remove=()):
        """The three checks on a sample repository with FILES, changed by `change` and without `remove`."""
        files = {**self.FILES, "claude/README.md": self.README, **(change or {})}
        with tempfile.TemporaryDirectory() as repo:
            for rel, text in files.items():
                if rel in remove:
                    continue
                os.makedirs(os.path.dirname(os.path.join(repo, rel)), exist_ok=True)
                with open(os.path.join(repo, rel), "w", encoding="utf-8") as f:
                    f.write(text)
            subprocess.run(["git", "init", "-q", repo], check=True)
            subprocess.run(["git", "-C", repo, "add", "-A"], check=True)
            found = layout_problems(repo) + orphan_references(repo)
            for path in doc_files(repo):
                found += path_problems(path, repo)
            return found

    def test_sample_passes(self):
        self.assertEqual(self.run_sample(), [])

    def test_each_check_catches_its_violation(self):
        cases = [
            ("a top-level directory without a row", {"claude/scripts/tool.py": ""}, (), "claude/scripts/ has no row"),
            ("a row for a missing entry", {"claude/README.md": self.README.replace("| `guides/` | 規定 |\n", "| `guides/` | 規定 |\n| `gone.md` | x |\n")}, (), "row for gone.md"),
            ("a new kind of folder in a skill", {"claude/skills/a/scripts/run.sh": ""}, (), "skills/<名前>/scripts/ has no row"),
            ("a stale path in a guide", {"claude/CLAUDE.md": "See `~/dotfiles/claude/rules/style.md`.\n"}, (), "rules/style.md does not exist"),
            ("a missing reference named in a reference", {"claude/skills/a/references/x.md": "Then `references/z.md`.\n"}, (), "references/z.md does not exist"),
            ("a cross-skill reference to a missing file", {"claude/CLAUDE.md": "Use `a`の`references/q.md`.\n"}, (), "`a`の`references/q.md` does not exist"),
            ("a reference nobody names", {}, ("claude/skills/a/references/x.md",), None),
        ]
        for label, change, remove, expected in cases:
            with self.subTest(label):
                found = self.run_sample(change, remove)
                if expected is None:
                    # Without x.md nothing names y.md, so y.md becomes the orphan.
                    self.assertIn("claude/skills/a/references/y.md is referred to from nowhere", found)
                else:
                    self.assertTrue(any(expected in p for p in found), found)

    def test_other_forms_of_reference(self):
        # A nested or non-Markdown file counts too, and is found by its path under references/.
        found = self.run_sample({
            "claude/skills/a/references/sub/z.json": "{}",
            "claude/skills/a/references/data.csv": "",
            "claude/skills/a/SKILL.md": "Read `references/x.md` and `references/sub/z.json`.\n",
        })
        self.assertEqual(found, ["claude/skills/a/references/data.csv is referred to from nowhere"])

    def test_an_absolute_path_names_only_its_own_skill(self):
        # a's SKILL.md naming b's x.md by its full path does not name a's own x.md.
        found = self.run_sample({
            "claude/skills/b/references/x.md": "B.\n",
            "claude/skills/b/SKILL.md": "Read `references/x.md`.\n",
            "claude/skills/a/SKILL.md": "Read `~/.claude/skills/b/references/x.md`.\n",
        })
        self.assertEqual(found, ["claude/skills/a/references/x.md is referred to from nowhere"])

    def test_a_tasks_file_is_mapped_and_named_like_a_reference(self):
        # tasks/ needs its own README row, and each file in it must be named, as the entry skill names its categories.
        # The Japanese name checks that git does not hand the path back quoted.
        tasks_row = "| `skills/<名前>/tasks/` | 手順 |\n"
        readme = self.README.replace("| `skills/<名前>/references/` | 具体 |\n", "| `skills/<名前>/references/` | 具体 |\n" + tasks_row)
        named = {"claude/skills/a/tasks/検証.md": "T.\n", "claude/skills/a/SKILL.md": "Read `references/x.md` and `tasks/検証.md`.\n"}
        self.assertEqual(self.run_sample({**named, "claude/README.md": readme}), [])
        self.assertIn("claude/skills/<名前>/tasks/ has no row in claude/README.md", self.run_sample(named))
        unnamed = {"claude/skills/a/tasks/検証.md": "T.\n", "claude/README.md": readme}
        self.assertEqual(self.run_sample(unnamed), ["claude/skills/a/tasks/検証.md is referred to from nowhere"])
        stale = {**named, "claude/README.md": readme, "claude/CLAUDE.md": "Use `a`の`tasks/gone.md`.\n"}
        self.assertTrue(any("`a`の`tasks/gone.md` does not exist" in p for p in self.run_sample(stale)))

    def test_only_the_other_skill_counts_for_a_cross_reference(self):
        # b's own references/x.md is not named by a's `references/x.md`.
        found = self.run_sample({"claude/skills/b/references/x.md": "B.\n"})
        self.assertEqual(found, ["claude/skills/b/references/x.md is referred to from nowhere"])


if __name__ == "__main__":
    unittest.main()
