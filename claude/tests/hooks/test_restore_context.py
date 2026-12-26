"""Tests for restore-context.py: what it prints after compaction and on resume
(the work note, shortened when long, and the procedure files the note names),
and when it must say nothing.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from .hook_runner import HOOKS_DIR, hook_path

HOOK = hook_path("restore-context.py", "RESTORE_CONTEXT_HOOK_UNDER_TEST")
PARTS = ("note", "procedure-1", "procedure-2")
# Claude Code replaces a longer hook output with a file path and a preview:
# https://code.claude.com/docs/en/hooks (JSON output)
OUTPUT_CAP = 10_000


class RestoreContextTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = self._tmp.name
        self.note = self.path(".local/state/claude-code/session-notes/s1.md")
        self.skill = self.write("dotfiles/claude/skills/task-workflow/SKILL.md", "SKILL BODY\n")
        self.category = self.write("dotfiles/claude/skills/task-workflow/tasks/バグ修正.md", "CATEGORY BODY\n")
        self.reference = self.write("dotfiles/claude/skills/verification/references/checks.md", "REFERENCE BODY\n")
        os.makedirs(self.path(".claude"))
        os.symlink(self.path("dotfiles/claude/skills"), self.path(".claude/skills"))

    def path(self, relative: str) -> str:
        return os.path.join(self.home, relative)

    def write(self, relative: str, text: str) -> str:
        path = self.path(relative)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def write_note(self, text: str) -> None:
        self.write(os.path.relpath(self.note, self.home), text)

    def run_part(self, part: str, source: str = "compact", **extra) -> str:
        payload = {"session_id": "s1", "source": source, "cwd": "/work/a", **extra}
        r = subprocess.run([sys.executable, HOOK, part], input=json.dumps(payload), capture_output=True, text=True,
                           timeout=30, env=dict(os.environ, HOME=self.home))
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertLessEqual(len(r.stdout), OUTPUT_CAP)
        return r.stdout

    def shown_note(self) -> str:
        out = self.run_part("note")
        return out.split("----- 作業メモ ここから -----\n")[1].split("\n----- 作業メモ ここまで -----")[0]

    def test_a_note_up_to_the_limit_is_printed_whole(self):
        text = "".join(f"{i:04d} " + "あ" * 94 + "\n" for i in range(50))
        self.assertEqual(len(text), 5000)
        self.write_note(text)
        for source in ("compact", "resume"):
            with self.subTest(source):
                out = self.run_part("note", source)
                self.assertIn(text, out)
                self.assertNotIn("省略", out)
                self.assertNotIn("まとめ直して", out)

    def test_a_long_note_keeps_its_first_and_last_lines(self):
        lines = [f"{i:04d} " + "あ" * 94 for i in range(161)]
        text = "".join(line + "\n" for line in lines) + "x" * 25 + "\n"
        self.assertEqual(len(text), 16126)
        self.write_note(text)

        out = self.run_part("note")
        head, tail = self.shown_note().split("\n……(ここで112行を省略)……\n")

        self.assertEqual(head.split("\n"), lines[:10])
        self.assertEqual(tail.split("\n"), lines[-39:] + ["x" * 25])
        self.assertLessEqual(len(head) + 1, 1000)
        self.assertLessEqual(len(tail) + 1, 4000)
        self.assertIn("16,126字", out)
        self.assertIn(self.note, out)
        self.assertIn("Read して、今の状態だけに短くまとめ直して", out)

    def test_a_line_is_cut_only_when_it_alone_is_too_long(self):
        for name, text, head, tail in (
            ("one line", "a" * 3000 + "b" * 6000, "a" * 1000, "b" * 4000),
            ("long first", "a" * 2000 + "\n" + "b\n" * 3000, "a" * 1000, "b\n" * 1999 + "b"),
            ("long last", "a\n" * 1000 + "b" * 9000, "a\n" * 499 + "a", "b" * 4000),
            ("long middle", "top\n" + "m" * 9000 + "\nend\n", "top\n" + "m" * 996, "m" * 3995 + "\nend"),
            ("long before short end", "a\n" * 100 + "m" * 9000 + "\n" + "z\n" * 100,
             "a\n" * 100 + "m" * 800, "m" * 3799 + "\n" + "z\n" * 99 + "z"),
        ):
            with self.subTest(name):
                self.write_note(text)
                got_head, rest = self.shown_note().split("\n……(ここで", 1)
                self.assertEqual(got_head, head)
                self.assertEqual(rest.split("を省略)……\n", 1)[1], tail)

    def test_the_omission_counts_only_what_was_left_out(self):
        for name, text, left_out in (
            ("two lines", "a" * 3000 + "\n" + "b" * 6000, "長い行の一部"),
            ("lines and a part", "a\n" * 1000 + "b" * 9000, "500行と長い行の一部"),
            ("lines only", "a\n" * 3000, "500行"),
        ):
            with self.subTest(name):
                self.write_note(text)
                self.assertIn(f"……(ここで{left_out}を省略)……", self.run_part("note"))

    def test_resume_prints_the_skill_and_category_files(self):
        self.write_note("cwd: /work/a\ntask: t\n手順: ~/.claude/skills/task-workflow/SKILL.md\n"
                        f"手順: `{self.category}`\n")
        self.assertIn("SKILL BODY", self.run_part("procedure-1", "resume"))
        self.assertIn("CATEGORY BODY", self.run_part("procedure-2", "resume"))

    def test_compact_leaves_skill_md_to_claude_code(self):
        self.write_note("手順: ~/.claude/skills/task-workflow/SKILL.md\n"
                        f"手順: {self.category}\n手順: {self.reference}\n")
        first, second = self.run_part("procedure-1"), self.run_part("procedure-2")
        self.assertIn("CATEGORY BODY", first)
        self.assertIn("REFERENCE BODY", second)
        self.assertNotIn("SKILL BODY", first + second)

    def test_compact_prints_skill_md_once_the_session_was_resumed(self):
        # The process started by a resume does not re-attach a skill invoked before it.
        self.write_note(f"手順: {self.skill}\n")
        self.run_part("note", "resume", session_id="other")
        self.assertEqual(self.run_part("procedure-1"), "")
        self.run_part("note", "resume")
        self.assertIn("SKILL BODY", self.run_part("procedure-1"))

    def test_a_resume_before_the_first_note_counts_too(self):
        self.run_part("note", "resume")
        self.write_note(f"手順: {self.skill}\n")
        self.assertIn("SKILL BODY", self.run_part("procedure-1"))

    def test_at_most_two_files_each_once(self):
        self.write_note(f"手順: {self.category}\n手順: {self.category}\n手順: {self.reference}\n手順: {self.skill}\n")
        out = "".join(self.run_part(part, "resume") for part in PARTS[1:])
        self.assertEqual(out.count("CATEGORY BODY"), 1)
        self.assertIn("REFERENCE BODY", out)
        self.assertNotIn("SKILL BODY", out)

    def test_only_markdown_under_the_skill_directories_is_printed(self):
        outside = self.write("secret.md", "SECRET")
        not_markdown = self.write("dotfiles/claude/skills/x/key.txt", "SECRET")
        sibling = self.write("dotfiles/claude/skills-x/a.md", "SECRET")
        os.symlink(outside, self.path("dotfiles/claude/skills/x/link.md"))
        for written in (outside, not_markdown, sibling, self.path("dotfiles/claude/skills/x/link.md"),
                        "~/.claude/skills/../../../secret.md", "~/.claude/skills/x/missing.md", "secret.md"):
            with self.subTest(written):
                self.write_note(f"手順: {written}\n")
                self.assertEqual(self.run_part("procedure-1", "resume"), "")

    def test_a_file_over_the_cap_is_cut_and_says_where_the_rest_is(self):
        long = self.write("dotfiles/claude/skills/x/long.md", "z" * 20_000)
        self.write_note(f"手順: {long}\n")
        out = self.run_part("procedure-1")
        self.assertIn("z" * 9000, out)
        self.assertIn(f"続きは {os.path.realpath(long)} を Read", out)

    def test_every_real_skill_file_fits_whole(self):
        skills = os.path.join(HOOKS_DIR, os.pardir, "skills")
        for folder, _, files in os.walk(skills):
            for name in files:
                path = os.path.join(folder, name)
                if name.endswith(".md") and "synced" not in path and ".trash" not in path:
                    with self.subTest(os.path.relpath(path, skills)), open(path, encoding="utf-8") as f:
                        self.assertLessEqual(len(f.read()), 9000)

    def test_a_subagent_gets_nothing(self):
        # Its input carries the parent's session_id; a reviewer must not see the parent's note.
        self.write_note(f"手順: {self.category}\n")
        for part in PARTS:
            with self.subTest(part):
                self.assertEqual(self.run_part(part, agent_id="a1", agent_type="reviewer"), "")
                self.assertEqual(self.run_part(part, "resume", agent_id="a1"), "")

    def test_the_main_session_run_as_an_agent_still_gets_the_note(self):
        # `claude --agent <name>` sets agent_type without agent_id: that is not a subagent.
        self.write_note("NOTE BODY\n")
        self.assertIn("NOTE BODY", self.run_part("note", agent_type="worker"))

    def test_silent_on_other_sources_and_without_a_note(self):
        self.assertEqual(self.run_part("note"), "")
        self.write_note(f"手順: {self.category}\n")
        for source in ("startup", "clear", "fork"):
            for part in PARTS:
                with self.subTest(source=source, part=part):
                    self.assertEqual(self.run_part(part, source), "")
