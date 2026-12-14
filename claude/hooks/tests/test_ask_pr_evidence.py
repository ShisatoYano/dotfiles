"""Tests for ask-pr-evidence.py.

Principles: 原則1「完了と判断できる十分な証拠を出す」, 原則5「失敗はルールではなく仕組みで防ぐ」

Expected verdicts come from the hook's docstring and the pull-request
skill's SKILL.md, not from its code.

Run from the repository root:
    python3 -m unittest discover -s claude/hooks/tests -v
"""
import json
import os
import re
import tempfile
import unittest

from hook_runner import HOOKS_DIR, bash, hook_path, run_hook, run_hook_process

HOOK = hook_path("ask-pr-evidence.py", "ASK_PR_EVIDENCE_HOOK")

HEREDOC = "gh pr create --draft --title t --body-file - <<'EOF'\n## Verification\n{body}\nEOF"

# PR creations whose body shows no figure and no reason. (why, command)
ASKED = [
    ("prose-only body", "gh pr create --title t --body 'tests pass'"),
    ("prose-only heredoc body", HEREDOC.format(body="tests pass")),
    ("prose-only body file", "gh pr create --title t --body-file body.md"),
    ("a marker without a reason", "gh pr create --title t --body '<!-- no-figure: -->'"),
    ("hidden behind a wrapper and a chain", "git push -u origin feat && env gh pr create --title t --body x"),
    ("the pr new alias", "gh pr new --title t --body x"),
    ("--repo before pr and before create", "gh -R o/r pr create --title t --body x; gh pr --repo o/r create --title t --body x"),
    ("an image only in the title", "gh pr create --title '![a](b)' --body x"),
    ("an image only in a shell comment", "gh pr create --title t --body x # ![a](b)"),
    ("only the second PR has an image", "gh pr create --title t --body x; gh pr create --title u --body '![a](b)'"),
    ("the body file after cd is prose only", "cd sub && gh pr create -t t -F figure.md"),
]

# PR creations with evidence that are not drafts, as pflag reads --draft/-d. (why, command)
READY = [
    ("no draft flag", "gh pr create --title t --body '![plot](https://example.com/a.png)'"),
    ("--draft=false", "gh pr create --draft=false --title t --body '![plot](https://example.com/a.png)'"),
    ("a later --draft=false wins", "gh pr create --draft --title t --body '![plot](https://example.com/a.png)' --draft=false"),
    ("-d=false", "gh pr create -d=false --title t --body '![plot](https://example.com/a.png)'"),
    ("-d as the value of --title", "gh pr create --title -d --body '![plot](https://example.com/a.png)'"),
    ("d as the value attached to -t", "gh pr create -td --body '![plot](https://example.com/a.png)'"),
    ("-d only after --", "gh pr create --title t --body '![plot](https://example.com/a.png)' -- -d"),
    ("the second PR is not a draft", "gh pr create -d --title t --body '![plot](https://example.com/a.png)'; gh pr create --title u --body '![plot](https://example.com/a.png)'"),
]

# (why, command)
PASSED = [
    ("an image in the body", "gh pr create --draft --title t --body '![plot](https://example.com/a.png)'"),
    ("-d", "gh pr create -d --title t --body '![plot](https://example.com/a.png)'"),
    ("--draft=true", "gh pr create --draft=true --title t --body '![plot](https://example.com/a.png)'"),
    ("-d=1", "gh pr create -d=1 --title t --body '![plot](https://example.com/a.png)'"),
    ("-d leading a group of short flags", "gh pr create -dt t --body '![plot](https://example.com/a.png)'"),
    ("a later --draft wins", "gh pr create --draft=false --title t --body '![plot](https://example.com/a.png)' --draft"),
    ("an img tag in a heredoc body", HEREDOC.format(body='<img src="https://example.com/a.png">')),
    ("an image in the body file", "gh pr create -d --title t -F figure.md"),
    ("an image in a body file attached to -F", "gh pr create -d --title t -Ffigure.md"),
    ("help, not a PR", "gh pr create --help"),
    ("a stated reason for no figure", HEREDOC.format(body="<!-- no-figure: docs only -->")),
    ("pr create only inside a commit message", "git commit -m 'gh pr create later'"),
    ("other gh pr commands", "gh pr view 1"),
]


class AskPrEvidenceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = self._tmp.name
        for name, text in [("body.md", "## Verification\ntests pass\n"), ("figure.md", "![plot](https://example.com/a.png)\n")]:
            with open(os.path.join(self.home, name), "w") as f:
                f.write(text)
        os.makedirs(os.path.join(self.home, "sub"))
        with open(os.path.join(self.home, "sub", "figure.md"), "w") as f:
            f.write("tests pass\n")

    def tearDown(self):
        self._tmp.cleanup()

    def test_pr_without_evidence_asks(self):
        for why, command in ASKED:
            with self.subTest(why):
                self.assertEqual(run_hook(HOOK, bash(command, self.home), self.home), "ask")

    def test_ready_pr_asks_even_with_evidence(self):
        for why, command in READY:
            with self.subTest(why):
                self.assertEqual(run_hook(HOOK, bash(command, self.home), self.home), "ask")

    def test_draft_pr_with_evidence_or_no_pr_passes(self):
        for why, command in PASSED:
            with self.subTest(why):
                self.assertEqual(run_hook(HOOK, bash(command, self.home), self.home), "pass")

    def test_message_points_at_steps_that_exist(self):
        # The message sends Claude to the pull-request skill's steps; a renamed section or step would strand it.
        r = run_hook_process(HOOK, bash("gh pr create --draft --title t --body x", self.home), self.home)
        reason = json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
        m = re.search(r"`([a-z-]+)` スキルの「([^」]+)」の(\d+)〜(\d+)", reason)
        self.assertIsNotNone(m, reason)
        skill, section, first, last = m.group(1), m.group(2), int(m.group(3)), int(m.group(4))
        with open(os.path.join(HOOKS_DIR, os.pardir, "skills", skill, "SKILL.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn(f"\n## {section}\n", text)
        body = text.split(f"\n## {section}\n", 1)[1].split("\n## ", 1)[0]
        steps = [int(n) for n in re.findall(r"^(\d+)\. ", body, re.M)]
        self.assertTrue(set(range(first, last + 1)) <= set(steps), steps)
        self.assertIn("no-figure", body)


if __name__ == "__main__":
    unittest.main()
