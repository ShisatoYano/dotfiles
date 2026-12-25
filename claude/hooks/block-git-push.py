#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that gates `git push`: pushes that can
damage shared history are hard-blocked. Any other push gets no verdict, except
those below that ask.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Blocked: force pushes (-f/--force*/+refspec), pushes whose destination is the
default branch (main/master or what <remote>/HEAD points to), remote branch
deletion (--delete/:dst/--prune), --all/--branches/--mirror, and pushes whose
destination can't be determined (no refspec while HEAD is detached, or after
a `cd` in the same command, where the hook's cwd is no longer the repo).
In repos listed in DEFAULT_BRANCH_ASK_REPOS, a default-branch push asks
instead (force push etc. stay blocked). A push to a shared branch (develop,
release, release/*; also the current branch or its upstream when no refspec or
HEAD is given) asks, as does a destination that holds an expansion ($B, $(...),
HEAD:$B), which may be any branch. A push to a branch other than
main/master asks when the remote's default branch can't be checked, as it may
be that branch: after a `cd`, or when there is no refs/remotes/<remote>/HEAD
(a URL or path given as the remote has none). Without a remote on the command
line, <remote> is --repo's value, else the one git would push the current
branch to, else origin.

Root cause this guards against: `git push` is outward-facing (visible to
others, triggers CI), and a push to the default branch or a force push can't
be cleanly taken back. Detection needs to be robust against quoted/heredoc
text that merely *contains* the words "git push" (e.g. inside a commit
message body) — a real false positive was hit with a plain regex approach —
so this reads the commands bash would run (shell_commands.runnable_commands)
and inspects each command's words directly.

Exit 2 blocks the tool call and feeds stderr back to the model; printing
permissionDecision "ask" on stdout prompts the user even in auto mode (Claude
Code PreToolUse hook contract). An unexpected error blocks when the command
contains "git" (others pass, so a bug in this script can't break every Bash
call).
"""
import json
import os
import re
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
    "共有ブランチ(develop・release)への push と、宛先を変数や $(...) で書いた push は承認が要ります。作業ブランチへの push は、ブランチ名を直接書くと確認が出ません。\n"
    "cd を含むコマンドで聞かれた場合は、cd とつながず `git -C <path> push ...` で実行し直すと、宛先を確かめて判定します。\n"
    "リモートの既定ブランチが分からない場合は、宛先が既定ブランチでないことを確かめてから承認してください。"
)

UNPARSED_GUIDANCE = (
    "Hookがこのコマンドを解析できなかったため、git を実行しうるコマンドとして止めました。 (error: {error})\n"
    "コマンドを短く分けて実行し直してください。それでも止まる場合は、対象と理由をユーザーに伝え、"
    "`!<コマンド>` をユーザー自身に実行してもらってください。"
)

PROTECTED_BRANCHES = {"main", "master"}
SHARED_BRANCHES = re.compile(r"develop|release(/.*)?")
# A refspec whose destination, after its last ":", is written out.
LITERAL_DESTINATION = re.compile(r".*:[\w./-]+")

# Repos (by toplevel path) where a default-branch push asks instead of blocking.
# Not a git config key: Claude could set that itself in any repo without a visible diff.
DEFAULT_BRANCH_ASK_REPOS = {os.path.realpath(os.path.expanduser("~/dotfiles"))}

# git push options that consume the following token as their argument
PUSH_OPTS_WITH_ARG = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}

BLOCKING_LONG_FLAGS = {"--delete", "--prune", "--all", "--branches", "--mirror"}

def git_out(cwd: str, *args: str) -> str:
    try:
        r = subprocess.run(
            ["git", "-C", cwd, *args], capture_output=True, text=True, timeout=5
        )
    except (OSError, subprocess.SubprocessError):
        return ""
    return r.stdout.strip() if r.returncode == 0 else ""


def default_branch(cwd: str, remote: str) -> str:
    """What <remote>/HEAD points to, or "" when it can't be checked."""
    head = git_out(cwd, "symbolic-ref", "--short", "-q", f"refs/remotes/{remote}/HEAD")
    return head[len(remote) + 1 :] if head.startswith(f"{remote}/") else ""


def strip_heads(ref: str) -> str:
    return ref[len("refs/heads/") :] if ref.startswith("refs/heads/") else ref


def push_verdict(args: list[str], cwd: str | None, expanded: set[str]) -> tuple[str, str]:
    """Return ("block" | "ask" | "pass", reason) for the given `git push` args.
    expanded: the args bash may turn into something other than their text."""
    positional = []
    repo_option = ""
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
            if name == "--repo":
                repo_option = a.partition("=")[2] if "=" in a else "".join(args[i + 1 : i + 2])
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

    refspecs = positional[1:]

    if any(r.startswith("+") for r in refspecs):
        return "block", "force push (+refspec)"
    if any(r.startswith(":") for r in refspecs):
        return "block", "delete (:refspec)"

    if cwd is None and not refspecs:
        return "block", "destination unknown (cwd changed by cd in the same command)"

    current = git_out(cwd, "symbolic-ref", "--short", "-q", "HEAD") if cwd else ""
    remote = positional[0] if positional else repo_option
    if not remote and current:
        remote = git_out(cwd, "for-each-ref", "--format=%(push:remotename)", f"refs/heads/{current}")
    remote = remote or "origin"
    default = default_branch(cwd, remote) if cwd else ""
    protected = PROTECTED_BRANCHES | {default}
    if cwd and not positional:
        protected |= {default_branch(cwd, "origin")}
    if not refspecs:
        if not current:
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
    if any(r in expanded and not LITERAL_DESTINATION.fullmatch(r) for r in refspecs):
        return "ask", f"push destination holds an expansion ({' '.join(refspecs)})"
    shared = sorted(d for d in dests if SHARED_BRANCHES.fullmatch(d))
    if shared:
        return "ask", f"push to shared branch ({', '.join(shared)})"
    if cwd is None:
        return "ask", f"push to {', '.join(sorted(dests))} after cd"
    if not default:
        return "ask", f"push to {', '.join(sorted(dests))}, default branch of {remote} unknown"
    return "pass", ""


def find_git_push(command: str, cwd: str) -> tuple[str, str] | None:
    """Return the strictest verdict over all `git push` commands bash may run, if any."""
    result = None
    cwd_changed = False
    for argv in shell_commands.parse(command)[0]:
        tokens = [shell_commands.plain_name(argv[0])] + [w.value for w in argv[1:]]
        segment = " ".join(tokens)
        if tokens[0] in ("cd", "pushd", "popd"):
            cwd_changed = True
            continue
        call = shell_commands.git_call(tokens, cwd)
        if not call or call[0] != "push":
            continue
        expanded = {w.value for w in argv if w.unsafe}
        decision, reason = push_verdict(call[1], None if cwd_changed else call[2], expanded)
        reason = f"{reason}: {segment}"
        if decision == "block":
            return decision, reason
        if decision == "ask":
            result = (decision, reason)
    return result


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
        # Imported here so that a missing or broken module fails closed below, not open.
        import shell_commands
        cwd = data.get("cwd") or os.getcwd()
        verdict = find_git_push(command, cwd)
        if not verdict:
            return 0
        decision, reason = verdict
        if decision == "block":
            print(BLOCK_GUIDANCE.format(reason=reason), file=sys.stderr)
            return 2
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
        # A bug must not stop every Bash call, only ones that may run git.
        if "git" not in command:
            return 0
        print(UNPARSED_GUIDANCE.format(error=type(e).__name__), file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
