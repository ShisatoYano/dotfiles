"""Syntax checks for claude/: every tracked *.json parses, and every agent
definition has a frontmatter whose name matches its file and a description.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import glob
import json
import os
import subprocess
import tempfile
import unittest

from test_skill_lint import REPO, frontmatter


def json_files(repo: str) -> list[str]:
    out = subprocess.run(
        ["git", "-C", repo, "ls-files", "-z", "--", "claude/*.json"],
        capture_output=True, text=True, check=True,
    ).stdout
    return sorted(os.path.join(repo, p) for p in out.split("\0") if p)


def reject_constant(name: str) -> None:
    raise ValueError(f"{name} is not valid JSON")


def json_problems(paths: list[str], repo: str) -> list[str]:
    problems = []
    for path in paths:
        rel = os.path.relpath(path, repo)
        try:
            with open(path, encoding="utf-8") as f:
                # Python's json accepts NaN and Infinity, which strict JSON readers such as Claude Code's reject.
                json.load(f, parse_constant=reject_constant)
        except json.JSONDecodeError as e:
            problems.append(f"{rel}: line {e.lineno} column {e.colno}: {e.msg}")
        except ValueError as e:
            problems.append(f"{rel}: {e}")
    return problems


def agent_problems(paths: list[str], repo: str) -> list[str]:
    problems = []
    for path in paths:
        rel = os.path.relpath(path, repo)
        with open(path, encoding="utf-8") as f:
            fields, error = frontmatter(f.read())
        if error:
            problems.append(f"{rel}: {error}")
            continue
        stem = os.path.splitext(os.path.basename(path))[0]
        if fields.get("name") != stem:
            problems.append(f"{rel}: name {fields.get('name')!r} does not match the file name {stem!r}")
        if not isinstance(fields.get("description"), str) or not fields["description"]:
            problems.append(f"{rel}: description is missing or empty")
    return problems


class ConfigSyntaxTest(unittest.TestCase):
    def test_current_files_pass(self):
        for name, files, check in [
            ("json", json_files(REPO), json_problems),
            ("agents", sorted(glob.glob(os.path.join(REPO, "claude", "agents", "*.md"))), agent_problems),
        ]:
            with self.subTest(name):
                # No files would mean the lookup broke, not that every file is clean.
                self.assertGreater(len(files), 0)
                self.assertEqual(check(files, REPO), [])

    def test_json_files_are_found_in_subdirectories(self):
        # git's pathspec * crosses /, so a JSON file in a subdirectory of claude/ is picked up without listing it.
        with tempfile.TemporaryDirectory() as repo:
            nested = self.write(repo, "claude/a/b/x.json", "{}\n")
            self.write(repo, "other/y.json", "{}\n")
            subprocess.run(["git", "init", "-q", repo], check=True)
            subprocess.run(["git", "-C", repo, "add", "-A"], check=True)
            self.assertEqual(json_files(repo), [nested])

    def write(self, repo, rel, text):
        path = os.path.join(repo, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def test_broken_files_are_reported(self):
        agent = "---\nname: helper\ndescription: Use when testing.\n---\n\nBody.\n"
        cases = [
            ("trailing comma in JSON", json_problems, "claude/x.json", '{"a": 1,}\n', "x.json: line 1 column 9"),
            ("NaN in JSON", json_problems, "claude/x.json", '{"a": NaN}\n', "NaN is not valid JSON"),
            ("-Infinity in JSON", json_problems, "claude/x.json", '{"a": -Infinity}\n', "-Infinity is not valid JSON"),
            ("agent name differs from the file name", agent_problems, "claude/agents/helper.md",
             agent.replace("name: helper", "name: other"), "does not match the file name 'helper'"),
            ("agent without description", agent_problems, "claude/agents/helper.md",
             agent.replace("description: Use when testing.\n", ""), "description is missing"),
            ("agent with a boolean description", agent_problems, "claude/agents/helper.md",
             agent.replace("description: Use when testing.", "description: true"), "description is missing"),
            ("agent without frontmatter", agent_problems, "claude/agents/helper.md", "Body.\n", "no frontmatter"),
            # Read as YAML like the lint; the lint's test covers the other broken forms.
            ("agent with an unclosed quote", agent_problems, "claude/agents/helper.md",
             agent.replace("description: Use when testing.", 'description: "Use when testing.'), "not valid YAML"),
            ("agent without the closing ---", agent_problems, "claude/agents/helper.md",
             agent.replace("---\n\nBody", "\nBody"), "no closing ---"),
        ]
        for why, check, rel, text, expected in cases:
            with self.subTest(why), tempfile.TemporaryDirectory() as repo:
                problems = check([self.write(repo, rel, text)], repo)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(expected, problems[0])
                self.assertTrue(problems[0].startswith(rel), problems[0])


    def test_agent_with_a_trailing_comment_passes(self):
        with tempfile.TemporaryDirectory() as repo:
            path = self.write(repo, "claude/agents/helper.md", "---\nname: helper # x\ndescription: Use when testing.\n---\n")
            self.assertEqual(agent_problems([path], repo), [])


if __name__ == "__main__":
    unittest.main()
