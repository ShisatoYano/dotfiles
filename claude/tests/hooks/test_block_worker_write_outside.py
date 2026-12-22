"""Tests for block-worker-write-outside.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Expected verdicts come from the hook's docstring, not from its code. HOME and a
repository are made in a temporary folder outside the scratchpad root.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import tempfile
import unittest

from .hook_runner import bash, hook_path, make_repo, run_hook, run_hook_process

HOOK = hook_path("block-worker-write-outside.py", "BLOCK_WORKER_WRITE_OUTSIDE_HOOK")
ROOT = f"/tmp/claude-{os.getuid()}"
IN = f"{ROOT}/s/test/scratchpad"
REPORT = "~/.local/state/claude-code/token-eff/report.md"

# Commands run in the repository that write outside it and the scratchpad. (why, command)
BLOCKED = [
    ("the failure that was hit: a report overwritten by a heredoc", f"cat > {REPORT} <<'EOF'\nx\nEOF"),
    ("an append", f"echo x >> {REPORT}"),
    ("both streams", f"make &> {REPORT}"),
    (">& with a file", f"make >& {REPORT}"),
    ("tee", f"echo x | tee {REPORT}"),
    ("tee -a's second file", f"echo x | tee -a out.log {REPORT}"),
    ("cp", f"cp report.md {REPORT}"),
    ("mv", f"mv report.md {REPORT}"),
    ("cp -t", "cp -t ~/.local/state a b"),
    ("cp -t joined to other letters", "cp -rt ~/.local/state a"),
    ("mv --target-directory", "mv --target-directory=~/.local/state a"),
    ("cp --target-directory as the next word", "cp --target-directory /etc a"),
    ("after env", "env cp a /etc/x"),
    ("in bash -c's string", "bash -c 'echo x > /etc/x'"),
    ("in a heredoc a shell reads", "bash <<'EOF'\necho x > /etc/x\nEOF"),
    ("in a command substitution", "v=$(cp a /etc/x)"),
    ("xargs with -t", "ls | xargs cp -t /etc"),
    (".. out of the repository", "echo x > ../x"),
    ("an absolute path after cd", "cd sub && echo x > /etc/x"),
    ("the scratchpad root's name as a prefix", f"echo x > {ROOT}x/f"),
    # [[ is the conditional only as an unquoted word where a command starts, and only up to ]].
    ("a redirection after [[ ]]", "[[ -f a ]] > /etc/zz"),
    ("a descriptor redirection after [[ ]]", "[[ -f a ]] 2> /etc/zz"),
    ("a quoted [[ as echo's argument", "echo '[[' > /etc/zz"),
    ("a quoted [[ as grep's pattern", "grep -c '[[' f > /etc/zz"),
    ("[[ that nothing closes, in an array", "a=([[); echo x > /etc/zz"),
    ("[[ in an array, with ]] as a later argument", "a=([[); echo x > /etc/zz; echo ]]"),
]

# Commands run in the repository that write inside, or nowhere the hook reads. (why, command)
PASSED = [
    ("a relative path", "echo x > out.log"),
    ("a new folder in the repository", "cp a new/dir/b"),
    ("the scratchpad", f"echo x > {IN}/f && cp a {IN}/b && tee {IN}/c"),
    ("the repository's .git", "echo msg > .git/msg"),
    ("/dev/null and descriptors", "make > /dev/null 2>&1; echo x >&2; echo x > /dev/stderr; exec 3>&-"),
    ("reading from outside", f"cat < /etc/hostname; cp {REPORT} report.md"),
    ("a variable target", 'echo x > "$OUT"; cp a "$D/b"; echo x | tee $F'),
    ("a glob target", "cp a /etc/*.conf"),
    ("process substitution", "make > >(tee out.log)"),
    ("a comparison in [[ ]]", "[[ a > /etc ]] && echo y"),
    # &&, || and ( ) split [[ ]] into several commands here, and the comparison stays one.
    ("a comparison after && in [[ ]]", "[[ -n a && b > /etc ]]"),
    ("a comparison after || in [[ ]]", "[[ -n a || b < c && d > /etc ]]"),
    ("a comparison in ( ) in [[ ]]", "[[ ( b > /etc ) ]]"),
    ("[[ ]] after reserved words", "if ! [[ -n a && b > /etc ]]; then echo y; fi"),
    ("[[ ]] after time", "time [[ a > /etc ]]"),
    ("[[ ]] as a named coproc or a function body", "coproc N [[ a > /etc ]]; function f [[ a > /etc ]]"),
    ("[[ ]] over two lines", "[[ -n a &&\n  b > /etc ]]"),
    ("a redirection that is only text", "git commit -m 'echo x > /etc/x'"),
    ("a heredoc python reads", "python3 - <<'EOF'\nprint(1 > 0)\ncp = x > /etc\nEOF"),
    ("a relative path after cd, which can't be read", "cd ~ && echo x > f"),
    ("one operand", "cp /etc/x"),
]


class BlockWorkerWriteOutsideTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.home = os.path.realpath(cls._tmp.name)
        cls.repo = make_repo(os.path.join(cls.home, "r"))

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        self.assertFalse(self.home.startswith(ROOT + "/"), "HOME must be outside the scratchpad root")

    def verdict(self, command, cwd=None):
        return run_hook(HOOK, bash(command, cwd or self.repo), self.home)

    def file_verdict(self, tool, path):
        return run_hook(HOOK, {"tool_name": tool, "tool_input": {"file_path": path}, "cwd": self.repo}, self.home)

    def test_writes_outside_are_blocked(self):
        for why, command in BLOCKED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "block")

    def test_writes_inside_and_unread_ones_pass(self):
        for why, command in PASSED:
            with self.subTest(why):
                self.assertEqual(self.verdict(command), "pass")

    def test_write_and_edit(self):
        report = os.path.join(self.home, ".local", "state", "claude-code", "token-eff", "report.md")
        for tool in ("Write", "Edit"):
            for path, verdict in [(report, "block"), (os.path.join(self.repo, "new", "f"), "pass"),
                                  (f"{IN}/f", "pass")]:
                with self.subTest(tool=tool, path=path):
                    self.assertEqual(self.file_verdict(tool, path), verdict)

    def test_monitor_commands_are_read(self):
        payload = {"tool_name": "Monitor", "tool_input": {"command": f"echo x > {REPORT}"}, "cwd": self.repo}
        self.assertEqual(run_hook(HOOK, payload, self.home), "block")

    def test_symlinks_are_resolved(self):
        with tempfile.TemporaryDirectory(dir=self.home) as out:
            os.symlink(out, os.path.join(self.repo, "out-link"))
            os.symlink(self.repo, os.path.join(out, "repo-link"))
            try:
                self.assertEqual(self.file_verdict("Write", os.path.join(self.repo, "out-link", "f")), "block")
                self.assertEqual(self.file_verdict("Write", os.path.join(out, "repo-link", "f")), "pass")
            finally:
                os.remove(os.path.join(self.repo, "out-link"))

    def test_a_relative_path_outside_a_repository_is_blocked(self):
        self.assertEqual(self.verdict("echo x > f", self.home), "block")

    def test_message_points_to_the_caller(self):
        r = run_hook_process(HOOK, bash(f"echo x > {REPORT}", self.repo), self.home)
        self.assertEqual(r.returncode, 2)
        self.assertIn("状態: 相談", r.stderr)

    def test_unexpected_input_passes(self):
        for payload in [{"tool_name": "Read", "tool_input": {"file_path": "/etc/x"}},
                        {"tool_name": "Write", "tool_input": {}}, {"tool_name": "Bash", "tool_input": {}}]:
            with self.subTest(payload=payload):
                self.assertEqual(run_hook(HOOK, payload, self.home), "pass")
