"""Tests for git-ops-journal.py (pre/post around a Bash call) and
report-git-ops.py (Stop): what gets journaled, that the reported undo command
really restores the remote, and that each change is reported once.

Principles: 原則4「人間をボトルネックにさせない」

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from .hook_runner import PLACES, SPELLINGS, git, has_branch, hook_path, location_cases, make_repo, run_hook_process

JOURNAL = hook_path("git-ops-journal.py", "GIT_OPS_JOURNAL_UNDER_TEST")
REPORT = hook_path("report-git-ops.py", "REPORT_GIT_OPS_UNDER_TEST")
SESSION = "s1"
# Known misses: a push into a bare repository from inside it, as pre() snapshots only what has --show-toplevel.
JOURNAL_MISSES = {("bare", s) for s in SPELLINGS if s != ".git"}


class JournalCase(unittest.TestCase):

    def setUp(self):
        self.home = tempfile.mkdtemp()
        self.repo = make_repo(os.path.join(self.home, "my repo"))
        self.calls = 0

    def tearDown(self):
        shutil.rmtree(self.home)

    def run_bash_between_hooks(self, command: str, cwd: str | None = None, meanwhile=None, waiting=None) -> subprocess.CompletedProcess:
        """waiting runs between the pre hook and the command, as others do while it waits for permission;
        meanwhile runs after the command and before the post hook, as a parallel session would."""
        cwd = cwd or self.repo
        self.calls += 1
        payload = {"session_id": SESSION, "tool_use_id": f"t{self.calls}", "tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}
        pre = run_hook_process_args(JOURNAL, "pre", payload, self.home)
        self.assertEqual((pre.returncode, pre.stdout), (0, ""))
        if waiting:
            waiting()
        env = dict(os.environ, HOME=self.home, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
                   GIT_AUTHOR_NAME="t", GIT_AUTHOR_EMAIL="t@example.com", GIT_COMMITTER_NAME="t", GIT_COMMITTER_EMAIL="t@example.com")
        r = subprocess.run(["bash", "-c", command], cwd=cwd, capture_output=True, text=True, env=env)
        if meanwhile:
            meanwhile()
        payload["tool_response"] = {"stdout": r.stdout, "stderr": r.stderr}
        post = run_hook_process_args(JOURNAL, "post", payload, self.home)
        self.assertEqual((post.returncode, post.stdout), (0, ""))
        return r

    def journal(self) -> list[dict]:
        path = os.path.join(self.home, ".local/state/claude-code/git-ops", f"{SESSION}.jsonl")
        if not os.path.exists(path):
            return []
        with open(path) as f:
            return [json.loads(line) for line in f]

    def stop(self) -> subprocess.CompletedProcess:
        return run_hook_process(REPORT, {"session_id": SESSION}, self.home)

    def report(self) -> str:
        """What a stop shows the user, "" for nothing; it never blocks the stop or talks to the model."""
        r = self.stop()
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        if not r.stdout:
            return ""
        shown = json.loads(r.stdout)
        self.assertEqual(list(shown), ["systemMessage"])
        return shown["systemMessage"]

    def undo_command(self, report: str, op: str) -> str:
        line = next(l for l in report.splitlines() if l.startswith(f"- {op}"))
        m = re.search(r"取り消し: `([^`]*)`", line)
        assert m, line
        return m.group(1)

    def remote_sha(self, branch: str) -> str:
        return git(self.repo + ".git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}") if branch_exists(self.repo + ".git", branch) else ""

    def colleague_pushes(self, branch: str = "main") -> str:
        other = os.path.join(self.home, "other")
        if not os.path.isdir(other):
            git(self.home, "clone", "-q", "-b", "main", self.repo + ".git", other)
        with open(os.path.join(other, "o"), "a") as f:
            f.write("o\n")
        git(other, "add", "o")
        git(other, "commit", "-qm", "other")
        git(other, "push", "-q", "origin", f"HEAD:{branch}")
        return git(other, "rev-parse", "HEAD")


class GitOpsJournalTest(JournalCase):
    def test_undo_restores_remote_after_push(self):
        before = git(self.repo, "rev-parse", "HEAD")
        self.run_bash_between_hooks("echo y > f2 && git add f2 && git commit -qm two && git push -q origin main")
        self.assertNotEqual(self.remote_sha("main"), before)
        [entry] = [e for e in self.journal() if e["op"] == "push"]
        self.assertEqual(entry["before"], before)

        report = self.report()
        self.run_bash_between_hooks(self.undo_command(report, "push"))
        self.assertEqual(self.remote_sha("main"), before)

    def test_undo_deletes_new_remote_branch(self):
        self.run_bash_between_hooks("git switch -qc feat/x && git push -q -u origin feat/x")
        self.assertTrue(self.remote_sha("feat/x"))
        report = self.report()
        self.assertIn("--delete feat/x", report)
        self.run_bash_between_hooks(self.undo_command(report, "push"))
        self.assertEqual(self.remote_sha("feat/x"), "")

    def test_rejected_push_is_not_journaled(self):
        self.colleague_pushes()
        r = self.run_bash_between_hooks("echo y > f2 && git add f2 && git commit -qm two && git push -q origin main")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual([e for e in self.journal() if e["op"] == "push"], [])

    def test_undo_after_pull_and_push_keeps_colleague_commit(self):
        theirs = self.colleague_pushes()
        self.run_bash_between_hooks("echo y > f2 && git add f2 && git commit -qm two && git pull -q --rebase origin main && git push -q origin main")
        self.run_bash_between_hooks(self.undo_command(self.report(), "push"))
        self.assertEqual(self.remote_sha("main"), theirs)

    def test_undo_keeps_what_a_colleague_pushed_while_the_call_waited(self):
        theirs = []
        self.run_bash_between_hooks("git commit -qm two --allow-empty && git pull -q --rebase origin main && git push -q origin main",
                                    waiting=lambda: theirs.append(self.colleague_pushes()))
        self.run_bash_between_hooks(self.undo_command(self.report(), "push"))
        self.assertEqual(self.remote_sha("main"), theirs[0])

    def test_undo_keeps_a_branch_a_colleague_created_while_the_call_waited(self):
        theirs = []
        self.run_bash_between_hooks("git switch -qc feat && git pull -q origin feat && git commit -qm mine --allow-empty && git push -q origin feat",
                                    waiting=lambda: theirs.append(self.colleague_pushes("feat")))
        report = self.report()
        self.assertNotIn("--delete", report)
        self.run_bash_between_hooks(self.undo_command(report, "push"))
        self.assertEqual(self.remote_sha("feat"), theirs[0])

    def colleague_script(self) -> str:
        """A command by which a colleague pushes to main in the middle of a call."""
        other = os.path.join(self.home, "other")
        if not os.path.isdir(other):
            git(self.home, "clone", "-q", "-b", "main", self.repo + ".git", other)
        self.script("colleague.sh", f"cd {shlex.quote(other)} && git pull -q && git commit -qm other --allow-empty && git push -q origin main")
        return "../colleague.sh"

    def test_undo_keeps_what_was_pulled_between_two_pushes(self):
        push = "git commit -qm mine --allow-empty && git push -q origin main"
        r = self.run_bash_between_hooks(f"{push} && {self.colleague_script()} && git pull -q --rebase origin main && {push}")
        self.assertEqual(r.returncode, 0, r.stderr)
        theirs = git(os.path.join(self.home, "other"), "rev-parse", "HEAD")
        self.run_bash_between_hooks(self.undo_command(self.report(), "push"))
        self.assertEqual(self.remote_sha("main"), theirs)

    def earlier_pull_and_push(self) -> str:
        """Reflog lines of earlier calls, and the commit the remote is at after them."""
        self.colleague_pushes()
        git(self.repo, "pull", "-q", "origin", "main")
        git(self.repo, "commit", "-qm", "earlier", "--allow-empty")
        git(self.repo, "push", "-q", "origin", "main")
        return git(self.repo, "rev-parse", "HEAD")

    def test_fetch_after_the_push_or_in_an_earlier_call_leaves_the_undo_as_it_was(self):
        before = self.earlier_pull_and_push()
        command = f"git commit -qm mine --allow-empty && git push -q origin main && {self.colleague_script()} && git fetch -q origin"
        r = self.run_bash_between_hooks(command)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.pushes(), [("main", before, git(self.repo, "rev-parse", "HEAD"))])

    def test_call_pending_with_push_lines_only_takes_no_earlier_fetch_for_its_own(self):
        before = self.earlier_pull_and_push()
        pending_dir = os.path.join(self.home, ".local/state/claude-code/git-ops/pending")

        def as_the_previous_version():
            [name] = os.listdir(pending_dir)
            path = os.path.join(pending_dir, name)
            with open(path) as f:
                pending = json.load(f)
            logs = pending.pop("reflogs", None) or pending["push_logs"]
            pending["push_logs"] = {root: {remote: [l for l in lines if "\tupdate by push" in l] for remote, lines in by.items()} for root, by in logs.items()}
            with open(path, "w") as f:
                json.dump(pending, f)

        self.run_bash_between_hooks("git commit -qm mine --allow-empty && git push -q origin main", meanwhile=as_the_previous_version)
        self.assertEqual(self.pushes(), [("main", before, git(self.repo, "rev-parse", "HEAD"))])

    def test_stash_push_with_pull_is_not_a_push(self):
        git(self.repo, "branch", "-q", "-u", "origin/main")
        self.colleague_pushes()
        with open(os.path.join(self.repo, "file.txt"), "a") as f:
            f.write("dirty\n")
        self.run_bash_between_hooks("git stash push -q && git pull -q --rebase && git stash pop -q")
        self.assertEqual([e for e in self.journal() if e["op"] == "push"], [])

    def test_unfetched_remote_branch_is_not_new(self):
        theirs = self.colleague_pushes("feat")
        self.run_bash_between_hooks("git switch -qc feat && git pull -q origin feat && echo a > a && git add a && git commit -qm a && git push -q origin feat")
        report = self.report()
        self.assertNotIn("--delete", report)
        self.run_bash_between_hooks(self.undo_command(report, "push"))
        self.assertEqual(self.remote_sha("feat"), theirs)

    def test_fetch_alongside_push_is_not_a_push(self):
        other = os.path.join(self.home, "other")
        git(self.home, "clone", "-q", "-b", "main", self.repo + ".git", other)
        git(other, "switch", "-qc", "theirs")
        git(other, "push", "-q", "origin", "theirs")
        self.run_bash_between_hooks("git fetch -q origin && git switch -qc feat/y && git push -q origin feat/y")
        self.assertEqual([e["branch"] for e in self.journal() if e["op"] == "push"], ["feat/y"])

    def worktree_on_feat(self) -> str:
        """The session's own worktree on feat, its main repository left on a branch of another session."""
        wt = os.path.join(self.home, "wt-feat")
        git(self.repo, "worktree", "add", "-q", "-b", "feat", wt)
        git(self.repo, "switch", "-qc", "work")
        return wt

    def feat_pushed(self) -> str:
        """A feat branch of our own on the remote, and the commit it is at."""
        git(self.repo, "switch", "-qc", "feat")
        git(self.repo, "commit", "-qm", "mine", "--allow-empty")
        git(self.repo, "push", "-q", "origin", "feat")
        return git(self.repo, "rev-parse", "HEAD")

    def pushes(self) -> list[tuple]:
        return [(e["branch"], e["before"], e["after"]) for e in self.journal() if e["op"] == "push"]

    def test_force_push_over_commits_never_fetched_is_journaled(self):
        # The tracking ref already holds what we send, so the push writes no reflog line.
        mine = self.feat_pushed()
        other = os.path.join(self.home, "other")
        git(self.home, "clone", "-q", "-b", "feat", self.repo + ".git", other)
        git(other, "commit", "-qm", "theirs", "--allow-empty")
        git(other, "push", "-q", "origin", "feat")
        theirs = self.remote_sha("feat")
        self.run_bash_between_hooks("git push -qf origin feat")
        self.assertEqual(self.pushes(), [("feat", theirs, mine)])

    def test_push_recreating_a_branch_deleted_on_the_remote_is_journaled_and_undone(self):
        mine = self.feat_pushed()
        git(self.repo + ".git", "branch", "-D", "feat")
        self.run_bash_between_hooks("git push -q origin feat")
        self.assertEqual(self.pushes(), [("feat", None, mine)])
        self.run_bash_between_hooks(self.undo_command(self.report(), "push"))
        self.assertEqual(self.remote_sha("feat"), "")

    def test_push_without_reflogs_is_journaled_and_undone(self):
        git(self.repo, "config", "core.logAllRefUpdates", "false")
        shutil.rmtree(os.path.join(self.repo, ".git", "logs"))
        before = git(self.repo, "rev-parse", "HEAD")
        self.run_bash_between_hooks("git commit -qm two --allow-empty && git push -q origin main")
        self.assertEqual(self.pushes(), [("main", before, git(self.repo, "rev-parse", "HEAD"))])
        self.run_bash_between_hooks(self.undo_command(self.report(), "push"))
        self.assertEqual(self.remote_sha("main"), before)

    def test_reflogs_kept_after_logging_is_turned_off_still_tell_a_fetch_from_a_push(self):
        git(self.repo, "config", "core.logAllRefUpdates", "false")

        def other_session():
            self.colleague_pushes()
            git(self.repo, "fetch", "-q", "origin")

        self.run_bash_between_hooks("git push -q origin main", meanwhile=other_session)
        self.assertEqual(self.journal(), [])

    def script(self, name: str, body: str) -> None:
        path = os.path.join(self.home, name)
        with open(path, "w") as f:
            f.write(f"#!/bin/sh\n{body}\n")
        os.chmod(path, 0o755)

    def test_switch_and_worktree_by_another_program_next_to_git_are_journaled(self):
        git(self.repo, "branch", "other")
        with open(os.path.join(self.repo, "Makefile"), "w") as f:
            f.write("sw:\n\tgit switch -q other\n")
        self.script("sw.sh", "exec git switch -q other")
        self.script("echo", "exec git switch -q other")  # a path, so not the echo known to switch nothing
        forms = ["../sw.sh && git status -s", "../echo && git status -s", "git stash list; make -s sw",
                 'B=other; C="git switch -q $B"; $C && git status -s', 'f() { git "$@"; }; f switch -q other; git status -s']
        for command in forms:
            with self.subTest(command=command):
                r = self.run_bash_between_hooks(command)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("switch", [e["op"] for e in self.journal()])
                self.run_bash_between_hooks(self.undo_command(self.report(), "切替"))
                self.assertEqual(git(self.repo, "symbolic-ref", "--short", "HEAD"), "main")
                self.report()
        self.script("wt.sh", "exec git worktree add -q --detach ../by-script")
        self.run_bash_between_hooks("../wt.sh && git status -s")
        self.run_bash_between_hooks(self.undo_command(self.report(), "worktree作成"))
        self.assertFalse(os.path.exists(os.path.join(self.home, "by-script")))

    def test_switch_next_to_programs_that_cannot_make_one_is_not_journaled(self):
        git(self.repo, "branch", "theirs")
        command = "cd . && pwd && echo x | grep x | head -1 | tail -1 | wc -l && ls && cat file.txt && for i in 1; do if true; then git status -s; fi; done"
        r = self.run_bash_between_hooks(command, meanwhile=lambda: git(self.repo, "switch", "-q", "theirs"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.journal(), [])

    def test_call_pending_from_the_previous_version_is_still_journaled(self):
        # The hooks were updated while the call ran: its pre hook saved none of the newer keys.
        pending_dir = os.path.join(self.home, ".local/state/claude-code/git-ops/pending")

        def drop_newer_keys():
            [name] = os.listdir(pending_dir)
            path = os.path.join(pending_dir, name)
            with open(path) as f:
                pending = json.load(f)
            for key in ("switches", "adds_worktree", "pulls", "reflogs"):
                pending.pop(key, None)
            with open(path, "w") as f:
                json.dump(pending, f)

        bindir = os.path.join(self.home, "bin")
        os.makedirs(bindir)
        flag = os.path.join(self.home, "fail-ls-remote")
        with open(os.path.join(bindir, "git"), "w") as f:  # fails ls-remote while the flag exists
            f.write(f'#!/bin/sh\ncase " $* " in *" ls-remote "*) [ -e {shlex.quote(flag)} ] && exit 1;; esac\nexec {shlex.quote(shutil.which("git"))} "$@"\n')
        os.chmod(os.path.join(bindir, "git"), 0o755)
        for branch, remote_answers in (("old1", True), ("old2", False)):
            with self.subTest(remote_answers=remote_answers):
                if not remote_answers:
                    open(flag, "w").close()
                with mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}):
                    self.run_bash_between_hooks(f"git switch -qc {branch} && git push -q origin {branch}", meanwhile=drop_newer_keys)
                self.assertEqual([(e["op"], e.get("verified")) for e in self.journal() if e.get("branch") == branch and e["op"] == "push"],
                                 [("push", remote_answers)])

    def test_rebase_pull_stopped_on_a_conflict_is_journaled_as_a_switch(self):
        self.colleague_pushes()
        with open(os.path.join(self.repo, "o"), "w") as f:
            f.write("mine\n")
        git(self.repo, "add", "o")
        git(self.repo, "commit", "-qm", "conflicting")
        r = self.run_bash_between_hooks("git pull -q --rebase origin main")
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual([(e["op"], e["from"], e["to"]) for e in self.journal()], [("switch", "main", None)])

    def commit_conflicting(self, text: str) -> None:
        with open(os.path.join(self.repo, "o"), "w") as f:
            f.write(f"{text}\n")
        git(self.repo, "add", "o")
        git(self.repo, "commit", "-qm", text)

    def status_command(self, report: str) -> str:
        [command] = re.findall(r"戻すなら `([^`]*)`", report)
        return command

    def assert_back_on(self, undo: str, branch: str) -> None:
        r = self.run_bash_between_hooks(undo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(git(self.repo, "symbolic-ref", "--short", "HEAD"), branch)
        self.assertFalse(os.path.isdir(os.path.join(self.repo, ".git", "rebase-merge")))
        self.assertFalse(os.path.isdir(os.path.join(self.repo, ".git", "rebase-apply")))

    def test_undo_of_a_rebase_pull_stopped_on_a_conflict_returns_to_the_branch(self):
        self.colleague_pushes()
        self.commit_conflicting("mine")
        mine = git(self.repo, "rev-parse", "HEAD")
        for pick in ("undo_command", "status_command"):
            with self.subTest(command=pick):
                self.assertNotEqual(self.run_bash_between_hooks("git pull -q --rebase origin main").returncode, 0)
                report = self.report()
                self.assertIn("(rebase 停止後の競合の解消と commit、追跡ファイルの未コミットの変更(add した新規ファイルを含む)は破棄されます)", report)
                undo = self.undo_command(report, "切替") if pick == "undo_command" else self.status_command(report)
                self.assert_back_on(undo, "main")
                self.assertEqual(git(self.repo, "rev-parse", "HEAD"), mine)
                self.report()

    def test_undo_of_a_stopped_rebase_of_another_branch_returns_to_where_the_call_started(self):
        git(self.repo, "switch", "-qc", "other")
        self.commit_conflicting("other")
        other = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "switch", "-q", "main")
        self.commit_conflicting("main")
        for backend, pick in (("--merge", "undo_command"), ("--apply", "undo_command"), ("--merge", "status_command")):
            with self.subTest(backend=backend, command=pick):
                self.assertNotEqual(self.run_bash_between_hooks(f"git rebase -q {backend} main other").returncode, 0)
                report = self.report()
                undo = self.undo_command(report, "切替") if pick == "undo_command" else self.status_command(report)
                self.assert_back_on(undo, "main")
                self.assertEqual(git(self.repo, "rev-parse", "other"), other)
                self.report()

    def test_status_after_a_detached_start_aborts_a_rebase_stopped_in_the_session(self):
        git(self.repo, "switch", "-qc", "other")
        self.commit_conflicting("other")
        git(self.repo, "switch", "-q", "main")
        self.commit_conflicting("main")
        git(self.repo, "switch", "-q", "--detach", "main~1")  # not where the rebase stops, so the status differs
        start = git(self.repo, "rev-parse", "HEAD")
        self.run_bash_between_hooks("git switch -q main")  # a rebase from a detached HEAD alone journals nothing
        self.report()
        self.assertNotEqual(self.run_bash_between_hooks("git rebase -q main other").returncode, 0)
        undo = self.status_command(self.report())
        self.assertIn("rebase --abort", undo)
        r = self.run_bash_between_hooks(undo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(git(self.repo, "rev-parse", "--abbrev-ref", "HEAD"), "HEAD")
        self.assertEqual(git(self.repo, "rev-parse", "HEAD"), start)
        self.assertFalse(os.path.isdir(os.path.join(self.repo, ".git", "rebase-merge")))

    def stop_rebase_before_the_session(self) -> None:
        """A rebase of two commits, the first conflict resolved and committed, the second still to come."""
        git(self.repo, "switch", "-qc", "other")
        self.commit_conflicting("other1")
        self.commit_conflicting("other2")
        git(self.repo, "switch", "-q", "main")
        self.commit_conflicting("main")
        self.assertNotEqual(subprocess.run(["git", "-C", self.repo, "rebase", "-q", "main", "other"], capture_output=True).returncode, 0)
        with open(os.path.join(self.repo, "o"), "w") as f:
            f.write("resolved\n")
        git(self.repo, "add", "o")
        git(self.repo, "commit", "-qm", "resolved")

    def assert_warns_without_a_command(self, report: str) -> None:
        self.assertNotIn("rebase --abort", report)
        changes, status = report.split("今の状態:\n")
        [switch] = [l for l in changes.splitlines() if l.startswith("- 切替")]
        [now] = status.splitlines()
        self.assertIn("戻すコマンドは出しません", switch)
        self.assertRegex(now, "戻すコマンドは出しません|セッション開始時と同じ")
        self.assertNotIn("`", switch + now)

    def test_no_command_for_a_rebase_stopped_before_the_session(self):
        for left_before, target in ((False, "{head}"), (False, "main~1"), (True, "main")):
            for turns in (1, 2):
                with self.subTest(left_before=left_before, target=target, turns=turns):
                    self.tearDown()
                    self.setUp()
                    self.stop_rebase_before_the_session()
                    detach = "git checkout -q --detach " + target.format(head=git(self.repo, "rev-parse", "HEAD"))
                    if left_before:
                        git(self.repo, "checkout", "-q", "main")
                        calls = [detach]
                    else:
                        calls = ["git checkout -q main", detach]
                    for i, call in enumerate(calls):
                        r = self.run_bash_between_hooks(call)
                        self.assertEqual(r.returncode, 0, r.stderr)
                        if turns == 2 or i == len(calls) - 1:
                            report = self.report()
                            self.assert_warns_without_a_command(report)
                    self.assertTrue(os.path.isdir(os.path.join(self.repo, ".git", "rebase-merge")))

    def test_start_recorded_without_the_rebase_state_gets_no_command_while_a_rebase_is_stopped(self):
        for rebase in (True, False):
            with self.subTest(rebase=rebase):
                self.tearDown()
                self.setUp()
                if rebase:
                    self.stop_rebase_before_the_session()
                    git(self.repo, "checkout", "-q", "main")
                self.run_bash_between_hooks("git checkout -q --detach main")
                meta = os.path.join(self.home, ".local/state/claude-code/git-ops", f"{SESSION}.meta.json")
                with open(meta) as f:
                    data = json.load(f)
                for first in data["start"].values():
                    first.pop("rebasing", None)
                with open(meta, "w") as f:
                    json.dump(data, f)
                report = self.report()
                if rebase:
                    self.assert_warns_without_a_command(report)
                else:
                    self.assertIn("switch main", self.status_command(report))

    def test_undo_restores_the_remote_after_a_force_push_over_a_commit_never_fetched(self):
        theirs = self.colleague_pushes()
        self.run_bash_between_hooks("git commit -qm two --allow-empty && git push -q -f origin main")
        undo = self.undo_command(self.report(), "push")
        r = self.run_bash_between_hooks(undo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.remote_sha("main"), theirs)

    def bare_clone(self, name: str) -> str:
        path = os.path.join(self.home, name)
        git(self.home, "clone", "-q", "--bare", self.repo + ".git", path)
        return path

    def push_elsewhere(self) -> str:
        """origin keeps fetching from repo.git and pushes to a mirror of it."""
        mirror = self.bare_clone("mirror.git")
        git(self.repo, "config", "remote.origin.pushurl", mirror)
        return mirror

    def undo_the_push(self) -> None:
        r = self.run_bash_between_hooks(self.undo_command(self.report(), "push"))
        self.assertEqual(r.returncode, 0, r.stderr)

    def assert_no_push_command(self, report: str) -> str:
        [line] = [l for l in report.splitlines() if l.startswith("- push")]
        self.assertIn("取り消しコマンドは出しません", line)
        self.assertNotIn("取り消し: `", line)
        self.assertNotRegex(line, "--force|--delete")
        return line

    def test_undo_restores_a_push_destination_behind_the_fetch_source(self):
        mirror = self.push_elsewhere()
        self.colleague_pushes()
        git(self.repo, "pull", "-q", "origin", "main")
        before = git(mirror, "rev-parse", "main")
        source = self.remote_sha("main")
        self.run_bash_between_hooks("git commit -qm two --allow-empty && git push -q origin main")
        self.undo_the_push()
        self.assertEqual(git(mirror, "rev-parse", "main"), before)
        self.assertEqual(self.remote_sha("main"), source)

    def test_undo_restores_a_push_destination_after_a_force_push_over_a_commit_never_fetched(self):
        mirror = self.push_elsewhere()
        other = os.path.join(self.home, "mirror-user")
        git(self.home, "clone", "-q", "-b", "main", mirror, other)
        git(other, "commit", "-qm", "theirs", "--allow-empty")
        git(other, "push", "-q", "origin", "main")
        theirs = git(mirror, "rev-parse", "main")
        self.run_bash_between_hooks("git commit -qm two --allow-empty && git push -q -f origin main")
        self.undo_the_push()
        self.assertEqual(git(mirror, "rev-parse", "main"), theirs)

    def test_undo_deletes_a_branch_new_on_the_push_destination_only(self):
        mirror = self.push_elsewhere()
        self.colleague_pushes("feat")
        theirs = self.remote_sha("feat")
        self.run_bash_between_hooks("git switch -qc feat && git commit -qm mine --allow-empty && git push -q origin feat")
        self.undo_the_push()
        self.assertFalse(branch_exists(mirror, "feat"))
        self.assertEqual(self.remote_sha("feat"), theirs)

    def test_no_command_for_a_push_to_several_destinations(self):
        for forced in (False, True):
            with self.subTest(forced=forced):
                self.tearDown()
                self.setUp()
                mirrors = [self.bare_clone("mirror1.git"), self.bare_clone("mirror2.git")]
                for mirror in mirrors:
                    git(self.repo, "config", "--add", "remote.origin.pushurl", mirror)
                before = self.remote_sha("main")
                r = self.run_bash_between_hooks(f"git commit -qm two --allow-empty && git push -q {'-f' if forced else ''} origin main")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertEqual([(e["branch"], e["before"]) for e in self.journal()], [("main", before)])
                self.assertIn("push先が複数", self.assert_no_push_command(self.report()))

    def test_no_command_when_a_commit_taken_in_during_the_call_may_not_be_what_the_push_replaced(self):
        # Spelled differently, the push URL may be the fetch source itself, where the colleague's commit would be lost.
        for same_repository in (True, False):
            with self.subTest(same_repository=same_repository):
                self.tearDown()
                self.setUp()
                dest = self.repo + ".git" if same_repository else self.bare_clone("mirror.git")
                git(self.repo, "config", "remote.origin.pushurl", "file://" + dest)
                theirs = []
                r = self.run_bash_between_hooks("git commit -qm two --allow-empty && git pull -q --rebase origin main && git push -q origin main",
                                                waiting=lambda: theirs.append(self.colleague_pushes()))
                self.assertEqual(r.returncode, 0, r.stderr)
                line = self.assert_no_push_command(self.report())
                self.assertIn(theirs[0][:8], line)

    def test_push_url_spelled_differently_keeps_the_command_when_nothing_was_taken_in(self):
        git(self.repo, "config", "remote.origin.pushurl", "file://" + self.repo + ".git")
        before = self.remote_sha("main")
        self.run_bash_between_hooks("git commit -qm two --allow-empty && git push -q origin main")
        self.undo_the_push()
        self.assertEqual(self.remote_sha("main"), before)

    def test_unanswered_push_destination_is_named_to_ask(self):
        mirror = self.push_elsewhere()
        bindir = os.path.join(self.home, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "git"), "w") as f:
            f.write(f'#!/bin/sh\ncase " $* " in *" ls-remote --heads "*) exit 1;; esac\nexec {shlex.quote(shutil.which("git"))} "$@"\n')
        os.chmod(os.path.join(bindir, "git"), 0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}):
            self.run_bash_between_hooks("git commit -qm two --allow-empty && git push -q origin main")
        [command] = re.findall(r"`([^`]*ls-remote[^`]*)`", self.report())
        r = self.run_bash_between_hooks(command)
        self.assertEqual(r.stdout.split()[0], git(mirror, "rev-parse", "main"), r.stderr)

    def test_no_command_for_a_push_url_git_would_rewrite_again(self):
        # ls-remote applies insteadOf to the resolved push URL once more and would read another repository.
        mirror = self.bare_clone("mirror.git")
        elsewhere = self.bare_clone("elsewhere.git")
        git(self.repo, "config", "remote.origin.pushurl", "alias:")
        git(self.repo, "config", f"url.{mirror}.insteadOf", "alias:")
        git(self.repo, "config", f"url.{elsewhere}.insteadOf", mirror)
        self.run_bash_between_hooks("git commit -qm two --allow-empty && git push -q origin main")
        self.assertEqual(git(mirror, "rev-parse", "main"), git(self.repo, "rev-parse", "HEAD"))
        self.assert_no_push_command(self.report())

    def test_no_command_when_the_call_changes_where_the_push_goes(self):
        for change in ("set the push URL", "unset the push URL", "set the URL"):
            with self.subTest(change=change):
                self.tearDown()
                self.setUp()
                if change == "unset the push URL":
                    self.push_elsewhere()
                    self.colleague_pushes()
                    git(self.repo, "pull", "-q", "origin", "main")
                    command = "git config --unset remote.origin.pushurl"
                elif change == "set the push URL":
                    command = f"git remote set-url --push origin {shlex.quote(self.bare_clone('mirror.git'))}"
                else:
                    command = f"git remote set-url origin {shlex.quote(self.bare_clone('mirror.git'))}"
                r = self.run_bash_between_hooks(f"{command} && git commit -qm two --allow-empty && git push -q origin main")
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("push先の設定が変わり", self.assert_no_push_command(self.report()))

    def test_no_command_when_the_push_destination_changes_before_the_report(self):
        self.push_elsewhere()
        self.run_bash_between_hooks("git commit -qm two --allow-empty && git push -q origin main")
        git(self.repo, "config", "--unset", "remote.origin.pushurl")
        self.assertIn("push先の設定が変わった", self.assert_no_push_command(self.report()))

    def test_push_url_is_not_kept_in_the_journal(self):
        mirror = self.bare_clone("secret-token.git")
        git(self.repo, "config", "remote.origin.pushurl", mirror)
        before = git(mirror, "rev-parse", "main")
        self.run_bash_between_hooks("git commit -qm two --allow-empty && git push -q origin main")
        self.assertTrue(self.journal())
        self.assertNotIn("secret-token", json.dumps(self.journal()))
        report = self.report()
        self.assertNotIn("secret-token", report)
        r = self.run_bash_between_hooks(self.undo_command(report, "push"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(git(mirror, "rev-parse", "main"), before)

    def test_undo_commands_are_unchanged_after_a_finished_rebase_and_with_the_commit_at_hand(self):
        git(self.repo, "branch", "other")
        before = git(self.repo, "rev-parse", "HEAD")
        repo = shlex.quote(os.path.realpath(self.repo))
        self.run_bash_between_hooks("git commit -qm two --allow-empty && git push -q origin main && git rebase -q HEAD other")
        after = self.remote_sha("main")
        report = self.report()
        self.assertEqual(self.undo_command(report, "切替"), f"git -C {repo} switch main")
        self.assertEqual(self.status_command(report), f"git -C {repo} switch main")
        self.assertEqual(self.undo_command(report, "push"),
                         f"git -C {repo} push --force-with-lease=main:{after} origin {before}:refs/heads/main")
        self.assertNotIn("破棄", report)

    def test_detach_another_session_makes_during_a_pull_is_not_journaled(self):
        r = self.run_bash_between_hooks("git pull -q origin main", meanwhile=lambda: git(self.repo, "switch", "-q", "--detach"))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.journal(), [])

    def test_another_sessions_switch_and_pull_during_a_push_are_not_journaled(self):
        wt = self.worktree_on_feat()

        def other_session():
            self.colleague_pushes()
            git(self.repo, "switch", "-q", "main")
            git(self.repo, "pull", "-q", "origin", "main")

        r = self.run_bash_between_hooks(f"git -C {shlex.quote(wt)} push -q -u origin feat", meanwhile=other_session)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual([(e["op"], e.get("branch")) for e in self.journal()], [("push", "feat")])
        report = self.report()
        self.assertNotIn("origin:main", report)
        self.assertNotIn("切替", report)

    def test_own_push_keeps_its_sha_when_others_move_the_branch_on(self):
        self.run_bash_between_hooks("git switch -qc feat && git push -q origin feat")
        self.report()

        def other_session():
            self.colleague_pushes("feat-theirs")
            other = os.path.join(self.home, "other")
            git(other, "fetch", "-q", "origin")
            git(other, "switch", "-qc", "on-feat", "origin/feat")
            git(other, "commit", "-qm", "theirs on top", "--allow-empty")
            git(other, "push", "-q", "origin", "HEAD:feat")
            git(self.repo, "fetch", "-q", "origin")

        before = git(self.repo, "rev-parse", "HEAD")
        self.run_bash_between_hooks("git commit -qm mine --allow-empty && git push -q origin feat", meanwhile=other_session)
        mine, theirs = git(self.repo, "rev-parse", "HEAD"), self.remote_sha("feat")
        self.assertNotEqual(mine, theirs)
        [entry] = [e for e in self.journal() if e["op"] == "push" and e["before"]]
        self.assertEqual((entry["before"], entry["after"]), (before, mine))
        r = self.run_bash_between_hooks(self.undo_command(self.report(), "push"))
        self.assertNotEqual(r.returncode, 0)
        self.assertEqual(self.remote_sha("feat"), theirs)

    def test_push_without_the_remote_answering_is_told_from_a_pull_by_the_reflog(self):
        # ls-remote fails, so only the tracking refs' reflogs are left to tell this call's push.
        bindir = os.path.join(self.home, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "git"), "w") as f:
            f.write(f'#!/bin/sh\ncase " $* " in *" ls-remote "*) exit 1;; esac\nexec {shlex.quote(shutil.which("git"))} "$@"\n')
        os.chmod(os.path.join(bindir, "git"), 0o755)
        wt = self.worktree_on_feat()

        def other_session():
            self.colleague_pushes()
            git(self.repo, "fetch", "-q", "origin")
            self.colleague_pushes("feat-theirs")
            other = os.path.join(self.home, "other")
            git(other, "fetch", "-q", "origin")
            git(other, "push", "-qf", "origin", "HEAD:feat")
            git(self.repo, "fetch", "-q", "origin")

        with mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}):
            self.run_bash_between_hooks(f"git -C {shlex.quote(wt)} push -q origin feat", meanwhile=other_session)
        [entry] = self.journal()
        self.assertEqual((entry["op"], entry["branch"], entry["after"], entry["verified"]),
                         ("push", "feat", git(wt, "rev-parse", "HEAD"), False))

    def test_commit_pulled_while_the_remote_does_not_answer_is_what_the_push_replaced(self):
        bindir = os.path.join(self.home, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "git"), "w") as f:
            f.write(f'#!/bin/sh\ncase " $* " in *" ls-remote "*) exit 1;; esac\nexec {shlex.quote(shutil.which("git"))} "$@"\n')
        os.chmod(os.path.join(bindir, "git"), 0o755)
        theirs = []
        with mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}):
            self.run_bash_between_hooks("git commit -qm two --allow-empty && git pull -q --rebase origin main && git push -q origin main",
                                        waiting=lambda: theirs.append(self.colleague_pushes()))
        [entry] = self.journal()
        self.assertEqual((entry["before"], entry["verified"]), (theirs[0], False))

    def test_earlier_push_is_not_taken_for_new_when_the_reflog_could_not_be_read_before(self):
        # Only the pre hook fails to read it; the older push would then look like this call's.
        git(self.repo, "commit", "-qm", "earlier", "--allow-empty")
        git(self.repo, "push", "-q", "origin", "main")
        self.colleague_pushes()
        bindir = os.path.join(self.home, "bin")
        os.makedirs(bindir)
        flag = os.path.join(self.home, "fail-log")
        with open(os.path.join(bindir, "git"), "w") as f:
            f.write(f'#!/bin/sh\ncase " $* " in *" log -g "*) [ -e {shlex.quote(flag)} ] && exit 1;; esac\nexec {shlex.quote(shutil.which("git"))} "$@"\n')
        os.chmod(os.path.join(bindir, "git"), 0o755)
        open(flag, "w").close()
        with mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}):
            self.run_bash_between_hooks(f"rm {shlex.quote(flag)} && git push -q origin main")
        self.assertEqual(self.journal(), [])

    def test_push_to_a_url_without_a_tracking_ref_is_journaled(self):
        url = shlex.quote(self.repo + ".git")
        self.run_bash_between_hooks(f"git commit -qm two --allow-empty && git push -q {url} main")
        self.assertEqual([(e["op"], e["branch"], e["after"]) for e in self.journal()],
                         [("push", "main", git(self.repo, "rev-parse", "HEAD"))])

    def test_worktree_another_session_adds_meanwhile_is_not_journaled(self):
        commands = ["git status", "git fetch -q", "git pull -q origin main", "git commit -qm none --allow-empty",
                    "git push -q origin main", "git switch -q main", "git checkout -q main", "git branch --show-current",
                    "git worktree list", "git stash list", "git rebase -q HEAD"]
        for i, command in enumerate(commands):
            with self.subTest(command=command):
                theirs = os.path.join(self.home, f"wt-theirs{i}")
                r = self.run_bash_between_hooks(command, meanwhile=lambda: git(self.repo, "worktree", "add", "-q", "--detach", theirs))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertNotIn("worktree_add", [e["op"] for e in self.journal()])

    def test_switch_another_session_makes_meanwhile_is_not_journaled(self):
        # Also with words bash expands, which decide nothing about a command that can't switch.
        commands = ["git status", "git fetch -q", "git pull -q origin main", 'git commit -qm "$(echo none)" --allow-empty',
                    "git push -q origin main", "git add -A", "git log -1", "git merge -q HEAD", "git reset -q",
                    "git branch --show-current", "git worktree list", "git stash list", "git status && git diff"]
        for i, command in enumerate(commands):
            with self.subTest(command=command):
                git(self.repo, "branch", f"theirs{i}")  # an existing one, so the switch is the only change
                r = self.run_bash_between_hooks(command, meanwhile=lambda: git(self.repo, "switch", "-q", f"theirs{i}"))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertNotIn("switch", [e["op"] for e in self.journal()])

    def test_every_switching_form_is_journaled_and_undone(self):
        bindir = os.path.join(self.home, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "gh"), "w") as f:  # stands for gh pr checkout, which switches through git
            f.write('#!/bin/sh\nexec git switch -q other\n')
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        git(self.repo, "branch", "other")
        git(self.repo, "config", "alias.sw", "switch")
        with open(os.path.join(self.repo, "file.txt"), "a") as f:
            f.write("dirty\n")
        git(self.repo, "stash")
        forms = ["git switch -q other", "git checkout -q other", f"PATH={bindir}:$PATH; gh pr checkout 1",
                 "git status && git switch -q other", "git sw -q other", "git rebase -q HEAD other",
                 "git bisect start -q && git bisect bad -q other 2>/dev/null; git switch -q other",
                 "git switch -q --detach"]
        for command in forms:
            with self.subTest(command=command):
                r = self.run_bash_between_hooks(command)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn("switch", [e["op"] for e in self.journal()])
                undo = self.run_bash_between_hooks(self.undo_command(self.report(), "切替"))
                self.assertEqual(undo.returncode, 0, undo.stderr)
                self.assertEqual(git(self.repo, "symbolic-ref", "--short", "HEAD"), "main")
                git(self.repo, "bisect", "reset")
                self.report()
        for command in ("git stash branch from-stash", "git branch -m renamed"):
            with self.subTest(command=command):
                r = self.run_bash_between_hooks(command)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(self.report())

    def test_own_worktree_is_journaled_and_undone(self):
        for i, command in enumerate(["git worktree add -q --detach ../own0", "git status && git worktree add -q --detach ../own1",
                                     "git -C . worktree add -q --detach ../own2"]):
            with self.subTest(command=command):
                self.run_bash_between_hooks(command)
                path = os.path.realpath(os.path.join(self.home, f"own{i}"))
                self.assertIn(path, [e.get("path") for e in self.journal() if e["op"] == "worktree_add"])
                undo = self.run_bash_between_hooks(self.undo_command(self.report(), "worktree作成"))
                self.assertEqual(undo.returncode, 0, undo.stderr)
                self.assertFalse(os.path.exists(path))

    def test_create_branch_reports_start_branch(self):
        self.run_bash_between_hooks("git switch -qc feat/z")
        self.assertEqual([e["op"] for e in self.journal()], ["create_branch"])
        report = self.report()
        self.assertIn("セッション開始時は main", report)
        self.assertIn(f"git -C '{os.path.realpath(self.repo)}' switch main", report)

    def test_every_branch_creating_form_is_journaled(self):
        # Also through git -C, a shell wrapper, an alias and a word bash expands.
        git(self.repo, "config", "alias.nb", "switch -c")
        forms = [
            ("git branch b1", "b1"),
            ("git switch -qc b2", "b2"),
            ("git checkout -qb b3", "b3"),
            ("git worktree add -q -b b4 ../wt4", "b4"),
            ("git -C ../wt4 switch -qc b5", "b5"),
            ("git status && bash -c 'git branch b6'", "b6"),
            ("git nb b7", "b7"),
            ("op=add; git worktree \"$op\" -b b8 ../wt8", "b8"),
        ]
        for command, branch in forms:
            with self.subTest(command=command):
                self.run_bash_between_hooks(command)
                self.assertIn(branch, [e["branch"] for e in self.journal() if e["op"] == "create_branch"])

    def test_push_into_itself_and_interactive_rebase_are_journaled(self):
        # A push to this repository by any path, URL or remote, and the commands a rebase todo runs.
        git(self.repo, "config", "remote.self.url", ".")
        git(self.repo, "worktree", "add", "-q", "--detach", "../wt")
        git(self.repo, "commit", "-qm", "second", "--allow-empty")
        forms = [
            ("git push -q .git HEAD:refs/heads/p2", "p2"),
            ("git push -q self HEAD:refs/heads/p4", "p4"),
            (f"git push -q {shlex.quote('file://' + os.path.realpath(self.repo))} HEAD:refs/heads/p5", "p5"),
            ("git push -q ../wt HEAD:refs/heads/p6", "p6"),
            ("GIT_SEQUENCE_EDITOR=\"sed -i '1i exec git branch p15'\" git rebase -q -i HEAD~1", "p15"),
            ("git -c sequence.editor=\"sed -i '1i exec git branch p16'\" rebase -q -i HEAD~1", "p16"),
            ("GIT_SEQUENCE_EDITOR=\"sed -i '1i exec git branch p17'\" git rebase -iq HEAD~1", "p17"),
            ("GIT_SEQUENCE_EDITOR=\"sed -i '1i exec git branch p18'\" git rebase -q --interactive HEAD~1", "p18"),
        ]
        for command, branch in forms:
            with self.subTest(command=command):
                r = self.run_bash_between_hooks(command)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(branch, [e["branch"] for e in self.journal() if e["op"] == "create_branch"])

    def test_push_into_itself_from_a_subdirectory_is_journaled(self):
        # git resolves a relative path, given or a remote's URL, from the top of the worktree, not the cwd.
        git(self.repo, "config", "remote.self.url", ".")
        git(self.repo, "worktree", "add", "-q", "--detach", "../wt")
        sub = os.path.join(self.repo, "sub")
        os.makedirs(sub)
        forms = [
            ("git push -q . HEAD:refs/heads/q1", sub, "q1"),
            ("git push -q ../wt HEAD:refs/heads/q8", sub, "q8"),
            ("git -C sub push -q . HEAD:refs/heads/q9", self.repo, "q9"),
            ("git push -q self HEAD:refs/heads/q10", sub, "q10"),
        ]
        for command, cwd, branch in forms:
            with self.subTest(command=command):
                r = self.run_bash_between_hooks(command, cwd=cwd)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(branch, [e["branch"] for e in self.journal() if e["op"] == "create_branch"])

    def journal_matrix(self, cases: set) -> list[tuple[tuple[str, str], bool, bool]]:
        """For each (place, spelling) in cases: whether the push was journaled, and whether git made the branch."""
        results = []
        for i, (place, spelling, target) in enumerate(location_cases(os.path.join(self.home, "loc"))):
            if (place.name, spelling) in cases:
                self.run_bash_between_hooks(f"{place.git} push -q {shlex.quote(target)} HEAD:refs/heads/m{i}", cwd=place.cwd)
                journaled = f"m{i}" in [e["branch"] for e in self.journal() if e["op"] == "create_branch"]
                results.append(((place.name, spelling), journaled, has_branch(place.repo, f"m{i}")))
        return results

    def test_push_into_itself_is_journaled_by_every_spelling_from_every_place(self):
        # Expected from git: journaled exactly when the push made the branch in the repository it ran in.
        for case, journaled, made in self.journal_matrix({(p, s) for p in PLACES for s in SPELLINGS} - JOURNAL_MISSES):
            with self.subTest(case=case):
                self.assertEqual(journaled, made)

    def test_push_by_an_insteadof_alias_and_a_resumed_rebase_are_journaled(self):
        # git rewrites a URL by url.<base>.insteadOf and pushInsteadOf, and a resumed rebase runs the todo's exec lines.
        me = os.path.realpath(self.repo)
        git(self.repo, "config", f"url.{me}.insteadOf", "me:")
        git(self.repo, "config", f"url.{me}.pushInsteadOf", "pme:")
        git(self.repo, "config", "remote.al.url", "me:")
        git(self.repo, "config", "remote.pal.url", "pme:")
        git(self.repo, "commit", "-qm", "second", "--allow-empty")
        forms = [
            ("git push -q me: HEAD:refs/heads/a1", "a1"),
            ("git push -q pme: HEAD:refs/heads/a2", "a2"),
            ("git push -q al HEAD:refs/heads/a3", "a3"),
            ("git push -q pal HEAD:refs/heads/a4", "a4"),
        ]
        for command, branch in forms:
            with self.subTest(command=command):
                r = self.run_bash_between_hooks(command)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(branch, [e["branch"] for e in self.journal() if e["op"] == "create_branch"])
        resumes = [
            ("git rebase --continue", "a5"),
            ("git rebase --skip", "a6"),
            ("git rebase --cont", "a7"),
            ("GIT_SEQUENCE_EDITOR='git branch a8; :' git rebase --edit-todo", "a8"),
        ]
        for command, branch in resumes:
            with self.subTest(command=command):
                # The rebase stops in a call of its own, with the exec line still in its todo.
                stop = f"GIT_SEQUENCE_EDITOR=\"sed -i -e '1i break' -e '1i exec git branch {branch}'\" git rebase -q -i HEAD~1"
                self.assertEqual(self.run_bash_between_hooks(stop).returncode, 0)
                self.assertFalse(branch_exists(self.repo, branch))
                r = self.run_bash_between_hooks(command)
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertIn(branch, [e["branch"] for e in self.journal() if e["op"] == "create_branch"])
                if os.path.isdir(os.path.join(self.repo, ".git", "rebase-merge")):  # --edit-todo leaves the rebase stopped
                    git(self.repo, "rebase", "--abort")

    def test_push_by_an_alias_for_elsewhere_meanwhile_is_not_journaled(self):
        other = os.path.join(self.home, "wt-other")
        git(self.repo, "worktree", "add", "-q", "--detach", other)
        git(self.repo, "config", f"url.{self.repo}.git.insteadOf", "up:")
        git(self.repo, "config", f"url.{self.repo}.git.pushInsteadOf", "pup:")
        git(self.repo, "config", "remote.pal.url", "pup:")
        for i, command in enumerate(["git push -q up: main", "git push -q pup: main", "git push -q pal main"]):
            with self.subTest(command=command):
                theirs = f"theirs{i}"
                r = self.run_bash_between_hooks(command, meanwhile=lambda: git(other, "switch", "-qc", theirs))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(branch_exists(self.repo, theirs))
                self.assertNotIn(theirs, [e.get("branch") for e in self.journal()])

    def test_push_whose_url_git_cannot_show_falls_back_to_the_configured_url(self):
        # When `git remote show` fails, a remote's configured URL is taken unrewritten and an alias is not resolved.
        bindir = os.path.join(self.home, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "git"), "w") as f:
            f.write(f'#!/bin/sh\ncase " $* " in *" remote show "*) exit 1;; esac\nexec {shlex.quote(shutil.which("git"))} "$@"\n')
        os.chmod(os.path.join(bindir, "git"), 0o755)
        git(self.repo, "config", "remote.self.url", ".")
        git(self.repo, "config", f"url.{os.path.realpath(self.repo)}.insteadOf", "me:")
        with mock.patch.dict(os.environ, {"PATH": f"{bindir}:{os.environ['PATH']}"}):
            self.assertNotEqual(self.run_bash_between_hooks("git remote show -n self").returncode, 0)
            for command, branch, journaled in [("git push -q self HEAD:refs/heads/f1", "f1", True), ("git push -q me: HEAD:refs/heads/f2", "f2", False)]:
                with self.subTest(command=command):
                    r = self.run_bash_between_hooks(command)
                    self.assertEqual(r.returncode, 0, r.stderr)
                    self.assertTrue(branch_exists(self.repo, branch))
                    self.assertEqual(branch in [e["branch"] for e in self.journal() if e["op"] == "create_branch"], journaled)

    def test_push_elsewhere_and_plain_rebase_meanwhile_is_not_journaled(self):
        other = os.path.join(self.home, "wt-other")
        git(self.repo, "worktree", "add", "-q", "--detach", other)
        git(self.repo, "commit", "-qm", "second", "--allow-empty")
        git(self.repo, "config", "remote.mirror.url", self.repo + ".git")
        commands = [f"git push -q {shlex.quote(self.repo + '.git')} main", f"git push -q {shlex.quote('file://' + self.repo + '.git')} main",
                    "git push -q mirror main", "git rebase -q -Xtheirs HEAD~1", "git rebase -q -s ort HEAD~1"]
        for i, command in enumerate(commands):
            with self.subTest(command=command):
                theirs = f"theirs{i}"
                r = self.run_bash_between_hooks(command, meanwhile=lambda: git(other, "switch", "-qc", theirs))
                self.assertEqual(r.returncode, 0, r.stderr)
                self.assertTrue(branch_exists(self.repo, theirs))
                self.assertNotIn(theirs, [e.get("branch") for e in self.journal()])

    def test_branch_another_worktree_creates_meanwhile_is_not_journaled(self):
        other = os.path.join(self.home, "wt-other")
        git(self.repo, "worktree", "add", "-q", "--detach", other)
        commands = ["git status", "git commit -qm none --allow-empty", "git push -q origin main",
                    "git branch --show-current", "git worktree list", "git tag -a v0 -m v0"]
        for i, command in enumerate(commands):
            with self.subTest(command=command):
                theirs = f"theirs{i}"
                self.run_bash_between_hooks(command, meanwhile=lambda: git(other, "switch", "-qc", theirs))
                self.assertTrue(branch_exists(self.repo, theirs))
                self.assertNotIn(theirs, [e.get("branch") for e in self.journal()])
        self.assertNotIn("theirs", self.report())

    def test_detached_start_returns_by_sha(self):
        head = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "switch", "-q", "--detach")
        self.run_bash_between_hooks("git switch -qc feat/d")
        self.assertIn(f"switch --detach {head}", self.report())

    def test_switches_in_a_turn_report_as_one_line(self):
        git(self.repo, "branch", "other")
        self.run_bash_between_hooks("git switch -q other")
        self.run_bash_between_hooks("git switch -q main")
        self.run_bash_between_hooks("git switch -q other")
        report = self.report()
        self.assertEqual(report.count("- 切替"), 1)
        self.assertIn("切替(3回) main → other", report)

    def test_report_is_shown_with_the_undo_and_the_current_state(self):
        self.run_bash_between_hooks("git switch -qc feat/m")
        report = self.report()
        repo = os.path.realpath(self.repo)
        quoted = shlex.quote(repo)
        self.assertIn(f"[{repo}]\n- ブランチ作成 feat/m", report)
        self.assertIn(f"取り消し: `git -C {quoted} switch main && git -C {quoted} branch -D feat/m`", report)
        self.assertIn(f"今の状態:\n- {repo}: 今のブランチ feat/m(セッション開始時は main。", report)

    def test_each_change_reported_once(self):
        self.assertEqual(self.report(), "")
        self.run_bash_between_hooks("git switch -qc feat/w")
        self.assertIn("feat/w", self.report())
        self.assertEqual(self.report(), "")
        self.run_bash_between_hooks("git status")
        self.assertEqual(self.report(), "")

    def test_report_that_fails_shows_nothing_and_stays_unreported(self):
        self.run_bash_between_hooks("git switch -qc feat/e")
        path = os.path.join(self.home, ".local/state/claude-code/git-ops", f"{SESSION}.jsonl")
        with open(path) as f:
            good = f.read()
        with open(path, "w") as f:
            f.write(good + '{"op": "push"}\n')  # no remote or branch, so describing it raises
        self.assertEqual(self.report(), "")
        with open(path, "w") as f:
            f.write(good)
        self.assertIn("feat/e", self.report())

    def test_every_pr_create_form_is_reported_from_outside_a_repo_too(self):
        bindir = os.path.join(self.home, "bin")
        os.makedirs(bindir)
        with open(os.path.join(bindir, "gh"), "w") as f:
            f.write("#!/bin/sh\necho https://github.com/o/r/pull/7\n")
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        outside = os.path.join(self.home, "outside")
        os.makedirs(outside)
        self.run_bash_between_hooks("git switch -qc feat/pr")
        self.run_bash_between_hooks(f"PATH={bindir}:$PATH; gh pr create --fill", cwd=outside)
        report = self.report()
        self.assertIn("ブランチ作成 feat/pr", report)
        self.assertIn("gh pr close https://github.com/o/r/pull/7", report)
        for form in ("gh pr new --fill", "gh -R o/r pr create --fill", "gh --repo o/r pr new --fill"):
            with self.subTest(form=form):
                self.run_bash_between_hooks(f"PATH={bindir}:$PATH; {form}")
                self.assertIn("gh pr close https://github.com/o/r/pull/7", self.report())

    def test_fails_open(self):
        for args in (["pre"], ["post"], ["bogus"]):
            r = subprocess.run([sys.executable, JOURNAL, *args], input="not json", capture_output=True, text=True,
                               env=dict(os.environ, HOME=self.home), timeout=30)
            self.assertEqual((r.returncode, r.stdout), (0, ""))
        self.run_bash_between_hooks("ls")
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local/state/claude-code/git-ops/pending/s1-t1.json")))
        self.assertEqual(self.stop().returncode, 0)


def known_journal_miss(case: tuple[str, str]):
    @unittest.expectedFailure
    def test(self):
        [(_, journaled, made)] = self.journal_matrix({case})
        self.assertEqual(journaled, made)
    return test


for _case in sorted(JOURNAL_MISSES):
    setattr(GitOpsJournalTest, f"test_known_miss_{_case[0]}_{_case[1].replace('.', 'dot').replace('/', 'slash').replace('-', '_')}", known_journal_miss(_case))


def run_hook_process_args(hook: str, mode: str, payload: dict, home: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, hook, mode], input=json.dumps(payload), capture_output=True, text=True,
                          timeout=30, env=dict(os.environ, HOME=home))


def branch_exists(bare: str, branch: str) -> bool:
    return subprocess.run(["git", "-C", bare, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], capture_output=True).returncode == 0
