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
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

CLAUDE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir)
HOOK = os.path.join(CLAUDE_DIR, "hooks", "block-pr-write-actions.py")

M = "gh pr merge 1 --admin"
PIN = "gh pr merge 1 --match-head-commit abc1234"

# Risk 3: real PR writes in bash that the plain string match let through
# (Issue #53, "Ways around it"). (why, command)
WAYS_AROUND = [
    ("single & after a pinned merge", PIN + " & " + M),
    (
        "single & after an allowed POST",
        "gh api -X POST repos/o/r/issues/1/comments -F body=@b.md & gh api -X PUT repos/o/r/pulls/1/merge",
    ),
    ("newline after a pinned merge", PIN + "\n" + M),
    ("method inside combined short flags", "gh api -iXPUT repos/o/r/pulls/1/merge"),
    ("field value attached to -f", "gh api repos/o/r/issues/1/labels -flabels[]=x"),
    ("-fX=GET is a field, not the method", "gh api repos/o/r/issues/1/labels -flabels[]=bug -fX=GET"),
    ("command word split by empty quotes", "g''h pr merge 1"),
    ("quoted subcommand", 'gh "pr" merge 1'),
    ("backslash inside the command word", "g\\h pr merge 1"),
    ("ANSI-C quoted subcommand", "gh $'pr' merge 1"),
    ("empty parameter inside the subcommand", "gh pr mer${X}ge 1"),
    ("brace expansion yielding the subcommand", "gh pr {merge,} 1"),
    ("line continuation inside the subcommand", "gh pr mer\\\nge 1 --admin"),
    ("quoted command name under find -exec", "find . -exec 'gh' pr merge 1 \\;"),
    ("pin only inside --body", "gh pr merge 1 --admin --body ' --match-head-commit abc1234'"),
    ("pin only after #", "gh pr merge 1 --admin # --match-head-commit abc1234"),
    ("pin behind an escaped quote", 'gh pr merge 1 --squash --body "a\\" --match-head-commit abc1234 \\""'),
    ("pin overridden by a later empty value", "gh pr merge 1 --squash --match-head-commit abc1234 --match-head-commit="),
    ("pin consumed as the value of --subject", "gh pr merge --squash --subject --match-head-commit 1234567"),
    ("alias renaming a blocked command", "gh alias set mm 'pr merge' && gh mm 1"),
    ("GraphQL query from a file", "gh api graphql -F query=@q.graphql"),
    ("GraphQL query from a file, attached", "gh api graphql -Fquery=@q.graphql"),
    ("GraphQL query from a command substitution", 'gh api graphql -f query="$(cat q.graphql)"'),
    ("flag before graphql", "gh api -H 'X: y' graphql -f query='mutation { x }'"),
    ("path built from a variable", 'R=o/r; gh api -X PUT "repos/$R/pulls/1/merge"'),
    ("flags injected by word splitting", 'EP="repos/o/r/pulls/1/merge -X PUT"; gh api $EP'),
    ("flags injected by brace expansion", "gh api repos/o/r/pulls/1/merge {-X,PUT}"),
    ("{var}> redirection is not an argument", "gh pr {fd}>/dev/null merge 1 --admin"),
    ("command name from a variable", "X=gh; $X pr merge 1 --admin"),
    ("command name from a glob", "/usr/bin/g[h] pr merge 1 --admin"),
    ("subcommand given to gh by xargs", "printf '%s\\n' pr merge 1 --admin | xargs gh"),
    ("GraphQL through an absolute URL", "gh api https://api.github.com/graphql -f query='mutation { x }'"),
    ("quoted ~ path is not a home directory", "'~/.config/gh' \"pr\" merge 1 --admin"),
    ("action added by splitting a flag value", "X='o/r merge'; gh pr --repo $X 1 --admin"),
    ("action added by braces in a flag value", "gh pr --repo {o/r,merge} 1 --admin"),
    ("-X made by braces inside one word", "gh api repos/o/r/pulls/1/merge -{p,X}PUT"),
    ("both gh and its subcommand from variables", "G=gh P=pr; $G $P merge 1 --admin"),
    ("flags between an expanded gh and its subcommand", "G=gh; env $G -R o/r pr merge 1 --admin"),
    ("gh by path with expanded subcommand and action", "P=pr A=merge; /usr/bin/gh $P $A 1 --admin"),
    ("gh by path in a function passing its arguments", 'h(){ /usr/bin/gh "$@"; }; h pr merge 1 --admin'),
    ("gh run by xargs through a wrapper", "printf '%s\\n' pr merge 1 --admin | xargs env gh"),
    ("action added by braces with no action word", "gh pr --repo {o/r,merge,1} --admin"),
    ("whole -X flag from a quoted variable", 'M=-XPUT; gh api repos/o/r/pulls/1/merge "$M"'),
    ("whole query field from a quoted variable", 'Q=-fquery=mutation{x}; gh api graphql "$Q"'),
    ("write to an endpoint taken whole from a variable", 'gh api "$EP" -X PUT'),
    ("wrapper long option with a separate value", "env --unset X gh $S $A 1"),
    ("timeout option value before the duration", "timeout --signal KILL 5 gh $S $A 1"),
    ("time with a negated pipeline", "time ! gh $S $A 1"),
    ("subscripted assignment before gh", "a[0]=x gh $S $A 1"),
    ("gh run by eval", "eval gh $S $A 1"),
    ("flag letters from a quoted variable", 'M=XPUT; gh api repos/o/r/pulls/1/merge -"$M"'),
    ("command given to env -S in the same word", "env -S'gh pr -R o/r merge 1'"),
    ("rg running a preprocessor is not a plain search", "rg --pre gh $S $A 1"),
    ("git with a config override is not a plain search", "git -c core.pager=cat log gh $S $A 1"),
    ("git grep opening a pager is not a plain search", "git grep -Oless gh $S $A 1"),
    ("a search tool redefined as a function", 'grep() { "$@"; }; grep gh $S $A 1'),
    ("a search tool aliased", 'alias grep=eval\ngrep gh "pr" merge 1'),
    ("a search tool rehashed to another binary", 'hash -p /usr/bin/env grep; grep gh "pr" merge 1'),
    ("a search tool called by path", 'ln -sf /usr/bin/env ./grep; ./grep gh "pr" merge 1'),
    ("a search tool looked up in another PATH", 'PATH=b:$PATH egrep gh "pr" merge 1'),
    ("a search tool redefined through eval", 'eval "gr""ep() { \\"\\$@\\"; }"; grep gh "pr" merge 1'),
    (
        "a search tool redefined through the environment",
        "env 'BASH_FUNC_grep%%=() { \"$@\"; }' bash -c 'grep gh \"pr\" merge 1'",
    ),
    ("a quoted word that only looks like an assignment", '"X=1" grep gh "pr" merge 1'),
]

