"""Tests for the allow paths of the push and PR hooks, given this session's journal.

Principles: 原則4「人間をボトルネックにさせない」, 原則5「失敗はルールではなく仕組みで防ぐ」

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import unittest

from .hook_runner import HOOKS_DIR, PLACES, git, location_places, run_hook
from .test_git_ops_journal import SESSION, JournalCase

PUSH = os.path.join(HOOKS_DIR, "block-git-push.py")
PR = os.path.join(HOOKS_DIR, "ask-pr-evidence.py")
TRAILER = "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
# Known misses: from another worktree, as session_branches matches the top of the worktree the branch was made in.
ALLOW_MISSES = {("worktree", "block-git-push.py"), ("worktree", "ask-pr-evidence.py")}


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
        cases = [
            (PUSH, "git push -u origin feat/a && rm -f file.txt"),
            (PR, "gh pr create --fill --body '<!-- no-figure: docs -->' && rm -f file.txt"),
        ]
        for hook, command in cases:
            with self.subTest(hook=os.path.basename(hook)):
                self.assertNotEqual(self.verdict(hook, command), "allow")

    def test_spellings_that_change_what_runs_are_not_allowed(self):
        self.make_session_branch_with_claude_commit()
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
            (PR, f"gh pr create -Rsomeone/else {body}"),
            (PR, f"GH_REPO=someone/else gh pr create {body}"),
        ]
        for hook, command in cases:
            with self.subTest(command=command):
                self.assertNotEqual(self.verdict(hook, command), "allow")

    def test_draft_pr_from_own_branch_with_evidence_is_allowed(self):
        self.make_session_branch_with_claude_commit()
        body = "--title t --body '<!-- no-figure: docs only -->'"
        self.assertEqual(self.verdict(PR, f"gh pr create --draft {body}"), "allow")
        self.assertEqual(self.verdict(PR, f"gh pr create --draft {body} --head carried-over"), "pass")
        self.assertEqual(self.verdict(PR, f"gh pr create {body}"), "ask")
        self.assertEqual(self.verdict(PR, "gh pr create --draft --title t --body x"), "ask")

    def test_the_forms_pull_request_tells_to_use_are_allowed(self):
        # pull-request「作成」7: each alone, push by git -C <repo>, the body file named without a variable.
        self.make_session_branch_with_claude_commit()
        body = os.path.join(self.home, "body.md")
        with open(body, "w") as f:
            f.write("<!-- no-figure: docs only -->\n")
        push = f"git -C '{self.repo}' push -u origin feat/a"
        create = f"gh pr create --draft --head feat/a --title t --body-file {body}"
        self.assertEqual(self.verdict(PUSH, push, cwd=self.home), "allow")
        self.assertEqual(self.verdict(PR, create), "allow")
        self.assertNotEqual(self.verdict(PUSH, f"{push} | tail -1", cwd=self.home), "allow")
        self.assertNotEqual(self.verdict(PR, f"B={body}; {create.replace(body, '$B')}"), "allow")

    def allow_matrix(self, cases: set) -> list[tuple[tuple[str, str], str]]:
        """The verdict for each (place, hook) in cases on a session branch made at the top of the repository."""
        top, *places = location_places(os.path.join(self.home, "loc"))
        self.run_bash_between_hooks(f"git switch -qc feat && git commit -q --allow-empty -m a -m '{TRAILER}' && git switch -q main", top.cwd)
        pr = "gh pr create --draft --head feat --title t --body '![a](b)'"
        results = []
        for place in [top, *places]:
            for hook, command in [(PUSH, f"{place.git} push -u origin feat"), (PR, pr)]:
                if (place.name, os.path.basename(hook)) in cases:
                    results.append(((place.name, os.path.basename(hook)), self.verdict(hook, command, place.cwd)))
        return results

    def test_session_branch_is_allowed_from_every_place_in_its_repository(self):
        # Branches are shared by every worktree. gh has no -C, and the bare repository is another one: not allowed.
        elsewhere = {("-C", "ask-pr-evidence.py"), ("bare", "block-git-push.py"), ("bare", "ask-pr-evidence.py")}
        cases = {(p, h) for p in PLACES for h in ("block-git-push.py", "ask-pr-evidence.py")}
        for case, verdict in self.allow_matrix(cases - ALLOW_MISSES):
            with self.subTest(case=case, verdict=verdict):
                self.assertEqual(verdict == "allow", case not in elsewhere)


def known_allow_miss(case: tuple[str, str]):
    @unittest.expectedFailure
    def test(self):
        [(_, verdict)] = self.allow_matrix({case})
        self.assertEqual(verdict, "allow")
    return test


for _case in sorted(ALLOW_MISSES):
    setattr(AutoGitOpsTest, f"test_known_miss_{_case[0]}_{_case[1].split('.')[0].replace('-', '_')}", known_allow_miss(_case))
