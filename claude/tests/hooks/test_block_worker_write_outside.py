"""Tests for block-worker-write-outside.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Expected verdicts come from the hook's docstring, not from its code. HOME and a
repository are made in a temporary folder outside the scratchpad root; the
cases that need a real scratchpad folder make one under it.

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
    # No [[ on the line hides a redirection.
    ("a redirection after [[ ]]", "[[ -f a ]] > /etc/zz"),
    ("a descriptor redirection after [[ ]]", "[[ -f a ]] 2> /etc/zz"),
    ("a quoted [[ as echo's argument", "echo '[[' > /etc/zz"),
    ("a quoted [[ as grep's pattern", "grep -c '[[' f > /etc/zz"),
    ("[[ as a word after {", "echo { [[; echo x > /etc/zz; echo ]]"),
    ("[[ as a command name after a redirection", "</dev/null [[; echo x > /etc/zz; echo ]]"),
    ("[[ as a command name after a quoted if", "'if' [[; echo x > /etc/zz; echo ]]"),
    ("[[ as a command name after ! -p", "! -p [[; echo x > /etc/zz; echo ]]"),
    # Writes nothing, but blocked: the known false block.
    ("a comparison in [[ ]] with a path outside", "[[ a > /etc ]] && echo y"),
]

# Commands run in the repository that write inside, or nowhere the hook reads. (why, command)
PASSED = [
    ("a relative path", "echo x > out.log"),
    ("a new folder in the repository", "cp a new/dir/b"),
    ("the scratchpad", f"echo x > {IN}/t/f && cp a {IN}/t/b && tee {IN}/t/c"),
    ("a folder named scratchpad in the repository", "echo x > scratchpad/f"),
    ("the repository's .git", "echo msg > .git/msg"),
    ("/dev/null and descriptors", "make > /dev/null 2>&1; echo x >&2; echo x > /dev/stderr; exec 3>&-"),
    ("reading from outside", f"cat < /etc/hostname; cp {REPORT} report.md"),
    ("a variable target", 'echo x > "$OUT"; cp a "$D/b"; echo x | tee $F'),
    ("a glob target", "cp a /etc/*.conf"),
    ("process substitution", "make > >(tee out.log)"),
    ("comparisons in [[ ]] with a relative path or a variable", "[[ a > b ]] && [[ $a > $b ]] && echo y"),
    ("a redirection that is only text", "git commit -m 'echo x > /etc/x'"),
    ("a heredoc python reads", "python3 - <<'EOF'\nprint(1 > 0)\ncp = x > /etc\nEOF"),
    ("a relative path after cd, which can't be read", "cd ~ && echo x > f"),
    ("one operand", "cp /etc/x"),
]


# Deletions run in the repository. {pad} is the session's scratchpad, holding a
# file f, a directory t and a link link -> t; {other} is another session's, with
# t/f. (why, command)
DELETE_BLOCKED = [
    ("rm outside", "rm /etc/x"),
    ("rm -rf of HOME", "rm -rf ~"),
    ("rm's target after --", "rm -f -- /etc/x"),
    ("rmdir", "rmdir /etc/x"),
    ("find -delete", "find /etc -name x -delete"),
    ("find -rm", "find /etc -rm"),
    ("truncate", "truncate -s 0 /etc/x"),
    ("shred", "shred -u /etc/x"),
    ("after env", "env rm /etc/x"),
    ("in bash -c's string", "bash -c 'rm /etc/x'"),
    ("an absolute path after cd", "cd sub && rm /etc/x"),
    ("a variable set in the command", "D=/etc; rm $D/x"),
    ("a variable built from another", 'D=/etc && E="${{D}}/sub" && rm -rf "$E"'),
    ("an exported variable", "export D=/etc; rm $D/x"),
    ("$HOME", 'rm -rf "$HOME/x"'),
    ("HOME set only for another command", "HOME={pad}/t make; rm -rf ${{HOME}}/x"),
    ("another session's file", "rm {other}/t/f"),
    ("another session's scratchpad", "rm -rf {other}"),
    ("the folder holding another session's scratchpad", "rm -rf {other}/.."),
    ("the scratchpad root", "rm -rf {root}"),
    ("every folder under the root", "rm -rf {root}/*"),
    ("find in another session", "find {other}/t -delete"),
    ("truncate in another session", "truncate -s 0 {other}/t/f"),
    ("the scratchpad itself", "rm -rf {pad}"),
    ("the scratchpad with a slash", "rm -rf {pad}/"),
    ("find from the scratchpad", "find {pad} -name f -delete"),
    ("a file directly in it", "rm {pad}/f"),
    ("a link directly in it", "rm {pad}/link"),
    ("a glob directly in it", "rm -rf {pad}/*"),
    ("a glob that names directories too", "rm -rf {pad}/t*"),
    ("braces directly in it", "rm {pad}/{{a,b}}"),
    ("a glob through a variable", "S={pad}; rm $S/*"),
    ("out of a subdirectory with ..", "rm {pad}/t/../f"),
    ("truncate creating a file directly in it", "truncate -s 0 {pad}/new"),
    ("a glob from above that matches it", "rm -rf {pad}/../*"),
    ("a glob on its name", "rm -rf {pad}*"),
    ("a glob on its name from above", "rm -rf {pad}/../scratch*"),
    ("a glob matching every session's scratchpad", "rm -rf {root}/*/*"),
    ("a glob matching scratchpads by name", "rm -rf {root}/*/scratch*"),
    ("find from a glob that matches it", "find {pad}/../* -delete"),
    ("a glob matching another session's scratchpad", "rm -rf {other}/../*"),
    ("a glob on another session's scratchpad name", "rm -rf {other}*"),
    ("find from a glob matching another's", "find {other}/../scratch* -delete"),
    ("a glob through the folder to what lies in it", "rm -rf {pad}/../*/t*"),
    ("braces naming paths outside", "rm {{/etc/a,/etc/b}}"),
    ("braces leading out of the repository", "rm {repo}/{{x,../../y}}"),
    ("nested braces", "rm /{{tmp/x,{{etc,var}}/y}}"),
    ("truncate with braces", "truncate -s 0 {{{repo}/x,/etc/x}}"),
    ("find starting points in braces", "find {{/etc,/var}} -delete"),
    ("braces with a variable", "D=/etc; rm {{build,$D}}/x"),
    ("braces naming a file and a directory in it", "rm -rf {pad}/{{t,f}}"),
    ("a value split into words", 'F="build/x /etc/x"; rm -f $F'),
    ("a split value with text around it", 'F="x /etc"; rm build/${{F}}/y'),
]

DELETE_PASSED = [
    ("a file under a directory in the scratchpad", "rm {pad}/t/f"),
    ("a directory directly in it", "rm -rf {pad}/t"),
    ("the same with a slash", "rm -rf {pad}/t/"),
    ("rmdir of it", "rmdir {pad}/t"),
    ("a glob in it", "rm -rf {pad}/t/*"),
    ("find in it", "find {pad}/t -delete"),
    ("through a variable", 'S={pad}/t; rm -rf "$S"'),
    ("a name that does not exist", "rm -rf {pad}/missing && mkdir {pad}/missing"),
    ("the working tree", "rm -rf build && rm -f {repo}/x && find . -name '*.pyc' -delete"),
    ("a link in the repository to outside", "rm {repo}/out"),
    ("/dev/null", "truncate -s 0 /dev/null; shred /dev/null"),
    ("a relative path after cd", "cd /etc && rm x"),
    ("an unknown variable", 'rm -rf "$OUT/x" /etc/$F'),
    ("a command substitution", "D=$(mktemp -d); rm -rf $D/x"),
    ("a variable with two values", "D=/etc; D=$PWD; rm $D/x"),
    ("a loop variable", "f=/etc/x; for f in a b; do rm $f; done"),
    ("a variable read", "f=/etc/x; read f; rm $f"),
    ("$HOME in single quotes, a relative name", "rm '$HOME/x'"),
    ("what find -exec fills in", "find . -exec rm {{}} ;"),
    ("find without -delete", "find /etc -name x"),
    ("truncate --help", "truncate --help /etc/x"),
    ("text only", "git commit -m 'rm -rf /etc'"),
    ("braces under a directory in the scratchpad", "rm {pad}/t/{{a,b}}"),
    ("braces naming only a directory directly in it", "rm -rf {pad}/{{t,t}}"),
    ("braces inside the repository", "rm -rf build/{{a,b}} build/{{1..3}}"),
    ("quoted braces, one relative name", "rm '{{/etc/a,/etc/b}}'"),
    ("an escaped comma", "rm {{build\\,/etc/x}}"),
    ("a quoted value is one word", 'F="build/x /etc/x"; rm -f "$F"'),
    ("a split value inside the repository", 'F="build/x build/y"; rm -f $F'),
    ("a glob from above that matches nothing", "rm -rf {pad}/../nothing*"),
    ("a glob that matches only under a directory", "rm -rf {pad}/../*/t/*"),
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
                                  (f"{IN}/t/f", "pass"), (f"{IN}/f", "block")]:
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

    def make_scratchpad(self):
        """A real scratchpad folder under the root, with a subdirectory t."""
        os.makedirs(ROOT, exist_ok=True)
        tmp = tempfile.TemporaryDirectory(dir=ROOT)
        self.addCleanup(tmp.cleanup)
        pad = os.path.join(os.path.realpath(tmp.name), "scratchpad")
        os.makedirs(os.path.join(pad, "t"))
        return pad

    def test_writes_directly_into_a_scratchpad_are_blocked(self):
        pad = self.make_scratchpad()
        os.symlink(pad, os.path.join(pad, "t", "link"))
        cases = [
            (f"echo x > {pad}/f", None),
            (f"echo x >> {pad}/f", None),
            (f"echo x | tee {pad}/f", None),
            (f"cp a {pad}/f", None),
            (f"mv a {pad}/f", None),
            (f"cp a {pad}", None),
            (f"mv a {pad}/", None),
            (f"cp -t {pad} a b", None),
            (f"echo x > {pad}/t/../f", None),
            (f"echo x > {pad}/t/link/f", None),
            ("echo x > f", pad),
            ("cp ../a .", pad),
        ]
        for command, cwd in cases:
            with self.subTest(command=command, cwd=cwd):
                self.assertEqual(self.verdict(command, cwd), "block")
        for tool in ("Write", "Edit"):
            with self.subTest(tool=tool):
                self.assertEqual(self.file_verdict(tool, f"{pad}/f"), "block")

    def test_writes_under_a_scratchpad_pass(self):
        pad = self.make_scratchpad()
        for command in [
            f"echo x > {pad}/t/f && echo x | tee {pad}/t/g && cp a {pad}/t/h && mv a {pad}/t/i",
            f"cp a {pad}/t && mv a {pad}/t/",
            f"echo msg > {pad}/.git/msg",
            f"echo x > {pad}/t/new/f",
            f"echo x > {os.path.dirname(pad)}/f",
        ]:
            with self.subTest(command):
                self.assertEqual(self.verdict(command), "pass")

    def test_message_for_a_scratchpad_points_to_the_given_directory(self):
        r = run_hook_process(HOOK, bash(f"echo x > {IN}/f", self.repo), self.home)
        self.assertEqual(r.returncode, 2)
        for text in ("スクラッチパッド直下", "渡された一時ディレクトリの下", "状態: 相談"):
            with self.subTest(text):
                self.assertIn(text, r.stderr)

    def make_session(self):
        """The session's scratchpad and another's, with what DELETE_* name."""
        pad, other = self.make_scratchpad(), self.make_scratchpad()
        for path in (f"{pad}/f", f"{pad}/t/f", f"{other}/t/f"):
            open(path, "w").close()
        os.symlink(f"{pad}/t", f"{pad}/link")
        link = os.path.join(self.repo, "out")
        os.symlink("/etc", link)
        self.addCleanup(os.remove, link)
        return pad, other

    def delete_verdict(self, command, pad, cwd=None):
        payload = bash(command, cwd or self.repo)
        if pad:
            payload["scratchpad_dir"] = pad
        return run_hook(HOOK, payload, self.home)

    def test_deletions(self):
        pad, other = self.make_session()
        names = {"pad": pad, "other": other, "root": ROOT, "repo": self.repo}
        for cases, verdict in [(DELETE_BLOCKED, "block"), (DELETE_PASSED, "pass")]:
            for why, command in cases:
                with self.subTest(why):
                    self.assertEqual(self.delete_verdict(command.format(**names), pad), verdict)

    def test_relative_deletions_are_read_from_cwd(self):
        pad, _ = self.make_session()
        for command in ("rm f", "find -delete"):
            with self.subTest(command):
                self.assertEqual(self.delete_verdict(command, pad, pad), "block")
        self.assertEqual(self.delete_verdict("rm f", pad, f"{pad}/t"), "pass")

    def test_a_folder_named_scratchpad_under_ones_own_is_an_ordinary_one(self):
        # A glob match was judged by its parent's name even under the session's own scratchpad.
        pad, _ = self.make_session()
        os.makedirs(f"{pad}/t/scratchpad/d")
        open(f"{pad}/t/scratchpad/f", "w").close()
        for command in (f"rm -rf {pad}/t/scratchpad/*", f"rm -rf {pad}/t/*/*",
                        f"find {pad}/t/scratchpad/* -delete"):
            with self.subTest(command):
                self.assertEqual(self.delete_verdict(command, pad), "pass")

    def test_without_scratchpad_dir_other_sessions_are_not_told_apart(self):
        pad, other = self.make_session()
        for command, verdict in [
            ("rm /etc/x", "block"),
            (f"rm -rf {other}", "block"),
            (f"rm -rf {pad}/*", "block"),
            (f"rm -rf {ROOT}", "block"),
            (f"rm -rf {pad}/../*", "block"),
            (f"rm -rf {pad}*", "block"),
            (f"rm -rf {other}/../scratch*", "block"),
            (f"rm {other}/t/f", "pass"),
            (f"rm -rf {pad}/t", "pass"),
        ]:
            with self.subTest(command):
                self.assertEqual(self.delete_verdict(command, None), verdict)

    def test_delete_messages(self):
        pad, other = self.make_session()
        for command, text in [(f"rm {pad}/f", "直下のファイル"), (f"rm {other}/t/f", "作業ツリーと自分のセッション"),
                              ("rm /etc/x", "作業ツリーと自分のセッション")]:
            with self.subTest(command):
                payload = dict(bash(command, self.repo), scratchpad_dir=pad)
                r = run_hook_process(HOOK, payload, self.home)
                self.assertEqual(r.returncode, 2)
                self.assertIn(text, r.stderr)
                self.assertIn("状態: 相談", r.stderr)

    def test_unexpected_input_passes(self):
        for payload in [{"tool_name": "Read", "tool_input": {"file_path": "/etc/x"}},
                        {"tool_name": "Write", "tool_input": {}}, {"tool_name": "Bash", "tool_input": {}}]:
            with self.subTest(payload=payload):
                self.assertEqual(run_hook(HOOK, payload, self.home), "pass")