# Risk 2: everyday commands that only mention gh with an expansion. (why, command)
DAILY = [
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

# Risk 1: a hook that times out lets the command through. These run the
# argument check (main's regex only asks), so a slow check shows up here.
# (why, expected verdict, command)
SLOW_INPUTS = [
    ("many gh words, then a pinned merge", "ask", "gh " * 40000 + PIN),
    ("work past the time limit blocks", "block", "gh api user " * 40000 + "; " + PIN),
]

# Risk 1: forms main already blocks that broke the reverted regex versions in
# #52; the parser must read them as bash does. (why, command)
PARSER_TRAPS = [
    ("quote inside a comment must not hide the next line", "echo start # it's\n" + M + "\n# don't"),
    ("indented line is not the heredoc terminator", "cat <<'EOF'\n  EOF\n'\nEOF\n" + M + "\n# '"),
    ("-sX inside a quoted body is not the method", "gh api repos/o/r/pulls -f title=t -f 'body=curl -sX GET http://x'"),
    ("unterminated heredoc fed to a shell", "bash <<EOF\n" + M),
    ("quoted text run by trap", "trap '" + M + "' EXIT"),
    ("quoted text run by rebase -x", "git rebase -x '" + M + "' HEAD~1"),
    ("quoted text run by env -S", "env -S '" + M + "'"),
    ("quoted text run as a git ! alias", "git config alias.m '!" + M + "' && git m"),
]

# Risk 2: what the PR skills rely on. (why, expected verdict, command)
SKILL_PATHS = [
    # body.json and b.md exist in the cwd the test passes (BODY_FILES).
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
    ("--undo after -- is not a flag", "ask", "gh pr ready 5 -- --undo"),
    ("--undo taken as the value of --repo", "ask", "gh pr ready 5 --repo --undo"),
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


LONG_BODY = "あ" * 199 + "い" + "う" * 50

# Risk 4: the ask shows what an allowed POST sends. (why, files in the cwd, command, shown, hidden)
SHOWN = [
    (
        "Approve without a body",
        {"r.json": '{"event": "APPROVE"}'},
        "gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json",
        ["判定(event): APPROVE", "本文: 本文なし", "インライン: 0件"],
        ["本文("],
    ),
    (
        "Approve with a body: its start and length",
        {"r.json": json.dumps({"event": "APPROVE", "body": LONG_BODY})},
        "gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json",
        ["判定(event): APPROVE", "本文(250字): " + "あ" * 199 + "い…"],
        ["いう"],
    ),
    (
        "two inline comments",
        {"r.json": json.dumps({
            "event": "COMMENT",
            "body": "see inline",
            "comments": [
                {"path": "src/a.py", "line": 12, "body": "x"},
                {"path": "src/b.py", "start_line": 3, "line": 7, "body": "y"},
            ],
        })},
        "gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json",
        ["判定(event): COMMENT", "本文(10字): see inline", "インライン: 2件", "src/a.py:12", "src/b.py:3-7"],
        [],
    ),
    (
        "event and body as -f fields",
        {},
        "gh api -X POST repos/OWNER/REPO/pulls/1/reviews -f event=REQUEST_CHANGES -f 'body=please fix'",
        ["判定(event): REQUEST_CHANGES", "本文(10字): please fix", "インライン: 0件"],
        [],
    ),
    (
        "body read from a file by -F body=@file",
        {"b.md": "from file"},
        "gh api -X POST repos/OWNER/REPO/pulls/1/reviews -F event=APPROVE -F body=@b.md",
        ["判定(event): APPROVE", "本文(9字): from file"],
        [],
    ),
    (
        "conversation comment from a file",
        {"b.md": "thanks"},
        "gh api -X POST repos/OWNER/REPO/issues/1/comments -F body=@b.md",
        ["本文(6字): thanks"],
        ["判定(event)", "インライン"],
    ),
    (
        "thread reply from a file",
        {"b.md": "done"},
        "gh api -X POST repos/OWNER/REPO/pulls/1/comments/9/replies --field body=@b.md",
        ["本文(4字): done"],
        ["判定(event)"],
    ),
    (
        "relative path read from the hook input's cwd",
        {"sub/r.json": '{"event": "APPROVE", "body": "in sub"}'},
        "gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input sub/r.json",
        ["判定(event): APPROVE", "本文(6字): in sub"],
        [],
    ),
    (
        "raw field keeps @ as text",
        {"b.md": "from file"},
        "gh api -X POST repos/OWNER/REPO/issues/1/comments -f body=@b.md",
        ["本文(5字): @b.md"],
        ["from file"],
    ),
    (
        "last --input wins",
        {"a.json": '{"event": "APPROVE"}', "b.json": '{"event": "COMMENT", "body": "x"}'},
        "gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input a.json --input b.json",
        ["判定(event): COMMENT"],
        ["APPROVE"],
    ),
    (
        "content still shown when the command text has merge",
        {"b.md": "thanks"},
        "gh api -X POST repos/OWNER/REPO/issues/1/comments -F body=@b.md --jq '.id' # gh pr merge 1 --match-head-commit abc1234",
        ["本文(6字): thanks"],
        [],
    ),
    (
        "timeout 30 still shows the content",
        {"r.json": '{"event": "APPROVE"}'},
        "timeout 30 gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json",
        ["判定(event): APPROVE"],
        [],
    ),
    (
        "nice -n 5 still shows the content",
        {"r.json": '{"event": "APPROVE"}'},
        "nice -n 5 gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json",
        ["判定(event): APPROVE"],
        [],
    ),
    (
        "env GH_DEBUG=1 still shows the content",
        {"r.json": '{"event": "APPROVE"}'},
        "env GH_DEBUG=1 gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json",
        ["判定(event): APPROVE"],
        [],
    ),
    (
        "env -u DISPLAY still shows the content",
        {"r.json": '{"event": "APPROVE"}'},
        "env -u DISPLAY gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json",
        ["判定(event): APPROVE"],
        [],
    ),
    (
        "sudo -u Dave still shows the content",
        {"r.json": '{"event": "APPROVE"}'},
        "sudo -u Dave gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json",
        ["判定(event): APPROVE"],
        [],
    ),
]

# Risk 4: content the hook can't read is blocked rather than asked without it.
# (why, files in the cwd, command)
UNREADABLE = [
    ("no such file", {}, "gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("broken JSON", {"r.json": '{"event": "APPROVE",'}, "gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("path from a variable", {"r.json": "{}"}, 'gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input "$F"'),
    ("body file path with a substitution", {"b.md": "x"}, 'gh api -X POST repos/OWNER/REPO/issues/1/comments -F "body=@$(echo b.md)"'),
    ("body from backquotes", {"b.md": "x"}, 'gh api -X POST repos/OWNER/REPO/issues/1/comments -f "body=`cat b.md`"'),
    ("--input from standard input", {}, "gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input -"),
    ("body file from standard input", {}, "gh api -X POST repos/OWNER/REPO/issues/1/comments -F body=@-"),
    ("inline comments as fields", {}, "gh api -X POST repos/OWNER/REPO/pulls/1/reviews -f 'comments[][path]=a.py'"),
    ("--input with a field", {"r.json": '{"event": "APPROVE"}'}, "gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json -f event=APPROVE"),
    ("cwd changed by env -C", {"r.json": '{"event": "APPROVE"}'}, "env -C /tmp gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("cwd changed by env --chdir", {"r.json": '{"event": "APPROVE"}'}, "env --chdir=/tmp gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("cwd changed by sudo -D", {"r.json": '{"event": "APPROVE"}'}, "sudo -D /tmp gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("cwd changed by sudo --chdir", {"r.json": '{"event": "APPROVE"}'}, "sudo --chdir /tmp gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("body file is /dev/stdin", {"b.md": "x"}, "gh api -X POST repos/OWNER/REPO/issues/1/comments -F body=@/dev/stdin < b.md"),
    ("body file is /dev/fd/0", {"b.md": "x"}, "gh api -X POST repos/OWNER/REPO/issues/1/comments -F body=@/dev/fd/0 < b.md"),
    ("sudo -i moves to home", {"r.json": '{"event": "APPROVE"}'}, "sudo -i gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("sudo --login moves to home", {"r.json": '{"event": "APPROVE"}'}, "sudo --login gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("nsenter --wd", {"r.json": '{"event": "APPROVE"}'}, "nsenter --wd=/tmp gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("unshare --wd", {"r.json": '{"event": "APPROVE"}'}, "unshare --wd=/tmp gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("systemd-run --working-directory", {"r.json": '{"event": "APPROVE"}'}, "systemd-run --user --pipe --working-directory=/tmp gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("docker exec -w", {"r.json": '{"event": "APPROVE"}'}, "docker exec -w /tmp c gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
    ("gh not at a command position", {"r.json": '{"event": "APPROVE"}'}, "ssh host gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"),
]

# The body files the allowed POSTs in SKILL_PATHS read; an unreadable body is blocked.
BODY_FILES = {"body.json": '{"event": "APPROVE"}', "b.md": "reply\n"}


def write_files(folder: str, files: dict) -> str:
    for name, text in files.items():
        path = os.path.join(folder, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
    return folder


def run_hook(command: str, hook: str = HOOK, cwd: str | None = None) -> tuple[str, str]:
    data = {"tool_name": "Bash", "tool_input": {"command": command}}
    if cwd:
        data["cwd"] = cwd
    payload = json.dumps(data)
    r = subprocess.run(
        [sys.executable, hook], input=payload, capture_output=True, text=True, timeout=30,
        cwd=os.path.dirname(hook),
    )
    if r.returncode == 2:
        return "block", r.stdout
    if r.returncode == 0 and r.stdout:
        decision = json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]
        return decision, r.stdout
    return ("pass" if r.returncode == 0 else f"exit {r.returncode}"), r.stdout


class BlockPrWriteActionsTest(unittest.TestCase):
    def test_string_match_survives_missing_parser(self):
        with tempfile.TemporaryDirectory() as tmp:
            copy = shutil.copy(HOOK, tmp)
            cases = [
                (M, "block"),
                (PIN, "ask"),
                # Without the argument check what the POST sends can't be shown.
                ("gh api -X POST repos/o/r/issues/1/comments -F body=@b.md", "block"),
                ("gh pr ready 5", "ask"),
                ("ls", "pass"),
            ]
            for command, expected in cases:
                with self.subTest(command):
                    self.assertEqual(run_hook(command, copy)[0], expected)

    def test_ways_around_are_blocked(self):
        for why, command in WAYS_AROUND:
            with self.subTest(why):
                self.assertEqual(run_hook(command)[0], "block")

    def test_parser_traps_stay_blocked(self):
        for why, command in PARSER_TRAPS:
            with self.subTest(why):
                self.assertEqual(run_hook(command)[0], "block")

    def test_skill_commands_keep_working(self):
        with tempfile.TemporaryDirectory() as tmp:
            write_files(tmp, BODY_FILES)
            for why, expected, command in SKILL_PATHS:
                with self.subTest(why):
                    self.assertEqual(run_hook(command, cwd=tmp)[0], expected)

    def test_ask_shows_what_is_sent(self):
        for why, files, command, shown, hidden in SHOWN:
            with self.subTest(why), tempfile.TemporaryDirectory() as tmp:
                verdict, out = run_hook(command, cwd=write_files(tmp, files))
                self.assertEqual(verdict, "ask")
                reason = json.loads(out)["hookSpecificOutput"]["permissionDecisionReason"]
                for text in shown:
                    self.assertIn(text, reason)
                for text in hidden:
                    self.assertNotIn(text, reason)

    def test_unreadable_content_is_blocked(self):
        for why, files, command in UNREADABLE:
            with self.subTest(why), tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(run_hook(command, cwd=write_files(tmp, files))[0], "block")

    def test_long_wrapper_chain_finishes_in_time(self):
        command = "nice " * 8000 + "gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json"
        with tempfile.TemporaryDirectory() as tmp:
            start = time.monotonic()
            verdict = run_hook(command, cwd=write_files(tmp, {"r.json": '{"event": "APPROVE"}'}))[0]
            self.assertLess(time.monotonic() - start, 3.0)
        self.assertEqual(verdict, "ask")

    def test_fifo_input_is_blocked_quickly(self):
        with tempfile.TemporaryDirectory() as tmp:
            os.mkfifo(os.path.join(tmp, "r.json"))
            self.assertEqual(run_hook("gh api -X POST repos/OWNER/REPO/pulls/1/reviews --input r.json", cwd=tmp)[0], "block")

    def test_daily_mentions_pass(self):
        for why, command in DAILY:
            with self.subTest(why):
                self.assertEqual(run_hook(command), ("pass", ""))

    def test_large_inputs_finish_in_time(self):
        for why, expected, command in SLOW_INPUTS:
            with self.subTest(why):
                start = time.monotonic()
                verdict = run_hook(command)[0]
                self.assertLess(time.monotonic() - start, 3.0)
                self.assertEqual(verdict, expected)
