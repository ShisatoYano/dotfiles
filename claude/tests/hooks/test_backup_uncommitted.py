"""Tests for backup-uncommitted.py: what it saves before a Bash call, that it
leaves the repository alone, and that a failure is shown without stopping the
command. What was saved is read back with scripts/restore_uncommitted.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from .hook_runner import HOOKS_DIR, bash, git, hook_path, make_repo

HOOK = hook_path("backup-uncommitted.py", "BACKUP_UNCOMMITTED_HOOK")
RESTORE = os.path.join(HOOKS_DIR, os.pardir, "scripts", "restore_uncommitted.py")
SETTINGS = os.path.join(HOOKS_DIR, os.pardir, "settings.json")
MB = 1024 * 1024


def write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def read_all(folder: str) -> dict[str, bytes]:
    """Every file under folder, .git included, by relative path."""
    found = {}
    for top, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(top, name)
            with open(path, "rb") as f:
                found[os.path.relpath(path, folder)] = f.read()
    return found


class BackupCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = os.path.realpath(self._tmp.name)
        self.state = os.path.join(self.home, ".local/state/claude-code/uncommitted-backups")
        self.env = dict(os.environ, HOME=self.home, TMPDIR=self.home)
        self.repo = make_repo(os.path.join(self.home, "repo"))
        self.outside = os.path.join(self.home, "outside")
        os.mkdir(self.outside)

    def tearDown(self):
        self._tmp.cleanup()

    def back_up(self, command: str = "ls", cwd: str | None = None, session: str = "s1") -> str:
        """Run the hook; return the message it shows."""
        payload = {**bash(command, cwd or self.repo), "session_id": session}
        r = subprocess.run([sys.executable, HOOK], input=json.dumps(payload), capture_output=True, text=True, timeout=30, env=self.env)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        if not r.stdout:
            return ""
        shown = json.loads(r.stdout)
        self.assertEqual(list(shown), ["systemMessage"])  # no permission decision
        return shown["systemMessage"]

    def restore(self, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, RESTORE, *args], capture_output=True, text=True, timeout=30, env=self.env)

    def records(self, repo: str | None = None) -> list[dict]:
        """The backups of repo, oldest first."""
        found = []
        for path in glob.glob(os.path.join(self.state, "*", "*", "*.json")):
            with open(path) as f:
                found.append(json.load(f))
        return sorted((r for r in found if r["root"] == (repo or self.repo)), key=lambda r: r["id"])

    def saved(self, repo: str | None = None) -> dict[str, bytes]:
        """What the restore command extracts from the last backup of repo."""
        records = self.records(repo)
        self.assertTrue(records, "nothing was backed up")
        out = tempfile.mkdtemp(dir=self.home)
        r = self.restore(records[-1]["id"], out)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return read_all(out)


class SavedContentTest(BackupCase):
    def test_everything_uncommitted_comes_back_after_the_repository_is_gone(self):
        write(f"{self.repo}/staged.txt", "base\n")
        write(f"{self.repo}/gone.txt", "base\n")
        write(f"{self.repo}/.gitignore", "ignored.env\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "more")
        write(f"{self.repo}/file.txt", "unstaged\n")
        write(f"{self.repo}/staged.txt", "staged\n")
        git(self.repo, "add", "staged.txt")
        write(f"{self.repo}/staged.txt", "edited after staging\n")
        os.remove(f"{self.repo}/gone.txt")
        write(f"{self.repo}/dir/日本 語.txt", "untracked\n")
        write(f"{self.repo}/ignored.env", "secret\n")
        os.symlink("file.txt", f"{self.repo}/link")

        self.assertEqual(self.back_up(), "")
        shutil.rmtree(self.repo)

        out = os.path.join(self.home, "out")
        r = self.restore(self.records()[-1]["id"], out)
        self.assertEqual(os.readlink(f"{out}/worktree/link"), "file.txt")
        os.remove(f"{out}/worktree/link")
        self.assertEqual(read_all(out), {
            "worktree/file.txt": b"unstaged\n",
            "worktree/staged.txt": b"edited after staging\n",
            "worktree/dir/日本 語.txt": b"untracked\n",
            "staged/staged.txt": b"staged\n",
        })
        self.assertRegex(r.stdout, r"worktree/gone\.txt  削除")

    def test_the_bytes_are_kept_where_git_would_convert_line_endings(self):
        write(f"{self.repo}/.gitattributes", "* text=auto\n")
        write(f"{self.repo}/crlf.txt", "a\r\nb\r\n")
        self.back_up()
        self.assertEqual(self.saved()["worktree/crlf.txt"], b"a\r\nb\r\n")

    def test_the_bytes_are_kept_under_attributes_set_outside_the_files(self):
        linked, sub = os.path.join(self.home, "linked"), f"{self.repo}/sub"
        git(self.repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", make_repo(f"{self.home}/source"), "sub")
        git(self.repo, "commit", "-qm", "sub")
        git(self.repo, "worktree", "add", "-q", linked)
        user, own, subs = (f"{self.home}/.config/git/attributes", f"{self.repo}/.git/info/attributes",
                           f"{self.repo}/.git/modules/sub/info/attributes")
        git(self.repo, "config", "filter.up.clean", "tr a-z A-Z")
        git(sub, "config", "filter.up.clean", "tr a-z A-Z")
        write(f"{self.repo}/.git/info/exclude", "ignored.env\n")
        write(f"{self.repo}/.git/ignore", "also-ignored.env\n")
        write(f"{self.repo}/.git/extra/config", f"[core]\n\texcludesFile = {self.repo}/.git/ignore\n")
        git(self.repo, "config", "include.path", "../.git/extra/config")
        for attributes, root in ((user, self.repo), (own, self.repo), (own, linked), (subs, sub)):
            with self.subTest(attributes=attributes, root=root):
                write(attributes, "*.txt text filter=up\n")
                write(f"{root}/file.txt", "edited\r\n")
                write(f"{root}/new.txt", "new\r\n")
                if root != sub:
                    write(f"{root}/ignored.env", "secret\n")
                    write(f"{root}/also-ignored.env", "secret\n")
                before = read_all(self.repo)
                self.assertEqual(self.back_up(cwd=root), "")
                self.assertEqual(self.saved(root), {"worktree/file.txt": b"edited\r\n", "worktree/new.txt": b"new\r\n"})
                self.assertEqual(read_all(self.repo), before)
                os.remove(attributes)
                shutil.rmtree(self.state)

    def test_files_outside_a_sparse_checkout_are_saved(self):
        for name in ("in/a.txt", "out/b.txt"):
            write(f"{self.repo}/{name}", "base\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "more")
        git(self.repo, "sparse-checkout", "set", "--sparse-index", "in")
        for name in ("file.txt", "in/a.txt", "out/untracked.txt"):
            write(f"{self.repo}/{name}", f"hand edit {name}\n")
        before = read_all(self.repo)
        self.assertEqual(self.back_up(), "")
        self.assertEqual(read_all(self.repo), before)
        self.assertEqual(self.saved(), {f"worktree/{n}": f"hand edit {n}\n".encode() for n in ("file.txt", "in/a.txt", "out/untracked.txt")})
        self.assertEqual(len(self.records()[-1]["files"]), 3)  # out/b.txt is absent, not deleted

    def test_edits_git_was_told_to_overlook_are_saved(self):
        # A hard reset discards an edit under --assume-unchanged, and deleting the repository takes both.
        write(f"{self.repo}/skipped.txt", "base\n")
        write(f"{self.repo}/absent.txt", "base\n")
        git(self.repo, "add", "-A")
        git(self.repo, "commit", "-qm", "more")
        git(self.repo, "update-index", "--assume-unchanged", "file.txt")
        git(self.repo, "update-index", "--skip-worktree", "skipped.txt", "absent.txt")
        write(f"{self.repo}/file.txt", "hand edit\n")
        write(f"{self.repo}/skipped.txt", "hand edit\n")
        os.remove(f"{self.repo}/absent.txt")  # as in a sparse checkout: not a deletion by the user
        self.back_up()
        self.assertEqual(self.saved(), {"worktree/file.txt": b"hand edit\n", "worktree/skipped.txt": b"hand edit\n"})
        self.assertEqual(len(self.records()[-1]["files"]), 2)

    def test_files_are_saved_during_a_merge_conflict(self):
        git(self.repo, "switch", "-qc", "other")
        write(f"{self.repo}/file.txt", "theirs\n")
        git(self.repo, "commit", "-qam", "theirs")
        git(self.repo, "switch", "-q", "main")
        write(f"{self.repo}/file.txt", "ours\n")
        git(self.repo, "commit", "-qam", "ours")
        with self.assertRaises(subprocess.CalledProcessError):
            git(self.repo, "merge", "-q", "other")
        write(f"{self.repo}/file.txt", "resolved by hand\n")
        self.assertEqual(self.back_up(), "")
        self.assertEqual(self.saved(), {"worktree/file.txt": b"resolved by hand\n"})

    def test_a_repository_without_a_commit(self):
        fresh = os.path.join(self.home, "fresh")
        os.mkdir(fresh)
        git(fresh, "init", "-q")
        write(f"{fresh}/new.txt", "new\n")
        self.assertEqual(self.back_up(cwd=fresh), "")
        self.assertEqual(self.saved(fresh), {"worktree/new.txt": b"new\n"})

    def test_the_repository_is_not_touched(self):
        write(f"{self.repo}/file.txt", "stashed\n")
        git(self.repo, "stash", "push", "-q")
        write(f"{self.repo}/file.txt", "staged\n")
        git(self.repo, "add", "file.txt")
        write(f"{self.repo}/file.txt", "unstaged\n")
        write(f"{self.repo}/new.txt", "untracked\n")
        make_repo(f"{self.repo}/nested")
        write(f"{self.repo}/nested/file.txt", "edited\n")
        # Settings and a hook by which git itself would write to .git.
        write(f"{self.repo}/.git/hooks/post-index-change", "#!/bin/sh\necho ran >> .git/hook-ran\n")
        os.chmod(f"{self.repo}/.git/hooks/post-index-change", 0o755)
        for key in ("core.splitIndex", "core.untrackedCache", "core.fsmonitor"):
            git(self.repo, "config", key, "true")

        before = read_all(self.repo)
        self.back_up()
        self.assertEqual(read_all(self.repo), before)
        self.assertEqual((len(self.records()), len(self.records(f"{self.repo}/nested"))), (1, 1))


class WhichRepositoriesTest(BackupCase):
    def test_paths_named_in_the_command(self):
        sub = make_repo(os.path.join(self.outside, "c3"))
        os.symlink(sub, os.path.join(self.outside, "link"))
        write(f"{sub}/my file.txt", "x\n")
        commands = [
            (self.outside, "cd c3 && python3 x.py"),
            (self.outside, "python3 x.py c3"),
            (self.outside, "python3 x.py ./c3/file.txt"),
            (self.outside, "python3 x.py --repo=c3"),
            (self.outside, "rm 'c3/my file.txt'"),
            (self.outside, "python3 x.py link"),
            (self.outside, "bash -c 'cd c3 && python3 x.py'"),
            (self.outside, "python3 x.py c3; echo " + "$(echo " * 10 + "x" + ")" * 10),  # too deep to parse
            (self.home, f"python3 x.py {sub}"),
            (self.home, f"cd {self.outside} && python3 x.py c3"),
            (self.home, "cd outside; python3 x.py c3"),
        ]
        for cwd, command in commands:
            with self.subTest(command):
                shutil.rmtree(self.state, ignore_errors=True)
                self.assertEqual(self.back_up(command, cwd), "")
                self.assertEqual(len(self.records(sub)), 1)

    def check_found(self, commands: list[str]) -> None:
        sub = make_repo(os.path.join(self.outside, "c3"))
        write(f"{sub}/file.txt", "edited\n")
        for command in commands:
            with self.subTest(command):
                shutil.rmtree(self.state, ignore_errors=True)
                self.assertEqual(self.back_up(command, self.home), "")
                self.assertEqual(len(self.records(sub)), 1)

    def test_paths_that_are_assigned(self):
        self.check_found([
            "W=outside/c3; python3 x.py",
            "W=~/outside/c3 python3 x.py",
            "W='outside/c3'; python3 x.py",
            "ARGS=\"-v outside/c3\"; python3 x.py",
            "bash -c 'W=outside/c3; python3 x.py'",
            "cd outside; W=c3; python3 x.py",
        ])

    def test_paths_that_use_a_variable(self):
        self.env["OUTSIDE"] = self.outside
        self.check_found([
            f"W={self.outside}; git -C $W/c3 status",
            f"W={self.outside}; git -C \"${{W}}/c3\" status",
            f"W={self.home}; D=$W/outside; python3 x.py --repo=$D/c3",
            f"W={self.outside}; cd $W && python3 x.py c3",
            f"export W={self.outside}; bash -c 'cd $W/c3 && python3 x.py'",
            f"D=c3; ARGS=\"-v {self.outside}/$D\"; python3 x.py $ARGS",
            f"if true; then W={self.outside}; else W=/nowhere; fi; python3 x.py $W/c3",
            "python3 x.py $OUTSIDE/c3",
            "python3 x.py $PWD/outside/c3",
            f"W={self.outside}; python3 x.py $W/c3; echo " + "$(echo " * 10 + "x" + ")" * 10,  # too deep to parse
        ])

    def test_variables_are_not_learned_by_running_anything(self):
        sub = make_repo(os.path.join(self.outside, "c3"))
        write(f"{sub}/file.txt", "edited\n")
        for command in ("W=$(touch ran; echo outside); ls $W/c3", "W=`touch ran`; ls $W/c3", "ls $UNSET_HERE/outside/c3"):
            with self.subTest(command):
                self.assertEqual(self.back_up(command, self.home), "")
                self.assertFalse(os.path.exists(f"{self.home}/ran"))
                self.assertEqual(self.records(sub), [])

    def test_values_that_would_grow_without_end(self):
        write(f"{self.repo}/file.txt", "edited\n")
        for command in ("P=xx; " + "P=$P$P; " * 60 + "ls $P", "".join(f"P=$P:{i}; " for i in range(300)) + "ls $P$P$P$P"):
            with self.subTest(command[:20]):
                shutil.rmtree(self.state, ignore_errors=True)
                start = time.monotonic()
                self.assertEqual(self.back_up(command), "")
                self.assertLess(time.monotonic() - start, 5)
                self.assertEqual(len(self.records()), 1)

    def check_quick(self, command: str) -> None:
        shutil.rmtree(self.state, ignore_errors=True)
        start = time.monotonic()
        self.assertEqual(self.back_up(command), "")
        self.assertLess(time.monotonic() - start, 5)
        self.assertEqual(len(self.records()), 1)

    def test_a_cd_and_back_repeated_with_a_new_value(self):
        for i in range(50):
            write(f"{self.repo}/d{i}/file.txt", "new\n")
        for times in (6, 20, 50):
            with self.subTest(times):
                self.check_quick("; ".join(f"D=d{i}; cd $D; make; cd .." for i in range(times)))

    def test_cds_that_lead_to_ever_more_places(self):
        for name in ("a", "b"):
            os.symlink(".", f"{self.repo}/{name}")
        self.check_quick("cd a; cd b; " * 20)

    def test_a_cd_back_from_a_link(self):
        # The shell goes back to the folder of the link, a program given the path to that of its target.
        sub = make_repo(os.path.join(self.outside, "c3"))
        write(f"{sub}/file.txt", "edited\n")
        os.makedirs(f"{self.outside}/target")
        os.symlink(f"{self.outside}/target", f"{self.repo}/link")
        write(f"{self.repo}/file.txt", "edited\n")
        self.assertEqual(self.back_up("cd link; cd ..; python3 x.py c3"), "")
        self.assertEqual((len(self.records()), len(self.records(sub))), (1, 1))

    def test_a_name_that_holds_a_dollar_sign(self):
        self.env["PART"] = "x"
        sub = make_repo(os.path.join(self.outside, "lit$PART"))
        write(f"{sub}/file.txt", "edited\n")
        self.assertEqual(self.back_up("rm -r 'outside/lit$PART'", self.home), "")
        self.assertEqual(len(self.records(sub)), 1)

    def test_repositories_the_command_does_not_name_are_left_out(self):
        write(f"{self.repo}/file.txt", "edited\n")
        self.assertEqual(self.back_up("ls", self.outside), "")
        self.assertEqual(self.records(), [])

    def test_nested_repositories_and_submodules(self):
        source = make_repo(os.path.join(self.home, "source"))
        git(self.repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", source, "sub")
        git(self.repo, "commit", "-qm", "sub")
        make_repo(f"{self.repo}/nested")
        make_repo(f"{self.repo}/nested/deeper")
        inside = [f"{self.repo}/{p}" for p in ("sub", "nested", "nested/deeper")]
        for root in inside:
            write(f"{root}/file.txt", f"edited {root}\n")
        self.assertEqual(self.back_up(), "")
        for root in inside:
            with self.subTest(root):
                self.assertEqual(self.saved(root)["worktree/file.txt"], f"edited {root}\n".encode())


class PartlySavedTest(BackupCase):
    def test_a_nested_repository_without_a_commit(self):
        write(f"{self.repo}/file.txt", "edited\n")
        os.makedirs(f"{self.repo}/nested")
        git(f"{self.repo}/nested", "init", "-q")
        write(f"{self.repo}/nested/new.txt", "nested\n")
        self.assertEqual(self.back_up(), "")
        self.assertEqual(self.saved(), {"worktree/file.txt": b"edited\n"})
        self.assertEqual(self.saved(f"{self.repo}/nested"), {"worktree/new.txt": b"nested\n"})

    @unittest.skipIf(os.getuid() == 0, "root reads every file")
    def test_unreadable_files(self):
        write(f"{self.repo}/file.txt", "edited\n")
        write(f"{self.repo}/secret.txt", "x\n")
        write(f"{self.repo}/locked/x.txt", "x\n")
        os.chmod(f"{self.repo}/secret.txt", 0)
        os.chmod(f"{self.repo}/locked", 0)
        message = self.back_up()
        self.assertEqual(self.saved(), {"worktree/file.txt": b"edited\n"})
        for part in (self.repo, "secret.txt", "locked", "Permission denied"):
            self.assertIn(part, message)
        self.assertEqual(len(self.records()[-1]["unsaved"]), 2)

    def test_an_untracked_file_over_the_limit(self):
        write(f"{self.repo}/file.txt", "edited\n")
        for name, size in (("big.bin", 50 * MB + 1), ("fits.bin", 50 * MB)):
            with open(f"{self.repo}/{name}", "wb") as f:
                f.truncate(size)
        message = self.back_up()
        self.assertIn("big.bin", message)
        self.assertNotIn("fits.bin", message)
        self.assertEqual(sorted(self.saved()), ["worktree/file.txt", "worktree/fits.bin"])
        self.assertIn("big.bin", self.restore(self.records()[-1]["id"]).stdout)


class FailureTest(BackupCase):
    @unittest.skipIf(os.getuid() == 0, "root writes everywhere")
    def test_an_unwritable_store_is_reported_once_per_session(self):
        write(f"{self.repo}/file.txt", "edited\n")
        os.makedirs(self.state)
        os.chmod(self.state, 0o500)
        message = self.back_up()
        self.assertIn(f"{self.repo}: 退避に失敗", message)
        self.assertIn("Permission denied", message)
        self.assertEqual(self.back_up(), "")
        self.assertIn("退避に失敗", self.back_up(session="s2"))

    @unittest.skipIf(os.getuid() == 0, "root writes everywhere")
    def test_a_failure_that_comes_back_after_a_backup_is_reported_again(self):
        other = make_repo(os.path.join(self.home, "other"))
        write(f"{self.repo}/secret.txt", "x\n")
        secret = {"broken": 0, "fixed": 0o600}
        for state, cwd, shown in (("broken", self.repo, True), ("broken", self.repo, False), ("broken", other, False),
                                  ("broken", self.repo, False), ("fixed", self.repo, False), ("broken", self.repo, True),
                                  ("broken", self.repo, False)):
            os.chmod(f"{self.repo}/secret.txt", secret[state])
            self.assertEqual("secret.txt" in self.back_up(cwd=cwd), shown, (state, cwd))
        os.chmod(f"{self.repo}/secret.txt", 0o600)
        for mode, shown in ((0o500, True), (0o500, False), (0o700, False), (0o500, True)):
            os.chmod(self.state, mode)
            self.assertEqual("退避に失敗" in self.back_up(), shown, oct(mode))
        os.chmod(self.state, 0o700)

    def test_one_broken_repository_does_not_stop_the_others(self):
        write(f"{self.repo}/file.txt", "edited\n")
        broken = make_repo(os.path.join(self.home, "broken"))
        write(f"{broken}/.git/index", "not an index")
        message = self.back_up(f"python3 x.py {broken}")
        self.assertIn(f"{broken}: 退避に失敗", message)
        self.assertNotIn(f"{self.repo}:", message)
        self.assertEqual(self.saved(), {"worktree/file.txt": b"edited\n"})

    def test_malformed_input(self):
        for stdin in ("not json", "{}"):
            with self.subTest(stdin):
                r = subprocess.run([sys.executable, HOOK], input=stdin, capture_output=True, text=True, timeout=30, env=self.env)
                self.assertEqual(r.returncode, 0)
                self.assertEqual(list(json.loads(r.stdout)), ["systemMessage"])

    def test_it_gives_up_before_claude_code_cancels_it(self):
        # A canceled hook's output is discarded, so the failure would go unseen.
        with open(SETTINGS, encoding="utf-8") as f:
            groups = json.load(f)["hooks"]["PreToolUse"]
        [(matcher, timeout)] = [
            (g["matcher"], h.get("timeout")) for g in groups for h in g["hooks"] if "backup-uncommitted.py" in h["command"]
        ]
        with open(HOOK, encoding="utf-8") as f:
            limit = re.search(r"^TIME_LIMIT = ([\d.]+)$", f.read(), re.M)
        self.assertEqual(matcher, "Bash")
        self.assertGreaterEqual(timeout, float(limit.group(1)) + 5)


class StoreTest(BackupCase):
    def test_only_changes_are_saved_again(self):
        self.back_up()
        self.assertEqual(self.records(), [])
        for text, count in (("one\n", 1), ("one\n", 1), ("two\n", 2), ("one\n", 3)):
            write(f"{self.repo}/file.txt", text)
            self.back_up()
            self.assertEqual(len(self.records()), count)
        self.assertEqual(self.saved(), {"worktree/file.txt": b"one\n"})

    def test_backups_are_deleted_after_30_days(self):
        write(f"{self.repo}/file.txt", "edited\n")
        self.back_up()
        [today] = os.listdir(self.state)
        day = {age: time.strftime("%Y%m%d", time.localtime(time.time() - age * 86400)) for age in (29, 31)}
        for name in day.values():
            shutil.copytree(f"{self.state}/{today}", f"{self.state}/{name}")
        self.back_up()
        self.assertEqual(sorted(os.listdir(self.state)), [day[29], today])

    def test_a_change_older_than_30_days_is_saved_anew(self):
        write(f"{self.repo}/file.txt", "edited\n")
        self.back_up()
        [today] = os.listdir(self.state)
        os.rename(f"{self.state}/{today}", f"{self.state}/20200101")
        self.back_up()
        self.assertEqual(self.saved(), {"worktree/file.txt": b"edited\n"})

    def test_only_the_user_can_read_the_store(self):
        write(f"{self.repo}/file.txt", "edited\n")
        self.back_up()
        for top, folders, files in os.walk(self.state):
            for path in [top, *(os.path.join(top, n) for n in folders + files)]:
                self.assertEqual(os.stat(path).st_mode & 0o077, 0, path)

    def test_parallel_calls_leave_whole_records(self):
        procs = []
        for i in range(8):
            write(f"{self.repo}/new{i}.txt", f"{i}\n")
            p = subprocess.Popen([sys.executable, HOOK], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=self.env)
            p.stdin.write(json.dumps({**bash("ls", self.repo), "session_id": "s1"}))
            p.stdin.close()
            procs.append(p)
        for p in procs:
            self.assertEqual((p.stdout.read(), p.wait()), ("", 0))
            p.stdout.close()
        self.assertTrue(self.records())
        for record in self.records():
            self.assertEqual(self.restore(record["id"], tempfile.mkdtemp(dir=self.home)).returncode, 0)
        self.back_up()
        self.assertEqual(self.saved(), {f"worktree/new{i}.txt": f"{i}\n".encode() for i in range(8)})
        self.assertEqual([n for n in os.listdir(self.state) if n.startswith("tmp-")], [])
