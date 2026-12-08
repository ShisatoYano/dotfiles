#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that gates `git push`: pushes that can
damage shared history are hard-blocked, every other push asks the user.

Blocked: force pushes (-f/--force*/+refspec), pushes whose destination is the
default branch (main/master or what <remote>/HEAD points to), remote branch
deletion (--delete/:dst/--prune), --all/--branches/--mirror, and pushes whose
destination can't be determined (no refspec while HEAD is detached, or after
a `cd` in the same command, where the hook's cwd is no longer the repo).
In repos listed in DEFAULT_BRANCH_ASK_REPOS, a default-branch push asks
instead (force push etc. stay blocked).

Root cause this guards against: `git push` is outward-facing (visible to
others, triggers CI), and a push to the default branch or a force push can't
be cleanly taken back. Detection needs to be robust against quoted/heredoc
text that merely *contains* the words "git push" (e.g. inside a commit
message body) — a real false positive was hit with a plain regex approach —
so this reads the commands bash would run (shell_commands.runnable_commands:
subshells, braces, if/while, &, prefixes such as env or timeout, sh -c and
$(...) included) and inspects each command's words directly.

A push that would ask is allowed without a prompt when every command in the
call is `git push` (or `git fetch`), each push names only branches created
this session (journaled by git-ops-journal.py) with the same name on both
sides, and every commit it would send, i.e. not yet on any ref of that remote,
carries Claude's Co-Authored-By trailer, so a user's own commits never go out
unasked. Flags other than -u/--set-upstream/-q/--quiet ask.

