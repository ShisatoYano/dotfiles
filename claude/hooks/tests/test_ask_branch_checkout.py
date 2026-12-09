"""Tests for ask-branch-checkout.py.

Expected verdicts come from the hook's docstring and guides/write-approval.md,
not from its code. Commands run against a throwaway repo, since whether
`git checkout <word>` switches branches depends on <word> being a ref.

Run from the repository root:
    python3 -m unittest discover -s claude/hooks/tests -v
"""
import os
import tempfile
import unittest

from hook_runner import bash, hook_path, make_repo, run_hook

HOOK = hook_path("ask-branch-checkout.py", "ASK_BRANCH_CHECKOUT_HOOK")

# Commands that create or switch the current branch. (why, command)
ASKED = [
    ("checkout of an existing branch", "git checkout feat"),
    ("checkout -b", "git checkout -b new"),
    ("checkout -B", "git checkout -B new"),
    ("checkout --orphan", "git checkout --orphan new"),
    ("checkout of the previous branch", "git checkout -"),
    ("switch", "git switch feat"),
    ("switch -c", "git switch -c new"),
    ("gh pr checkout", "gh pr checkout 5"),
    ("checkout through git -C", "git -C . checkout feat"),
    ("a switch after a harmless command", "git status && git switch feat"),
    ("a switch on the next line", "git status\ngit switch feat"),
    ("a switch after ||", "git status || git switch feat"),
    ("a switch after another command", "echo hi && git switch feat"),
    ("git -c takes a value before checkout", "git -c core.x=1 checkout feat"),
    ("a global flag without a value before checkout", "git --no-pager checkout feat"),
    ("a quoted branch name", 'git checkout "feat"'),
    # Issue #56: -b/-B and --orphan spelled the other ways git accepts, and hidden forms.
    ("checkout -b with its value attached", "git checkout -bnew"),
    ("checkout -b inside a cluster", "git checkout -qb new2"),
    ("checkout --orphan=<name>", "git checkout --orphan=orph"),
    ("switch after env", "env git switch feat"),
    ("switch in a subshell", "(git switch feat)"),
    ("switch in sh -c's string after timeout", "timeout 5 sh -c 'git switch feat'"),
    ("switch after a substitution whose heredoc has it's", 'git commit -m "$(cat <<\'EOF\'\nit\'s done\nEOF\n)" && git switch feat'),
    ("switch in a heredoc a shell reads through < <(...)", "bash < <(cat <<'EOF'\ngit switch feat\nEOF\n)"),
    ("switch in a heredoc a shell in docker reads", "docker exec -i c sh <<'EOF'\ngit switch feat\nEOF"),
]

# Commands that do not change the branch. (why, command)
PASSED = [
    ("restoring a path after -- is left to block-discard-changes", "git checkout -- file.txt"),
    ("lone word that is not a ref is a path", "git checkout file.txt"),
    ("path from a commit", "git checkout HEAD file.txt"),
    ("paths from a commit listed in a file", "git checkout feat --pathspec-from-file=list.txt"),
    ("other git commands", "git status"),
    ("the words after echo, not git", "echo checkout feat"),
    ("switch only inside a commit message", "git commit -m 'git switch feat'"),
    ("switch after ; inside a commit message", "git commit -m 'wip; git switch feat'"),
]


class AskBranchCheckoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.repo = make_repo(os.path.join(cls._tmp.name, "repo"), ("feat",))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def verdict(self, command):
        return run_hook(HOOK, bash(command, self.repo), self._tmp.name)

    def test_branch_changes_ask(self):
        for why, command in ASKED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "ask")

    def test_git_c_resolves_the_ref_in_that_repo(self):
        # From the parent directory, feat is a branch only inside the repo -C points at.
        self.assertEqual(run_hook(HOOK, bash(f"git -C {self.repo} checkout feat", self._tmp.name), self._tmp.name), "ask")

    def test_other_commands_pass(self):
        for why, command in PASSED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "pass")


if __name__ == "__main__":
    unittest.main()
