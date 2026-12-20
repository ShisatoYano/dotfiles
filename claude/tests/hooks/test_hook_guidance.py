"""Tests that a blocked command's message tells how to get around the block.

Principles: 原則4「人間をボトルネックにさせない」

The hooks' messages carry these workarounds, so each one is checked against
the message of a command it is for.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import tempfile
import unittest

from .hook_runner import bash, hook_path, run_hook_process

PR_HOOK = hook_path("block-pr-write-actions.py", "BLOCK_PR_WRITE_ACTIONS_HOOK")
PUSH_HOOK = hook_path("block-git-push.py", "BLOCK_GIT_PUSH_HOOK")
RM_HOOK = hook_path("ask-irreversible-commands.py", "ASK_IRREVERSIBLE_COMMANDS_HOOK")
DISCARD_HOOK = hook_path("block-discard-changes.py", "BLOCK_DISCARD_CHANGES_HOOK")

# (why, hook, blocked command, text the message must contain)
CASES = [
    ("pass text that names a PR command through a file", PR_HOOK, "git commit -m 'gh pr merge 1'", "git commit -F <file>"),
    ("put the search tool first when gh is a search word", PR_HOOK, "git commit -m 'gh pr merge 1'", "git grep/log/show/diff"),
    ("write the merge pin as a literal sha", PR_HOOK, "gh pr merge 1 --squash --match-head-commit $SHA", "16進の値をそのまま"),
    ("keep variables after the gh pr action", PR_HOOK, "gh pr --repo $R view 1", "アクションの後ろに置いて"),
    ("push with git -C instead of cd", PUSH_HOOK, "cd repo && git push", "git -C <path> push"),
    ("make a new folder instead of removing one", RM_HOOK, 'rm -rf "$D"', "mktemp -d"),
    ("rewrite rm with an absolute path", RM_HOOK, 'rm -rf "$D"', "絶対パスで書き直して"),
    ("leave rm outside the scratchpad to the user", RM_HOOK, 'rm -rf "$D"', "`!` での実行を頼み"),
    ("switch to a branch with git switch", DISCARD_HOOK, "cd repo && git checkout topic", "`git switch <ブランチ>`"),
    ("check out a commit with git switch --detach", DISCARD_HOOK, "cd repo && git checkout topic", "`git switch --detach <コミット>`"),
]


class HookGuidanceTest(unittest.TestCase):
    def test_block_messages_carry_the_workarounds(self):
        with tempfile.TemporaryDirectory() as home:
            for why, hook, command, text in CASES:
                with self.subTest(why):
                    r = run_hook_process(hook, bash(command, home), home)
                    self.assertEqual(r.returncode, 2, r.stdout)
                    self.assertIn(text, r.stderr)
