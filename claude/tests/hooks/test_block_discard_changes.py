"""Tests for block-discard-changes.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Expected verdicts come from the hook's docstring, not from its code. Commands
run against a throwaway repo, since whether `git checkout <word>` restores files
depends on <word> being a ref.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import tempfile
import unittest
from unittest import mock

from .hook_runner import bash, git, hook_path, make_repo, run_hook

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
    ("checkout of paths listed in a file", "git checkout --pathspec-from-file=list.txt"),
    ("restore of the index with the worktree by -W", "git restore --staged -W file.txt"),
    ("git -c takes a value before stash", "git -c core.x=1 stash"),
    ("--work-tree takes a value before restore", "git --work-tree . restore file.txt"),
    ("a global flag without a value before reset", "git --no-pager reset --hard"),
    ("a quoted path that is not a ref", 'git checkout "file.txt"'),
    # Issue #56: switch options that throw changes away, and forms the old splitting missed.
    ("switch --discard-changes", "git switch --discard-changes feat"),
    ("switch -f", "git switch -f feat"),
    ("switch --force", "git switch --force feat"),
    ("switch -f inside a cluster", "git switch -qf feat"),
    ("stash in sh -c's string", "sh -c 'git stash'"),
    ("reset in a heredoc cat pipes to a shell", "cat <<'EOF' | bash\ngit reset --hard\nEOF"),
    ("reset in printf's output piped to a shell", "printf 'git reset --hard\\n' | bash"),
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
    # The block message for git checkout <branch or commit> points at these two.
    ("switch after a cd keeps changes", "cd . && git switch feat"),
    ("switch --detach to a commit keeps changes", "cd . && git switch --detach HEAD"),
    ("reset without --hard", "git reset HEAD file.txt"),
    ("stash list is read-only", "git stash list"),
    ("worktree remove refuses a dirty worktree without --force", "git worktree remove wt"),
    ("worktree add", "git worktree add -f ../wt feat"),
    ("stash show is read-only", "git stash show"),
    ("clean dry run", "git clean -n"),
    ("clean -f with dry run", "git clean -fn"),
    ("clean -f with --dry-run", "git clean -f --dry-run"),
    ("restore -S only unstages", "git restore -S file.txt"),
    ("discard command only inside a commit message", "git commit -m 'git reset --hard'"),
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


# `cd` with `git checkout <word>`, run from here/ (names: see CheckoutAfterCdTest). (why, command)
CD_PASSED = [
    ("cd then a branch of that repo", "cd ../other && git checkout feat"),
    ("the same after ;", "cd ../other; git checkout feat"),
    ("the same on the next line", "cd ../other\ngit checkout feat"),
    ("a commit only that repo has", "cd ../other && git checkout {commit}"),
    ("an absolute cd", "cd {base}/other && git checkout feat"),
    ("a quoted cd", 'cd "../other" && git checkout feat'),
    ("cd under ~", "cd ~/other && git checkout feat"),
    ("relative cds in a row", "cd .. && cd other && git checkout feat"),
    ("a relative -C after a cd", "cd ../other && git -C inner checkout topic"),
    ("output piped to tail", "cd ../other && git checkout feat 2>&1 | tail -1"),
    ("echo, head and more git around it",
     "cd ../other && git --no-pager status | head -3; git checkout feat > /dev/null && echo $?"),
    ("a line continuation", "cd ../other && \\\ngit checkout feat"),
]

CD_BLOCKED = [
    ("a tracked file where cd leads", "cd ../other && git checkout only-theirs"),
    ("a tracked file and also a branch where cd leads", "cd ../other && git checkout theirs"),
    # A failed or subshell cd leaves git in the hook's cwd.
    ("a branch there, a file here: cd skipped", "false && cd ../other; git checkout mine"),
    ("a branch there, a file here: cd in a subshell", "(cd ../other); git checkout mine"),
    ("a branch there, a file here: cd that runs", "cd ../other && git checkout mine"),
    ("a branch there, a deleted tracked file here", "(cd ../other); git checkout removed"),
    ("a branch there, a tracked directory here", "(cd ../other); git checkout lib"),
    ("every file", "cd ../other && git checkout ."),
    ("a file where the second cd leads if the subshell's is dropped", "(cd ../other) && cd inner && git checkout deep"),
    ("a relative -C from the cwd after a subshell's cd", "(cd ../other) && git -C inner checkout deep"),
    ("-f throws changes away even when switching", "cd ../other && git checkout -f feat"),
    ("-p discards hunks", "cd ../other && git checkout -p feat"),
    ("cd to a variable", 'cd "$DIR" && git checkout feat'),
    ("an unknown cd after a known one", 'cd ../other && cd "$DIR" && git checkout feat'),
    ("cd to a glob", "cd ../othe* && git checkout feat"),
    ("cd -", "cd ../other && cd - && git checkout feat"),
    ("cd to ~+", "cd ~+/../other && git checkout feat"),
    ("cd with an option", "cd -P ../other && git checkout feat"),
    ("cd with two words", "cd ../other inner && git checkout feat"),
    ("cd with no directory", "cd ../other && cd && git checkout feat"),
    ("a word that is no commit where cd leads", "cd ../other && git checkout nosuch"),
    ("pushd", "pushd ../other && git checkout feat"),
    ("popd after a cd", "cd ../other && popd; git checkout feat"),
    ("builtin cd after a cd", "cd ../other && builtin cd .. && git checkout feat"),
    ("more cds than are followed", "cd . && cd . && cd . && cd . && cd ../other && git checkout feat"),
    # Only cd, git, echo, head and tail may run.
    ("another command", "cd ../other && ls && git checkout feat"),
    ("sh -c", "sh -c 'cd ../other && git checkout feat'"),
    ("a wrapper", "cd ../other && env git checkout feat"),
    ("a path to git", "cd ../other && /usr/bin/git checkout feat"),
    ("an assignment prefix", "cd ../other && A=1 git checkout feat"),
    ("a reserved word", "cd ../other && ! git checkout feat"),
    ("a loop", "for i in 1 2; do cd {base}/other; git checkout feat; done"),
    ("eval", "eval 'cd ..'; cd other && git checkout feat"),
    ("CDPATH set in the command", "export CDPATH=/tmp; cd ../other && git checkout feat"),
    ("CDPATH assigned by an expansion", "cd ../other && echo ${{CDPATH:=/tmp}} && git checkout feat"),
    ("the same split over lines", "cd ../other && echo $\\\n{{CDPATH:=/tmp}} && git checkout feat"),
    ("a variable assigned by a redirect", "cd ../other && echo {{CDPATH}}>/dev/null && git checkout feat"),
    ("a function named like an allowed command", "echo() {{ cd inner; }}; cd ../other && git checkout feat"),
    ("a subshell", "(cd ../other && git checkout feat)"),
    ("a command substitution", "cd ../other && echo $(date) && git checkout feat"),
    ("backticks", "cd ../other && echo `date` && git checkout feat"),
    ("a process substitution", "cd ../other && head <(date) && git checkout feat"),
    ("a heredoc", "cd ../other && head <<E\nx\nE\ngit checkout feat"),
    ("a here-string", "cd ../other && head <<< x && git checkout feat"),
    # git pointed somewhere the cds don't lead to.
    ("env -C moves git after the cd", "cd ../other/inner && env -C ../../here/inner git checkout deep"),
    ("--git-dir and --work-tree move git",
     "cd ../other/inner && git --git-dir=../../here/inner/.git --work-tree=../../here/inner checkout deep"),
    ("core.worktree moves git", "cd ../other/inner && git -c core.worktree={base}/here/inner checkout deep"),
    ("another git command with a global option", "cd ../other && git -c a.b=c status && git checkout feat"),
    ("GIT_DIR moves git",
     "cd ../other/inner && GIT_DIR=../../here/inner/.git GIT_WORK_TREE=../../here/inner git checkout deep"),
    ("a repo whose index can't be read", "cd ../broken && git checkout feat"),
]


class CheckoutAfterCdTest(unittest.TestCase):
    """here/ is the hook's cwd, with tracked mine, removed (deleted) and lib/.
    other/ has branches feat, mine, removed, lib and theirs, and tracked theirs
    and only-theirs. deep is a tracked file in here/inner and a branch in
    other/inner, which also has the branch topic."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        base = cls.base = cls._tmp.name

        def repo(name, branches=(), files=()):
            path = make_repo(os.path.join(base, name), branches)
            for file in files:
                os.makedirs(os.path.dirname(os.path.join(path, file)), exist_ok=True)
                with open(os.path.join(path, file), "w") as f:
                    f.write("x\n")
            if files:
                git(path, "add", *files)
                git(path, "commit", "-q", "-m", "files")
            return path

        cls.here = repo("here", files=("mine", "removed", "lib/a"))
        os.remove(os.path.join(cls.here, "removed"))
        other = repo("other", ("feat", "mine", "removed", "lib", "theirs"), ("theirs", "only-theirs"))
        cls.commit = git(other, "rev-parse", "HEAD")
        repo("here/inner", files=("deep",))
        repo("other/inner", ("deep", "topic"))
        broken = repo("broken", ("feat",))
        with open(os.path.join(broken, ".git", "index"), "w") as f:
            f.write("broken")

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def verdict(self, command, cwd=None):
        command = command.format(base=self.base, commit=self.commit)
        return run_hook(HOOK, bash(command, cwd or self.here), self.base)

    def test_switching_after_cd_passes(self):
        for why, command in CD_PASSED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "pass")

    def test_a_cwd_outside_any_repository_has_nothing_to_lose(self):
        self.assertEqual(self.verdict("cd other && git checkout feat", self.base), "pass")

    def test_what_may_discard_after_cd_is_blocked(self):
        for why, command in CD_BLOCKED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "block")

    def test_cdpath_in_the_environment_blocks_a_relative_cd(self):
        with mock.patch.dict(os.environ, {"CDPATH": self.base}):
            self.assertEqual(self.verdict("cd ../other && git checkout feat"), "block")


