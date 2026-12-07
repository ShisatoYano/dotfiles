"""Tests for the per-PR subcommands of claude/skills/pr-task-planning/scripts/pr-scope.sh.

A fake `gh` on PATH serves canned GitHub responses, so the jq filters and
the since-review decision run as pr-watch and pr-workflow run them.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import json
import os
import subprocess
import tempfile
import unittest

SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, "skills", "pr-task-planning", "scripts", "pr-scope.sh"
)

# Serves graphql.json, view.json, pr.diff, compare.json and base.diff from $FAKE_GH; a missing file fails like a 404.
FAKE_GH = """#!/usr/bin/env bash
case "$*" in
  "api graphql "*) f=graphql.json ;;
  "pr view "*) f=view.json ;;
  "pr diff "*) f=pr.diff ;;
  "api -H "*compare/*) f=base.diff ;;
  "api repos/"*compare/*) f=compare.json ;;
  *) echo "fake gh: unexpected $*" >&2; exit 9 ;;
esac
[ -f "$FAKE_GH/$f" ] || { echo "HTTP 404" >&2; exit 1; }
cat "$FAKE_GH/$f"
"""


def diff(line: str) -> str:
    return (
        "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n"
        f"@@ -1 +1 @@\n-old\n+{line}\n"
    )


def state(reviewed: str | None, head: str = "h2", replied_at: str | None = None) -> dict:
    reviews = [{"author": {"login": "other"}, "state": "APPROVED", "body": "", "commit": {"oid": head}}]
    if reviewed:
        reviews.append({"author": {"login": "me"}, "state": "CHANGES_REQUESTED", "body": "fix", "commit": {"oid": reviewed}})
    if replied_at:
        # GitHub records a thread reply as a COMMENTED review with an empty body at the then head.
        reviews.append({"author": {"login": "me"}, "state": "COMMENTED", "body": "", "commit": {"oid": replied_at}})
    return {"data": {"viewer": {"login": "me"}, "repository": {"pullRequest": {
        "headRefOid": head, "baseRefName": "main",
        "reviews": {"nodes": reviews}, "reviewThreads": {"nodes": []}}}}}


def approved_at(commit: str, base: str = "main") -> dict:
    got = state(None)
    got["data"]["repository"]["defaultBranchRef"] = {"name": "main"}
    pr = got["data"]["repository"]["pullRequest"]
    pr["baseRefName"] = base
    pr["reviews"]["nodes"][0]["commit"]["oid"] = commit
    return got


class PrScopeTest(unittest.TestCase):
    def run_script(self, cmd: str, files: dict[str, object]) -> dict:
        with tempfile.TemporaryDirectory() as tmp:
            bindir = os.path.join(tmp, "bin")
            os.mkdir(bindir)
            with open(os.path.join(bindir, "gh"), "w") as f:
                f.write(FAKE_GH)
            os.chmod(os.path.join(bindir, "gh"), 0o755)
            for name, content in files.items():
                with open(os.path.join(tmp, name), "w") as f:
                    f.write(content if isinstance(content, str) else json.dumps(content))
            env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", FAKE_GH=tmp)
            out = subprocess.run(["bash", SCRIPT, cmd, "o/r", "1"], env=env, capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr)
            return json.loads(out.stdout)

    # pr-watch drafts a reply for each item, so a bot, the user's own words or
    # anything the user already answered must not come back as new.
    def test_new_comments_keep_only_others_after_my_last_comment(self):
        def comment(i, at, login, kind="User"):
            return {"databaseId": i, "createdAt": at, "author": {"__typename": kind, "login": login}, "body": f"c{i}"}

        def review(i, at, login, body="r", kind="User"):
            return {"databaseId": i, "submittedAt": at, "state": "COMMENTED",
                    "author": {"__typename": kind, "login": login}, "body": body}

        def thread(i, last_by, resolved=False, kind="User"):
            return {"isResolved": resolved, "isOutdated": i == 1, "path": "a.txt", "line": None if i == 1 else 1, "originalLine": 1, "first": {"nodes": [{"databaseId": i}]},
                    "last": {"nodes": [{"databaseId": i + 100, "author": {"__typename": kind, "login": last_by},
                                        "body": "t"}]}}

        pr = {"reviewThreads": {"nodes": [thread(1, "other"), thread(2, "me"), thread(3, "other", resolved=True),
                                          thread(4, "copilot", kind="Bot")]},
              "comments": {"nodes": [comment(10, "2026-01-01T00:00:00Z", "other"),
                                     comment(11, "2026-01-02T00:00:00Z", "me"),
                                     comment(12, "2026-01-03T00:00:00Z", "other"),
                                     comment(13, "2026-01-03T00:00:00Z", "ci-bot", kind="Bot"),
                                     comment(14, "2026-01-07T00:00:00Z", "other")]},
              "reviews": {"nodes": [review(20, "2026-01-01T00:00:00Z", "other"),
                                    review(21, "2026-01-03T00:00:00Z", "other"),
                                    review(22, "2026-01-03T00:00:00Z", "other", body=""),
                                    review(23, "2026-01-03T00:00:00Z", "review-bot", kind="Bot"),
                                    review(24, "2026-01-04T00:00:00Z", "other"),
                                    # answered in a review body, not the conversation
                                    review(25, "2026-01-05T00:00:00Z", "me"),
                                    review(26, "2026-01-06T00:00:00Z", "other")]}}
        got = self.run_script("new-comments", {"graphql.json": {"data": {
            "viewer": {"login": "me"}, "repository": {"pullRequest": pr}}}})
        self.assertEqual([t["id"] for t in got["threads"]], [1])
        # GitHub drops line on an outdated thread, so the original line must still locate it
        self.assertEqual((got["threads"][0]["isOutdated"], got["threads"][0]["originalLine"]), (True, 1))
        self.assertEqual([c["id"] for c in got["comments"]], [14])
        self.assertEqual([r["id"] for r in got["reviews"]], [26])

    # A rebase moves the head and makes the reviewed commit diverge, but the
    # PR's change is the same, so there is nothing to review again.
    def test_rebase_without_change_is_same(self):
        got = self.run_script("since-review", {
            "graphql.json": state("h1"), "pr.diff": diff("new"), "base.diff": diff("new"),
            "compare.json": {"status": "diverged", "commits": []}})
        self.assertEqual(got["status"], "same")

    # Indentation changes meaning in Python or YAML, so a whitespace-only fix is new work to review.
    def test_whitespace_only_change_is_not_same(self):
        got = self.run_script("since-review", {
            "graphql.json": state("h1"), "pr.diff": diff("    new"), "base.diff": diff("new"),
            "compare.json": {"status": "diverged", "commits": []}})
        self.assertEqual(got["status"], "rewritten")

    # GitHub refuses the diff of a PR over 300 files; pr-watch must still finish
    # its pass, so the head stands in for the patch and the PR counts as changed.
    def test_diff_too_large_falls_back_to_head(self):
        got = self.run_script("since-review", {
            "graphql.json": state("h1"), "base.diff": diff("new"),
            "compare.json": {"status": "ahead", "commits": []}})
        self.assertEqual(got["patch"], "head:h2")
        self.assertNotEqual(got["status"], "same")

    # A thread reply moves latestReviews to the head; the work pushed between the
    # review and the reply must still count as unreviewed.
    def test_thread_reply_does_not_move_the_reviewed_commit(self):
        got = self.run_script("since-review", {
            "graphql.json": state("h1", replied_at="h2"), "pr.diff": diff("newer"), "base.diff": diff("new"),
            "compare.json": {"status": "ahead", "commits": []}})
        self.assertEqual((got["status"], got["reviewed"], got["state"]), ("ahead", "h1", "CHANGES_REQUESTED"))

    # Plain commits on top of the reviewed one: the compare diff holds only the PR's new work.
    def test_commits_added_on_top_is_ahead(self):
        got = self.run_script("since-review", {
            "graphql.json": state("h1"), "pr.diff": diff("newer"), "base.diff": diff("new"),
            "compare.json": {"status": "ahead", "commits": [{"parents": [{"sha": "h1"}]}]}})
        self.assertEqual(got["status"], "ahead")
        self.assertEqual(got["reviewed"], "h1")

    # Merging the base branch in keeps the reviewed commit an ancestor, but the
    # compare diff would carry other people's changes, so the full diff is needed.
    def test_base_merged_in_with_change_is_rewritten(self):
        got = self.run_script("since-review", {
            "graphql.json": state("h1"), "pr.diff": diff("newer"), "base.diff": diff("new"),
            "compare.json": {"status": "ahead", "commits": [{"parents": [{"sha": "h1"}, {"sha": "m"}]}]}})
        self.assertEqual(got["status"], "rewritten")

    # After a force-push GitHub may no longer serve the reviewed commit; that must
    # not abort the pass or read as "ahead".
    def test_reviewed_commit_gone_is_rewritten(self):
        got = self.run_script("since-review", {"graphql.json": state("h1"), "pr.diff": diff("newer")})
        self.assertEqual(got["status"], "rewritten")

    # An approval only vouches for the change its reviewer read; a push after it
    # must not let the PR merge as approved.
    def test_merge_gate_change_after_approval_is_not_covered(self):
        got = self.run_script("merge-gate", {
            "graphql.json": approved_at("h1"), "pr.diff": diff("newer"), "base.diff": diff("new")})
        self.assertEqual(got["approvals"], [{"by": "other", "commit": "h1", "covers": False}])

    # A rebase moves the head without changing what was approved.
    def test_merge_gate_rebase_only_is_covered(self):
        got = self.run_script("merge-gate", {
            "graphql.json": approved_at("h1"), "pr.diff": diff("new"), "base.diff": diff("new")})
        self.assertTrue(got["approvals"][0]["covers"])

    # After a force-push the approved commit may be gone; what it covered can no longer be shown.
    def test_merge_gate_approved_commit_gone_is_not_covered(self):
        got = self.run_script("merge-gate", {"graphql.json": approved_at("h1"), "pr.diff": diff("new")})
        self.assertFalse(got["approvals"][0]["covers"])

    # The parent branch is kept after its merge, so a stacked PR would land there.
    def test_merge_gate_reports_stacked_base(self):
        got = self.run_script("merge-gate", {
            "graphql.json": approved_at("h2", base="feat/parent"), "pr.diff": diff("new")})
        self.assertEqual((got["base"], got["defaultBranch"]), ("feat/parent", "main"))
        self.assertTrue(got["approvals"][0]["covers"])

    # The priority categories read CI by result; a finished check reports conclusion,
    # a running one only state or status, and both must be counted.
    def test_pr_status_counts_checks_by_result(self):
        got = self.run_script("pr-status", {"view.json": {
            "isDraft": False, "reviewDecision": "REVIEW_REQUIRED", "mergeStateStatus": "BLOCKED",
            "statusCheckRollup": [{"conclusion": "SUCCESS"}, {"conclusion": "FAILURE"}, {"conclusion": "SUCCESS"},
                                  {"conclusion": "", "status": "IN_PROGRESS"}, {"state": "PENDING"}],
            "latestReviews": [{"author": {"login": "a"}, "state": "COMMENTED"}],
            "reviewRequests": [{"login": "b"}, {"name": "team"}], "comments": [{}, {}]}})
        self.assertEqual(got["checks"], {"SUCCESS": 2, "FAILURE": 1, "IN_PROGRESS": 1, "PENDING": 1})
        self.assertEqual((got["reviewers"], got["pending"], got["comments"]), ({"a": "COMMENTED"}, ["b", "team"], 2))

    # The review depth weighs new files apart from edits to existing ones.
    def test_pr_size_splits_added_from_modified(self):
        files = [{"path": "new.py", "changeType": "ADDED", "additions": 5, "deletions": 0},
                 {"path": "old.py", "changeType": "MODIFIED", "additions": 2, "deletions": 3},
                 {"path": "moved.py", "changeType": "RENAMED", "additions": 0, "deletions": 0}]
        got = self.run_script("pr-size", {"graphql.json": {"data": {"repository": {"pullRequest": {
            "additions": 7, "deletions": 3, "files": {"nodes": files}}}}}})
        self.assertEqual(got["added"], ["new.py"])
        self.assertEqual(got["modified"], [{"path": "old.py", "lines": 5}, {"path": "moved.py", "lines": 0}])

    # A PR comes back for another look only on new commits or on the author's answer
    # after the user's last word; older replies were already read.
    def test_rereview_counts_only_answers_after_my_last_word(self):
        def thread(path, last_by, at):
            return {"path": path, "first": {"nodes": [{"author": {"login": "me"}}]},
                    "last": {"nodes": [{"author": {"login": last_by}, "createdAt": at}]}}

        pr = {"url": "u", "author": {"login": "dev"}, "headRefOid": "h2",
              "latestReviews": {"nodes": [{"author": {"login": "me"}, "commit": {"oid": "h1"}}]},
              "reviews": {"nodes": [{"author": {"login": "me"}, "submittedAt": "2026-01-02T00:00:00Z"}]},
              "reviewThreads": {"nodes": [thread("old.py", "dev", "2026-01-01T00:00:00Z"),
                                          thread("new.py", "dev", "2026-01-03T00:00:00Z"),
                                          thread("mine.py", "me", "2026-01-03T00:00:00Z")]},
              # the user's later word in the conversation moves the cut-off past the 01-03 reply
              "comments": {"nodes": [{"author": {"login": "dev"}, "createdAt": "2026-01-01T00:00:00Z"},
                                     {"author": {"login": "dev"}, "createdAt": "2026-01-04T00:00:00Z"}]}}
        got = self.run_script("rereview", {"graphql.json": {"data": {
            "viewer": {"login": "me"}, "repository": {"pullRequest": pr}}}})
        self.assertEqual(got, {"pr": "u", "newCommits": True, "repliedThreads": ["new.py"], "authorComments": 1})

    # Nothing new since the review: the PR must stay out of the re-review list.
    def test_rereview_quiet_pr_has_no_reason(self):
        pr = {"url": "u", "author": {"login": "dev"}, "headRefOid": "h1",
              "latestReviews": {"nodes": [{"author": {"login": "me"}, "commit": {"oid": "h1"}}]},
              "reviews": {"nodes": [{"author": {"login": "me"}, "submittedAt": "2026-01-02T00:00:00Z"}]},
              "reviewThreads": {"nodes": []},
              "comments": {"nodes": [{"author": {"login": "dev"}, "createdAt": "2026-01-01T00:00:00Z"}]}}
        got = self.run_script("rereview", {"graphql.json": {"data": {
            "viewer": {"login": "me"}, "repository": {"pullRequest": pr}}}})
        self.assertEqual((got["newCommits"], got["repliedThreads"], got["authorComments"]), (False, [], 0))


if __name__ == "__main__":
    unittest.main()
