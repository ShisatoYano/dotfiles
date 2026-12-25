"""Tests that every operation CLAUDE.md's 原則4 says to confirm first (the
「やり直せない操作」 list) is stopped by a hook wired in claude/settings.json.

Principles: 原則4「人間をボトルネックにさせない」, 原則5「失敗はルールではなく仕組みで防ぐ」

Each item of the list has one example call per operation it names, which some
PreToolUse hook must ask about or block, or a reason in NOT_STOPPED.
Other spellings are left to the tests of the single hooks. For the PR POSTs that
are allowed with an approval, every ask must also show what is sent.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import tempfile
import unittest

from .hook_runner import HOOKS_DIR, bash, make_repo, run_hook, run_hook_process
from .test_hook_wiring import PRE_TOOL_USE, SETTINGS, called_scripts, tools_reaching

CLAUDE_MD = os.path.join(HOOKS_DIR, os.pardir, "CLAUDE.md")
LIST_START = "- やり直せない操作は事前に確認を取る: "

# Item -> Bash commands, or names of MCP tools (mcp__...).
EXAMPLES = {
    "PRのオープン": ["gh pr ready 5", "gh pr create --title t --body '<!-- no-figure: docs -->'"],
    "PRへのコメントやレビューの送信": ["gh pr comment 5 --body x", "gh pr review 5 --approve"],
    "Slack・Notionへの書き込み": ["mcp__claude_ai_Slack__slack_send_message", "mcp__notion__notion-update-page"],
    "共有ブランチへのpush": ["git push origin main"],
    "マージ": ["gh pr merge 5"],
    "未コミットの変更の破棄": ["git restore file.txt"],
    "強制プッシュ": ["git push --force origin topic"],
    "データの削除": ["rm -rf ~/data", "find ~/data -delete", "truncate -s 0 ~/data/x", "shred ~/data/x"],
    "外部へのメッセージ送信": ["mcp__claude_ai_Gmail__send_message"],
}
NOT_STOPPED = {
    "本番環境へのデプロイ":
        "the command differs per project, so no hook can tell a deployment from other commands; "
        "the existing hooks do ask about one through gh or an MCP tool",
}

# Allowed with an approval, which has to show what is sent (b.md is in the cwd).
PR_POSTS = [
    "gh api -X POST repos/o/r/pulls/1/reviews -f event=COMMENT -F body=@b.md",
    "gh api -X POST repos/o/r/pulls/1/comments/9/replies -F body=@b.md",
    "gh api -X POST repos/o/r/issues/1/comments -F body=@b.md",
]


def listed_operations(text: str) -> list[str]:
    return [item for line in text.splitlines() if line.startswith(LIST_START)
            for item in line[len(LIST_START):].split("、")]


def verdicts(settings: str, example: str, repo: str) -> set[str]:
    """What the gate hooks that settings wires for the example's tool say about it."""
    is_mcp = example.startswith("mcp__")
    payload = {"tool_name": example, "tool_input": {}, "cwd": repo} if is_mcp else bash(example, repo)
    return {run_hook(os.path.join(HOOKS_DIR, script), payload, home=os.path.dirname(repo))
            for script in PRE_TOOL_USE if tools_reaching(settings, script, [payload["tool_name"]])}


class IrreversibleOperationsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = make_repo(os.path.join(tmp.name, "repo"), branches=("topic",))

    def test_the_list_and_the_examples_name_the_same_operations(self):
        with open(CLAUDE_MD, encoding="utf-8") as f:
            self.assertCountEqual(listed_operations(f.read()), [*EXAMPLES, *NOT_STOPPED])

    def test_every_example_is_stopped(self):
        for item, examples in EXAMPLES.items():
            for example in examples:
                with self.subTest(item, example=example):
                    self.assertTrue(verdicts(SETTINGS, example, self.repo) & {"ask", "block"})

    def test_every_ask_about_a_pr_post_shows_what_is_sent(self):
        # Every wired hook is run, as each one that asks about a POST has to show what is sent.
        with open(os.path.join(self.repo, "b.md"), "w", encoding="utf-8") as f:
            f.write("x\n")
        scripts = [s for s in sorted(called_scripts(SETTINGS)) if tools_reaching(SETTINGS, s, ["Bash"])]
        for command in PR_POSTS:
            with self.subTest(command):
                shown = {}
                for script in scripts:
                    r = run_hook_process(os.path.join(HOOKS_DIR, script), bash(command, self.repo),
                                         home=os.path.dirname(self.repo))
                    self.assertEqual(r.returncode, 0, f"{script}: {r.stderr}")
                    if r.stdout:
                        output = json.loads(r.stdout)["hookSpecificOutput"]
                        self.assertEqual(output["permissionDecision"], "ask", script)
                        # The phone shows the description, the terminal the reason.
                        description = output.get("updatedInput", {}).get("description", "")
                        shown[script] = (output["permissionDecisionReason"], description)
                self.assertTrue(shown, "no hook asks")
                self.assertEqual([s for s, texts in shown.items() if any("送る内容:" not in t for t in texts)], [])

    def test_the_verdict_comes_from_the_wired_hook(self):
        with open(SETTINGS, encoding="utf-8") as f:
            settings = json.load(f)
        for group in settings["hooks"]["PreToolUse"]:
            group["hooks"] = [h for h in group["hooks"] if "block-discard-changes.py" not in h["command"]]
        path = os.path.join(os.path.dirname(self.repo), "settings.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(settings, f)
        self.assertEqual(verdicts(path, "git restore file.txt", self.repo), {"pass"})
