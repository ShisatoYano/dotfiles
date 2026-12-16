"""Tests that claude/README.md's flow diagram and its table of reference
directions match the references the files under claude/ actually make.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

The diagram once lacked three arrows that the skills had (pull-request ->
task-workflow and two more), and nothing noticed. So: every skill or agent that
uses another one in its body has an arrow, and every arrow has such a use behind
it; and every reference from one part of claude/ to another (skills, agents,
hooks, scripts, guides, tests, CLAUDE.md, README.md, settings.json,
statusline-command.sh) goes in a direction that the README's table allows for the
referring part. README.md and tests/ are only targets, as they may name any part.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import re
import subprocess
import tempfile
import unittest

from .test_layout import MERMAID, NODE_NOTE, tracked
from .test_skill_lint import CODE_SPAN, REPO

TABLE_SECTION = "### 参照の向き"
WORD_IN_TABLE = {
    "guide": "guides",
    "skill": "スキル",
    "agent": "エージェント",
    "hook": "hook",
    "script": "scripts/",
    "tests": "tests/",
    "claude": "CLAUDE.md",
    "README.md": "README.md",
    "settings.json": "settings.json",
    "statusline-command.sh": "statusline-command.sh",
}
FLOW_NODE_ID = re.compile(r'([\w-]+)\["([^"]+)"\]')
FLOW_EDGE = re.compile(r'\s*([\w-]+)(?:\["[^"]*"\])?\s*-->(?:\|"[^"]*"\|)?\s*([\w-]+)(?:\["[^"]*"\])?\s*')
QUOTED = re.compile(r'"[^"]*"')
ARROW = re.compile(r"--|==|-\.")
# A sentence with the other skill as its subject draws a line between the two (`task-workflow`が行う);
# it does not use the other skill.
SUBJECT = re.compile(r"(?:スキル|エージェント)?が")


def unit(path: str) -> tuple[str, str] | None:
    """The part of claude/ a path belongs to, as (kind, name)."""
    parts = path.split("/")
    if parts[0] == "skills" and len(parts) >= 2:
        return ("skill", parts[1])
    if parts[0] == "agents" and len(parts) == 2:
        return ("agent", parts[1][:-len(".md")])
    if parts[0] in ("hooks", "scripts", "guides") and len(parts) == 2:
        return ({"hooks": "hook", "scripts": "script", "guides": "guide"}[parts[0]], parts[1])
    if path == "CLAUDE.md":
        return ("claude", path)
    if parts[0] == "tests":
        return ("tests", "claude/tests")
    if path in ("README.md", "settings.json", "statusline-command.sh"):
        return (path, path)
    return None


def patterns(files: list[str]) -> list[tuple[tuple[str, str], re.Pattern]]:
    """For each part that can be referred to, the ways a file names it."""
    found = []
    for u in dict.fromkeys(unit(f) for f in files):
        if not u or (u[0] == "skill" and f"skills/{u[1]}/SKILL.md" not in files):
            continue
        e = re.escape(u[1])
        if u[0] == "skill":
            rx = rf"`{e}`|skills/{e}/|(?<![\w/`-]){e}(?= skill)"
        elif u[0] == "agent":
            rx = rf"`{e}`|agents/{e}\.md"
        elif u[0] == "claude":
            rx = r"CLAUDE\.md|原則\d+「"
        elif u[0] == "tests":
            rx = rf"(?<![\w.-]){e}(?![\w-])"
        elif u[0] == "README.md":
            rx = rf"(?<![\w.-])claude/{e}"
        elif u[0] == "settings.json":
            # Other projects have a settings.json too (.vscode/, their own .claude/).
            rx = rf"(?:(?<![\w./-])|(?<![\w.-])claude/|(?:~|\$HOME)/\.claude/){e}"
        else:
            rx = rf"(?<![\w-]){e}"
        found.append((u, re.compile(rx)))
    return found


def references(repo: str) -> list[dict]:
    """Every reference from one part of claude/ to another, self references left out."""
    files = tracked(repo)
    targets = patterns(files)
    refs = []
    for f in files:
        src = unit(f)
        if not src or src[0] in ("README.md", "tests") or not f.endswith((".md", ".py", ".sh", ".json")):
            continue
        with open(os.path.join(repo, "claude", f), encoding="utf-8") as fh:
            lines = fh.read().split("\n")
        # The frontmatter's description draws lines between skills; it does not use them.
        fm_lines = lines.index("---", 1) + 1 if f.endswith(".md") and lines[0] == "---" and "---" in lines[1:] else 0
        for i, line in enumerate(lines, 1):
            for dst, rx in targets:
                if dst == src:
                    continue
                for m in rx.finditer(line):
                    refs.append({
                        "where": f"claude/{f}:{i}", "src": src, "dst": dst,
                        "use": i > fm_lines and not SUBJECT.match(line, m.end()),
                    })
    return refs


def readme(repo: str) -> str:
    with open(os.path.join(repo, "claude", "README.md"), encoding="utf-8") as f:
        return f.read()


def flow_edge_problems(repo: str) -> list[str]:
    """Uses between skills and agents that have no arrow, arrows that have no use behind them, and arrows this cannot read."""
    diagram = MERMAID.search(readme(repo))
    text = diagram.group(1) if diagram else ""
    names = {nid: NODE_NOTE.sub("", label).strip() for nid, label in FLOW_NODE_ID.findall(text)}
    edges = {line: FLOW_EDGE.fullmatch(line) for line in text.splitlines() if ARROW.search(QUOTED.sub("", line))}
    drawn = {(names.get(m[1], m[1]), names.get(m[2], m[2])) for m in edges.values() if m}
    used = {}
    for r in references(repo):
        if r["use"] and r["src"][0] in ("skill", "agent") and r["dst"][0] in ("skill", "agent"):
            used.setdefault((r["src"][1], r["dst"][1]), r["where"])
    problems = [f'claude/README.md: cannot read the arrow in {line.strip()!r}; write one a -->|"label"| b per line'
                for line, m in edges.items() if not m]
    problems += [f"{where}: {a} uses {b}, but the flow of claude/README.md has no arrow {a} --> {b}"
                 for (a, b), where in sorted(used.items()) if (a, b) not in drawn]
    problems += [f"claude/README.md: the arrow {a} --> {b} has no use of {b} in {a}"
                 for a, b in sorted(drawn - used.keys())]
    return problems


def allowed_directions(repo: str) -> dict[str, set[str]]:
    """For each kind of referring part in the table under TABLE_SECTION, the kinds it may refer to."""
    section = readme(repo).split(TABLE_SECTION, 1)[1].split("\n#", 1)[0]
    rows = [line.strip().strip("|").split("|") for line in section.splitlines() if line.lstrip().startswith("|")]
    allowed = {}
    for row in rows[2:]:
        kinds = {k for k, word in WORD_IN_TABLE.items() if word in row[1]}
        for span in CODE_SPAN.findall(row[0]):
            src = unit(span) or (("skill", "") if span.startswith(("references/", "tasks/")) else None)
            if src:
                allowed.setdefault(src[0], set()).update(kinds)
    return allowed


def direction_problems(repo: str) -> list[str]:
    """References in a direction that the README's table does not allow."""
    allowed = allowed_directions(repo)
    problems = []
    for r in references(repo):
        src, dst = r["src"], r["dst"]
        if src[0] not in allowed:
            problems.append(f"{r['where']}: claude/README.md has no row for {src[0]} in {TABLE_SECTION}")
        elif dst[0] not in allowed[src[0]]:
            problems.append(f"{r['where']}: {src[0]} refers to {dst[0]} {dst[1]}, which {TABLE_SECTION} does not allow")
    return sorted(set(problems))


