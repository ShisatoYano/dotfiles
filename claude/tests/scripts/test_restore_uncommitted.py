"""Tests for restore_uncommitted.py: the list, what it says of each file, and
that it never overwrites. The backups come from backup-uncommitted.py.

Principles: 原則4「人間をボトルネックにさせない」

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import glob
import os
import re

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

    def test_the_unsaved_are_counted_beyond_those_the_record_names(self):
        for i in range(8):
            write(f"{self.repo}/new{i}.txt", "x\n")
        with self.hook_with("MAX_UNTRACKED_FILES", "1"), self.hook_with("MAX_RECORDED_UNSAVED", "3"):
            self.back_up()
        self.assertIn("退避できなかったもの7)", self.restore().stdout)
        shown = self.restore(self.records()[-1]["id"]).stdout
        self.assertRegex(shown, r"退避できなかった: new5\.txt .*\n  退避できなかった: ほか4件")
        self.assertNotIn("new4.txt", shown)

    def test_a_record_from_before_the_count(self):
        for i in range(8):
            write(f"{self.repo}/new{i}.txt", "x\n")
        with self.hook_with("MAX_UNTRACKED_FILES", "1"):
            self.back_up()
        self.forget_the_count()
        self.assertIn("退避できなかったもの7)", self.restore().stdout)
        shown = self.restore(self.records()[-1]["id"]).stdout
        self.assertEqual(shown.count("退避できなかった: new"), 7)
        self.assertNotIn("ほか", shown)
        self.assertEqual(self.saved(), {"worktree/new0.txt": b"x\n"})

    def test_existing_files_and_the_repository_are_not_written(self):
        write(f"{self.repo}/file.txt", "edited\n")
        self.back_up()
        before = read_all(self.repo)
        r = self.restore(self.records()[-1]["id"], self.repo)
        self.assertEqual(r.returncode, 2)
        self.assertIn("空のフォルダではありません", r.stderr)
        self.assertEqual(self.restore(self.records()[-1]["id"], os.path.join(self.home, "new/folder")).returncode, 0)
        self.assertEqual(read_all(self.repo), before)

    def test_git_is_started_as_often_for_many_files_as_for_one(self):
        counts = []
        for files in (1, 20):
            for i in range(files):
                write(f"{self.repo}/new{i}.txt", f"{i}\n")
            self.back_up()
            trace = self.env["GIT_TRACE"] = os.path.join(self.home, f"trace{files}")
            self.assertEqual(len(self.saved()), files)
            del self.env["GIT_TRACE"]
            with open(trace) as f:
                counts.append(len(re.findall(r"trace: built-in: git", f.read())))
        self.assertGreater(counts[0], 0)
        self.assertEqual(counts[0], counts[1])

    def test_bare_repositories_refused_by_the_settings(self):
        write(f"{self.home}/.gitconfig", "[safe]\n\tbareRepository = explicit\n")
        write(f"{self.repo}/file.txt", "edited\n")
        self.back_up()
        self.assertEqual(self.saved(), {"worktree/file.txt": b"edited\n"})

    def test_a_damaged_file_does_not_stop_the_others(self):
        write(f"{self.repo}/damaged.txt", "x" * 1000)
        self.back_up()
        [pack] = glob.glob(f"{self.state}/*/*/objects/pack/*.pack")
        for name in ("a.txt", "z.txt"):
            write(f"{self.repo}/{name}", name)
        self.back_up()
        os.chmod(pack, 0o600)
        # The first object follows a 12-byte header. Its size is 4 bits of the first byte and 7 of each later
        # one, as long as the top bit is set: 3 << 4 in the first byte says blob.
        damages = {
            "its data": (16, 8, b"\xff" * 8),
            "a size over the memory": (12, 8, b"\xbf" + b"\xff" * 6 + b"\x7f"),
            # Its own size takes 2 bytes; the data after it stays whole.
            "a size git would stream": (12, 2, b"\xb0\x80\x80\x80\x11"),
        }
        with open(pack, "rb") as f:
            whole = f.read()
        for what, (offset, length, damage) in damages.items():
            with self.subTest(what):
                with open(pack, "wb") as f:
                    f.write(whole[:offset] + damage + whole[offset + length:])
                out = os.path.join(self.home, what)
                r = self.restore(self.records()[-1]["id"], out)
                self.assertEqual((r.returncode, r.stderr), (1, ""))
                self.assertRegex(r.stdout, r"damaged\.txt  追加: 取り出せなかった")
                self.assertEqual(read_all(out), {"worktree/a.txt": b"a.txt", "worktree/z.txt": b"z.txt"})

    def test_an_unknown_id(self):
        self.assertEqual(self.restore("20200101-000000-000000-abcd").returncode, 2)
