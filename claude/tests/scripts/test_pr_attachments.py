"""Tests for claude/scripts/pr_attachments.py.

Principles: 原則1「完了と判断できる十分な証拠を出す」

A fake `gh` on PATH serves the rendered HTML of a PR, and a local HTTP
server stands in for GitHub's signed attachment URLs, so the parsing,
downloading and frame cutting run as a PR review runs them.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import functools
import http.server
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest

SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "scripts", "pr_attachments.py"
)

# Serves <name>.json from $FAKE_GH, the name taken from the API path; with
# --slurp, wraps it as the one page gh would return.
FAKE_GH = """#!/usr/bin/env bash
case "$*" in
  "api graphql "*) f=closing ;;
  "api user") f=me ;;
  *"repos/o/r/pulls/1/comments") f=review_comments ;;
  *"repos/o/r/pulls/1/reviews") f=reviews ;;
  *"repos/o/r/issues/1/comments") f=comments ;;
  *"repos/o/r/pulls/1") f=pr ;;
  *"repos/o/other/issues/7") f=issue ;;
  *) echo "fake gh: unexpected $*" >&2; exit 9 ;;
esac
case "$*" in *--slurp*) echo "[$(cat "$FAKE_GH/$f.json")]" ;; *) cat "$FAKE_GH/$f.json" ;; esac
"""


def user(login: str = "author") -> dict:
    return {"login": login}


class QuietHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args: object) -> None:
        pass


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs ffmpeg")
class PrAttachmentsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.media = os.path.join(self.tmp, "media")
        os.mkdir(self.media)
        handler = functools.partial(QuietHandler, directory=self.media)
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.make_media()

    def make_media(self) -> None:
        def ffmpeg(*args: str) -> None:
            subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)
        src = ["-f", "lavfi", "-i", "testsrc=size=64x48:rate=10"]
        ffmpeg(*src, "-t", "3", "-pix_fmt", "yuv420p", os.path.join(self.media, "clip.mp4"))
        ffmpeg(*src, "-t", "2", os.path.join(self.media, "anim.gif"))
        ffmpeg(*src, "-frames:v", "1", os.path.join(self.media, "shot.png"))
        ffmpeg("-f", "lavfi", "-t", "1", "-i", "testsrc=size=64x48:rate=10", "-f", "lavfi", "-i", "sine=duration=10",
               "-pix_fmt", "yuv420p", os.path.join(self.media, "short_video.mp4"))
        os.makedirs(os.path.join(self.media, "user-attachments/assets"))
        shutil.copy(os.path.join(self.media, "clip.mp4"), os.path.join(self.media, "user-attachments/assets/bare.mp4"))
        # A private file fetched without a session lands on GitHub's sign-in page.
        os.makedirs(os.path.join(self.media, "user-attachments/files/1/run.log"))
        with open(os.path.join(self.media, "user-attachments/files/1/run.log/index.html"), "w") as f:
            f.write("<html>Sign in to GitHub</html>")

    def run_with(self, body: str) -> dict:
        return self.run_script(self.pr_files(body))

    def url(self, name: str) -> str:
        return f"{self.base}/{name}?jwt=SECRET"

    def run_script(self, files: dict[str, object]) -> dict:
        bindir = os.path.join(self.tmp, "bin")
        os.makedirs(bindir, exist_ok=True)
        with open(os.path.join(bindir, "gh"), "w") as f:
            f.write(FAKE_GH)
        os.chmod(os.path.join(bindir, "gh"), 0o755)
        for name, content in files.items():
            with open(os.path.join(self.tmp, f"{name}.json"), "w") as f:
                json.dump(content, f)
        env = dict(os.environ, PATH=f"{bindir}:{os.environ['PATH']}", FAKE_GH=self.tmp)
        out = subprocess.run(["python3", SCRIPT, "o/r", "1", os.path.join(self.tmp, "out")],
                             env=env, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertNotIn("SECRET", out.stdout)
        return json.loads(out.stdout)

    def pr_files(self, body_html: str, **extra: object) -> dict[str, object]:
        files: dict[str, object] = {
            "pr": {"user": user(), "body_html": body_html},
            "comments": [], "reviews": [], "review_comments": [], "me": user("me"),
            "closing": {"data": {"repository": {"pullRequest": {"closingIssuesReferences": {"nodes": []}}}}},
        }
        files.update(extra)
        return files

    # A reviewer reads stills only: a video or an animation must come back as
    # frames and a contact sheet, a still image as itself.
    def test_cuts_videos_and_animations_into_frames(self):
        body = (f'<p>before</p><a href="{self.url("shot.png")}"><img src="{self.url("shot.png")}" alt="shot"></a>'
                f'<p>the run</p><video src="{self.url("clip.mp4")}"></video>'
                f'<p>loop</p><img src="{self.url("anim.gif")}">')
        result = self.run_script(self.pr_files(body))
        self.assertEqual(result["links"], [])
        got = result["attachments"]
        self.assertEqual([a["kind"] for a in got], ["image", "video", "animation"])
        self.assertTrue(all(a["status"] == "ok" for a in got), got)
        self.assertEqual(got[0]["context"], "before")
        self.assertNotIn("frames", got[0])
        for a in got[1:]:
            self.assertEqual(len(a["frames"]), 12)
            self.assertTrue(all(os.path.getsize(f["path"]) > 0 for f in a["frames"]))
            self.assertTrue(os.path.getsize(a["sheet"]) > 0)
        self.assertEqual(got[1]["context"], "before the run")

    # The evidence is not only in the PR body: comments, review bodies, review
    # comments and the closed issue can carry it too.
    def test_reads_every_place_text_is_written(self):
        img = f'<img src="{self.url("shot.png")}">'
        files = self.pr_files(
            "<p>no picture</p>",
            comments=[{"id": 11, "user": user("bob"), "body_html": img}],
            reviews=[{"id": 21, "user": user("eve"), "body_html": img}, {"id": 22, "user": user("eve"), "body_html": ""}],
            review_comments=[{"id": 31, "user": user("eve"), "path": "a.py", "line": 3, "body_html": img}],
            closing={"data": {"repository": {"pullRequest": {"closingIssuesReferences": {"nodes": [
                {"number": 7, "repository": {"nameWithOwner": "o/other"}}]}}}}},
            issue={"user": user("pm"), "body_html": img},
        )
        got = self.run_script(files)
        self.assertEqual([s["source"] for s in got["sources"]],
                         ["pr_body", "comment:11", "review:21", "review_comment:31 a.py:3", "issue:o/other#7"])
        self.assertEqual([a["source"] for a in got["attachments"]],
                         ["comment:11", "review:21", "review_comment:31 a.py:3", "issue:o/other#7"])
        self.assertEqual(list(got), ["sources", "attachments", "links", "due_replies"])
        self.assertEqual(list(got["sources"][0]), ["source", "author", "attachments"])
        self.assertEqual(set(got["attachments"][0]), {"id", "source", "author", "kind", "url", "alt", "context",
                                                     "status", "path"})

    # An expired signature or a deleted file must show up as unread, without
    # hiding the attachments that did download.
    def test_failed_download_is_reported_and_the_rest_continue(self):
        body = (f'<img src="{self.url("gone.png")}"><img src="http://127.0.0.1:1/closed.png">'
                f'<img src="{self.url("shot.png")}"><a href="https://drive.example.com/x">logs</a>'
                f'<a href="{self.base}/user-attachments/files/1/run.log">run.log</a>')
        got = self.run_script(self.pr_files(body))
        self.assertEqual([a["status"] for a in got["attachments"]], ["failed", "failed", "ok", "failed"])
        self.assertIn("404", got["attachments"][0]["reason"])
        self.assertIn("refused", got["attachments"][1]["reason"])
        self.assertIn("sign-in", got["attachments"][3]["reason"])
        self.assertEqual(got["links"], [{"source": "pr_body", "url": "https://drive.example.com/x"}])

    # Not knowing who you are must not cost the attachments; the replies due say they are unknown.
    def test_unknown_user_leaves_attachments_and_marks_replies_failed(self):
        files = self.pr_files(f'<img src="{self.url("shot.png")}">')
        del files["me"]
        got = self.run_script(files)
        self.assertEqual([a["status"] for a in got["attachments"]], ["ok"])
        self.assertEqual([(d["status"], d["reason"].split(":")[0]) for d in got["due_replies"]],
                         [("failed", "gh api user")])

    # GitHub leaves a video URL on a line of its own text as a plain link, and
    # a link that does not parse must not take the other attachments down.
    def test_bare_video_link_is_fetched_and_a_broken_link_is_skipped(self):
        body = (f'<p>Before: <a href="{self.base}/user-attachments/assets/bare.mp4">x</a></p>'
                '<a href="http://[bad" rel="nofollow">raw</a>')
        got = self.run_with(body)
        self.assertEqual([(a["kind"], a["status"], len(a["frames"])) for a in got["attachments"]], [("video", "ok", 12)])
        self.assertEqual([link["url"] for link in got["links"]], ["http://[bad"])

    # Frames must come from this video: not from a longer audio track, and not
    # left over from the last run into the same folder.
    def test_frames_span_the_video_and_a_rerun_replaces_them(self):
        self.run_with(f'<video src="{self.url("clip.mp4")}"></video>')
        got = self.run_with(f'<video src="{self.url("short_video.mp4")}"></video>')["attachments"][0]
        self.assertEqual(got["duration"], 1.0)
        self.assertEqual(len(got["frames"]), 12)
        frames = sorted(f for f in os.listdir(os.path.join(self.tmp, "out")) if "-frame" in f)
        self.assertEqual(frames, [os.path.basename(f["path"]) for f in got["frames"]])
        self.assertTrue(all(os.path.getmtime(f["path"]) >= os.path.getmtime(got["path"]) for f in got["frames"]))


class OldAttachmentLinkTest(unittest.TestCase):
    # Issues from before 2024 link files under /<owner>/<repo>/files/.
    def test_pre_2024_file_link_counts_as_an_attachment(self):
        spec = importlib.util.spec_from_file_location("pr_attachments", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        parser = module.MediaParser()
        parser.feed('<a href="https://github.com/o/r/files/7926165/dump.zip">dump.zip</a>')
        self.assertEqual([a["url"] for a in parser.found], ["https://github.com/o/r/files/7926165/dump.zip"])
        self.assertEqual(parser.links, [])


def at(n: int) -> str:
    return f"2026-12-01T00:00:{n:02d}Z"


class DueRepliesTest(unittest.TestCase):
    """The author's words after your last one must each get an answer, wherever they were written."""

    def due(self, comments: list, reviews: list, review_comments: list) -> list[str]:
        spec = importlib.util.spec_from_file_location("pr_attachments", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        data = {"repos/o/r/pulls/1": {"user": user()}, "user": user("me"), "graphql": {"data": {"repository": {
            "pullRequest": {"closingIssuesReferences": {"nodes": []}}}}},
            "repos/o/r/issues/1/comments": [comments], "repos/o/r/pulls/1/reviews": [reviews],
            "repos/o/r/pulls/1/comments": [review_comments]}
        module.gh = lambda *a: data["graphql" if a[-1].startswith("query=") else a[-1]]
        _, due = module.sources("o/r", "1")
        return [d["source"] for d in due]

    def test_author_words_after_my_last_are_due_in_all_three_places(self):
        def c(i: int, who: str, t: int) -> dict:
            return {"id": i, "user": user(who), "created_at": at(t), "body_text": f"c{i}", "path": "a.py", "line": 1}
        got = self.due(
            comments=[c(1, "author", 1), c(2, "me", 2), c(3, "author", 3), c(4, "author", 6), c(5, "bob", 7)],
            # an approval without a body is my last word; a pending review is not said yet
            reviews=[{"id": 21, "user": user("me"), "state": "APPROVED", "submitted_at": at(4), "body_html": ""},
                     {"id": 22, "user": user("author"), "state": "COMMENTED", "submitted_at": at(8), "body_html": "x"},
                     {"id": 23, "user": user("me"), "state": "PENDING", "body_html": ""},
                     {"id": 24, "user": user("author"), "state": "COMMENTED", "submitted_at": at(3), "body_html": "x"},
                     {"id": 25, "user": user("bob"), "state": "COMMENTED", "submitted_at": at(11), "body_html": "x"}],
            review_comments=[c(31, "author", 0), c(32, "author", 9), {**c(33, "me", 10), "pull_request_review_id": 23},
                             c(34, "bob", 12)])
        self.assertEqual(got, ["comment:4", "review:22", "review_comment:32 a.py:1"])

    # Before you have said anything, any of the author's words may be asking you.
    def test_every_author_word_is_due_when_i_have_said_nothing(self):
        got = self.due(
            comments=[{"id": 1, "user": user("author"), "created_at": at(1)},
                      {"id": 2, "user": user("bob"), "created_at": at(2)}],
            reviews=[{"id": 21, "user": user("author"), "state": "COMMENTED", "submitted_at": at(3), "body_html": "x"}],
            review_comments=[{"id": 31, "user": user("author"), "created_at": at(4), "path": "a.py", "line": 2}])
        self.assertEqual(got, ["comment:1", "review:21", "review_comment:31 a.py:2"])

    # GitHub keeps the draft time on a comment from a pending review, but it is said when the review is.
    def test_comment_drafted_before_my_last_word_is_due_once_its_review_is_submitted(self):
        got = self.due(
            comments=[{"id": 1, "user": user("me"), "created_at": at(5)}],
            reviews=[{"id": 9, "user": user("author"), "state": "COMMENTED", "submitted_at": at(10), "body_html": ""}],
            review_comments=[{"id": 31, "user": user("author"), "created_at": at(0), "pull_request_review_id": 9,
                              "path": "a.py", "line": 2}])
        self.assertEqual(got, ["review:9", "review_comment:31 a.py:2"])