Exit 2 blocks the tool call and feeds stderr back to the model; printing
permissionDecision "ask" on stdout prompts the user even in auto mode (Claude
Code PreToolUse hook contract). Running past shell_commands.MAX_DEPTH or
TIME_LIMIT blocks too, and so does an unexpected error when the command
contains "git" (others pass, so a bug in this script can't break every Bash
call).
"""
import json
import os
import subprocess
import sys


BLOCK_GUIDANCE = (
    "この git push は禁止されています。 (matched: {reason})\n"
    "default branch への push・force push・リモートブランチの削除などは自動では実行できません。\n"
    "本当に必要な場合は、対象と理由をユーザーに伝え、`!git push ...` をユーザー自身に実行してもらってください。\n"
    "同じコマンド内の cd・pushd の後では宛先のリポジトリとブランチを確かめられずブロックされるので、"
    "push は cd とつながず `git -C <path> push ...` で実行してください。"
)

ASK_GUIDANCE = (
    "git push にはユーザーの承認が必要です。 (matched: {reason})\n"
    "このセッションで作ったブランチを `git push -u origin <branch>` で単独でpushし、送るコミットがすべてClaudeのCo-Authored-By付きなら、確認なしで進みます。"
)

ALLOW_REASON = "このセッションで作ったブランチへの、Claudeのコミットだけのpushのため、確認なしで実行します(ターンの終わりに報告されます)。"

ALLOWED_PUSH_FLAGS = {"-u", "--set-upstream", "-q", "--quiet"}

UNPARSED_GUIDANCE = (
    "Hookがこのコマンドを解析できなかったため、git を実行しうるコマンドとして止めました。 (error: {error})\n"
    "コマンドを短く分けて実行し直してください。それでも止まる場合は、対象と理由をユーザーに伝え、"
    "`!<コマンド>` をユーザー自身に実行してもらってください。"
)

PROTECTED_BRANCHES = {"main", "master"}

# Repos (by toplevel path) where a default-branch push asks instead of blocking.
# Not a git config key: Claude could set that itself in any repo without a visible diff.
DEFAULT_BRANCH_ASK_REPOS = {os.path.realpath(os.path.expanduser("~/dotfiles"))}

# git global options that consume the following token as their argument
OPTS_WITH_ARG = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--exec-path",
    "--super-prefix",
    "--config-env",
}

# git push options that consume the following token as their argument
PUSH_OPTS_WITH_ARG = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}

BLOCKING_LONG_FLAGS = {"--delete", "--prune", "--all", "--branches", "--mirror"}

def parse_git_push(tokens: list[str], cwd: str) -> tuple[str, list[str]] | None:
    """Return (effective cwd, push args) if tokens invoke `git push`."""
    if not tokens or tokens[0] != "git":
        return None
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if not tok.startswith("-"):
            return (cwd, tokens[i + 1 :]) if tok == "push" else None
        if tok == "-C" and i + 1 < len(tokens):
            cwd = os.path.join(cwd, os.path.expanduser(tokens[i + 1]))
        if "=" not in tok and tok in OPTS_WITH_ARG:
            i += 2
        else:
            i += 1
    return None


def git_out(cwd: str, *args: str) -> str:
    try:
        r = subprocess.run(
            ["git", "-C", cwd, *args], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def protected_branches(cwd: str, remote: str) -> set[str]:
    branches = set(PROTECTED_BRANCHES)
    head = git_out(cwd, "symbolic-ref", "--short", "-q", f"refs/remotes/{remote}/HEAD")
    if head.startswith(f"{remote}/"):
        branches.add(head[len(remote) + 1 :])
    return branches


def strip_heads(ref: str) -> str:
    return ref[len("refs/heads/") :] if ref.startswith("refs/heads/") else ref


def push_verdict(args: list[str], cwd: str | None) -> tuple[str, str]:
    """Return ("block" | "ask", reason) for the given `git push` args."""
    positional = []
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            positional.extend(args[i + 1 :])
            break
        if a.startswith("--"):
            name = a.split("=", 1)[0]
            if name.startswith("--force"):
                return "block", f"force push ({a})"
            if name in BLOCKING_LONG_FLAGS:
                return "block", a
            i += 2 if "=" not in a and a in PUSH_OPTS_WITH_ARG else 1
            continue
        if a.startswith("-") and len(a) > 1:
            if "f" in a[1:]:
                return "block", f"force push ({a})"
            if "d" in a[1:]:
                return "block", f"delete ({a})"
            i += 2 if a == "-o" else 1
            continue
        positional.append(a)
        i += 1

    remote = positional[0] if positional else "origin"
    refspecs = positional[1:]

    if any(r.startswith("+") for r in refspecs):
        return "block", "force push (+refspec)"
    if any(r.startswith(":") for r in refspecs):
        return "block", "delete (:refspec)"

    if cwd is None:
        if not refspecs:
            return "block", "destination unknown (cwd changed by cd in the same command)"
        protected = set(PROTECTED_BRANCHES)
    else:
        protected = protected_branches(cwd, remote)

    current = git_out(cwd, "symbolic-ref", "--short", "-q", "HEAD") if cwd else ""
    if not refspecs:
        if cwd is None or not current:
            return "block", "destination unknown (detached HEAD)"
        upstream = git_out(
            cwd, "for-each-ref", "--format=%(upstream:lstrip=3)", f"refs/heads/{current}"
        )
        dests = {current, upstream} - {""}
    else:
        dests = set()
        for r in refspecs:
            src, _, dst = r.partition(":")
            dst = dst or src
            if dst == "HEAD":
                if not current:
                    return "block", "destination unknown (detached HEAD)"
                dst = current
            dests.add(strip_heads(dst))

    hit = dests & protected
    if hit:
        label = f"push to default branch ({', '.join(sorted(hit))})"
        toplevel = git_out(cwd, "rev-parse", "--show-toplevel") if cwd else ""
        if toplevel and os.path.realpath(toplevel) in DEFAULT_BRANCH_ASK_REPOS:
            return "ask", label
        return "block", label
    return "ask", f"push to {', '.join(sorted(dests))}"


def only_claude_commits(root: str, branch: str, remote: str) -> bool:
    out = git_out(
        root, "log", "--format=%H%x1f%(trailers:key=Co-Authored-By,valueonly,separator=%x1e)%x1d",
        f"refs/heads/{branch}", "--not", f"--remotes={remote}",
    )
    records = [r.strip() for r in out.split("\x1d") if r.strip()]
    if not out and git_out(root, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}") == "":
        return False
    return all(state.CLAUDE_TRAILER in r.partition("\x1f")[2] for r in records)


def safe_push(args: list[str], where: str, session: str | None) -> bool:
    positional = []
    for a in args:
        if a.startswith("-"):
            if a not in ALLOWED_PUSH_FLAGS:
                return False
        else:
            positional.append(a)
    root = state.repo_root(where)
    if not root:
        return False
    current = git_out(root, "symbolic-ref", "--short", "-q", "HEAD")
    remote = positional[0] if positional else state.push_remote(root, current or None)
    if remote not in git_out(root, "remote").split():
        return False
    mine = state.session_branches(session, root)
    for spec in positional[1:] or [current]:
        src, _, dst = spec.partition(":")
        src, dst = (strip_heads(current if x == "HEAD" else x) for x in (src, dst or src))
        if not src or src != dst or src not in mine or not only_claude_commits(root, src, remote):
            return False
    return True


def find_git_push(command: str, cwd: str) -> tuple[str, str] | None:
    """Return the strictest verdict over all `git push` commands bash may run, if any."""
    result = None
    cwd_changed = False
    for tokens in shell_commands.runnable_commands(command):
        segment = " ".join(tokens)
        if tokens[0] in ("cd", "pushd", "popd"):
            cwd_changed = True
            continue
        parsed = parse_git_push(tokens, cwd)
        if not parsed:
            continue
        decision, reason = push_verdict(parsed[1], None if cwd_changed else parsed[0])
        reason = f"{reason}: {segment}"
        if decision == "block":
            return decision, reason
        result = (decision, reason)
    return result


def main() -> int:
    global shell_commands, state
    command = ""
    try:
        data = json.load(sys.stdin)
        if data.get("tool_name") != "Bash":
            return 0
        command = data.get("tool_input", {}).get("command", "")
        if not command:
            return 0
        # Imported here so that a missing or broken module fails closed below, not open.
        import shell_commands
        shell_commands.start_clock()
        cwd = data.get("cwd") or os.getcwd()
        verdict = find_git_push(command, cwd)
        if not verdict:
            return 0
        decision, reason = verdict
        if decision == "block":
            print(BLOCK_GUIDANCE.format(reason=reason), file=sys.stderr)
            return 2
        import git_ops_state as state
        session = data.get("session_id")
        if state.only_git(
            command, cwd, lambda sub, args, where: state.is_fetch(sub, args, where) or (sub == "push" and safe_push(args, where, session))
        ):
            state.allow(ALLOW_REASON)
            return 0
        print(
            json.dumps(
                {
                    "hookSpecificOutput": {
                        "hookEventName": "PreToolUse",
                        "permissionDecision": "ask",
                        "permissionDecisionReason": ASK_GUIDANCE.format(reason=reason),
                    }
                }
            )
        )
        return 0
    except Exception as e:
        # A bug must not stop every Bash call, only ones that may run git; past the
        # depth or time limit, unread text may run git under any spelling.
        if "git" not in command and type(e).__name__ not in ("TooDeep", "OutOfTime"):
            return 0
        print(UNPARSED_GUIDANCE.format(error=type(e).__name__), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
