"""Tests for session-notes.py: what it tells Claude after compaction and on a
fresh start, and the note format and entry points it names on every start.

Principles: 原則外

Run from the repository root:
    python3 -m unittest discover -s claude/hooks/tests -v
"""
import os
import tempfile
import time
import unittest

from hook_runner import hook_path, run_hook_process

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
        self.assertIn("Read", r.stdout)
        self.assertEqual(os.listdir(self.warn), [])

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


if __name__ == "__main__":
    unittest.main()
