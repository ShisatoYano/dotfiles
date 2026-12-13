#!/usr/bin/env python3
"""Find the mechanical patterns of claude/skills/writing-check/references/style-rules.md in Markdown, HTML or plain text.

Reports one line per hit as `path:line: rule: text`. Code (fenced and indented
blocks, inline code, and <pre>, <code>, <script> and <style> elements) and the
comments in Slidev's YAML frontmatter are skipped.
Only patterns with no legitimate use are checked. The wording patterns, and the
one-bold-per-paragraph rule that defined terms legitimately break, need a reader.

Exits 1 when anything is found, 2 when a file cannot be read, 0 otherwise.

    check_prose.py docs/report.md slides.md
    git log -1 --format=%B | check_prose.py -
"""
import html
import re
import sys

# Only characters shown as emoji by default, or made so by U+FE0F: text symbols such as a legend's ★ or ✓ stay legal.
EMOJI = re.compile(
    "[\U0001F000-\U0001FAFF⌚⌛⏩-⏬⏰⏳◽◾☔☕♈-♓"
    "♿⚓⚡⚪⚫⚽⚾⛄⛅⛎⛔⛪⛲⛳⛵⛺"
    "⛽✅✊✋✨❌❎❓-❕❗➕-➗➰➿⬛⬜"
    "⭐⭕]|.️"
)
# The gitmoji after a commit type ("feat: 🎸 ...") is part of the repository's commit convention, also when a
# squash lists the subjects as bullets. The type list keeps a YAML "title: 🚀" from passing as a subject.
GITMOJI_SUBJECT = re.compile(
    r"^\s*([-*]\s+)?((fixup|squash|amend)! |Revert \")*"
    r"((feat|fix|docs|style|refactor|perf|test|chore|ci|build|release|revert)(\([^)]*\))?!?|BREAKING CHANGE): \S+\s"
)
WHAT_IS = re.compile(r"とは[?？]\s*$")
CAPS_LABEL = re.compile(r"^[A-Z][A-Z0-9 &/.-]*[A-Z0-9]$")
INLINE_CAPS_LABEL = re.compile(r">\s*([A-Z][A-Z0-9 &/.-]*[A-Z0-9])\s*</(p|span|div|small)>\s*<h[1-6]\b")
LIST_ITEM = re.compile(r"^\s*([-*+]|\d+[.)])\s+|^\s*<li\b", re.IGNORECASE)
LABEL_ITEM = re.compile(
    r"^\s*([-*+]|\d+[.)])\s+\*\*[^*]+(\*\*\s*[:：]|[:：]\*\*)"
    r"|^\s*<li\b[^>]*>\s*<(strong|b)\b[^>]*>[^<]+(</\3>\s*[:：]|[:：]</\3>)",
    re.IGNORECASE,
)
LIST_CONTAINER = re.compile(r"^\s*(</?(ul|ol)\b[^>]*>|</li>)\s*$", re.IGNORECASE)
# Words with a common literal meaning (landscape, enhance, crucial, showcase as a folder name) are left to the reader.
AI_WORDS = re.compile(
    r"\b(delv(e|es|ed|ing)|leverag(e|es|ed|ing)|utiliz(e|es|ed|ing|ation)|testament"
    r"|pivotal|foster(s|ed|ing)?|vibrant|seamless(ly)?|tapestry)\b"
    r"|I hope this helps|Let me know if",
    re.IGNORECASE,
)
URL = re.compile(r"\]\([^)]*\)|https?://\S+")
# A dash between words: a lone dash in a table cell means "none", and an en dash in "10–20" marks a range.
DASH = re.compile(r"\w\s*—\s*\w|\s–\s")
CJK = re.compile(r"[぀-ヿ㐀-鿿]")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
INLINE_CODE = re.compile(r"(`+).*?\1")
CODE_ELEMENT = re.compile(r"<(pre|code|script|style)\b[^>]*>.*?</\1>", re.IGNORECASE)
CODE_OPEN = re.compile(r"<(pre|script|style)\b", re.IGNORECASE)
CODE_CLOSE = re.compile(r"</(pre|script|style)>", re.IGNORECASE)
YAML_KEY = re.compile(r"^[A-Za-z_][\w-]*:")
TAG = re.compile(r"<[^>]+>")
MD_HEADING = re.compile(r"^ {0,3}#{1,6}\s+(.*)$")
HTML_HEADING_OPEN = re.compile(r"<h([1-6])\b[^>]*>", re.IGNORECASE)
LINK_TEXT = re.compile(r"\[([^\]]*)\]\(|<(a|button)\b[^>]*>(.*?)</\2>", re.IGNORECASE)


def plain(text: str) -> str:
    return html.unescape(TAG.sub("", text)).strip()