# Run from here/ with super/ beside it (see CheckoutAfterCdIntoNestedReposTest): forms a
# review got through, each able to run git somewhere with a tracked docs/a. (why, command)
NESTED_BLOCKED = [
    ("xargs -I{}", "cd ../super && ls -d sub* | xargs -I{} sh -c 'cd {} && git checkout docs'"),
    ("xargs -I%", "cd ../super && ls -d sub* | xargs -I% sh -c 'cd % && git checkout docs'"),
    ("xargs with a fixed prefix",
     "(cd ../super); ls ../super | grep sub | xargs -I{} sh -c 'cd ../super/{} && git checkout docs'"),
    ("find -exec sh -c", "cd ../super && find . -mindepth 2 -name .git -exec sh -c 'cd {}/.. && git checkout docs' \\;"),
    ("find -execdir", "cd ../super && find . -mindepth 2 -name .git -execdir git checkout docs \\;"),
    ("sourcing a heredoc", ". /dev/stdin <<'E'\ncd ../super\nE\ncd sub && git checkout docs"),
    ("trap DEBUG", "cd ../super && trap 'cd sub 2>/dev/null' DEBUG; git checkout docs"),
    ("set -P", "(cd ../super); set -P; cd ../super/link/../.. && git checkout docs"),
    ("the same sh -c text twice",
     "sh -c 'cd .. && git checkout docs'; sh -c 'cd ../super/sub/docs && sh -c \"cd .. && git checkout docs\"'; "
     "cd ../super"),
    # No super/y exists by the text of link/../y, so bash follows the link to up/deep/y.
    ("cd through a symlink and ..", "cd ../super && cd link/../y && git checkout docs"),
    # super/sub by the text of sub/link/.., up/deep by the link.
    ("cd .. out of a symlink", "cd ../super && cd sub/link && cd .. && git checkout docs"),
]


