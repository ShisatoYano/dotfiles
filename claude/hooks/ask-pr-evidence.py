#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that asks the user before `gh pr create`
runs with a body that shows neither a figure nor a stated reason for having
none.

Root cause this guards against: PRs went out with only prose about the effect
of a change, because the figure was never planned, so nothing at PR time
reminded anyone it was missing. task-workflow decides the evidence when the
plan is approved; this hook catches the PR that still lacks it.

A body passes when it has an image (`![...](...)` or `<img`) or the marker
`<!-- no-figure: <reason> -->`. The body is the --body/-b value or the
--body-file/-F file, read relative to the cwd after any plain `cd`. For
--body-file - (a heredoc) the whole command text stands in for the body.
`gh pr new` is `gh pr create`. A PR created any other way (gh api, the web
UI) is not seen; --web, --fill and a body built from $(...) ask.

A call that is nothing but `gh pr create` with evidence, without -R/--repo
or --web, whose head (--head, else the current branch) was created this
session (journaled by git-ops-journal.py) is allowed without a prompt.

Emits permissionDecision "ask" on stdout (Claude Code PreToolUse hook
contract), so the prompt appears even in auto mode. An unexpected error asks
when the command mentions `pr create`, and passes otherwise, so a bug in this
script can't break every Bash call.
"""
import json
import os
import re
import sys

EVIDENCE = re.compile(r"!\[[^\]]*\]\([^)\s]+|<img\b|<!--\s*no-figure:\s*(?!-->)\S", re.IGNORECASE)

GUIDANCE = (
    "PR本文に、変更の効果を示す図(画像)も、図を載せない理由の宣言も見つかりません。 (matched: {reason})\n"
    "承認した「PRに載せる証拠」の画像を本文に入れてください(手順は ~/.claude/skills/task-workflow/references/pr-submission.md の3)。"
    "図が要らない変更なら、本文に `<!-- no-figure: <理由> -->` を書いてください。"
)

UNPARSED_GUIDANCE = "Hookがこのコマンドを解析できなかったため、PR作成として承認を求めます。 (error: {error})"

ALLOW_REASON = "このセッションで作ったブランチからの、証拠付きのPR作成のため、確認なしで実行します(ターンの終わりに報告されます)。"


def ask(reason: str) -> None:
    print(
        json.dumps(
            {
                "hookSpecificOutput": {
                    "hookEventName": "PreToolUse",
                    "permissionDecision": "ask",
                    "permissionDecisionReason": reason,
                }
            },
            ensure_ascii=True,
        )
    )


def is_pr_create(tokens: list[str]) -> bool:
    if not tokens or os.path.basename(tokens[0]) != "gh" or "--help" in tokens or "-h" in tokens:
        return False
    words = iter(tokens[1:])
    expected = ["pr", ("create", "new")]
    for tok in words:
        if tok in ("-R", "--repo"):
            next(words, None)  # the repository, which gh accepts before pr or create
        elif tok.startswith("-"):
            continue
        elif tok == expected[0] or (isinstance(expected[0], tuple) and tok in expected[0]):
            expected.pop(0)
            if not expected:
                return True
        else:
            return False
    return False


def flag_values(tokens: list[str], short: str, long: str) -> list[str]:
    values = []
    for i, tok in enumerate(tokens):
        if tok in (short, long) and i + 1 < len(tokens):
            values.append(tokens[i + 1])
        elif tok.startswith(long + "="):
            values.append(tok.split("=", 1)[1])
        elif tok.startswith(short) and len(tok) > 2 and not tok.startswith("--"):
            values.append(tok[2:])
    return values


def has_evidence(command: str, tokens: list[str], cwd: str) -> bool:
    texts = flag_values(tokens, "-b", "--body")
    for path in flag_values(tokens, "-F", "--body-file"):
        if path in ("-", "/dev/stdin"):
            texts.append(command)  # the heredoc is not among the words
            continue
        path = os.path.join(cwd, os.path.expanduser(path))
        if not os.path.isfile(path):
            continue  # a FIFO or device would block the hook; it counts as a body without evidence
        try:
            with open(path, encoding="utf-8") as f:
                texts.append(f.read())
        except (OSError, UnicodeDecodeError):
            pass  # an unreadable body counts as one without evidence
    return any(EVIDENCE.search(t) for t in texts)


def creates_without_evidence(command: str, cwd: str) -> str | None:
    """The first `gh pr create` bash may run from command whose body has no evidence."""
    for tokens in shell_commands.runnable_commands(command):
        # Follow plain `cd <dir>` so a relative body file resolves like the shell would.
        if len(tokens) == 2 and tokens[0] == "cd":
            cwd = os.path.join(cwd, os.path.expanduser(tokens[1]))
        elif is_pr_create(tokens) and not has_evidence(command, tokens, cwd):
            return " ".join(tokens)
    return None


def safe_pr_create(command: str, cwd: str, session: str | None) -> bool:
    import git_ops_state as state

    commands = shell_commands.runnable_commands(command)
    root = state.repo_root(cwd)
    if not commands or not root:
        return False
    mine = state.session_branches(session, root)
    current = state.git(root, "symbolic-ref", "--quiet", "--short", "HEAD")
    for tokens in commands:
        if not is_pr_create(tokens) or not has_evidence(command, tokens, cwd):
            return False
        if any(t in ("-R", "--repo", "-w", "--web") or t.startswith("--repo=") for t in tokens):
            return False
        heads = flag_values(tokens, "-H", "--head") or [current]
        if any(not h or h not in mine for h in heads):
            return False
    return True


def main() -> int:
    global shell_commands
    command = ""
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") != "Bash":
            return 0
        command = data.get("tool_input", {}).get("command", "")
        if not command:
            return 0
        # Imported here so that a missing or broken module asks below instead of passing.
        import shell_commands
        shell_commands.start_clock()
        cwd = data.get("cwd") or os.getcwd()
        reason = creates_without_evidence(command, cwd)
        if reason:
            ask(GUIDANCE.format(reason=reason))
        elif safe_pr_create(command, cwd, data.get("session_id")):
            print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "allow", "permissionDecisionReason": ALLOW_REASON}}))
    except Exception as e:
        if re.search(r"\bpr\b.*\b(?:create|new)\b", command, re.S):
            ask(UNPARSED_GUIDANCE.format(error=type(e).__name__))
    return 0


if __name__ == "__main__":
    sys.exit(main())
