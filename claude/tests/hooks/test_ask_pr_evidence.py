"""Tests for ask-pr-evidence.py.

Principles: 原則1「完了と判断できる十分な証拠を出す」, 原則5「失敗はルールではなく仕組みで防ぐ」

Expected verdicts come from the hook's docstring and the pull-request
skill's SKILL.md, not from its code.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import re
import tempfile
import unittest

from .hook_runner import HOOKS_DIR, bash, hook_path, run_hook, run_hook_process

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
    ("a substitution bash expands in an unquoted python3 heredoc", "python3 - <<EOF\nx = \"$(gh pr create --title t)\"\nEOF"),
    ("a python3 heredoc's output piped to sh", "python3 - <<'EOF' | sh\ngh pr create --title t --body x\nEOF"),
    ("a bash heredoc", "bash <<'EOF'\ngh pr create --title t --body x\nEOF"),
    ("a PR after a python3 heredoc", "python3 - <<'EOF'\nprint(1)\nEOF\ngh pr create --title t --body x"),
]

# Ways a shell runs what a python3 or node heredoc prints. {script} is the
# interpreter with its quoted heredoc opener, {body} the lines after it. (why, template)
OUTPUT_TAKEN = [
    ("bash -c of a substitution", 'bash -c "$({script}\n{body}\n)"'),
    ("eval of a substitution", 'eval "$({script}\n{body}\n)"'),
    ("bash reading a process substitution", "bash <({script}\n{body}\n)"),
    ("source of a process substitution", "source <({script}\n{body}\n)"),
    ("a here-string of a substitution", 'sh <<< "$({script}\n{body}\n)"'),
    ("eval of an assigned substitution", 'x=$({script}\n{body}\n); eval "$x"'),
    ("eval of a quoted backquote", 'eval "`{script}\n{body}\n`"'),
    ("a bare substitution", "$({script}\n{body}\n)"),
    ("piped to bash /dev/stdin", "{script} | bash /dev/stdin\n{body}"),
    ("piped to source /dev/stdin", "{script} | source /dev/stdin\n{body}"),
    ("piped to xargs sh -c", "{script} | xargs -I{{}} sh -c '{{}}'\n{body}"),
    ("piped to a read loop", '{script} | while read l; do eval "$l"; done\n{body}'),
    ("written to a process substitution", "{script} > >(sh)\n{body}"),
    ("written to a file sh runs", "{script} > f.sh; sh f.sh\n{body}"),
    ("written to a file bash runs", "{script} > f.sh && bash f.sh\n{body}"),
    ("appended to a file", "{script} >> f.sh; sh f.sh\n{body}"),
    ("both streams to a file", "{script} &> f.sh; sh f.sh\n{body}"),
    ("stderr joined, then stdout to a file", "{script} 2>&1 >f.sh; sh f.sh\n{body}"),
    ("a group written to a file", "{{ {script}\n{body}\n}} > f.sh; sh f.sh"),
    ("a subshell written to a file", "( {script}\n{body}\n) > f.sh; sh f.sh"),
    ("a group piped to bash /dev/stdin", "{{ {script}\n{body}\n}} | bash /dev/stdin"),
    ("a loop written to a file", "for i in 1; do {script}\n{body}\ndone > f.sh; sh f.sh"),
    ("stdout redirected by exec", "exec > f.sh\n{script}\n{body}\nsh f.sh"),
    ("a coprocess", 'coproc {script}\n{body}\nread l <&"${{COPROC[0]}}"; eval "$l"'),
    ("a substitution in an unquoted heredoc written to a file", "tee f.sh <<A\n$({script}\n{body}\n)\nA\nsh f.sh"),
]
PRINTERS = [
    ("python3 - <<'EOF'", 'print("$(gh pr create --title t --body x)")\nEOF'),
    ("node - <<'EOF'", "console.log(`gh pr create --title t --body x`)\nEOF"),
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

# Draft PRs with evidence whose body claims unchanged behavior without the compared marker. (why, command)
COMPARED_ASKED = [
    ("as before", "gh pr create -d --title t --body '![p](https://example.com/a.png) rm still asks as before'"),
    ("same as main in a heredoc", HEREDOC.format(body="![p](https://example.com/a.png)\nThe verdicts are the same as main.")),
    ("main と同じ in a body file", "gh pr create -d --title t -F same.md"),
    ("a compared marker without content", "gh pr create -d --title t --body '![p](https://example.com/a.png) unchanged <!-- compared: -->'"),
    ("従来通り with 通り in kanji", "gh pr create -d --title t --body '![p](https://example.com/a.png) 従来通り確認を挟む'"),
    ("これまで通り", "gh pr create -d --title t --body '![p](https://example.com/a.png) これまで通り止める'"),
    ("今まで通り", "gh pr create -d --title t --body '![p](https://example.com/a.png) 今まで通り止める'"),
    ("変わりません", "gh pr create -d --title t --body '![p](https://example.com/a.png) 判定は変わりません'"),
]

# (why, command)
PASSED = [
    ("a comparison claim with the compared marker",
     HEREDOC.format(body="![p](https://example.com/a.png)\nas before <!-- compared: compare_hooks.py main HEAD -->")),
    ("a compared marker in capitals", HEREDOC.format(body="![p](https://example.com/a.png)\nas before <!-- COMPARED: main HEAD -->")),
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
    ("pr create only in a string of a python3 heredoc", "python3 - <<'EOF'\nx = \"`gh pr create`\"\nEOF"),
    ("pr create only in a string of a node heredoc", "node - <<'EOF'\nconst x = \"`gh pr create`\";\nEOF"),
    ("only a python3 heredoc's stderr joined to stdout", "python3 - 2>&1 <<'EOF'\nx = \"`gh pr create`\"\nEOF"),
    ("only a python3 heredoc's stderr discarded", "python3 - <<'EOF' 2>/dev/null\nx = \"`gh pr create`\"\nEOF"),
]


class AskPrEvidenceTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.home = self._tmp.name
        for name, text in [("body.md", "## Verification\ntests pass\n"), ("figure.md", "![plot](https://example.com/a.png)\n"),
                           ("same.md", "![plot](https://example.com/a.png)\n判定は main と同じ\n")]:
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

    def test_pr_printed_by_a_script_and_run_by_a_shell_asks(self):
        for why, template in OUTPUT_TAKEN:
            for script, body in PRINTERS:
                if why == "eval of a quoted backquote" and script.startswith("node"):
                    continue  # node's backquote would close the outer one, so the script never gets it
                with self.subTest(why, script=script):
                    command = template.format(script=script, body=body)
                    self.assertEqual(run_hook(HOOK, bash(command, self.home), self.home), "ask")

    def test_ready_pr_asks_even_with_evidence(self):
        for why, command in READY:
            with self.subTest(why):
                self.assertEqual(run_hook(HOOK, bash(command, self.home), self.home), "ask")

    def test_comparison_claim_without_compared_marker_asks(self):
        for why, command in COMPARED_ASKED:
            with self.subTest(why):
                self.assertEqual(run_hook(HOOK, bash(command, self.home), self.home), "ask")

    def test_draft_pr_with_evidence_or_no_pr_passes(self):
        for why, command in PASSED:
            with self.subTest(why):
                self.assertEqual(run_hook(HOOK, bash(command, self.home), self.home), "pass")

    def test_message_points_at_a_section_that_exists(self):
        # The message sends Claude to the pull-request skill's section; a renamed section would strand it.
        for command, words in [("gh pr create --draft --title t --body x", ["no-figure", "github-image-upload.md"]),
                               (COMPARED_ASKED[0][1], ["compared:", "compare_hooks.py"])]:
            r = run_hook_process(HOOK, bash(command, self.home), self.home)
            reason = json.loads(r.stdout)["hookSpecificOutput"]["permissionDecisionReason"]
            m = re.search(r"`([a-z-]+)` スキルの「([^」]+)」", reason)
            self.assertIsNotNone(m, reason)
            skill, section = m.group(1), m.group(2)
            with open(os.path.join(HOOKS_DIR, os.pardir, "skills", skill, "SKILL.md"), encoding="utf-8") as f:
                text = f.read()
            self.assertIn(f"\n## {section}\n", text)
            body = text.split(f"\n## {section}\n", 1)[1].split("\n## ", 1)[0]
            for word in words:
                self.assertIn(word, body)