class CheckoutAfterCdIntoNestedReposTest(unittest.TestCase):
    """super/ has the branch docs; super/sub, super/sub2, up/ and up/deep/y have a
    tracked docs/a, and super/link and super/sub/link are symlinks to up/deep/x."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        base = cls._tmp.name
        cls.here = make_repo(os.path.join(base, "here"))
        make_repo(os.path.join(base, "super"), ("docs",))
        for name in ("super/sub", "super/sub2", "up", "up/deep/y"):
            path = make_repo(os.path.join(base, name))
            os.makedirs(os.path.join(path, "docs"))
            with open(os.path.join(path, "docs", "a"), "w") as f:
                f.write("x\n")
            git(path, "add", "docs/a")
            git(path, "commit", "-q", "-m", "docs")
        os.makedirs(os.path.join(base, "up", "deep", "x"))
        for link in ("super/link", "super/sub/link"):
            os.symlink(os.path.join(base, "up", "deep", "x"), os.path.join(base, link))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def verdict(self, command):
        return run_hook(HOOK, bash(command, self.here), self._tmp.name)

    def test_switching_the_outer_repo_passes(self):
        self.assertEqual(self.verdict("cd ../super && git checkout docs"), "pass")

    def test_what_may_discard_in_a_nested_repo_is_blocked(self):
        for why, command in NESTED_BLOCKED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "block")
