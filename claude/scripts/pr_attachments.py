#!/usr/bin/env python3
"""Download every image, video and file attached to a PR, so a reviewer can look at them.

Reads the rendered HTML of the PR body, its conversation comments, review
bodies, review comments and the issues it closes. GitHub signs the URLs of
private attachments only in the rendered HTML, and the signatures expire in
five minutes, so this downloads right away. Videos and animated images are cut
into frames plus one contact sheet, because a reviewer can only read stills.

    pr_attachments.py <owner/repo> <number> <outdir>

Prints JSON: `sources` (each text that was read), `attachments` (one per
image, video or file, with where it was, the text before it, the local
paths, and status ok / failed with a reason), `links` (links outside
GitHub, which are listed but not fetched) and `due_replies` (the PR author's
comments, reviews and review comments after the last one of yours, the gh
user's; all of them while you have said nothing, since any may ask you
something; one entry with status failed and a reason when the gh user is
unknown). Exits 0 even when some downloads failed: those come back as
failed. Exits 2 when gh fails elsewhere.
"""
import html.parser
import json
import os
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from typing import Any

FULL = "Accept: application/vnd.github.full+json"
SHEET_COLS, SHEET_ROWS = 4, 3
FRAMES = SHEET_COLS * SHEET_ROWS
# A link to an uploaded file, a bare video URL GitHub did not embed, or the pre-2024 form of both.
ATTACHMENT_LINK = re.compile(
    r"/user-attachments/(assets|files)/|user-images\.githubusercontent\.com/|^https://github\.com/[^/]+/[^/]+/files/\d+/")
GITHUB_HOST = re.compile(r"^https?://([^/?#]*\.)?(github\.com|githubusercontent\.com)([/?#:]|$)")
EXTENSIONS = {
    "image/png": ".png", "image/jpeg": ".jpg", "image/gif": ".gif", "image/webp": ".webp",
    "image/svg+xml": ".svg", "video/mp4": ".mp4", "video/quicktime": ".mov", "video/webm": ".webm",
}
CLOSING_ISSUES = """query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){
pullRequest(number:$number){closingIssuesReferences(first:20){nodes{number repository{nameWithOwner}}}}}}"""


class GhError(Exception):
    pass


def gh(*args: str) -> Any:
    out = subprocess.run(["gh", *args], capture_output=True, text=True)
    if out.returncode != 0:
        raise GhError(f"gh {' '.join(args)}: {out.stderr.strip()}")
    return json.loads(out.stdout)


def gh_list(path: str) -> list[dict]:
    pages = gh("api", "-H", FULL, "--paginate", "--slurp", path)
    return [item for page in pages for item in page]


class MediaParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.text = ""
        self.found: list[dict] = []
        self.links: list[str] = []
        self.in_video = False
        self.anchor: dict | None = None  # held until </a>, dropped if it turns out to wrap an image

    def handle_data(self, data: str) -> None:
        self.text += data

    def context(self) -> str:
        return " ".join(self.text.split())[-200:]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.text += " "
        a = dict(attrs)
        src = a.get("src") or ""
        if tag == "img" and src and "emoji" not in (a.get("class") or "") and "githubassets.com" not in src:
            self.anchor = None
            self.found.append({"kind": "image", "url": src, "alt": a.get("alt") or "", "context": self.context()})
        elif tag == "video":
            self.in_video = True
            if src:
                self.found.append({"kind": "video", "url": src, "alt": "", "context": self.context()})
        elif tag == "source" and self.in_video and src:
            self.found.append({"kind": "video", "url": src, "alt": "", "context": self.context()})
        elif tag == "a":
            href = a.get("href") or ""
            if ATTACHMENT_LINK.search(href):
                self.anchor = {"kind": "file", "url": href, "alt": "", "context": self.context()}
            elif href.startswith("http") and not GITHUB_HOST.match(href):
                self.anchor = {"kind": "link", "url": href}

    def handle_endtag(self, tag: str) -> None:
        self.text += " "
        if tag == "a" and self.anchor:
            if self.anchor["kind"] == "link":
                self.links.append(self.anchor["url"])
            else:
                self.found.append(self.anchor)
            self.anchor = None
        elif tag == "video":
            self.in_video = False


def strip_query(url: str) -> str:
    """The signed query is a short-lived credential: keep it out of the output."""
    return re.split(r"[?#]", url, maxsplit=1)[0]


def download(url: str, stem: str) -> tuple[str, str]:
    with urllib.request.urlopen(url, timeout=120) as res:
        ctype = res.headers.get_content_type()
        ext = EXTENSIONS.get(ctype) or os.path.splitext(urllib.parse.urlsplit(url).path)[1] or ".bin"
        path = stem + ext
        with open(path, "wb") as f:
            while chunk := res.read(1 << 20):
                f.write(chunk)
    return path, ctype


def probe(path: str) -> tuple[float, int]:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-count_packets", "-select_streams", "v:0",
         "-show_entries", "stream=nb_read_packets,duration:format=duration", "-of", "json", path],
        capture_output=True, text=True, check=True)
    info = json.loads(out.stdout)
    stream = (info.get("streams") or [{}])[0]
    # The container's duration also covers a longer audio track; a GIF has only the container's.
    duration = float(stream.get("duration") or info.get("format", {}).get("duration") or 0)
    packets = int(stream.get("nb_read_packets") or 0)
    return duration, packets