def prose_lines(text: str, is_html: bool) -> list[str]:
    """The lines with code and YAML comments blanked out, so that line numbers stay put."""
    lines = []
    fence = None
    in_block = in_yaml = in_list = in_indented = False
    raw = text.lstrip("﻿").split("\n")
    for i, line in enumerate(raw):
        line = line.rstrip("\r")
        blank_before = i == 0 or not raw[i - 1].strip()
        if fence:
            m = FENCE.match(line)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) and not line[m.end():].strip():
                fence = None
            lines.append("")
            continue
        if m := FENCE.match(line):
            fence = m.group(1)
            lines.append("")
            continue
        # Slidev puts YAML between --- lines at the top and at each slide; its # lines are comments, not headings.
        if line.strip() == "---":
            following = raw[i + 1] if i + 1 < len(raw) else ""
            in_yaml = not in_yaml and (i == 0 or bool(YAML_KEY.match(following)))
            lines.append("")
            continue
        if in_yaml and line.lstrip().startswith("#"):
            lines.append("")
            continue
        if not is_html and not in_list and line.startswith(("    ", "\t")) and (blank_before or in_indented):
            in_indented = True
            lines.append("")
            continue
        if line.strip():
            in_indented = False
            if LIST_ITEM.match(line):
                in_list = True
            elif not line.startswith((" ", "\t")):
                in_list = False
        line = CODE_ELEMENT.sub("", INLINE_CODE.sub("", line))
        if in_block:
            if CODE_CLOSE.search(line):
                in_block = False
            lines.append("")
            continue
        if CODE_OPEN.search(line):
            in_block = not CODE_CLOSE.search(line)
            line = line[: CODE_OPEN.search(line).start()]
        lines.append(line)
    return lines


def headings(lines: list[str]) -> dict[int, str]:
    """Heading text by line number, joining an HTML heading that a formatter split over lines."""
    found = {}
    open_no, buf, level = None, [], None
    for no, line in enumerate(lines, 1):
        if open_no is not None:
            buf.append(line)
            if re.search(rf"</h{level}>", line, re.IGNORECASE):
                found[open_no] = plain(" ".join(buf))
                open_no = None
            continue
        if m := MD_HEADING.match(line):
            found[no] = plain(m.group(1))
        elif m := HTML_HEADING_OPEN.search(line):
            level = m.group(1)
            rest = line[m.start():]
            if re.search(rf"</h{level}>", rest, re.IGNORECASE):
                found[no] = plain(re.split(rf"</h{level}>", rest, flags=re.IGNORECASE)[0])
            else:
                open_no, buf = no, [rest]
    return found


def check(text: str, is_html: bool = False) -> list[tuple[int, str, str]]:
    lines = prose_lines(text, is_html)
    titles = headings(lines)
    hits = []
    for no, line in enumerate(lines, 1):
        text_only = plain(line)
        if EMOJI.search(GITMOJI_SUBJECT.sub("", line)):
            hits.append((no, "emoji", text_only))
        title = titles.get(no)
        if title is not None:
            if title.endswith(("→", "->")):
                hits.append((no, "arrow at the end of a heading", title))
            if WHAT_IS.search(title):
                hits.append((no, "「〜とは?」heading", title))
        if any(plain(m.group(1) if m.group(1) is not None else m.group(3)).endswith(("→", "->")) for m in LINK_TEXT.finditer(line)):
            hits.append((no, "arrow at the end of a link or button", text_only))
        following = next((n for n in range(no + 1, len(lines) + 1) if lines[n - 1].strip()), None)
        if title is None and CAPS_LABEL.match(text_only) and re.search("[A-Z]{2}", text_only) and following in titles:
            hits.append((no, "capital label above a heading", text_only))
        if m := INLINE_CAPS_LABEL.search(line):
            hits.append((no, "capital label above a heading", m.group(1)))
        if m := AI_WORDS.search(URL.sub("]", text_only)):
            hits.append((no, f"AI vocabulary '{m.group(0)}'", text_only))
        if DASH.search(text_only) and not CJK.search(text_only):
            hits.append((no, "dash in English text", text_only))
    run = []
    for no, line in enumerate(lines + ["end"], 1):
        if LIST_ITEM.match(line):
            run.append((no, line))
        elif line.strip() and not LIST_CONTAINER.match(line) and not line.startswith((" ", "\t")):
            if len(run) >= 2 and all(LABEL_ITEM.match(item) for _, item in run):
                hits.append((run[0][0], "every list item is a bold label", run[0][1].strip()))
            run = []
    return sorted(hits)


def main(argv: list[str]) -> int:
    if not argv:
        print("usage: check_prose.py FILE... (- reads stdin)", file=sys.stderr)
        return 2
    found = False
    for path in argv:
        try:
            text = sys.stdin.read() if path == "-" else open(path, encoding="utf-8").read()
        except (OSError, UnicodeDecodeError) as e:
            print(f"{path}: {e}", file=sys.stderr)
            return 2
        for no, rule, excerpt in check(text, path.lower().endswith((".html", ".htm"))):
            found = True
            print(f"{path}:{no}: {rule}: {excerpt[:80]}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