class ReadmeRefsTest(unittest.TestCase):
    def test_current_tree_passes(self):
        # No references would mean the parsing broke, not that the README matches.
        self.assertGreater(len(references(REPO)), 0)
        self.assertEqual(flow_edge_problems(REPO), [])
        self.assertEqual(direction_problems(REPO), [])

    README = (
        "# claude/\n\n```mermaid\nflowchart LR\n"
        '  a["a"] -->|"呼ぶ"| b["b (手動)"]\n  a --> w["w (エージェント)"]\n```\n\n'
        "### 参照の向き\n\n| 参照する側 | 参照してよいもの |\n| --- | --- |\n"
        "| `skills/<名前>/SKILL.md`・`references/` | 他のスキル、エージェント、`scripts/` |\n"
        "| `agents/` | 他のエージェント |\n\n## 次の節\n"
    )
    FILES = {
        "claude/skills/a/SKILL.md": "---\nname: a\ndescription: A.\n---\nUse `b` with `w`. Run tool.py.\n",
        "claude/skills/b/SKILL.md": "---\nname: b\ndescription: B.\n---\n",
        "claude/skills/b/references/x.md": "Done.\n",
        "claude/agents/w.md": "---\nname: w\ndescription: W.\n---\n",
        "claude/agents/v.md": "---\nname: v\ndescription: V.\n---\n",
        "claude/scripts/tool.py": "",
        "claude/settings.json": "{}\n",
        "claude/tests/lint/test_x.py": "",
    }

    def run_sample(self, change):
        files = {**self.FILES, "claude/README.md": self.README, **change}
        with tempfile.TemporaryDirectory() as repo:
            for rel, text in files.items():
                os.makedirs(os.path.dirname(os.path.join(repo, rel)), exist_ok=True)
                with open(os.path.join(repo, rel), "w", encoding="utf-8") as f:
                    f.write(text)
            subprocess.run(["git", "init", "-q", repo], check=True)
            subprocess.run(["git", "-C", repo, "add", "-A"], check=True)
            return flow_edge_problems(repo) + direction_problems(repo)

    def test_each_check_catches_its_violation(self):
        reference = "claude/skills/b/references/x.md"
        arrow = ' -->|"呼ぶ"| b["b (手動)"]'
        cases = [
            ("the sample", {}, None),
            ("a line drawn in a description or with the other as its subject is not a use",
             {"claude/skills/b/SKILL.md": "---\nname: b\ndescription: Not `a`.\n---\nThen `a`が続ける.\n",
              "claude/agents/w.md": "---\nname: w\ndescription: Not `v`.\n---\n"}, None),
            ("a settings.json of another project", {reference: "`.vscode/settings.json`と対象リポジトリの`.claude/settings.json`を読む。\n"}, None),
            ("a use without an arrow", {reference: "Back to `a`の「節」.\n"},
             "b uses a, but the flow of claude/README.md has no arrow b --> a"),
            ("an arrow without a use", {"claude/README.md": self.README.replace(arrow, arrow + "\n  b --> w")},
             "the arrow b --> w has no use of w in b"),
            ("an arrow in a form that is not read", {"claude/README.md": self.README.replace(arrow, arrow + "\n  b -.-> w")},
             "cannot read the arrow in 'b -.-> w'"),
            ("a skill that refers to a test", {reference: "`~/dotfiles/claude/tests/lint/test_x.py`を読む。\n"},
             "skill refers to tests claude/tests, which ### 参照の向き does not allow"),
            ("a skill that refers to the README", {reference: "`~/dotfiles/claude/README.md`を読む。\n"},
             "skill refers to README.md README.md, which ### 参照の向き does not allow"),
            ("a skill that refers to settings.json", {reference: "`~/dotfiles/claude/settings.json`を読む。\n"},
             "skill refers to settings.json settings.json, which ### 参照の向き does not allow"),
            ("a direction the table does not allow", {"claude/agents/w.md": "---\nname: w\ndescription: W.\n---\nRun tool.py.\n"},
             "agent refers to script tool.py, which ### 参照の向き does not allow"),
            ("a referring part with no row", {"claude/scripts/tool.py": "# See `a`.\n"},
             "has no row for script in ### 参照の向き"),
        ]
        for label, change, expected in cases:
            with self.subTest(label):
                found = self.run_sample(change)
                if expected is None:
                    self.assertEqual(found, [])
                else:
                    self.assertTrue(any(expected in p for p in found), found)