def cut_frames(path: str, stem: str, duration: float) -> tuple[list[dict], str]:
    folder, name = os.path.split(stem)
    for old in os.listdir(folder):  # a rerun into the same folder must not pass off the last run's frames
        if old.startswith(name + "-frame"):
            os.remove(os.path.join(folder, old))
    fps = FRAMES / duration
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-vf", f"fps={fps}", "-frames:v", str(FRAMES),
                    f"{stem}-frame%02d.png"], check=True)
    sheet = f"{stem}-sheet.png"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", path, "-vf",
                    f"fps={fps},scale=480:-2,tile={SHEET_COLS}x{SHEET_ROWS}", "-frames:v", "1", sheet], check=True)
    frames = sorted(f for f in os.listdir(folder) if f.startswith(name + "-frame"))
    return [{"t": round(i / fps, 2), "path": os.path.join(folder, f)} for i, f in enumerate(frames)], sheet


def fetch(item: dict, stem: str) -> dict:
    out = {**item, "url": strip_query(item["url"]), "status": "ok"}
    try:
        path, ctype = download(item["url"], stem)
    except Exception as e:
        return {**out, "status": "failed", "reason": str(e)}
    out["path"] = path
    if item["kind"] == "file" and ctype == "text/html":
        return {**out, "status": "failed", "reason": "got an HTML page, likely a sign-in page"}
    if item["kind"] == "file" and ctype.split("/")[0] in ("image", "video"):
        out["kind"] = ctype.split("/")[0]
    if ctype.startswith("video/") or ctype == "image/gif":
        try:
            duration, packets = probe(path)
            if packets > 1 and duration > 0:
                out["kind"] = "video" if ctype.startswith("video/") else "animation"
                out["duration"] = round(duration, 2)
                out["frames"], out["sheet"] = cut_frames(path, stem, duration)
        except (subprocess.CalledProcessError, OSError, ValueError) as e:
            out.update(status="failed", reason=f"frames: {e}")
    return out


def sources(repo: str, number: str) -> tuple[list[dict], list[dict]]:
    pr = gh("api", "-H", FULL, f"repos/{repo}/pulls/{number}")
    found = [{"source": "pr_body", "author": pr["user"]["login"], "html": pr.get("body_html") or ""}]
    said: list[dict] = []
    for c in gh_list(f"repos/{repo}/issues/{number}/comments"):
        found.append({"source": f"comment:{c['id']}", "author": c["user"]["login"], "html": c.get("body_html") or ""})
        said.append({**found[-1], "at": c.get("created_at") or "", "text": c.get("body_text") or ""})
    pending = set()  # a review not yet submitted, with its comments, has not been said
    submitted = {}  # a comment drafted in a pending review is said when the review is submitted
    for r in gh_list(f"repos/{repo}/pulls/{number}/reviews"):
        if r.get("body_html"):
            found.append({"source": f"review:{r['id']}", "author": r["user"]["login"], "html": r["body_html"]})
        if r.get("state") == "PENDING":
            pending.add(r["id"])
        elif r.get("submitted_at"):  # an approval without a body still counts as yours
            submitted[r["id"]] = r["submitted_at"]
            said.append({"source": f"review:{r['id']}", "author": r["user"]["login"], "at": r["submitted_at"],
                         "text": r.get("body_text") or ""})
    for c in gh_list(f"repos/{repo}/pulls/{number}/comments"):
        where = f"{c['path']}:{c.get('line') or c.get('original_line')}"
        found.append({"source": f"review_comment:{c['id']} {where}", "author": c["user"]["login"],
                      "html": c.get("body_html") or ""})
        if c.get("pull_request_review_id") not in pending:
            at = max(c.get("created_at") or "", submitted.get(c.get("pull_request_review_id"), ""))
            said.append({**found[-1], "at": at, "text": c.get("body_text") or ""})
    try:
        me = gh("api", "user")["login"]
        last = max((s["at"] for s in said if s["author"] == me), default="")
        due = [{k: s[k] for k in ("source", "at", "text")} for s in sorted(said, key=lambda s: s["at"])
               if s["author"] == pr["user"]["login"] != me and s["at"] > last]
    except GhError as e:
        due = [{"status": "failed", "reason": str(e)}]
    owner, name = repo.split("/")
    q = gh("api", "graphql", "-F", f"owner={owner}", "-F", f"name={name}", "-F", f"number={number}",
           "-f", f"query={CLOSING_ISSUES}")
    for issue in q["data"]["repository"]["pullRequest"]["closingIssuesReferences"]["nodes"]:
        ref = f"{issue['repository']['nameWithOwner']}#{issue['number']}"
        got = gh("api", "-H", FULL, f"repos/{issue['repository']['nameWithOwner']}/issues/{issue['number']}")
        found.append({"source": f"issue:{ref}", "author": got["user"]["login"], "html": got.get("body_html") or ""})
    return found, due


def main() -> None:
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    repo, number, outdir = sys.argv[1:]
    os.makedirs(outdir, exist_ok=True)
    try:
        found, due = sources(repo, number)
    except GhError as e:
        print(e, file=sys.stderr)
        sys.exit(2)
    result: dict[str, list] = {"sources": [], "attachments": [], "links": [], "due_replies": due}
    for src in found:
        parser = MediaParser()
        parser.feed(src["html"])
        result["sources"].append({"source": src["source"], "author": src["author"], "attachments": len(parser.found)})
        result["links"] += [{"source": src["source"], "url": u} for u in dict.fromkeys(parser.links)]
        seen = set()
        for item in parser.found:
            key = strip_query(item["url"])
            if key in seen:
                continue
            seen.add(key)
            n = len(result["attachments"]) + 1
            att = fetch(item, os.path.join(outdir, f"a{n:02d}"))
            result["attachments"].append({"id": f"a{n:02d}", "source": src["source"], "author": src["author"], **att})
    json.dump(result, sys.stdout, ensure_ascii=False, indent=1)
    print()


if __name__ == "__main__":
    main()
