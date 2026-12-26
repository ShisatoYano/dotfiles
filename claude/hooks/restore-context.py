#!/usr/bin/env python3
"""SessionStart hook (compact and resume) that puts back into the context what
compaction and a resume drop: this session's work note, and the procedure files
the note names for the current step.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

The text itself is printed: a request to Read it is often skipped, and files
read with Read (tasks/, references/) are not re-attached. Claude Code cuts one
hook's output at 10,000 characters, so settings.json runs this once per part,
chosen by the argument:

- note: the work note, whole up to NOTE_LIMIT characters. A longer one is shown
  as its first lines and last lines, with a request to condense it. A line that
  alone is too long for its end is cut to fill that end.
- procedure-1, procedure-2: the first and second file named by a
  `手順: <absolute or ~/ path>` line of the note. Only Markdown under the skill
  directories is printed, since the note is free text. A SKILL.md is left out
  after compaction, where Claude Code re-attaches invoked skills itself, unless
  the session was ever resumed: the new process does not re-attach a skill
  invoked before it.

A resume leaves <session_id>.resumed beside the note (same id after --resume);
session-notes.py prunes it like any old file there.

Says nothing inside a subagent (its input has agent_id): the session_id is the
parent's, and a reviewer must not get the parent's note. Nor in a temporary
directory (temp_dirs.py).

Any unexpected error fails open (exit 0).
"""
import json
import os
import sys
import time

import temp_dirs

NOTES_DIR = os.path.expanduser("~/.local/state/claude-code/session-notes")
SKILL_DIRS = (os.path.expanduser("~/.claude/skills"), os.path.expanduser("~/dotfiles/claude/skills"))
PROCEDURE_PREFIX = "手順: "
NOTE_LIMIT = 5000
NOTE_HEAD = 1000
NOTE_TAIL = 4000
# Leaves room under the 10,000 cap for the lines around the file.
PROCEDURE_LIMIT = 9000


def lines_within(lines: list[str], limit: int) -> list[str]:
    """The leading lines that fit in limit characters together."""
    taken, size = [], 0
    for line in lines:
        size += len(line)
        if size > limit:
            break
        taken.append(line)
    return taken


def fill(lines: list[str], limit: int, from_end: bool) -> tuple[list[str], bool]:
    """(lines shown, whether one was cut) for one end of a note, lines ordered from that end inwards.
    The next line is cut to fill the room left only when it alone is over limit."""
    taken = lines_within(lines, limit)
    room = limit - sum(map(len, taken))
    following = lines[len(taken)] if len(taken) < len(lines) else ""
    if len(following) <= limit or not room:
        return taken, False
    return taken + [following[-room:] if from_end else following[:room]], True


def shorten(text: str) -> tuple[str, str, int, bool]:
    """(first lines, last lines, number of lines left out, whether a line was cut) of a text over NOTE_LIMIT."""
    lines = text.splitlines(keepends=True)
    head, head_cut = fill(lines, NOTE_HEAD, False)
    tail, tail_cut = fill(lines[::-1], NOTE_TAIL, True)
    omitted = max(0, len(lines) - len(head) - len(tail))
    return "".join(head), "".join(tail[::-1]), omitted, head_cut or tail_cut


def note_message(path: str, text: str, updated: float) -> str:
    when = time.strftime("%m-%d %H:%M", time.localtime(updated))
    lines = [f"このセッションの作業メモ(最終更新 {when})の中身です。記録されている状態から作業を続けてください。"]
    if len(text) <= NOTE_LIMIT:
        lines += ["----- 作業メモ ここから -----", text.rstrip("\n")]
    else:
        head, tail, omitted, cut = shorten(text)
        left_out = "と".join([f"{omitted}行"] * bool(omitted) + ["長い行の一部"] * cut)
        lines += [
            f"{len(text):,}字あり{NOTE_LIMIT:,}字を超えるので、先頭と末尾だけを出します。全文: {path}",
            "全文を Read して、今の状態だけに短くまとめ直してください。",
            "----- 作業メモ ここから -----",
            head.rstrip("\n"),
            f"……(ここで{left_out}を省略)……",
            tail.rstrip("\n"),
        ]
    lines.append("----- 作業メモ ここまで -----")
    return "\n".join(lines)


def procedure_files(note: str, skip_skill: bool) -> list[str]:
    """The files the note's 手順 lines name that may be printed, in the order written."""
    roots = [os.path.realpath(d) for d in SKILL_DIRS]
    found = []
    for line in note.splitlines():
        if not line.startswith(PROCEDURE_PREFIX):
            continue
        written = os.path.expanduser(line[len(PROCEDURE_PREFIX):].strip().strip("`"))
        if not os.path.isabs(written):
            continue
        path = os.path.realpath(written)
        if (
            path.endswith(".md")
            and any(os.path.commonpath([path, root]) == root for root in roots)
            and os.path.isfile(path)
            and not (skip_skill and os.path.basename(path) == "SKILL.md")
            and path not in found
        ):
            found.append(path)
    return found


def procedure_message(path: str) -> str:
    with open(path, encoding="utf-8", errors="replace") as f:
        text = f.read()
    lines = [f"作業メモの`手順:`にあるファイル {path} の中身です。この手順に沿って続けてください。", "----- ここから -----"]
    if len(text) <= PROCEDURE_LIMIT:
        lines.append(text.rstrip("\n"))
    else:
        lines += [text[:PROCEDURE_LIMIT], f"……(長いので途中まで。続きは {path} を Read してください)"]
    lines.append("----- ここまで -----")
    return "\n".join(lines)


def main() -> int:
    try:
        part = sys.argv[1]
        data = json.load(sys.stdin)
        session_id = data.get("session_id")
        source = data.get("source")
        if (
            not session_id
            or "agent_id" in data
            or source not in ("compact", "resume")
            or temp_dirs.is_temp_trial(data.get("cwd"), NOTES_DIR)
        ):
            return 0
        resumed = os.path.join(NOTES_DIR, f"{session_id}.resumed")
        if source == "resume":
            os.makedirs(NOTES_DIR, exist_ok=True)
            with open(resumed, "w"):
                pass
        path = os.path.join(NOTES_DIR, f"{session_id}.md")
        if not os.path.isfile(path):
            return 0
        with open(path, encoding="utf-8", errors="replace") as f:
            note = f.read()
        if part == "note":
            print(note_message(path, note, os.path.getmtime(path)))
        else:
            index = {"procedure-1": 0, "procedure-2": 1}[part]
            files = procedure_files(note, source == "compact" and not os.path.exists(resumed))
            if index < len(files):
                print(procedure_message(files[index]))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
