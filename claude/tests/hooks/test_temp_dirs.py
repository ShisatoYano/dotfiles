"""Tests for temp_dirs.py and the hooks that use it (session-notes.py,
git-ops-journal.py, report-git-ops.py): a call from a temporary directory
leaves records kept outside one alone, and any other call works as before.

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

from .hook_runner import HOOKS_DIR, git, hook_path, make_repo, run_hook_process

sys.path.insert(0, HOOKS_DIR)
import temp_dirs  # noqa: E402

NOTES_HOOK = hook_path("session-notes.py", "SESSION_NOTES_HOOK_UNDER_TEST")
JOURNAL = hook_path("git-ops-journal.py", "GIT_OPS_JOURNAL_UNDER_TEST")
REPORT = hook_path("report-git-ops.py", "REPORT_GIT_OPS_UNDER_TEST")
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

    def journal_hook(self, mode: str, payload: dict) -> None:
        r = subprocess.run([sys.executable, JOURNAL, mode], input=json.dumps(payload), capture_output=True, text=True,
                           timeout=30, env=dict(os.environ, HOME=self.home))
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))

    def call(self, repo: str, pre_cwd: str, post_cwd: str, branch: str) -> None:
        """One Bash call that creates a branch in repo, between the journal hooks."""
        payload = {"session_id": "s1", "tool_use_id": branch, "tool_name": "Bash", "cwd": pre_cwd,
                   "tool_input": {"command": f"git -C {repo} switch -q -c {branch}"}}
        self.journal_hook("pre", payload)
        git(repo, "switch", "-q", "-c", branch)
        self.journal_hook("post", dict(payload, cwd=post_cwd, tool_response={}))

    def stop(self, cwd: str) -> str:
        r = run_hook_process(REPORT, {"session_id": "s1", "cwd": cwd}, self.home)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        return json.loads(r.stdout)["systemMessage"] if r.stdout else ""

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

    def test_session_notes_works_as_before_elsewhere(self):
        # A missing cwd is judged as before too, though the hook's own directory is then used.
        for cwd in (self.home, None):
            with self.subTest(cwd=cwd):
                payload = {"session_id": "s1", "source": "startup"} | ({"cwd": cwd} if cwd else {})
                r = run_hook_process(NOTES_HOOK, payload, self.home)
                self.assertIn(os.path.join(self.state, "session-notes", "s1.md"), r.stdout)
                self.assertTrue(os.path.isdir(os.path.join(self.state, "session-notes")))

    def test_git_calls_from_a_temp_dir_are_not_journaled(self):
        repo = make_repo(os.path.join(self.trial, "r"))
        self.call(repo, repo, repo, "feat/a")
        self.assertEqual(os.listdir(self.home), [])
        self.assertEqual(self.stop(repo), "")
        self.assertEqual(os.listdir(self.home), [])

    def test_an_old_pending_file_is_left_alone(self):
        pending = os.path.join(self.state, "git-ops", "pending", "old.json")
        os.makedirs(os.path.dirname(pending))
        with open(pending, "w") as f:
            f.write("{}")
        os.utime(pending, (0, 0))
        self.call(make_repo(os.path.join(self.trial, "r")), self.trial, self.trial, "feat/a")
        self.assertTrue(os.path.exists(pending))

    def test_git_calls_elsewhere_are_journaled_and_reported_as_before(self):
        repo = make_repo(os.path.join(self.home, "r"))
        self.call(repo, repo, repo, "feat/a")
        self.assertIn("ブランチ作成 feat/a", self.stop(repo))

    def test_the_cwd_a_call_started_in_decides(self):
        # `git switch -c x && cd /tmp/...` reaches the post hook with the new cwd.
        repo = make_repo(os.path.join(self.home, "r"))
        self.call(repo, repo, self.trial, "feat/a")
        journal = os.path.join(self.state, "git-ops", "s1.jsonl")
        with open(journal) as f:
            self.assertIn("feat/a", f.read())
        self.assertEqual(os.listdir(os.path.join(self.state, "git-ops", "pending")), [])
        # A stop from the temporary directory keeps the entry for the next one.
        before = tree(self.home)
        self.assertEqual(self.stop(self.trial), "")
        self.assertEqual(tree(self.home), before)
        self.assertIn("ブランチ作成 feat/a", self.stop(repo))


if __name__ == "__main__":
    unittest.main()
