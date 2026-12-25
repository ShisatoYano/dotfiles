"""Tests for block-worker-git-init-outside.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Expected verdicts come from the hook's docstring, not from its code. The hook
only reads paths, so most cases name places that need not exist; HOME is a
temporary folder outside the scratchpad root, so ~ is outside it too.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import shutil
import tempfile
import unittest

from .hook_runner import bash, git, hook_path, run_hook, run_hook_process

HOOK = hook_path("block-worker-git-init-outside.py", "BLOCK_WORKER_GIT_INIT_OUTSIDE_HOOK")
ROOT = f"/tmp/claude-{os.getuid()}"
IN = f"{ROOT}/s/test/scratchpad"  # a scratchpad the cases run in or name
URL = "https://example.com/o/y.git"

# Repositories made outside the scratchpad root, or where the hook can't tell. (why, command, cwd)
BLOCKED = [
    ("init of a folder in the home", "git init r", "HOME"),
    ("init of a folder outside", "git init /tmp/x", IN),
    ("init-db, init's other name, of a folder outside", "git init-db /tmp/x", IN),
    ("init-db of a folder in the home", "git init-db r", "HOME"),
    ("clone from the home names its folder there", f"git clone {URL}", "HOME"),
    ("clone into a folder outside", f"git clone {URL} /tmp/x", IN),
    ("the failure that was hit: cd to an empty path", 'cd "" && git init r', IN),
    ("cd to a variable that may be empty, which goes home", "cd $D && git init r", IN),
    ("-C to the home", "git -C ~ init", IN),
    ("-C to an empty path", 'git -C "" init', IN),
    ("init in sh -c's string", "sh -c 'git init /tmp/x'", IN),
    ("init after cd, even into the scratchpad", f"cd {IN}/a && git init", IN),
    ("a separate git dir outside", f"git init --separate-git-dir=/tmp/o.git {IN}/r", IN),
    ("a separate git dir outside as the next word", f"git init --separate-git-dir /tmp/o.git {IN}/r", IN),
    ("clone's separate git dir outside", f"git clone --separate-git-dir=/tmp/o.git {URL} {IN}/y", IN),
    ("--git-dir outside", "git --git-dir=/tmp/o.git init", IN),
    ("--work-tree outside", "git --work-tree /tmp/w init", IN),
    ("bare init in the home", "git init --bare ~/o.git", IN),
    ("bare clone from the home names y.git there", f"git clone --bare {URL}", "HOME"),
    ("-b's value is not the folder", f"git clone -b main {URL} /tmp/x", IN),
    ("-b's value joined to it is not the folder", f"git clone -bmain {URL} /tmp/x", IN),
    ("init -b's value is not the folder", "git init -b main /tmp/x", IN),
    ("the folder after --", f"git clone -- {URL} /tmp/x", IN),
    ("an empty folder", 'git init ""', IN),
    ("a folder bash expands", 'git init "$HOME/r"', IN),
    ("a folder made by mktemp, which may have failed", 'D=$(mktemp -d) && git init "$D/r"', IN),
    ("a repository bash expands, so its folder name is unknown", 'git clone "$URL"', IN),
    ("a quoted ~ is read both ways", 'git init "~/r"', IN),
    (".. out of the scratchpad", f"git init {IN}/../../../../../home/r", IN),
    ("a path that only starts with the root's name", f"git init {ROOT}x/r", IN),
    ("the root itself", "git init", ROOT),
    ("-C after cd, relative, then init", "cd ~ && git -C . init", IN),
    ("-C after cd, relative, then init of an absolute path", f"cd ~ && git -C . init {IN}/r", IN),
    ("-C after cd, relative, then clone", f"cd ~ && git -C . clone {URL}", IN),
    ("-C after cd, relative, then a command not known to be git's own", "cd ~ && git -C . gc", IN),
    ("-C after cd, relative, then no command, which xargs may add", "cd ~ && echo init | xargs git -C .", IN),
    ("-C after cd, relative, then -C with no value, which xargs may add", "cd ~ && xargs git -C . -C", IN),
    ("-C after cd to a variable", 'cd ~ && git -C "$D" log', IN),
    ("-C after cd to an empty path", 'cd ~ && git -C "" log', IN),
    ("more folders than init takes", f"git init --unknown-option /tmp/x {IN}/r", IN),
]

# Spellings that hide where or whether git runs. (why, command)
HIDDEN = [
    ("after env", "env git init /tmp/x"),
    ("after timeout", "timeout 5 git init /tmp/x"),
    ("after command", "command git init /tmp/x"),
    ("after nohup", "nohup git init /tmp/x"),
    ("by an absolute path", "/usr/bin/git init /tmp/x"),
    ("with quotes inside the name", "g''it init /tmp/x"),
    ("with a backslash", "\\git init /tmp/x"),
    ("in bash -c's string", 'bash -c "git init /tmp/x"'),
    ("in eval's arguments", "eval git init /tmp/x"),
    ("in a command substitution", "echo $(git init /tmp/x)"),
    ("in a subshell", "(git init /tmp/x)"),
    ("in a heredoc a shell reads", "bash <<'EOF'\ngit init /tmp/x\nEOF"),
    ("in echo's output piped to a shell", "echo 'git init /tmp/x' | sh"),
    ("after an allowed one", f"git init {IN}/r && git init /tmp/x"),
    ("a command name bash expands", "g=git; $g init r"),
    ("init from a -c alias", "git -c alias.mk=init mk /tmp/x"),
    ("a shell -c alias", "git -c 'alias.mk=!git init /tmp/x' mk"),
    ("GIT_DIR before git", "GIT_DIR=/tmp/o.git git init"),
    ("GIT_DIR through env", "env GIT_DIR=/tmp/o.git git init"),
    ("GIT_WORK_TREE exported first", "export GIT_WORK_TREE=/tmp/w; git init"),
    ("after pushd", "pushd ~ && git init r"),
    ("after popd", "popd && git init r"),
    ("after cd in a subshell", "(cd ~ && git init r)"),
    ("after builtin cd", "builtin cd ~; git init r"),
    ("after env -C", "env -C ~ git init r"),
    ("after sudo -D", "sudo -D /tmp git init r"),
    ("run by find -execdir", "find ~ -maxdepth 0 -execdir git init r \\;"),
    ("given words by xargs", "echo /tmp/x | xargs git init"),
    ("given words by find -exec", "find /tmp -maxdepth 0 -exec git init {} \\;"),
]

# Repositories made under the scratchpad root, and other commands. (why, command, cwd)
PASSED = [
    ("init in the scratchpad", "git init", IN),
    ("init of a folder in the scratchpad", "git init r", IN),
    ("clone in the scratchpad", f"git clone {URL}", IN),
    ("clone into a folder in the scratchpad", f"git clone {URL} y", IN),
    ("init of an absolute path in the scratchpad, from the home", f"git init {IN}/r", "HOME"),
    ("-C into the scratchpad, from the home", f"git -C {IN} init r", "HOME"),
    ("-C twice into the scratchpad", f"git -C {IN} -C sub init", "HOME"),
    ("clone into an absolute path in the scratchpad", f"git clone {URL} {IN}/y", "HOME"),
    ("bare init in the scratchpad with a branch", f"git init --bare -b main {IN}/o.git", "HOME"),
    ("a separate git dir in the scratchpad", f"git init --separate-git-dir={IN}/o.git {IN}/r", "HOME"),
    ("an absolute path after cd", f"cd ~ && git init {IN}/r", IN),
    ("other git commands", "git status", "HOME"),
    ("git log after cd", "cd ~ && git log", IN),
    ("git log after cd with a relative -C", "cd claude && git -C .. log", IN),
    ("git status after cd with a relative -C", "cd claude && git -C .. status", IN),
    ("git diff after cd with a relative -C", "cd claude && git -C .. diff", IN),
    ("commands without git", "ls ~ && echo hi", "HOME"),
    ("git init inside a commit message", "git commit -m 'git init ~/r'", "HOME"),
    ("git init as grep's pattern", "grep -rn 'git init ~/r' notes.txt", "HOME"),
    ("git init in echo's output", "echo git init ~/r", "HOME"),
    ("git init in a heredoc cat reads", "cat <<'EOF'\ngit init ~/r\nEOF", "HOME"),
]


class BlockWorkerGitInitOutsideTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.home = os.path.realpath(cls._tmp.name)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def verdict(self, command, cwd=IN):
        return run_hook(HOOK, bash(command, self.home if cwd == "HOME" else cwd), self.home)

    def test_repositories_outside_are_blocked(self):
        self.assertFalse(self.home.startswith(ROOT + "/"), "HOME must be outside the scratchpad root")
        for why, command, cwd in BLOCKED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command, cwd), "block")

    def test_hidden_spellings_are_blocked(self):
        for why, command in HIDDEN:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "block")

    def test_repositories_in_the_scratchpad_and_other_commands_pass(self):
        for why, command, cwd in PASSED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command, cwd), "pass")

    def test_message_points_to_an_absolute_path_and_the_caller(self):
        r = run_hook_process(HOOK, bash('cd "" && git init r', IN), self.home)
        self.assertEqual(r.returncode, 2)
        for text in ("git -C <絶対パス>", "mktemp -d", "状態: 相談"):
            with self.subTest(text):
                self.assertIn(text, r.stderr)

    def test_paths_are_resolved_through_symlinks(self):
        # A folder in the scratchpad that is a symlink to one outside: git would write outside.
        os.makedirs(ROOT, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT) as base:
            os.symlink(self.home, os.path.join(base, "y"))
            self.assertEqual(self.verdict(f"git clone {URL}", base), "block")
            self.assertEqual(self.verdict("git init y/r", base), "block")
            self.assertEqual(self.verdict("git init r", base), "pass")

    def test_an_alias_in_git_config_that_runs_init_is_blocked(self):
        os.makedirs(ROOT, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT) as base:
            git(base, "init", "-q")
            git(base, "config", "alias.mk", "init")
            self.assertEqual(self.verdict("git mk /tmp/x", base), "block")
            self.assertEqual(self.verdict(f"git -C {base} mk /tmp/x", "HOME"), "block")
            git(base, "config", "alias.st", "status")
            self.assertEqual(self.verdict("git st", base), "pass")
            # After cd the hook can't read the alias of the repository -C leads to.
            self.assertEqual(self.verdict(f"cd {base} && git -C . mk /tmp/x", "HOME"), "block")

    def test_a_broken_parser_blocks_git_and_passes_the_rest(self):
        # shell_commands.py missing next to the hook: commands with git stop, others pass.
        with tempfile.TemporaryDirectory() as alone:
            copy = shutil.copy(HOOK, alone)
            self.assertEqual(run_hook(copy, bash("git status", IN), self.home), "block")
            self.assertEqual(run_hook(copy, bash("ls", IN), self.home), "pass")

    def test_other_tools_pass(self):
        payload = {"tool_name": "Write", "tool_input": {"file_path": "/home/x", "content": "git init"}, "cwd": IN}
        self.assertEqual(run_hook(HOOK, payload, self.home), "pass")
