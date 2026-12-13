"""Tests for block-discard-changes.py.

Expected verdicts come from the hook's docstring, not from its code. Commands
run against a throwaway repo, since whether `git checkout <word>` restores files
depends on <word> being a ref.

Run from the repository root:
    python3 -m unittest discover -s claude/hooks/tests -v
"""
import os
import tempfile
import unittest

from hook_runner import bash, hook_path, make_repo, run_hook

HOOK = hook_path("block-discard-changes.py", "BLOCK_DISCARD_CHANGES_HOOK")

# Commands that throw away working-tree changes. (why, command)
BLOCKED = [
    ("checkout of a path after --", "git checkout -- file.txt"),
    ("checkout of a lone path that is not a ref", "git checkout file.txt"),
    ("checkout of a path from a commit", "git checkout HEAD file.txt"),
    ("restore", "git restore file.txt"),
    ("restore of both index and worktree", "git restore --staged --worktree file.txt"),
    ("reset --hard", "git reset --hard"),
    ("bare stash", "git stash"),
    ("stash push", "git stash push -m wip"),
    ("stash drop", "git stash drop"),
    ("clean -f", "git clean -f"),
    ("clean with combined flags", "git clean -fd"),
    ("clean --force", "git clean --force"),
    ("restore through git -C", "git -C . restore file.txt"),
    ("a discard after a harmless command", "git status && git restore file.txt"),
    ("a discard on the next line", "git status\ngit reset --hard"),
    ("checkout of paths listed in a file", "git checkout --pathspec-from-file=list.txt"),
    ("restore of the index with the worktree by -W", "git restore --staged -W file.txt"),
    ("git -c takes a value before stash", "git -c core.x=1 stash"),
    ("a discard after another command", "echo hi && git reset --hard"),
    ("--work-tree takes a value before restore", "git --work-tree . restore file.txt"),
    ("a global flag without a value before reset", "git --no-pager reset --hard"),
    ("a quoted path that is not a ref", 'git checkout "file.txt"'),
    # Issue #56: switch options that throw changes away, and forms the old splitting missed.
    ("switch --discard-changes", "git switch --discard-changes feat"),
    ("switch -f", "git switch -f feat"),
    ("switch --force", "git switch --force feat"),
    ("switch -f inside a cluster", "git switch -qf feat"),
    ("reset in a subshell", "(git reset --hard)"),
    ("stash after a single &", "git status & git stash"),
    ("reset after env", "env git reset --hard"),
    ("stash in sh -c's string", "sh -c 'git stash'"),
    ("stash in a substitution", "x=$(git stash)"),
    ("stash in sh -c's string after env", "env bash -c 'git stash'"),
    ("stash in sh -c's string run by xargs", "echo x | xargs sh -c 'git stash'"),
    ("reset in sh -c's string after sudo", "sudo bash -c 'git reset --hard'"),
    ("reset in a heredoc cat pipes to a shell", "cat <<'EOF' | bash\ngit reset --hard\nEOF"),
    ("stash in a heredoc cat pipes to sh -s", "cat <<'EOF' | sh -s\ngit stash\nEOF"),
    ("stash in echo's output piped to a shell", "echo 'git stash' | sh"),
    ("reset in printf's output piped to a shell", "printf 'git reset --hard\\n' | bash"),
    ("reset after a substitution whose heredoc has an apostrophe", 'git commit -m "$(cat <<\'EOF\'\nDon\'t stash\nEOF\n)" && git reset --hard HEAD~1'),
    ("stash after a substitution whose heredoc has a lone double quote", 'git commit -m "$(cat <<\'EOF\'\nsay "hi\nEOF\n)" && git stash'),
    ("stash in a heredoc piped to bash -", "cat <<'EOF' | bash -\ngit stash\nEOF"),
    ("reset in a heredoc sudo -s reads", "sudo -s <<'EOF'\ngit reset --hard HEAD~1\nEOF"),
    ("stash after an arithmetic command's <<", '((x = 1<<2))\ngit stash'),
    ("worktree remove --force", "git worktree remove --force wt"),
    ("worktree remove -f", "git worktree remove -f wt"),
    ("worktree remove -f after the path", "git worktree remove wt -f"),
    ("worktree remove --forc, an abbreviation git takes", "git worktree remove --forc /x"),
    ("worktree remove --f, an abbreviation git takes", "git worktree remove --f wt"),
]

# Commands that leave the working tree alone. (why, command)
PASSED = [
    ("restore --staged only unstages", "git restore --staged file.txt"),
    ("checkout of a branch is a switch", "git checkout feat"),
    ("checkout -b creates a branch", "git checkout -b new"),
    ("checkout -b inside a cluster creates a branch", "git checkout -qb feat"),
    ("switch -c takes the rest as the branch name", "git switch -cfix"),
    ("switch -c's value may look like a flag", "git switch -c -f"),
    ("plain switch keeps changes", "git switch feat"),
    ("discard command in a heredoc cat reads", "cat <<'EOF'\ngit reset --hard\nEOF"),
    ("discard command in a heredoc piped to grep, not a shell", "cat <<'EOF' | grep reset\ngit reset --hard\nEOF"),
    ("reset without --hard", "git reset HEAD file.txt"),
    ("stash list is read-only", "git stash list"),
    ("worktree remove refuses a dirty worktree without --force", "git worktree remove wt"),
    ("worktree add", "git worktree add -f ../wt feat"),
    ("the words after echo, not git", "echo reset --hard"),
    ("stash show is read-only", "git stash show"),
    ("clean dry run", "git clean -n"),
    ("clean -f with dry run", "git clean -fn"),
    ("clean -f with --dry-run", "git clean -f --dry-run"),
    ("restore -S only unstages", "git restore -S file.txt"),
    ("discard command only inside a commit message", "git commit -m 'git reset --hard'"),
    ("discard command between ; inside a commit message", "git commit -m 'wip; git reset --hard HEAD; done'"),
    ("stash only in a string after a substitution with a heredoc", 'git commit -m "$(cat <<\'EOF\'\nDon\'t stash\nEOF\n)" && echo "committed; git stash pop later"'),
]


class BlockDiscardChangesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.repo = make_repo(os.path.join(cls._tmp.name, "repo"), ("feat",))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def verdict(self, command):
        return run_hook(HOOK, bash(command, self.repo), self._tmp.name)

    def test_discarding_commands_are_blocked(self):
        for why, command in BLOCKED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "block")

    def test_git_c_resolves_the_ref_in_that_repo(self):
        # From the parent directory, feat is a branch only inside the repo -C points at, so this is a switch.
        self.assertEqual(run_hook(HOOK, bash(f"git -C {self.repo} checkout feat", self._tmp.name), self._tmp.name), "pass")

    def test_other_commands_pass(self):
        for why, command in PASSED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "pass")


if __name__ == "__main__":
    unittest.main()
