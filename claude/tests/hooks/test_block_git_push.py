"""Tests for block-git-push.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Expected verdicts come from the hook's docstring, not from its code. Each case
runs in a throwaway repo under a temporary HOME, whose ~/dotfiles stands in for
the dotfiles repo.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import shlex
import subprocess
import tempfile
import unittest

from .hook_runner import bash, git, hook_path, location_cases, make_repo, run_hook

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

# Issue #56: forms bash runs that splitting on && || ; | and newlines missed. (why, command)
HIDDEN = [
    ("in a subshell", "(git push -f origin feat)"),
    ("after command", "command git push -f origin feat"),
    ("after an assignment", "GIT_TRACE=0 git push -f origin feat"),
    ("after env", "env git push -f origin feat"),
    ("after timeout and its duration", "timeout 60 git push -f origin feat"),
    ("in sh -c's string", "bash -c 'git push -f origin feat'"),
    ("in a command substitution", "echo $(git push -f origin feat)"),
    ("in a brace group", "{ git push -f origin feat; }"),
    ("in an if body", "if true; then git push -f origin feat; fi"),
    ("after a single &", "git status & git push -f origin feat"),
    ("by an absolute path", "/usr/bin/git push -f origin feat"),
    ("in sh -c's string after env", "env bash -c 'git push -f origin feat'"),
    ("in sh -c's string after timeout", "timeout 5 sh -c 'git push -f origin feat'"),
    ("in sh -c's string run by xargs", "echo x | xargs sh -c 'git push -f origin feat'"),
    ("in sh -c's string after sudo", "sudo bash -lc 'git push -f origin feat'"),
    ("in eval's arguments", "eval git push -f origin feat"),
    ("in a heredoc a shell reads", "bash <<EOF\ngit push -f origin feat\nEOF"),
    ("in a here-string a shell reads", "bash <<< 'git push -f origin feat'"),
    ("in a substitution inside an unquoted heredoc", "cat <<EOF\n$(git push -f origin feat)\nEOF"),
    ("in a heredoc cat pipes to a shell", "cat <<'EOF' | bash\ngit push -f origin feat\nEOF"),
    ("in a heredoc cat pipes to sh -s", "cat <<'EOF' | sh -s\ngit push -f origin feat\nEOF"),
    ("in echo's output piped to a shell", "echo 'git push -f origin feat' | sh"),
    # A heredoc body's quotes inside $( ) must not swallow what follows; a heredoc is read
    # unless its receiver only reads stdin as data.
    ("after a substitution whose heredoc has an apostrophe", 'git commit -m "$(cat <<\'EOF\'\nfix: don\'t break it\nEOF\n)" && git push --force origin feat'),
    ("after a substitution whose heredoc has it's", 'git commit -m "$(cat <<\'EOF\'\nit\'s done\nEOF\n)" && git push --force origin feat'),
    ("after a substitution whose heredoc has a lone double quote", 'git commit -m "$(cat <<\'EOF\'\nsay "hi\nEOF\n)" && git push --force origin feat'),
    ("after a substitution whose heredoc has a lone (", 'git commit -m "$(cat <<\'EOF\'\nfix (wip\nEOF\n)" && git push --force origin feat'),
    ("after a substitution whose comment has an apostrophe", 'git commit -m "$(ls # it\'s\n)" && git push --force origin feat'),
    ("in a heredoc piped to bash -", "cat <<'EOF' | bash -\ngit push --force origin feat\nEOF"),
    ("in a heredoc piped to bash with --rcfile's value", "cat <<'EOF' | bash --rcfile /dev/null\ngit push --force origin feat\nEOF"),
    ("in a heredoc a shell reads through < <(...)", "bash < <(cat <<'EOF'\ngit push --force origin feat\nEOF\n)"),
    ("in a heredoc sudo -s reads", "sudo -s <<'EOF'\ngit push --force origin feat\nEOF"),
    ("in a heredoc a shell in docker reads", "docker exec -i c sh <<'EOF'\ngit push --force origin feat\nEOF"),
    ("in a heredoc fish reads", "fish <<'EOF'\ngit push --force origin feat\nEOF"),
    ("in a heredoc busybox sh reads", "busybox sh <<'EOF'\ngit push --force origin feat\nEOF"),
]

# Pushes to other branches get no verdict. (why, command)
OTHERS = [
    ("push to a feature branch", "git push origin feat"),
    ("push of the current feature branch with no refspec", "git push"),
    ("push of HEAD on a feature branch", "git push -u origin HEAD"),
    # --repo takes "up" as its value, so feat:release is read as the remote and no refspec is left.
]

# Pushes to a branch that may be the remote's default, which can't be checked. "fork" is a
# remote without refs/remotes/fork/HEAD. (why, command)
ASKED = [
    ("a remote without a HEAD", "git push fork develop"),
    ("a remote without a HEAD, given by --repo", "git push --repo=fork"),
    ("a URL as the remote", "git push https://example.com/o/r.git develop"),
    ("an scp-like URL as the remote", "git push git@example.com:o/r.git feat"),
    # --repo takes "up" as its value, so feat:release is read as the remote and no refspec is left.
    ("--repo takes the next word as its value", "git push --repo up feat:release"),
    ("a feature branch after cd", "cd . && git push origin feat"),
    ("a default branch that isn't main, after cd", "cd . && git push origin develop"),
    ("after pushd", "pushd . && git push -u origin feat"),
    ("before a push that gets no verdict", "cd . && git push origin develop; git push origin feat"),
]

# Text that only mentions git push. (why, command)
PASSED = [
    ("git push inside a commit message", "git commit -m 'git push -f origin main'"),
    ("git push after ; inside a commit message", "git commit -m 'wip; git push -f origin main'"),
    ("git push in a heredoc cat reads", "cat <<'EOF'\ngit push -f origin main\nEOF"),
    ("git push in a commit message built from a heredoc",
     "git commit -m \"$(cat <<'EOF'\nfix: never git push -f origin main\nEOF\n)\""),
    ("git push as grep's pattern", "grep -rn 'git push -f' notes.txt"),
    ("git push in a heredoc piped to grep, not a shell", "cat <<'EOF' | grep push\ngit push -f origin main\nEOF"),
    ("git push in a commit message read from a heredoc", "git commit -F - <<'EOF'\ngit push -f origin main\nEOF"),
    ("git push in a PR body read from a heredoc", "gh pr create --body-file - <<'EOF'\ngit push -f origin main\nEOF"),
    ("git push in a heredoc cat writes to a file", "cat <<'EOF' > notes.txt\ngit push -f origin main\nEOF"),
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
        git(cls.repo, "remote", "add", "fork", cls.repo + ".git")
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

    def test_hidden_pushes_are_blocked(self):
        for why, command in HIDDEN:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "block")

    def test_other_pushes_get_no_verdict(self):
        for why, command in OTHERS:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "pass")

    def test_pushes_whose_default_branch_is_unknown_ask(self):
        for why, command in ASKED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "ask")

    def test_mentions_pass(self):
        for why, command in PASSED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "pass")

    def test_without_origin_head_only_main_and_force_are_blocked(self):
        nohead = make_repo(os.path.join(self.home, "work", "nohead"), ("feat", "develop"))
        git(nohead, "remote", "set-head", "origin", "-d")  # newer git sets it on fetch
        git(nohead, "checkout", "-q", "develop")
        for command, expected in [
            ("git push", "ask"),
            ("git push origin develop", "ask"),
            ("git push origin feat", "ask"),
            ("git push origin main", "block"),
            ("git push origin feat:master", "block"),
            ("git push -f origin develop", "block"),
            ("git push origin --delete develop", "block"),
        ]:
            with self.subTest(command):
                self.assertEqual(self.verdict(command, nohead), expected)

    def test_push_without_a_remote_is_judged_by_the_remote_git_pushes_to(self):
        repo = make_repo(os.path.join(self.home, "work", "push-remote"), ("feat",))
        git(repo, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
        git(repo, "remote", "add", "fork", repo + ".git")
        git(repo, "checkout", "-q", "feat")
        git(repo, "config", "branch.feat.pushRemote", "fork")
        with self.subTest("fork has no HEAD"):
            self.assertEqual(self.verdict("git push", repo), "ask")
        git(repo, "fetch", "-q", "fork")
        git(repo, "symbolic-ref", "refs/remotes/fork/HEAD", "refs/remotes/fork/feat")
        for command in ("git push", "git push --repo=fork"):
            with self.subTest("fork's default is the current branch", command=command):
                self.assertEqual(self.verdict(command, repo), "block")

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
        self.assertEqual(self.verdict(f"git -C {self.repo} push origin feat", self.home), "pass")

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
                # Run from a feature-branch repo, where only the cd makes the destination unknown.
                self.assertEqual(self.verdict(command, self.repo), "block")

    def test_dotfiles_default_branch_push_asks(self):
        self.assertEqual(self.verdict("git push origin main", self.dotfiles), "ask")
        self.assertEqual(self.verdict(f"git -C {self.dotfiles} push origin main", self.home), "ask")

    def test_dotfiles_force_push_stays_blocked(self):
        self.assertEqual(self.verdict("git push -f origin main", self.dotfiles), "block")
        self.assertEqual(self.verdict("git push origin --delete feat", self.dotfiles), "block")

    def test_push_into_itself_is_judged_by_where_git_would_write(self):
        # Expected from git's dry run: blocked when it would write main, else asked, as none of these
        # spellings has a remote HEAD to check. A push git refuses is not judged.
        env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        for place, spelling, target in location_cases(tempfile.mkdtemp(dir=self.home)):
            for refspec in ("", " HEAD"):
                with self.subTest(place=place.name, spelling=spelling, refspec=refspec):
                    command = f"{place.git} push {shlex.quote(target)}{refspec}"
                    dry = subprocess.run(f"{place.git} push --porcelain --dry-run {shlex.quote(target)}{refspec}", shell=True,
                                         cwd=place.cwd, capture_output=True, text=True, env=env)
                    dests = [line.split("\t")[1].split(":")[1] for line in dry.stdout.splitlines() if line.count("\t") >= 2]
                    if dry.returncode == 0 and dests:
                        expected = "block" if {"refs/heads/main", "refs/heads/master"} & set(dests) else "ask"
                        self.assertEqual(run_hook(HOOK, bash(command, place.cwd), self.home), expected, dests)
