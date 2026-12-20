"""Tests that claude/ stays as claude/README.md maps it: every tracked top-level
entry and every kind of folder inside a skill has a row in the README's table, and
every top-level row exists; the paths written in the Markdown files other than
SKILL.md exist (SKILL.md has its own lint); every file under a skill's
references/ or tasks/ is referred to from some Markdown file, and every file under
guides/ or scripts/ from some other file or workflow; and the nodes of the README's
flow diagram are the tracked skills and agents, no more and no fewer. The README,
a test or a permission that names a file does not count as a use of it.

Principles: 原則外

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import re
import subprocess
import tempfile
import unittest

from .test_skill_lint import CODE_SPAN, CROSS_REFERENCE, PLACEHOLDER, REPO, SKILL_FOLDERS, resolve

README_SECTION = "## 置き場所"


def tracked(repo: str, folder: str = "claude") -> list[str]:
    """Files git tracks under folder, as paths relative to it."""
    # -z keeps a non-ASCII name (tasks/検証.md) as it is; without it git quotes the path.
    out = subprocess.run(
        ["git", "-C", repo, "ls-files", "-z", folder], capture_output=True, text=True, check=True
    ).stdout
    return [p[len(folder) + 1:] for p in out.split("\0") if p]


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


MERMAID = re.compile(r"^```mermaid\n(.*?)^```", re.M | re.S)
FLOW_NODE = re.compile(r'[\w-]+\["([^"]+)"\]')
# A note after the name, as in "worker (エージェント)", is not part of the name.
NODE_NOTE = re.compile(r"\s*\([^)]*\)")


def flow_problems(repo: str) -> list[str]:
    """Skills and agents missing from the README's flow diagram, and nodes in it that have no skill or agent."""
    with open(os.path.join(repo, "claude", "README.md"), encoding="utf-8") as f:
        text = f.read()
    diagram = MERMAID.search(text)
    nodes = {NODE_NOTE.sub("", label).strip() for label in FLOW_NODE.findall(diagram.group(1) if diagram else "")}
    # skills/synced/ and skills/.trash/ are not tracked, so their skills are not counted.
    real = {}
    for f in tracked(repo):
        parts = f.split("/")
        if len(parts) == 3 and parts[0] == "skills" and parts[2] == "SKILL.md":
            real[parts[1]] = f
        elif len(parts) == 2 and parts[0] == "agents" and f.endswith(".md"):
            real[parts[1][:-len(".md")]] = f
    problems = [f"claude/{real[name]} has no node in the flow of claude/README.md" for name in sorted(real.keys() - nodes)]
    problems += [f"claude/README.md has a node for {name} in the flow, which does not exist" for name in sorted(nodes - real.keys())]
    return problems


# A path into some skill's references/ or tasks/, so that skill's file is not taken for this one's.
SKILL_REFERENCE_PATH = re.compile(r"skills/[\w-]+/(?:references|tasks)/[^\s`'\")]+")


def orphan_references(repo: str) -> list[str]:
    """Files under skills/<名前>/references/ or tasks/ that no Markdown file in claude/ refers to, and
    files under guides/ or scripts/ that no other file or workflow names and no other script imports."""
    files = tracked(repo)
    texts, code = {}, {}
    for f in files:
        if f.endswith((".md", ".py", ".sh", ".json")) and f != "README.md" and not f.startswith("tests/"):
            with open(os.path.join(repo, "claude", f), encoding="utf-8") as fh:
                (texts if f.endswith(".md") else code)[f] = fh.read()
    if "settings.json" in code:
        code["settings.json"] = json.dumps({**json.loads(code["settings.json"]), "permissions": None})
    for f in tracked(repo, ".github/workflows"):
        with open(os.path.join(repo, ".github/workflows", f), encoding="utf-8") as fh:
            code[f".github/workflows/{f}"] = fh.read()
    problems = []
    for f in sorted(files):
        parts = f.split("/")
        module = re.escape(os.path.splitext(parts[-1])[0])
        imported = re.compile(rf"^\s*(?:from {module} |import (?:[\w. ]+,)*\s*{module}\b)", re.M)
        if parts[0] in ("guides", "scripts") and not any(
            f"claude/{f}" in text or (f.endswith(".py") and other.startswith("scripts/") and imported.search(text))
            for other, text in {**texts, **code}.items() if other != f
        ):
            problems.append(f"claude/{f} is referred to from nowhere")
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
        self.assertEqual(flow_problems(REPO), [])

    README = (
        "# claude/\n\n## 置き場所\n\n| 置き場所 | 置くもの |\n| --- | --- |\n"
        "| `README.md` | 地図 |\n| `CLAUDE.md` | 指示 |\n| `guides/` | 規定 |\n| `skills/<名前>/SKILL.md` | 手順 |\n"
        "| `skills/<名前>/references/` | 具体 |\n\n### 流れ\n\n```mermaid\nflowchart LR\n"
        '  a["a"] -->|"呼ぶ"| b["b (手動)"]\n```\n\n## 次の節\n\n| `ignored/` | x |\n'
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
        """The four checks on a sample repository with FILES, changed by `change` and without `remove`."""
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
            found = layout_problems(repo) + orphan_references(repo) + flow_problems(repo)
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
            ("a skill missing from the flow", {"claude/README.md": self.README.replace(' -->|"呼ぶ"| b["b (手動)"]', "")}, (), "claude/skills/b/SKILL.md has no node"),
            ("a node with no skill behind it", {"claude/README.md": self.README.replace('b["b (手動)"]', 'b["b (手動)"]\n  a --> gone["gone"]')}, (), "node for gone in the flow"),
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

    def test_the_readme_a_test_or_a_permission_is_no_use_of_a_script(self):
        path = "~/dotfiles/claude/scripts/tool.py"
        rows = f"| `guides/` | 規定 |\n| `scripts/` | `{path}` |\n| `tests/` | テスト |\n| `settings.json` | 設定 |\n"
        unused = {
            "claude/README.md": self.README.replace("| `guides/` | 規定 |\n", rows),
            "claude/scripts/tool.py": f'"""Run {path}."""\n',
            "claude/tests/test_tool.py": f"# {path}\n",
            "claude/settings.json": json.dumps({"permissions": {"allow": [f"Bash(python3 {path} *)"]}}),
        }
        self.assertEqual(self.run_sample(unused), ["claude/scripts/tool.py is referred to from nowhere"])
        wired = {"claude/settings.json": json.dumps({"statusLine": {"command": f"python3 {path}"}})}
        self.assertEqual(self.run_sample({**unused, **wired}), [])
        self.assertEqual(self.run_sample({**unused, "claude/scripts/cli.py": "import tool\n", ".github/workflows/ci.yml": "- run: claude/scripts/cli.py\n"}), [])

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

    def test_the_flow_counts_agents_too(self):
        # An agent is a node like a skill; its row in the table is a separate check.
        agents_row = "| `agents/<名前>.md` | 定義 |\n"
        readme = self.README.replace("| `README.md` | 地図 |\n", "| `README.md` | 地図 |\n" + agents_row)
        agent = {"claude/agents/worker.md": "W.\n", "claude/README.md": readme}
        self.assertEqual(self.run_sample(agent), ["claude/agents/worker.md has no node in the flow of claude/README.md"])
        drawn = readme.replace('b["b (手動)"]', 'b["b (手動)"]\n  a --> worker["worker (エージェント)"]')
        self.assertEqual(self.run_sample({**agent, "claude/README.md": drawn}), [])
