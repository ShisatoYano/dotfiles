#!/usr/bin/env python3
"""SessionStart hook (every source) that tells Claude where this session's
work note lives, and points back to it after compaction.

Principles: 原則外, except the audit reminder: 原則3「追加の前に削除ができないかを検討する」

The note (~/.local/state/claude-code/session-notes/<session_id>.md) is kept
current by Claude at each checkpoint (see CLAUDE.md "運用"), so
compaction can be absorbed instead of forcing a hand-off to a new session.
Claude cannot learn its own session_id any other way, hence the path is
printed on every start; SessionStart stdout is injected into the context.

All four sources also name the note's format file and the entry skills,
since after /clear or compaction the earlier mention is no longer in the
context.

- compact: also re-arms the 50% reminder (warn-context-threshold.py), which
  otherwise fires once per session_id and would stay silent after the first
  compaction.
- any other source (startup, clear, resume, fork): also lists other
  sessions' recent notes for the same cwd, so a new session can offer to pick
  up (`session-pickup`). resume/fork are included because they may start under
  a new session_id. Notes from other directories are never listed, to avoid
  resuming the wrong task. Also, in every cwd since the settings apply to all
  projects, asks for a whole-settings audit before a settings task when
  claude/, not counting claude/tests, has grown past AUDIT_THRESHOLD lines
  since the commit in AUDIT_RECORD, or when that record is missing; silent if
  git cannot tell.

Does nothing for a trial in a temporary directory (temp_dirs.py): no output,
and no note or reminder file is pruned or removed.

Any unexpected error fails open (exit 0).
"""
import json
import os
import re
import subprocess
import sys
import time

import temp_dirs

NOTES_DIR = os.path.expanduser("~/.local/state/claude-code/session-notes")
WARN_DIR = os.path.expanduser("~/.local/state/claude-code/context-warnings")
RETENTION_SECONDS = 30 * 24 * 60 * 60
RECENT_SECONDS = 24 * 60 * 60
MAX_LISTED = 3
NOTE_FORMAT = os.path.expanduser("~/.claude/skills/session-pickup/references/progress-record-format.md")
DOTFILES = os.path.expanduser("~/dotfiles")
AUDIT_RECORD = os.path.expanduser("~/.local/state/claude-code/principle-audit/last-audit")
# Why: provisional, from one case (#141): counted from #140, claude/ outside claude/tests grew 487 lines by #141
# and 525 by #142.
AUDIT_THRESHOLD = 500
SHORTSTAT = re.compile(r"(?: \d+ files? changed(?:, (\d+) insertions?\(\+\))?(?:, \d+ deletions?\(-\))?)?\n?")
ENTRY_POINTS = "タスクを始めるときは`task-workflow`、前の作業の続きは`session-pickup`を使ってください。"


def prune_old_notes(now: float) -> None:
    for name in os.listdir(NOTES_DIR):
        path = os.path.join(NOTES_DIR, name)
        try:
            if now - os.path.getmtime(path) > RETENTION_SECONDS:
                os.remove(path)
        except OSError:
            pass


def header(path: str) -> dict[str, str]:
    """The `key: value` lines at the top of a note (cwd, task)."""
    fields = {}
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            key, sep, value = line.partition(":")
            if not sep or " " in key.strip():
                break
            fields[key.strip()] = value.strip()
    return fields


def recent_notes_for(cwd: str, exclude: str, now: float) -> list[tuple[float, str, str]]:
    found = []
    for name in os.listdir(NOTES_DIR):
        path = os.path.join(NOTES_DIR, name)
        if path == exclude or not name.endswith(".md"):
            continue
        try:
            mtime = os.path.getmtime(path)
            fields = header(path)
        except OSError:
            continue
        if now - mtime <= RECENT_SECONDS and fields.get("cwd") == cwd:
            found.append((mtime, path, fields.get("task", "")))
    return sorted(found, reverse=True)[:MAX_LISTED]


def audit_reminder() -> str | None:
    """Ask for a whole-settings audit if claude/, not counting claude/tests, grew too much since the last one."""
    if not os.path.isdir(DOTFILES):
        return None
    try:
        with open(AUDIT_RECORD, encoding="utf-8") as f:
            commit = f.readline().strip()
    except FileNotFoundError:
        commit = ""
    if not commit:
        reason = "全体点検の記録が無いので"
    elif not re.fullmatch(r"[0-9a-f]{4,40}", commit):
        return None
    else:
        r = subprocess.run(["git", "-C", DOTFILES, "diff", "--shortstat", commit, "origin/main", "--", "claude",
                            ":(exclude)claude/tests"], capture_output=True, text=True, timeout=2)
        m = SHORTSTAT.fullmatch(r.stdout) if r.returncode == 0 else None
        added = int(m.group(1) or 0) if m else 0
        if added <= AUDIT_THRESHOLD:
            return None
        reason = f"前回の全体点検から`claude/`にテスト以外で{added:,}行足されたので"
    return (f"{reason}、設定を変えるタスクを始める前に、全体点検(全体が目的・原則・設計思想から外れていないか)をするかユーザーに聞いてください。"
            f"点検を終えたら、点検したコミットを{AUDIT_RECORD}に書いてください。")


def main() -> int:
    try:
        data = json.load(sys.stdin)
        session_id = data.get("session_id")
        if not session_id or temp_dirs.is_temp_trial(data.get("cwd"), NOTES_DIR):
            return 0
        source = data.get("source", "")
        cwd = os.path.abspath(data.get("cwd") or os.getcwd())
        now = time.time()

        os.makedirs(NOTES_DIR, exist_ok=True)
        prune_old_notes(now)
        note = os.path.join(NOTES_DIR, f"{session_id}.md")

        lines = [f"このセッションの作業メモ: {note}", f"作業メモの書式: {NOTE_FORMAT}"]

        if source == "compact":
            for name in (session_id, f"{session_id}.notified"):
                try:
                    os.remove(os.path.join(WARN_DIR, name))
                except OSError:
                    pass
            if os.path.isfile(note):
                updated = time.strftime("%H:%M", time.localtime(os.path.getmtime(note)))
                lines.append(
                    f"圧縮前に更新した作業メモがあります(最終更新 {updated})。"
                    "Readして、記録されている状態から作業を続けてください。"
                )

        if source != "compact":
            recent = recent_notes_for(cwd, note, now)
            if recent:
                lines.append("同じディレクトリに直近24時間の作業メモがあります(新しい順):")
                for mtime, path, task in recent:
                    updated = time.strftime("%m-%d %H:%M", time.localtime(mtime))
                    lines.append(f"- {updated} {task or '(タスク名なし)'}: {path}")
                lines.append("ユーザーが前の作業の続きを頼んだら、`session-pickup`で再開してください。")
            try:
                reminder = audit_reminder()
            except Exception:
                reminder = None
            if reminder:
                lines.append(reminder)

        lines += ["", ENTRY_POINTS]
        print("\n".join(lines))
    except Exception:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
