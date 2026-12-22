"""Tests for claude/scripts/extract_session_log.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

The logs are synthetic, shaped like the entries Claude Code writes. Expected
output comes from the script's docstring: instructions, answers and replies
whole, git and gh results with their IDs, everything else left out, and
unreadable lines reported without stopping.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "scripts", "extract_session_log.py"
)

LONG = "長い指示の行。" * 600 + "末尾の印"
END = "=== 抽出の末尾 ==="


def user(content: object, **fields: object) -> dict:
    return {"type": "user", "message": {"role": "user", "content": content}, **fields}


def assistant(*blocks: dict, **fields: object) -> dict:
    return {"type": "assistant", "message": {"role": "assistant", "content": list(blocks)}, **fields}


def text(value: str) -> dict:
    return {"type": "text", "text": value}


def use(tool_id: str, name: str, **tool_input: object) -> dict:
    return {"type": "tool_use", "id": tool_id, "name": name, "input": tool_input}


def result(tool_id: str, content: object, error: bool = False, **fields: object) -> dict:
    return user([{"type": "tool_result", "tool_use_id": tool_id, "content": content, "is_error": error}], **fields)


def queued(prompt: object, kind: str = "human", **fields: object) -> dict:
    attached = {"type": "queued_command", "prompt": prompt, "origin": {"kind": kind}, **fields}
    return {"type": "attachment", "attachment": attached}


def extract(*entries: object) -> subprocess.CompletedProcess:
    """Run the script on a log of these entries; a str is written as is."""
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "log.jsonl")
        with open(path, "w", encoding="utf-8") as f:
            for entry in entries:
                f.write((entry if isinstance(entry, str) else json.dumps(entry, ensure_ascii=False)) + "\n")
        return subprocess.run([sys.executable, SCRIPT, path], capture_output=True, text=True, encoding="utf-8")


class ExtractSessionLogTest(unittest.TestCase):
    def output(self, *entries: object) -> str:
        r = extract(*entries)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertTrue(r.stdout.endswith(END + "\n"))
        return r.stdout[: -len(END + "\n")]

    def test_long_instruction_answer_and_reply_are_whole(self):
        out = self.output(
            user(LONG + "A", origin={"kind": "human"}),
            assistant(use("q", "AskUserQuestion", questions=[])),
            result("q", LONG + "B"),
            assistant(text(LONG + "C")),
        )
        for suffix in "ABC":
            self.assertIn(LONG + suffix + "\n", out)

    def test_question_and_answer_with_line_numbers(self):
        question = {"question": "どれにする?", "multiSelect": True, "options": [{"label": "案1", "description": "説明1"}]}
        out = self.output(
            assistant(use("q", "AskUserQuestion", questions=[question])),
            result("q", 'Your questions have been answered: "どれにする?"="案1".'),
        )
        self.assertEqual(
            out,
            "=== ログ行1 AskUserQuestion 質問 ===\nQ: どれにする? (複数選択可)\n  - 案1: 説明1\n\n"
            '=== ログ行2 AskUserQuestion 回答 ===\nYour questions have been answered: "どれにする?"="案1".\n\n',
        )

    def test_queued_input_commands_interrupt_and_rejection(self):
        out = self.output(
            queued("途中の指示"),
            queued([text("画像つきの指示"), {"type": "image"}]),
            user("<command-message>x</command-message>\n<command-name>/x</command-name>\n<command-args>引数</command-args>"),
            user("<bash-input> git push</bash-input>"),
            user([text("[Request interrupted by user]")]),
            assistant(use("e", "Edit", file_path="/a")),
            result("e", "The user doesn't want to proceed with this tool use. the user said: やめて", error=True),
        )
        for expected in [
            "ログ行1 ユーザー(途中入力) ===\n途中の指示\n",
            "画像つきの指示\n[画像]\n",
            "ログ行3 ユーザー ===\n/x 引数\n",
            "ログ行4 ユーザー ===\n! git push\n",
            "[Request interrupted by user]",
            "ログ行7 ユーザーが Edit の実行を拒否 ===",
            "the user said: やめて",
        ]:
            self.assertIn(expected, out)

    def test_compaction_summary(self):
        out = self.output(user("圧縮の本文\n<system-reminder>\n注意書き\n</system-reminder>\n続き", isCompactSummary=True))
        self.assertEqual(out, "=== ログ行1 圧縮の要約 ===\n圧縮の本文\n続き\n\n")

    def test_commit_push_and_pr_keep_ids(self):
        commit = "cd /r && git -C /r commit -q -F - <<'EOF' && git push\nfeat: x\ngh pr merge 1\nEOF\ngit log --oneline -1"
        operation = {"pr": {"number": 7, "url": "https://github.com/o/r/pull/7", "action": "created"}}
        out = self.output(
            assistant(use("c", "Bash", command=commit)),
            result("c", "abc1234 feat: x"),
            assistant(use("p", "Bash", command="git push -u origin feat/x; gh pr create --draft")),
            result(
                "p",
                "remote: noise\n * [new branch]  feat/x -> feat/x\nhttps://github.com/o/r/pull/7",
                toolUseResult={"gitOperation": operation},
            ),
            assistant(use("m", "Bash", command="timeout 60 gh pr merge 7 --merge")),
            result("m", "Exit code 1\nblocked by hook", error=True),
        )
        for expected in [
            "$ cd /r && git -C /r commit -q -F -  && git push\ngit log --oneline -1\n",
            "abc1234 feat: x",
            "$ git push -u origin feat/x; gh pr create --draft\n",
            "[new branch]  feat/x -> feat/x",
            "https://github.com/o/r/pull/7",
            '"number": 7',
            "$ timeout 60 gh pr merge 7 --merge\n結果: 失敗\nExit code 1\nblocked by hook",
        ]:
            self.assertIn(expected, out)
        self.assertNotIn("noise", out)
        self.assertNotIn("gh pr merge 1", out)

    def commands_printed(self, *commands: str) -> str:
        entries = []
        for i, command in enumerate(commands):
            entries += [assistant(use(str(i), "Bash", command=command)), result(str(i), "")]
        return self.output(*entries)

    def test_commands_with_operations_are_printed_whole(self):
        commands = [
            'git commit -m "fix: a; b" && echo done',
            "git commit -m 'fix: (a | b) & c'",
            'git -C "/a b/r" push',
            "gh -R o/r pr merge 1",
            "if true; then git push; fi",
            'url="$(gh pr create --title "t" --draft)"',
            "git \\\n  push",
            "# it's a note\ngit push --tags",
        ]
        out = self.commands_printed(*commands)
        for command in commands:
            self.assertIn(f"$ {command}\n結果: 成功\n", out)

    def test_operation_names_inside_quotes_or_comments_are_left_out(self):
        out = self.commands_printed(
            "sed -i 's/x/(gh pr ready 153)/' f",
            'echo "a; git push | gh pr merge 1"',
            'grep -E "(git commit|git push)" f',
            "ls # ; git push",
            "python3 - <<'EOF'\ngit push\nEOF",
        )
        self.assertEqual(out, "")

    def test_output_of_user_shell_commands(self):
        out = self.output(
            user("<bash-stdout> - [deleted]  a\nmain -&gt; origin &amp;amp;</bash-stdout><bash-stderr></bash-stderr>"),
            user("<bash-stdout></bash-stdout><bash-stderr>error: x</bash-stderr>"),
            user("<bash-stdout></bash-stdout><bash-stderr></bash-stderr>"),
        )
        self.assertEqual(
            out,
            "=== ログ行1 ユーザーの ! コマンドの出力 ===\n[標準出力]\n - [deleted]  a\nmain -> origin &amp;\n\n"
            "=== ログ行2 ユーザーの ! コマンドの出力 ===\n[標準エラー]\nerror: x\n\n",
        )

    def test_noise_is_left_out(self):
        out = self.output(
            user("残す指示\n<system-reminder>\n落とす1\n</system-reminder>"),
            user([text("落とす2: Skill の本文")], isMeta=True),
            user("落とす3", origin={"kind": "task-notification"}),
            user("落とす4", origin={"kind": "peer"}),
            queued("落とす5", "task-notification"),
            queued("落とす6", "peer", isMeta=True),
            user("<local-command-stdout>落とす7</local-command-stdout>"),
            assistant({"type": "thinking", "thinking": "落とす8"}),
            assistant(use("r", "Read", file_path="/落とす9")),
            result("r", "落とす10"),
            assistant(use("g", "Bash", command='grep -rn "git push" . && git log && gh pr view 1')),
            result("g", "落とす11"),
            user("落とす12", isSidechain=True),
            assistant(text("落とす13"), isSidechain=True),
            {"type": "system", "subtype": "away_summary", "content": "落とす14"},
        )
        self.assertEqual(out, "=== ログ行1 ユーザー ===\n残す指示\n\n")

    def test_broken_lines_are_reported_and_skipped(self):
        r = extract(user("前"), "{broken", "[1]", user("後"), '{"type": "user", "mess')
        self.assertEqual(r.returncode, 0)
        self.assertIn("2, 3, 5", r.stderr)
        for expected in ["前", "後", "=== ログ行2 壊れた行 ===", "=== ログ行5 壊れた行 ===", END]:
            self.assertIn(expected, r.stdout)

    def test_missing_file_fails(self):
        r = subprocess.run([sys.executable, SCRIPT, "/nonexistent.jsonl"], capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("nonexistent", r.stderr)


if __name__ == "__main__":
    unittest.main()
