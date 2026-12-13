"""Tests for the allow paths of the branch, push, PR and worktree hooks, given this session's journal.

Run from the repository root:
    python3 -m unittest discover -s claude/hooks/tests -v
"""
import os
import unittest

from hook_runner import HOOKS_DIR, git, run_hook
from test_git_ops_journal import SESSION, JournalCase

BRANCH = os.path.join(HOOKS_DIR, "ask-branch-checkout.py")
PUSH = os.path.join(HOOKS_DIR, "block-git-push.py")
PR = os.path.join(HOOKS_DIR, "ask-pr-evidence.py")
WORKTREE = os.path.join(HOOKS_DIR, "ask-worktree-creation.py")
TRAILER = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"


class AutoGitOpsTest(JournalCase):
    def verdict(self, hook: str, command: str, cwd: str | None = None) -> str:
        payload = {"session_id": SESSION, "tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd or self.repo}
        return run_hook(hook, payload, self.home)

    def make_session_branch_with_claude_commit(self, name: str = "feat/a") -> None:
        git(self.repo, "fetch", "-q", "origin")
        git(self.repo, "remote", "set-head", "origin", "main")
        self.run_bash_between_hooks(f"git switch -q -c {name} origin/main")
        self.commit("a", TRAILER)

    def commit(self, name: str, *body: str) -> None:
        with open(os.path.join(self.repo, name), "w") as f:
            f.write(name)
        git(self.repo, "add", name)
        git(self.repo, "commit", "-q", "-m", name, *[a for b in body for a in ("-m", b)])

    def test_create_branch_needs_explicit_default_start(self):
        git(self.repo, "fetch", "-q", "origin")
        git(self.repo, "remote", "set-head", "origin", "main")
        self.assertEqual(self.verdict(BRANCH, "git switch -c feat/new origin/main"), "allow")
        self.assertEqual(self.verdict(BRANCH, "git switch -c feat/new"), "ask")
        self.assertEqual(self.verdict(BRANCH, "git switch -c feat/new main"), "ask")

    def test_create_branch_with_existing_remote_name_asks(self):
        git(self.repo, "fetch", "-q", "origin")
        git(self.repo, "remote", "set-head", "origin", "main")
        self.colleague_pushes("feat/taken")
        self.assertEqual(self.verdict(BRANCH, "git switch -c feat/taken origin/main"), "ask")

    def test_switch_back_needs_clean_tracked_files(self):
        self.make_session_branch_with_claude_commit()
        self.assertEqual(self.verdict(BRANCH, "git switch main"), "allow")
        self.assertEqual(self.verdict(BRANCH, f"cd '{self.repo}' && git switch main", cwd=self.home), "allow")
        with open(os.path.join(self.repo, "file.txt"), "a") as f:
            f.write("user edit\n")
        self.assertEqual(self.verdict(BRANCH, "git switch main"), "ask")

    def test_switch_to_branch_not_created_this_session_asks(self):
        git(self.repo, "branch", "carried-over")
        self.assertEqual(self.verdict(BRANCH, "git switch carried-over"), "ask")

    def test_push_of_own_branch_with_claude_commits_is_allowed(self):
        self.make_session_branch_with_claude_commit()
        self.assertEqual(self.verdict(PUSH, "git push -u origin feat/a"), "allow")
        self.assertEqual(self.verdict(PUSH, "git fetch -q origin && git push origin HEAD:feat/a"), "allow")

    def test_push_with_a_commit_not_by_claude_asks(self):
        self.make_session_branch_with_claude_commit()
        self.commit("b")
        self.assertEqual(self.verdict(PUSH, "git push -u origin feat/a"), "ask")

    def test_push_to_branch_not_created_this_session_asks(self):
        git(self.repo, "switch", "-q", "-c", "carried-over")
        self.commit("a", TRAILER)
        self.assertEqual(self.verdict(PUSH, "git push -u origin carried-over"), "ask")

    def test_blocks_still_win_on_own_branch(self):
        self.make_session_branch_with_claude_commit()
        self.assertEqual(self.verdict(PUSH, "git push --force origin feat/a"), "block")
        self.assertEqual(self.verdict(PUSH, "git push origin feat/a:main"), "block")

    def test_allow_never_covers_a_chained_command(self):
        self.make_session_branch_with_claude_commit()
        root = os.path.join(self.home, ".cache/claude-code/worktrees")
        cases = [
            (BRANCH, "git switch main && rm -f file.txt"),
            (PUSH, "git push -u origin feat/a && rm -f file.txt"),
            (PR, "gh pr create --fill --body '<!-- no-figure: docs -->' && rm -f file.txt"),
            (WORKTREE, f"git worktree add {root}/wt HEAD && rm -f file.txt"),
        ]
        for hook, command in cases:
            with self.subTest(hook=os.path.basename(hook)):
                self.assertNotEqual(self.verdict(hook, command), "allow")

    def test_spellings_that_change_what_runs_are_not_allowed(self):
        self.make_session_branch_with_claude_commit()
        root = os.path.join(self.home, ".cache/claude-code/worktrees")
        body = "--draft --title t --body '<!-- no-figure: docs -->'"
        cases = [
            (PUSH, "GIT_SSH_COMMAND=x git push -u origin feat/a"),
            (PUSH, "git -c core.sshCommand=x push -u origin feat/a"),
            (PUSH, "git --git-dir=/elsewhere/.git push -u origin feat/a"),
            (PUSH, "/tmp/evil/git push -u origin feat/a"),
            (PUSH, "git push -u origin feat/a > file.txt"),
            (PUSH, "git push"),
            (PUSH, "(cd /elsewhere); git push -u origin feat/a"),
            (PUSH, "cd sub && git push -u origin feat/a"),
            (BRANCH, "git fetch --upload-pack=x origin && git switch main"),
            (BRANCH, "git fetch origin feat/a:main && git switch main"),
            (PR, f"gh pr create -Rsomeone/else {body}"),
            (PR, f"GH_REPO=someone/else gh pr create {body}"),
            (WORKTREE, f"git worktree add -B main {root}/wt origin/main"),
            (WORKTREE, "git worktree add '~/.cache/claude-code/worktrees/wt' HEAD"),
        ]
        for hook, command in cases:
            with self.subTest(command=command):
                self.assertNotEqual(self.verdict(hook, command), "allow")

    def test_create_branch_with_uncommitted_changes_asks(self):
        git(self.repo, "fetch", "-q", "origin")
        git(self.repo, "remote", "set-head", "origin", "main")
        with open(os.path.join(self.repo, "file.txt"), "a") as f:
            f.write("user edit\n")
        self.assertEqual(self.verdict(BRANCH, "git switch -c feat/new origin/main"), "ask")

    def test_draft_pr_from_own_branch_with_evidence_is_allowed(self):
        self.make_session_branch_with_claude_commit()
        body = "--title t --body '<!-- no-figure: docs only -->'"
        self.assertEqual(self.verdict(PR, f"gh pr create --draft {body}"), "allow")
        self.assertEqual(self.verdict(PR, f"gh pr create --draft {body} --head carried-over"), "pass")
        self.assertEqual(self.verdict(PR, f"gh pr create {body}"), "ask")
        self.assertEqual(self.verdict(PR, "gh pr create --draft --title t --body x"), "ask")

    def test_worktree_under_the_fixed_root_is_allowed(self):
        root = os.path.join(self.home, ".cache/claude-code/worktrees")
        self.assertEqual(self.verdict(WORKTREE, f"git worktree add --detach {root}/wt HEAD"), "allow")
        self.assertEqual(self.verdict(WORKTREE, f"git worktree add {root}/wt"), "ask")
        self.assertEqual(self.verdict(WORKTREE, f"git worktree add {self.home}/elsewhere HEAD"), "ask")


if __name__ == "__main__":
    unittest.main()
