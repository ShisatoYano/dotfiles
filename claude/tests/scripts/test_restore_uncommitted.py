"""Tests for restore_uncommitted.py: the list, what it says of each file, and
that it never overwrites. The backups come from backup-uncommitted.py.

Principles: 原則4「人間をボトルネックにさせない」

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os

from hooks.hook_runner import git, make_repo
from hooks.test_backup_uncommitted import BackupCase, read_all, write


class RestoreUncommittedTest(BackupCase):
    def test_the_list_is_newest_first_and_can_be_narrowed_to_a_repository(self):
        other = make_repo(os.path.join(self.home, "other"))
        for repo in (self.repo, other):
            write(f"{repo}/file.txt", "edited\n")
            self.back_up("python3 x.py", repo)
        first, second = self.records()[0]["id"], self.records(other)[0]["id"]
        listed = self.restore().stdout
        self.assertLess(listed.index(second), listed.index(first))
        self.assertIn("python3 x.py", listed)
        narrowed = self.restore("--repo", self.repo).stdout
        self.assertIn(first, narrowed)
        self.assertNotIn(second, narrowed)

    def test_an_empty_list_says_so(self):
        self.assertIn("退避はありません", self.restore().stdout)

    def test_each_file_is_compared_with_the_repository_now(self):
        write(f"{self.repo}/removed.txt", "base\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "more")
        os.remove(f"{self.repo}/removed.txt")
        for name in ("file.txt", "kept.txt", "deleted-later.txt"):
            write(f"{self.repo}/{name}", "hand edit\n")
        self.back_up()
        write(f"{self.repo}/file.txt", "x\n")
        os.remove(f"{self.repo}/deleted-later.txt")
        shown = self.restore(self.records()[-1]["id"]).stdout
        self.assertRegex(shown, r"worktree/file\.txt  変更、今のリポジトリ: 違う中身")
        self.assertRegex(shown, r"worktree/kept\.txt  追加、今のリポジトリ: 同じ中身")
        self.assertRegex(shown, r"worktree/deleted-later\.txt  追加、今のリポジトリ: 無い")
        self.assertRegex(shown, r"worktree/removed\.txt  削除: 退避した時点で削除されていた")

    def test_existing_files_and_the_repository_are_not_written(self):
        write(f"{self.repo}/file.txt", "edited\n")
        self.back_up()
        before = read_all(self.repo)
        r = self.restore(self.records()[-1]["id"], self.repo)
        self.assertEqual(r.returncode, 2)
        self.assertIn("空のフォルダではありません", r.stderr)
        self.assertEqual(self.restore(self.records()[-1]["id"], os.path.join(self.home, "new/folder")).returncode, 0)
        self.assertEqual(read_all(self.repo), before)

    def test_an_unknown_id(self):
        self.assertEqual(self.restore("20200101-000000-000000-abcd").returncode, 2)
