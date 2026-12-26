"""Tests for temp_dirs.py and the hooks that use it (session-notes.py,
restore-context.py): a call from a temporary directory leaves records kept outside one alone,
and any other call works as before.

The records must really be outside /tmp for this, so HOME is a throwaway
directory in this checkout; the real ~/.local/state is never touched.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from .hook_runner import HOOKS_DIR, hook_path, run_hook_process

sys.path.insert(0, HOOKS_DIR)
import temp_dirs  # noqa: E402

NOTES_HOOK = hook_path("session-notes.py", "SESSION_NOTES_HOOK_UNDER_TEST")
RESTORE_HOOK = hook_path("restore-context.py", "RESTORE_CONTEXT_HOOK_UNDER_TEST")
CHECKOUT = os.path.normpath(os.path.join(HOOKS_DIR, os.pardir, os.pardir))


def tree(root: str) -> dict[str, tuple[int, int]]:
    """Every file and directory under root with its size and mtime."""
    found = {}
    for folder, dirs, files in os.walk(root):
        for name in dirs + files:
            st = os.lstat(os.path.join(folder, name))
            found[os.path.relpath(os.path.join(folder, name), root)] = (st.st_size, st.st_mtime_ns)
    return found


class TempDirsTest(unittest.TestCase):
    def test_temp_roots_and_what_lies_under_them(self):
        for path in ("/tmp", "/tmp/", "/tmp/a/b", "/var/tmp/a"):
            self.assertTrue(temp_dirs.in_temp_dir(path), path)
        for path in ("/", "/tmpx", "/var/tmpx/a", "/var", "/home/u/tmp", "/tmp/../home/u"):
            self.assertFalse(temp_dirs.in_temp_dir(path), path)

    def test_tmpdir_counts_when_set_to_an_absolute_path(self):
        with mock.patch.dict(os.environ, TMPDIR="/srv/scratch"):
            self.assertTrue(temp_dirs.in_temp_dir("/srv/scratch/a"))
        # An empty or relative value would otherwise resolve against the hook's own directory.
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir("/")
        for value in ("", "srv"):
            with self.subTest(value=value), mock.patch.dict(os.environ, TMPDIR=value):
                self.assertFalse(temp_dirs.in_temp_dir("/srv/a"))

    def test_symlinks_are_resolved(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, into = os.path.join(tmp, "out"), os.path.join(tmp, "into")
            os.symlink("/usr", out)
            os.symlink(tmp, into)
            self.assertFalse(temp_dirs.in_temp_dir(out))
            self.assertTrue(temp_dirs.in_temp_dir(into))

    def test_only_a_temp_cwd_with_records_outside_is_a_trial(self):
        self.assertTrue(temp_dirs.is_temp_trial("/tmp/a", "/home/u/.local/state"))
        self.assertFalse(temp_dirs.is_temp_trial("/tmp/a", "/tmp/home/.local/state"))
        self.assertFalse(temp_dirs.is_temp_trial("/work/a", "/home/u/.local/state"))
        for cwd in (None, "", "tmp/a", 1, ["/tmp"]):
            self.assertFalse(temp_dirs.is_temp_trial(cwd, "/home/u/.local/state"), repr(cwd))


@unittest.skipIf(temp_dirs.in_temp_dir(CHECKOUT), "needs a checkout outside the temporary directories")
class HooksFromTempDirTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix=".test-home-", dir=CHECKOUT)
        self.addCleanup(shutil.rmtree, self.home)
        self.trial = tempfile.mkdtemp(dir="/tmp")
        self.addCleanup(shutil.rmtree, self.trial)
        self.state = os.path.join(self.home, ".local/state/claude-code")

    def test_session_notes_says_writes_and_removes_nothing(self):
        notes, warn = os.path.join(self.state, "session-notes"), os.path.join(self.state, "context-warnings")
        os.makedirs(notes)
        os.makedirs(warn)
        expired = os.path.join(notes, "old.md")
        for path in (expired, os.path.join(notes, "recent.md"), os.path.join(warn, "s1"), os.path.join(warn, "s1.notified")):
            with open(path, "w") as f:
                f.write(f"cwd: {self.trial}\ntask: t\n")
        old = time.time() - 31 * 24 * 60 * 60
        os.utime(expired, (old, old))
        before = tree(self.home)
        for source in ("startup", "resume", "clear", "fork", "compact"):
            with self.subTest(source):
                r = run_hook_process(NOTES_HOOK, {"session_id": "s1", "source": source, "cwd": self.trial}, self.home)
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
                self.assertEqual(tree(self.home), before)

    def test_session_notes_does_not_even_make_its_directory(self):
        run_hook_process(NOTES_HOOK, {"session_id": "s1", "source": "startup", "cwd": self.trial}, self.home)
        self.assertEqual(os.listdir(self.home), [])

    def test_restore_context_says_nothing_of_a_real_note(self):
        notes = os.path.join(self.state, "session-notes")
        os.makedirs(notes)
        with open(os.path.join(notes, "s1.md"), "w") as f:
            f.write("secret\n")
        for source in ("resume", "compact"):
            with self.subTest(source):
                payload = {"session_id": "s1", "source": source, "cwd": self.trial}
                r = subprocess.run([sys.executable, RESTORE_HOOK, "note"], input=json.dumps(payload), capture_output=True,
                                   text=True, timeout=30, env=dict(os.environ, HOME=self.home))
                self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
                self.assertEqual(os.listdir(notes), ["s1.md"])

    def test_session_notes_works_as_before_elsewhere(self):
        # A missing cwd is judged as before too, though the hook's own directory is then used.
        for cwd in (self.home, None):
            with self.subTest(cwd=cwd):
                payload = {"session_id": "s1", "source": "startup"} | ({"cwd": cwd} if cwd else {})
                r = run_hook_process(NOTES_HOOK, payload, self.home)
                self.assertIn(os.path.join(self.state, "session-notes", "s1.md"), r.stdout)
                self.assertTrue(os.path.isdir(os.path.join(self.state, "session-notes")))


if __name__ == "__main__":
    unittest.main()
