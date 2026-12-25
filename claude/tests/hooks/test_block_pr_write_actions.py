"""Tests for block-pr-write-actions.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

The hook is started as a subprocess, as Claude Code does, and judged by its
contract: exit code 2 blocks, permissionDecision "ask" on stdout prompts, and
exit code 0 with empty stdout lets the command through.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from .hook_runner import run_hook_process

CLAUDE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir)
HOOK = os.path.join(CLAUDE_DIR, "hooks", "block-pr-write-actions.py")

M = "gh pr merge 1 --admin"
PIN = "gh pr merge 1 --match-head-commit abc1234"

# Risk 3: PR writes that don't read as plain `gh pr ...` text
# (Issue #53, "Ways around it"). (why, command)
WAYS_AROUND = [
    ("single & after a pinned merge", PIN + " & " + M),
    (
        "single & after an allowed POST",
        "gh api -X POST repos/o/r/issues/1/comments -F body=@b.md & gh api -X PUT repos/o/r/pulls/1/merge",
    ),
    ("newline after a pinned merge", PIN + "\n" + M),
    ("field value attached to -f", "gh api repos/o/r/issues/1/labels -flabels[]=x"),
    ("-fX=GET is a field, not the method", "gh api repos/o/r/issues/1/labels -flabels[]=bug -fX=GET"),
    ("command word split by empty quotes", "g''h pr merge 1"),
    ("quoted subcommand", 'gh "pr" merge 1'),
    ("backslash inside the command word", "g\\h pr merge 1"),
    ("ANSI-C quoted subcommand", "gh $'pr' merge 1"),
    ("line continuation inside the subcommand", "gh pr mer\\\nge 1 --admin"),
    ("quoted command name under find -exec", "find . -exec 'gh' pr merge 1 \\;"),
    ("pin only inside --body", "gh pr merge 1 --admin --body ' --match-head-commit abc1234'"),
    ("pin only after #", "gh pr merge 1 --admin # --match-head-commit abc1234"),
    ("pin behind an escaped quote", 'gh pr merge 1 --squash --body "a\\" --match-head-commit abc1234 \\""'),
    ("pin overridden by a later empty value", "gh pr merge 1 --squash --match-head-commit abc1234 --match-head-commit="),
    ("GraphQL query from a file", "gh api graphql -F query=@q.graphql"),
    ("GraphQL query from a file, attached", "gh api graphql -Fquery=@q.graphql"),
    ("GraphQL query from a command substitution", 'gh api graphql -f query="$(cat q.graphql)"'),
    ("flag before graphql", "gh api -H 'X: y' graphql -f query='mutation { x }'"),
    ("path built from a variable", 'R=o/r; gh api -X PUT "repos/$R/pulls/1/merge"'),
    ("GraphQL through an absolute URL", "gh api https://api.github.com/graphql -f query='mutation { x }'"),
    ("quoted ~ path is not a home directory", "'~/.config/gh' \"pr\" merge 1 --admin"),
    ("write to an endpoint taken whole from a variable", 'gh api "$EP" -X PUT'),
]

# Risk 2: everyday commands that only mention gh. (why, command)
DAILY = [
    ("a merge only mentioned in a commit message", "git commit -m 'gh pr merge 1'"),
    ("a review only mentioned in a python3 heredoc", "python3 - <<'EOF'\nprint('gh pr review 1 --approve')\nEOF"),
    ("commit message naming a read with $N", "git commit -m 'docs: use gh pr view $N for the check'"),
    ("braces in a mentioned path", "echo 'run gh api repos/o/r/{a,b}'"),
    ("gh as a search word under xargs", "git ls-files | xargs grep -lw gh"),
    ("an editor and a file from variables", "$EDITOR $FILE"),
    ("gh only inside a longer word of an expanded name", '"$(ghq root)"/github.com/o/r/run.sh "$ARG"'),
    ("a /gh directory given to ls", "ls ~/.config/gh $HOME"),
    ("gh as a search word before a substitution", "grep -lw gh $(git ls-files)"),
    ("gh as a search word before a path with a variable", "rg gh $HOME/dotfiles"),
    ("gh as a git log search word", "git log -S gh -- $F"),
    ("a search in the current directory", "grep -rn gh ."),
    ("read from an endpoint taken whole from a variable", 'gh api "$EP"'),
    (
        "braces in the value of -H on a read",
        "gh api repos/o/r/pulls/1/files --jq '.[] | {f: .filename}' -H{Accept:x,X-A:y}",
    ),
]

# Risk 1: forms main already blocks that broke the reverted regex versions in
# #52; the parser must read them as bash does. (why, command)
PARSER_TRAPS = [
    ("quote inside a comment must not hide the next line", "echo start # it's\n" + M + "\n# don't"),
    ("indented line is not the heredoc terminator", "cat <<'EOF'\n  EOF\n'\nEOF\n" + M + "\n# '"),
    ("-sX inside a quoted body is not the method", "gh api repos/o/r/pulls -f title=t -f 'body=curl -sX GET http://x'"),
    ("unterminated heredoc fed to a shell", "bash <<EOF\n" + M),
]

# Risk 2: what the PR skills rely on. (why, expected verdict, command)
SKILL_PATHS = [
    ("review POST", "ask", "gh api -X POST repos/o/r/pulls/1/reviews --input body.json"),
    ("thread reply POST", "ask", "gh api -X POST repos/o/r/pulls/1/comments/9/replies -F body=@b.md"),
    ("conversation comment POST", "ask", "gh api -X POST repos/o/r/issues/1/comments -F body=@b.md"),
    ("draft to ready", "ask", "gh pr ready 5 --repo o/r"),
    ("draft to ready with the number in a variable", "ask", 'gh pr ready "$N"'),
    ("back to draft", "pass", "gh pr ready 5 --undo"),
    ("back to draft with --undo=true", "pass", "gh pr ready 5 --repo o/r --undo=true"),
    ("--undo=false is a release", "ask", "gh pr ready 5 --undo=false"),
    ("the last --undo wins: false", "ask", "gh pr ready 5 --undo --undo=false"),
    ("the last --undo wins: true", "pass", "gh pr ready 5 --undo=0 --undo"),
    ("--undo value from a variable", "ask", 'gh pr ready 5 --undo="$U"'),
    ("word splitting may add --undo=false", "ask", "gh pr ready 5 --undo $X"),
    ("a quoted expansion may be --undo=false", "ask", 'gh pr ready 5 --undo "$U"'),
    ('"$@" may add --undo=false', "ask", 'set -- --undo=false; gh pr ready 5 --undo "$@"'),
    ("an array may add --undo=false", "ask", 'A=(--undo=false); gh pr ready 5 --undo "${A[@]}"'),
    ('"$*" may be --undo=false', "ask", 'gh pr ready 5 --undo "$*"'),
    ("a glob among the arguments is not read", "ask", "gh pr ready 5 --undo -- *"),
    ("back to draft chained with a release", "ask", "gh pr ready 5 --undo && gh pr ready 6"),
    ("gh pr review stays blocked", "block", "gh pr review 5 --approve"),
    ("gh pr comment stays blocked", "block", "gh pr comment 5 --body x"),
    ("merge without a pin stays blocked", "block", "gh pr merge 5 --squash"),
    (
        "allowed POST chained with another command",
        "block",
        "cat b.json && gh api -X POST repos/o/r/pulls/1/reviews --input b.json",
    ),
    ("a POST behind a wrapper still runs alone", "ask",
     "timeout 30 gh api -X POST repos/o/r/pulls/1/reviews --input body.json"),
    ("pinned merge", "ask", "gh pr merge 5 --repo o/r --squash --match-head-commit abc1234"),
    (
        "pinned merge with & inside a quoted subject",
        "ask",
        'gh pr merge 5 --repo o/r --squash --subject "Fix A & B" --match-head-commit abc1234',
    ),
    ("gh pr view", "pass", "gh pr view 5 --json title"),
    ("gh pr diff", "pass", "gh pr diff 5 --repo o/r"),
    ("gh pr checks", "pass", "gh pr checks 5 --repo o/r"),
    ("GET with a pipe inside --jq", "pass", "gh api repos/o/r/pulls/1/comments --jq '.[] | .body'"),
    ("GET with a glob-like query string", "pass", "gh api repos/o/r/issues?state=open --jq '.[].number'"),
]


# The files the allowed POSTs above send, and broken ones.
FILES = {
    "body.json": json.dumps({"event": "APPROVE", "body": "line1\nline2", "comments": [
        {"path": "a.py", "line": 3, "body": "x"}, {"path": "b.py", "position": 7, "body": "y"}]}),
    "b.md": "y" * 201,
    "broken.json": "{",
    "list.json": "[]",
    "bad-comments.json": '{"comments": ["x"]}',
}

REVIEW = "gh api -X POST repos/o/r/pulls/1/reviews"
REPLY = "gh api -X POST repos/o/r/pulls/1/comments/9/replies"
COMMENT = "gh api -X POST repos/o/r/issues/1/comments"
REVIEW_SHOWN = ["判定(event): APPROVE", "本文(11字): line1⏎line2", "インライン: 2件", "a.py:3", "b.py:position 7"]
LONG_SHOWN = ["本文(201字): " + "y" * 200 + "…"]

# What the ask for an allowed POST shows. (why, command, texts in the reason)
SHOWN = [
    ("--input JSON by a relative path", REVIEW + " --input body.json", REVIEW_SHOWN),
    ("--input= attached", REVIEW + " --input=body.json", REVIEW_SHOWN),
    ("env prefix", "env GH_HOST=github.com " + REVIEW + " --input body.json", REVIEW_SHOWN),
    ("event and body as fields", REVIEW + " -f event=REQUEST_CHANGES -f body='fix this'",
     ["判定(event): REQUEST_CHANGES", "本文(8字): fix this", "インライン: 0件"]),
    ("a review without event or body", REVIEW + " -f commit_id=abc", ["判定(event): なし", "本文: なし"]),
    ("reply body read from a file", REPLY + " -F body=@b.md", LONG_SHOWN),
    ("comment body from --field=", COMMENT + " --field=body=@b.md", LONG_SHOWN),
    ("-f does not read @file", COMMENT + " -f body=@b.md", ["本文(5字): @b.md"]),
]

# POSTs whose content can't be read. (why, command)
UNREADABLE = [
    ("no such file", REVIEW + " --input missing.json"),
    ("broken JSON", REVIEW + " --input broken.json"),
    ("JSON that is no object", REVIEW + " --input list.json"),
    ("comments that are no objects", REVIEW + " --input bad-comments.json"),
    ("path from a variable", REVIEW + ' --input "$F"'),
    ("path under ~", COMMENT + " -F body=@~/b.md"),
    ("body from a variable", COMMENT + ' -f body="$B"'),
    ("standard input", REVIEW + " --input - < body.json"),
    ("heredoc on standard input", COMMENT + " -F body=@- <<'EOF'\nx\nEOF"),
    ("not a regular file", REVIEW + " --input /dev/null"),
    ("--input with a field", REVIEW + " --input body.json -f event=APPROVE"),
    ("inline comments as fields", REVIEW + " -f 'comments[][path]=a.py' -F 'comments[][line]=1'"),
]


def run_hook(command: str, cwd: str | None = None) -> tuple[str, str]:
    payload = {"tool_name": "Bash", "tool_input": {"command": command}}
    if cwd:
        payload["cwd"] = cwd
    payload = json.dumps(payload)
    r = subprocess.run([sys.executable, HOOK], input=payload, capture_output=True, text=True, timeout=30)
    if r.returncode == 2:
        return "block", r.stdout
    if r.returncode == 0 and r.stdout:
        decision = json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]
        return decision, r.stdout
    return ("pass" if r.returncode == 0 else f"exit {r.returncode}"), r.stdout


class BlockPrWriteActionsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.dir = tmp.name
        for name, text in FILES.items():
            with open(os.path.join(cls.dir, name), "w", encoding="utf-8") as f:
                f.write(text)

    def test_the_ask_for_a_post_shows_what_it_sends(self):
        for why, command, texts in SHOWN:
            with self.subTest(why):
                verdict, out = run_hook(command, self.dir)
                self.assertEqual(verdict, "ask")
                reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
                for text in texts:
                    self.assertIn(text, reason)

    def test_the_ask_for_a_post_replaces_only_the_description(self):
        # updatedInput replaces the whole tool_input, so a field left out would be lost.
        tool_input = {"command": COMMENT + " -F body=@b.md", "description": "d", "timeout": 1000,
                      "run_in_background": True}
        r = run_hook_process(HOOK, {"tool_name": "Bash", "tool_input": tool_input, "cwd": self.dir})
        updated = json.loads(r.stdout)["hookSpecificOutput"]["updatedInput"]
        self.assertTrue(updated["description"].startswith("送る内容:"))
        self.assertEqual(updated, {**tool_input, "description": updated["description"]})

    def test_merge_and_ready_asks_leave_the_input_alone(self):
        for command in (PIN, "gh pr ready 1"):
            with self.subTest(command):
                verdict, out = run_hook(command)
                self.assertEqual(verdict, "ask")
                self.assertNotIn("updatedInput", json.loads(out)["hookSpecificOutput"])

    def test_an_absolute_path_needs_no_cwd(self):
        path = os.path.join(self.dir, "b.md")
        self.assertEqual(run_hook(f"{COMMENT} -F body=@{path}")[0], "ask")
        self.assertEqual(run_hook(COMMENT + " -F body=@b.md")[0], "block")

    def test_a_post_that_cannot_be_read_is_blocked(self):
        for why, command in UNREADABLE:
            with self.subTest(why):
                payload = {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": self.dir}
                r = subprocess.run([sys.executable, HOOK], input=json.dumps(payload),
                                   capture_output=True, text=True, timeout=30)
                self.assertEqual((r.returncode, r.stdout), (2, ""))
                self.assertIn("-F body=@<ファイル>", r.stderr)

    def test_ways_around_are_blocked(self):
        for why, command in WAYS_AROUND:
            with self.subTest(why):
                self.assertEqual(run_hook(command)[0], "block")

    def test_parser_traps_stay_blocked(self):
        for why, command in PARSER_TRAPS:
            with self.subTest(why):
                self.assertEqual(run_hook(command)[0], "block")

    def test_skill_commands_keep_working(self):
        for why, expected, command in SKILL_PATHS:
            with self.subTest(why):
                self.assertEqual(run_hook(command, self.dir)[0], expected)


    def test_daily_mentions_pass(self):
        for why, command in DAILY:
            with self.subTest(why):
                self.assertEqual(run_hook(command), ("pass", ""))

