"""Tests for ask-mcp-writes.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Expected verdicts come from the hook's docstring, not from its code. The
tool names are real ones from the connected servers, plus a made-up server
that stands for one added later.

Run from the repository root:
    python3 -m unittest discover -s claude/hooks/tests -v
"""
import unittest

from hook_runner import hook_path, run_hook

HOOK = hook_path("ask-mcp-writes.py", "ASK_MCP_WRITES_HOOK")

ASKED = [
    "mcp__claude_ai_Google_Drive__trash_file",
    "mcp__claude_ai_Google_Drive__update_file",
    "mcp__claude_ai_Google_Drive__share_file",
    "mcp__claude_ai_Google_Drive__create_file",
    "mcp__claude_ai_Google_Docs__update_doc",
    "mcp__claude_ai_Google_Sheets__update_values",
    "mcp__claude_ai_Google_Calendar__create_event",
    "mcp__claude_ai_Google_Calendar__update_event",
    "mcp__claude_ai_Google_Calendar__delete_event",
    "mcp__claude_ai_Google_Calendar__respond_to_event",
    "mcp__claude_ai_Gmail__send_message",
    "mcp__claude_ai_Gmail__create_draft",
    "mcp__claude_ai_Gmail__trash_message",
    "mcp__claude_ai_Gmail__label_message",
    "mcp__claude_ai_Slack__slack_send_message",
    "mcp__claude_ai_Slack__slack_add_reaction",
    "mcp__notion__notion-create-pages",
    "mcp__notion__notion-update-page",
    "mcp__notion__notion-calendar-create-events",
    "mcp__claude_ai_Claude_Docs__delete",
    "mcp__claude-artifacts__delete_artifact",
    "mcp__claude-artifacts__db_write",
    "mcp__newsrv__do_thing",
    "mcp__newsrv__getaway",  # "get" must be a word of its own
]

PASSED = [
    "mcp__claude_ai_Google_Drive__get_file_metadata",
    "mcp__claude_ai_Google_Drive__list_recent_files",
    "mcp__claude_ai_Google_Drive__search_files",
    "mcp__claude_ai_Slack__slack_read_channel",
    "mcp__claude_ai_Slack__slack_search_public",
    "mcp__notion__notion-fetch",
    "mcp__notion__notion-get-comments",
    "mcp__notion__notion-calendar-list-events",
    "mcp__notion__notion-memory-search",
    "mcp__claude-artifacts__read_artifact",
    "mcp__claude-artifacts__db_query",
    "mcp__claude_ai_Claude_Docs__guide",
    "mcp__claude_ai_Claude_Docs__export",
    "mcp__claude-artifacts__publish_files",
    "mcp__claude-artifacts__publish_version",
    "mcp__claude-artifacts__edit_version",
    "mcp__claude_ai_Claude_Docs__create",
    "mcp__claude_ai_Claude_Docs__batch",
    "mcp__claude_ai_Claude_Docs__update",
    "mcp__claude-in-chrome__navigate",
    "mcp__newsrv__list_things",
    "Bash",
]


class AskMcpWritesTest(unittest.TestCase):
    def verdict(self, tool):
        return run_hook(HOOK, {"tool_name": tool, "tool_input": {}})

    def test_writes_ask(self):
        for tool in ASKED:
            with self.subTest(tool=tool):
                self.assertEqual(self.verdict(tool), "ask")

    def test_reads_and_private_writes_pass(self):
        for tool in PASSED:
            with self.subTest(tool=tool):
                self.assertEqual(self.verdict(tool), "pass")


if __name__ == "__main__":
    unittest.main()
