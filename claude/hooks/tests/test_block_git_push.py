"""Tests for block-git-push.py.

Expected verdicts come from the hook's docstring and rules/write-approval.md,
not from its code. Each case runs in a throwaway repo under a temporary HOME,
whose ~/dotfiles stands in for the dotfiles repo.

Run from the repository root:
    python3 -m unittest discover -s claude/hooks/tests -v
"""
import os
import tempfile
import unittest

from hook_runner import bash, git, hook_path, make_repo, run_hook

HOOK = hook_path("block-git-push.py", "BLOCK_GIT_PUSH_HOOK")

# Pushes that damage shared history or whose destination is unknown. (why, command)
BLOCKED = [
    ("force push by -f", "git push -f origin feat"),
    ("force push by a combined short flag", "git push -uf origin feat"),
    ("force push by --force-with-lease", "git push --force-with-lease origin feat"),
    ("force push by a +refspec", "git push origin +feat"),
    ("push to main", "git push origin main"),
    ("push to master", "git push origin feat:master"),
    ("push to main by its full ref", "git push origin HEAD:refs/heads/main"),
    ("push to what origin/HEAD points to", "git push origin develop"),
    ("delete by --delete", "git push origin --delete feat"),
    ("delete by -d", "git push -d origin feat"),
    ("delete by an empty source", "git push origin :feat"),
    ("delete by --prune", "git push --prune origin feat"),
    ("every branch by --all", "git push --all origin"),
    ("every branch by --branches", "git push --branches origin"),
    ("every ref by --mirror", "git push --mirror origin"),
    ("a blocked push after an allowed one", "git push origin feat && git push -f origin feat"),
    ("git -c takes a value before push", "git -c push.default=current push -f origin feat"),
    ("a push on the next line", "git status\ngit push -f origin feat"),
    ("a push after a pipe", "echo x | git push -f origin feat"),
    ("push to what another remote's HEAD points to", "git push up release"),
]

# Pushes the user approves one by one. (why, command)
ASKED = [
    ("push to a feature branch", "git push origin feat"),
    ("push of the current feature branch with no refspec", "git push"),
    ("push of HEAD on a feature branch", "git push -u origin HEAD"),
    # --repo takes "up" as its value, so feat:release is read as the remote and no refspec is left.
    ("--repo takes the next word as its value", "git push --repo up feat:release"),
]

# Text that only mentions git push. (why, command)
PASSED = [
    ("git push inside a commit message", "git commit -m 'git push -f origin main'"),
    ("git push after ; inside a commit message", "git commit -m 'wip; git push -f origin main'"),
    ("other git commands", "git status"),
]


class BlockGitPushTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.home = cls._tmp.name
        cls.repo = make_repo(os.path.join(cls.home, "work", "repo"), ("feat", "develop", "release"))
        git(cls.repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/develop")
        git(cls.repo, "remote", "add", "up", cls.repo + ".git")
        git(cls.repo, "fetch", "-q", "up")
        git(cls.repo, "symbolic-ref", "refs/remotes/up/HEAD", "refs/remotes/up/release")
        git(cls.repo, "checkout", "-q", "feat")
        cls.dotfiles = make_repo(os.path.join(cls.home, "dotfiles"), ("feat",))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def verdict(self, command, cwd=None):
        return run_hook(HOOK, bash(command, cwd or self.repo), self.home)

    def test_dangerous_pushes_are_blocked(self):
        for why, command in BLOCKED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "block")

    def test_other_pushes_ask(self):
        for why, command in ASKED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "ask")

    def test_mentions_pass(self):
        for why, command in PASSED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "pass")

    def test_push_with_no_refspec_on_main_is_blocked(self):
        main = make_repo(os.path.join(self.home, "work", "on-main"))
        self.assertEqual(self.verdict("git push", main), "block")

    def test_push_with_no_refspec_to_a_main_upstream_is_blocked(self):
        tracking = make_repo(os.path.join(self.home, "work", "tracking"))
        git(tracking, "checkout", "-q", "-b", "topic", "--track", "origin/main")
        self.assertEqual(self.verdict("git push", tracking), "block")

    def test_git_c_points_the_check_at_that_repo(self):
        # From the home directory (not a repo), -C must still find main as the default branch.
        self.assertEqual(self.verdict(f"git -C {self.repo} push origin main", self.home), "block")
        self.assertEqual(self.verdict(f"git -C {self.repo} push origin feat", self.home), "ask")

    def test_detached_head_without_destination_is_blocked(self):
        detached = make_repo(os.path.join(self.home, "work", "detached"))
        git(detached, "checkout", "-q", "--detach")
        for command in ("git push", "git push origin HEAD"):
            with self.subTest(command):
                self.assertEqual(self.verdict(command, detached), "block")

    def test_cd_in_the_same_command_blocks_unknown_destinations(self):
        for why, command in [
            ("no refspec after cd", f"cd {self.repo} && git push"),
            ("HEAD after cd", f"cd {self.repo} && git push origin HEAD"),
            ("no refspec after pushd", f"pushd {self.repo} && git push"),
            ("no refspec after popd", "popd && git push"),
            ("default branch after cd, even in dotfiles", f"cd {self.dotfiles} && git push origin main"),
        ]:
            with self.subTest(why):
                # Run from a feature-branch repo, where the same push without the cd would only ask.
                self.assertEqual(self.verdict(command, self.repo), "block")

    def test_dotfiles_default_branch_push_asks(self):
        self.assertEqual(self.verdict("git push origin main", self.dotfiles), "ask")
        self.assertEqual(self.verdict(f"git -C {self.dotfiles} push origin main", self.home), "ask")

    def test_dotfiles_force_push_stays_blocked(self):
        self.assertEqual(self.verdict("git push -f origin main", self.dotfiles), "block")
        self.assertEqual(self.verdict("git push origin --delete feat", self.dotfiles), "block")


if __name__ == "__main__":
    unittest.main()
