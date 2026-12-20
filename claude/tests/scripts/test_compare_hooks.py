"""Tests for claude/scripts/compare_hooks.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Each case builds a throwaway repository with one Bash hook, commits a base and
a head that loosens or tightens it, and reads the lines the script prints.
Expected lines come from the script's docstring.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

from hooks.hook_runner import git

SCRIPT = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "scripts", "compare_hooks.py")
SETTINGS = {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "python3 ~/dotfiles/claude/hooks/h.py"}]}]}}
HOOK = """import json, sys
command = json.load(sys.stdin)["tool_input"]["command"]
if {blocks}:
    sys.exit(2)
if "ls" in command and {asks}:
    print(json.dumps({{"hookSpecificOutput": {{"permissionDecision": "ask"}}}}))
"""
TEST = 'CASES = [("removes a folder", "rm -rf x"), ("lists", "ls")]\n'


def write(repo: str, path: str, text: str) -> None:
    os.makedirs(os.path.dirname(os.path.join(repo, path)), exist_ok=True)
    with open(os.path.join(repo, path), "w", encoding="utf-8") as f:
        f.write(text)


class CompareHooksTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = os.path.join(self._tmp.name, "repo")
        git(self._tmp.name, "init", "-q", "-b", "main", self.repo)
        write(self.repo, "claude/settings.json", json.dumps(SETTINGS))
        write(self.repo, "claude/tests/hooks/test_h.py", TEST)
        self.commit("base", blocks='"rm" in command', asks=False)
        self.commit("head", blocks='"rm -rf /" in command', asks=True)

    def tearDown(self):
        self._tmp.cleanup()

    def commit(self, tag: str, **hook: object) -> None:
        write(self.repo, "claude/hooks/h.py", HOOK.format(**hook))
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", tag)
        git(self.repo, "tag", tag)

    def run_script(self, *args: str, cwd: str | None = None) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, SCRIPT, *args], capture_output=True, text=True, cwd=cwd or self.repo)

    def test_same_ref_has_no_difference(self):
        r = self.run_script("base", "base")
        lines = r.stdout.splitlines()
        self.assertEqual((r.returncode, lines[:-1]), (0, ["cases=6 hooks=1 run=0 looser=0 stricter=0 changed=0"]), r.stderr)
        # The last line names what the run cannot reach and where to check it instead.
        for word in ["session", "HOME", "claude/tests/hooks"]:
            self.assertIn(word, lines[-1])

    def test_loosened_hook_is_looser_with_the_cd_and_wrapper_forms(self):
        cases = os.path.join(self._tmp.name, "cases.txt")
        write(self._tmp.name, "cases.txt", "# a comment\nrm q\n")
        r = self.run_script("base", "head", "--cases", cases, cwd=os.path.join(self.repo, "claude"))
        self.assertEqual(r.returncode, 1, r.stderr)
        lines = r.stdout.splitlines()
        for command in ["rm -rf x", "cd sub && rm -rf x", "env rm -rf x", "rm q"]:
            self.assertIn(f"LOOSER\th.py\tblock -> pass\t{command!r}", lines)
        self.assertIn("STRICTER\th.py\tpass -> ask\t'ls'", lines)
        self.assertEqual(lines[-2], "cases=9 hooks=1 run=1 looser=6 stricter=3 changed=0")
        other = os.path.join(self._tmp.name, "other")
        git(self.repo, "worktree", "add", "-q", "--detach", other, "base")
        for why, cwd, args in [("the top", self.repo, ()), ("another worktree", other, ()), ("outside", self._tmp.name, ("--repo", other))]:
            with self.subTest(why):
                self.assertEqual(self.run_script("base", "head", "--cases", cases, *args, cwd=cwd).stdout, r.stdout)

    def test_a_changed_helper_module_runs_the_hook(self):
        write(self.repo, "claude/hooks/shell_commands.py", "# changed\n")
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "helper")
        self.assertIn(" run=1 looser=0 ", self.run_script("head", "HEAD").stdout)

    def test_removed_hook_counts_as_pass(self):
        write(self.repo, "claude/settings.json", json.dumps({"hooks": {}}))
        git(self.repo, "commit", "-q", "-am", "unwire")
        r = self.run_script("base", "HEAD", "--repo", self.repo, cwd=self._tmp.name)
        self.assertEqual(r.returncode, 1)
        self.assertIn("looser=3 ", r.stdout)


if __name__ == "__main__":
    unittest.main()
