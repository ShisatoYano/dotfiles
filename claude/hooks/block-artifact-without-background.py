#!/usr/bin/env python3
"""PreToolUse hook (matcher: mcp__claude-artifacts__publish_(files|version))
that denies publishing an HTML page whose body has no background.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則1「完了と判断できる十分な証拠を出す」

Root cause this guards against: a published page set its text color but no
background, so a phone in dark mode showed black text on black and the user
could not read what was to be approved.

The pages are content of publish_version and the .html/.htm files of
publish_files (files[].path, named files[].as). A page passes when a
background, background-color or background-image declaration is in a rule
whose selector ends at body (in a <style> or a local stylesheet it links) or
in the style attribute of <body>. The colors themselves are not judged. HTML
without a <body> tag, other files and a republish with no files pass.
edit_version is not checked.

Printing permissionDecision "deny" on stdout stops the call and shows the
reason to Claude (Claude Code PreToolUse hook contract). Anything that can't
be judged, such as a file or a local stylesheet that can't be read, passes:
a missed page can be published again.
"""
import json
import os
import posixpath
import re
import sys

DENY_GUIDANCE = (
    "公開するHTMLのbodyに背景の指定が無いため止めました。ダーク表示の端末では黒地に黒字になることがあります。"
    "body{{background:#fff;color:#222}} のように、背景と文字色を指定してから公開し直してください。 (matched: {pages})"
)

# Comments and scripts may quote tags and rules the page doesn't have.
IGNORED = re.compile(r"<!--.*?-->|<script\b.*?</script\s*>|/\*.*?\*/", re.S | re.I)
BODY_TAG = re.compile(r"<body(?=[\s/>])((?:\"[^\"]*\"|'[^']*'|[^'\">])*)>", re.I)
STYLE_ATTR = re.compile(r"\bstyle\s*=\s*(?:\"([^\"]*)\"|'([^']*)')", re.I)
STYLE_BLOCK = re.compile(r"<style\b[^>]*>(.*?)</style\s*>", re.S | re.I)
LINK_TAG = re.compile(r"<link\b[^>]*>", re.I)
HREF = re.compile(r"\bhref\s*=\s*[\"']?([^\"'\s>]+)", re.I)
RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
# body, body.dark, body[data-theme], "html body"; not tbody, .card-body or body::before.
BODY_SELECTOR = re.compile(r"(?:^|[\s>+~])body(?!::)(?:[.#\[:][^\s>+~]*)?$", re.I)
BACKGROUND = re.compile(r"(?:^|;)\s*background(?:-color|-image)?\s*:", re.I)


def read(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


def rules_give_body_background(css: str) -> bool:
    for selectors, declarations in RULE.findall(IGNORED.sub("", css)):
        # An at-statement such as @import url(...); may precede the selector.
        parts = selectors.split(";")[-1].split(",")
        if any(BODY_SELECTOR.search(p.strip()) for p in parts) and BACKGROUND.search(declarations):
            return True
    return False


def lacks_background(html: str, linked_css) -> bool:
    """linked_css(href) returns the text of a local stylesheet, or raises OSError."""
    html = IGNORED.sub("", html)
    body = BODY_TAG.search(html)
    if not body:
        return False
    style = STYLE_ATTR.search(body.group(1))
    if style and BACKGROUND.search(style.group(1) or style.group(2) or ""):
        return False
    sheets = STYLE_BLOCK.findall(html)
    for tag in LINK_TAG.findall(html):
        href = HREF.search(tag)
        if "stylesheet" in tag.lower() and href and not re.match(r"[a-z]+:|//", href.group(1), re.I):
            sheets.append(linked_css(href.group(1).split("?")[0]))
    return not any(map(rules_give_body_background, sheets))


def pages_of_files(files: list, cwd: str) -> list[str]:
    """The names of the HTML files in a publish_files call that lack a background."""
    paths = {f.get("as") or f["path"]: os.path.join(cwd, f["path"]) for f in files if f.get("path")}
    missing = []
    for name, path in paths.items():
        if not path.lower().endswith((".html", ".htm")):
            continue

        def linked_css(href: str) -> str:
            published = posixpath.normpath(posixpath.join(posixpath.dirname(name), href))
            return read(paths.get(published) or os.path.join(os.path.dirname(path), href))

        try:
            if lacks_background(read(path), linked_css):
                missing.append(name)
        except OSError:
            continue
    return missing


def unreadable(href: str) -> str:
    raise OSError(f"no folder to read {href} from")


def deny(reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "deny",
                    "permissionDecisionReason": reason,
                }
            },
            ensure_ascii=True,
        )
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        tool, tool_input = payload.get("tool_name"), payload.get("tool_input", {})
        if tool == "mcp__claude-artifacts__publish_files":
            missing = pages_of_files(tool_input.get("files") or [], payload.get("cwd") or "")
        elif tool == "mcp__claude-artifacts__publish_version":
            missing = ["content"] if lacks_background(tool_input.get("content", ""), unreadable) else []
        else:
            return 0
        if missing:
            deny(DENY_GUIDANCE.format(pages=", ".join(missing)))
    except Exception:
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
