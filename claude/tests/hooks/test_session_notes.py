"""Tests for session-notes.py: what it tells Claude after compaction and on a
fresh start, the note format and entry points it names on every start, and
when it has Claude report that a whole-settings audit is due.

Principles: 原則外, except the audit reminder: 原則3「追加の前に削除ができないかを検討する」

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import shutil
import tempfile
import time
import unittest

from .hook_runner import git, hook_path, run_hook_process

HOOK = hook_path("session-notes.py", "SESSION_NOTES_HOOK_UNDER_TEST")


class SessionNotesTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = self._tmp.name
        self.notes = os.path.join(self.home, ".local/state/claude-code/session-notes")
        self.warn = os.path.join(self.home, ".local/state/claude-code/context-warnings")
        os.makedirs(self.notes)
        os.makedirs(self.warn)

    def tearDown(self):
        self._tmp.cleanup()

    def write_note(self, session_id: str, cwd: str) -> str:
        path = os.path.join(self.notes, f"{session_id}.md")
        with open(path, "w", encoding="utf-8") as f:
            f.write(f"cwd: {cwd}\ntask: t-{session_id}\n\n## 現状\n")
        return path

    def test_compact_points_to_note_and_rearms_the_reminder(self):
        # Without the re-arm the 50% reminder stays silent after the first compaction.
        note = self.write_note("s1", "/work/a")
        for name in ("s1", "s1.notified"):
            open(os.path.join(self.warn, name), "w").close()

        r = run_hook_process(HOOK, {"session_id": "s1", "source": "compact", "cwd": "/work/a"}, self.home)

        self.assertIn(note, r.stdout)
        self.assertEqual(os.listdir(self.warn), [])

    def test_a_subagent_compaction_says_nothing_and_keeps_the_reminder(self):
        # A subagent's hook gets the parent's session_id: a reviewer must not be pointed at the parent's note,
        # nor may its compaction re-arm the parent's reminder.
        self.write_note("s1", "/work/a")
        open(os.path.join(self.warn, "s1.notified"), "w").close()
        payload = {"session_id": "s1", "source": "compact", "cwd": "/work/a", "agent_id": "a1", "agent_type": "reviewer"}

        r = run_hook_process(HOOK, payload, self.home)

        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        self.assertEqual(os.listdir(self.warn), ["s1.notified"])

    def test_startup_lists_only_notes_for_the_same_cwd(self):
        # A note from another directory belongs to another task; offering it invites a wrong pickup.
        same = self.write_note("old-a", "/work/a")
        other = self.write_note("old-b", "/work/b")

        r = run_hook_process(HOOK, {"session_id": "new", "source": "startup", "cwd": "/work/a"}, self.home)

        self.assertIn(os.path.join(self.notes, "new.md"), r.stdout)
        self.assertIn(same, r.stdout)
        self.assertNotIn(other, r.stdout)

    def test_notes_are_deleted_only_after_30_days(self):
        # Deleting a note loses the state of a paused task; one untouched for 2 days must stay.
        day = 24 * 60 * 60
        kept = {age: self.write_note(f"age-{age}", "/work/a") for age in (2, 29)}
        gone = self.write_note("age-31", "/work/a")
        for age, path in [*kept.items(), (31, gone)]:
            old = time.time() - age * day
            os.utime(path, (old, old))

        run_hook_process(HOOK, {"session_id": "new", "source": "startup", "cwd": "/work/a"}, self.home)

        for path in kept.values():
            self.assertTrue(os.path.exists(path), path)
        self.assertFalse(os.path.exists(gone))

    def test_every_source_names_the_note_format_and_the_entry_points(self):
        fmt = os.path.join(self.home, ".claude/skills/session-pickup/references/progress-record-format.md")
        self.write_note("old-a", "/work/a")
        for source in ("startup", "resume", "clear", "compact"):
            with self.subTest(source):
                r = run_hook_process(HOOK, {"session_id": "s1", "source": source, "cwd": "/work/a"}, self.home)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(f"作業メモの書式: {fmt}", r.stdout)
                self.assertIn("タスクを始めるときは`task-workflow`、前の作業の続きは`session-pickup`", r.stdout)


class AuditReminderTest(unittest.TestCase):
    NOTICE = "ユーザーに聞かず、最初の報告で全体点検(全体が目的・原則・設計思想から外れていないか)の時期だと1行知らせて"

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = self._tmp.name
        self.record = os.path.join(self.home, ".local/state/claude-code/principle-audit/last-audit")
        os.makedirs(os.path.dirname(self.record))

    def tearDown(self):
        self._tmp.cleanup()

    def make_dotfiles(self, added: int, deleted: int = 0, tests: int = 0) -> str:
        """~/dotfiles whose origin/main adds `added` and deletes `deleted` lines under claude/, and adds `tests` lines
        under claude/tests, from the returned commit."""
        repo = os.path.join(self.home, "dotfiles")
        os.makedirs(os.path.join(repo, "claude"))
        git(repo, "init", "-q", "-b", "main")
        old = os.path.join(repo, "claude", "old.md")
        with open(old, "w") as f:
            f.write("y\n" * deleted)
        git(repo, "add", ".")
        git(repo, "commit", "-q", "-m", "base")
        base = git(repo, "rev-parse", "HEAD")
        os.remove(old)
        with open(os.path.join(repo, "claude", "a.md"), "w") as f:
            f.write("x\n" * added)
        os.makedirs(os.path.join(repo, "claude", "tests"))
        with open(os.path.join(repo, "claude", "tests", "t.py"), "w") as f:
            f.write("x\n" * tests)
        with open(os.path.join(repo, "outside.md"), "w") as f:
            f.write("x\n" * 5000)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", "add")
        git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
        return base

    def start(self, source: str = "startup"):
        r = run_hook_process(HOOK, {"session_id": "s1", "source": source, "cwd": "/work/a"}, self.home)
        self.assertEqual(r.returncode, 0, r.stderr)
        return r.stdout

    def write_record(self, text: str) -> None:
        with open(self.record, "w") as f:
            f.write(text)

    def test_tells_when_there_is_no_record(self):
        # Without a record the growth cannot be measured, so the first audit is due.
        self.make_dotfiles(1)
        for text in (None, "", "\n"):
            with self.subTest(record=text):
                if text is not None:
                    self.write_record(text)
                out = self.start()
                self.assertIn("全体点検の記録が無いので", out)
                self.assertIn(self.NOTICE, out)
                self.assertIn(self.record, out)

    def test_counts_only_lines_added_under_claude(self):
        # 500 is the provisional threshold; lines outside claude/ are not settings, nor are deleted lines.
        for added, deleted, told in ((500, 0, False), (501, 0, True), (500, 500, False)):
            with self.subTest(added=added, deleted=deleted):
                shutil.rmtree(os.path.join(self.home, "dotfiles"), ignore_errors=True)
                self.write_record(self.make_dotfiles(added, deleted) + "\n")
                out = self.start()
                self.assertEqual(self.NOTICE in out, told, out)
                if told:
                    self.assertIn("`claude/`にテスト以外で501行足されたので", out)

    def test_does_not_count_lines_added_under_claude_tests(self):
        # Tests are not settings to audit: they must neither trigger the audit nor inflate the reported count.
        for added, told in ((0, False), (501, True)):
            with self.subTest(added=added):
                shutil.rmtree(os.path.join(self.home, "dotfiles"), ignore_errors=True)
                self.write_record(self.make_dotfiles(added, tests=1001))
                out = self.start()
                self.assertEqual(self.NOTICE in out, told, out)
                if told:
                    self.assertIn("`claude/`にテスト以外で501行足されたので", out)

    def test_silent_when_git_cannot_tell(self):
        # A broken setup must not pass for a missing record, nor hide the rest of the output.
        self.make_dotfiles(5000)
        for record in ("0" * 40, "--output=x", "not a commit"):
            with self.subTest(record=record):
                self.write_record(record)
                out = self.start()
                self.assertNotIn("全体点検", out)
                self.assertIn("タスクを始めるときは`task-workflow`", out)
        # A record must never reach git as an option: --output=x would write a file.
        self.assertEqual(git(os.path.join(self.home, "dotfiles"), "status", "--porcelain"), "")
        git(os.path.join(self.home, "dotfiles"), "update-ref", "-d", "refs/remotes/origin/main")
        self.write_record(git(os.path.join(self.home, "dotfiles"), "rev-list", "--max-parents=0", "HEAD"))
        self.assertNotIn("全体点検", self.start())
        shutil.rmtree(os.path.join(self.home, "dotfiles"))
        os.remove(self.record)
        self.assertNotIn("全体点検", self.start())

    def test_unreadable_record_keeps_the_rest_of_the_output(self):
        # An audit-reminder failure must not drop the note path and entry points with it.
        self.make_dotfiles(5000)
        for kind in ("directory", "bad bytes"):
            with self.subTest(kind):
                if kind == "directory":
                    os.makedirs(self.record)
                else:
                    os.rmdir(self.record)
                    with open(self.record, "wb") as f:
                        f.write(b"\xff\xfe\n")
                out = self.start()
                self.assertNotIn("全体点検", out)
                self.assertIn("タスクを始めるときは`task-workflow`", out)

    def test_only_new_starts_tell(self):
        # After compaction the task is already under way; there is no first report left to tell it in.
        self.make_dotfiles(1)
        for source in ("startup", "clear", "resume", "fork", "compact"):
            with self.subTest(source):
                self.assertEqual(self.NOTICE in self.start(source), source != "compact")
