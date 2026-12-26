#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that asks the user before Bash commands
that can't be taken back: every gh command that is not a read (except the
label, assignee and project board writes listed below), a recursive
rm, find -delete, truncate or shred outside the scratchpad, `git branch -D`
and `git tag -d`. `gh repo delete` and a recursive rm whose targets can't be
read are blocked.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Root cause this guards against: the hooks listed the writes to stop one by
one (gh pr merge/review/comment, git push, ...), so every write nobody had
listed went through without a prompt: gh issue close, gh repo delete,
gh api -X DELETE, gh secret set, rm -rf, git branch -D. CLAUDE.md's
「人間をボトルネックにさせない」 asks the user before such operations, so for gh
the list is turned around: reads and the few writes listed below pass, and
anything else asks, a gh subcommand added later included.

gh passes when it reads: a known group (pr, issue, run, repo, ...) with one
of GH_READ_ACTIONS, repo clone and gist clone; search, status, version, help
and completion; gh alone or a group without an action (help). gh api passes
for a GET and for a graphql query written out (shell_commands.gh_api).

Writes that pass, because removing what they added (or putting back what they
removed or changed) takes them back:
- gh pr edit and gh issue edit whose options are --add-label, --remove-label,
  --add-assignee, --remove-assignee (at least one of them) and -R/--repo. Any
  other option (reviewers, body, title, base, milestone, projects, attach, an
  unknown one), a word bash builds from an expansion, glob or braces (it could
  be another option), and adding a coding agent as an assignee (a name
  containing "copilot", claude, codex, anthropic-code-agent,
  openai-code-agent: it starts working) still ask.
- gh project item-add.
- gh project item-edit without --title or --body (a draft item's text) and
  without --field naming the title or body, in any case. A word built from an
  expansion asks unless it is the value of an option such as --id (not
  --field, which it could point at the title); splitting of an unquoted value
  is not followed.

Left to the other hooks, so their verdicts stand: gh pr create/new
(ask-pr-evidence.py) and gh pr ready/merge/review/comment
(block-pr-write-actions.py), and the gh api POSTs that submit a review, reply to
a review comment or comment at issues/<n>/comments (shell_commands.is_pr_post):
that hook asks, and the one confirmation per POST is left to it, as a reason
here would carry only the command, not what it sends. Every other gh api write
to a pull request or issue asks here too; block-pr-write-actions.py blocks the
ones it doesn't allow, and a block wins over an ask.

rm with -r/-R/--recursive passes when every target is under /tmp/claude-<uid>/
(the scratchpad), after symlinks and .. are resolved, and asks when one is
outside it, there is none (xargs rm -rf adds them from its input) or one is
the {} that find -exec fills in. It is blocked when a target is built from an
expansion, glob or braces, or is relative after a cd, pushd or popd (before
them it is read from the hook's cwd). find with -delete, truncate and shred
pass when every target is under the scratchpad, resolved as for rm, and
otherwise ask, never block.

git branch asks with -D, or -d/--delete with -f/--force; git tag with
-d/--delete.

Commands are read the way bash runs them (shell_commands.parse), so text that
merely mentions a command, such as a commit message, doesn't ask. Rare shapes
pass: a command named by a variable, rm flags or git subcommands that come
from an expansion, abbreviated long options, unknown wrappers, and a link
made and deleted through in one command.

Printing permissionDecision "ask" on stdout prompts the user even in auto
mode, and exit 2 blocks (Claude Code PreToolUse hook contract). An unexpected
error asks when the command contains gh, rm, git, delete, truncate or shred
(others pass, so a bug in this script can't break every Bash call).
"""
import json
import os
import re
import sys

ASK_GUIDANCE = (
    "やり直せない操作のため、ユーザーの承認が必要です。 (matched: {reason})\n"
    "対象と影響を確認してから承認してください。"
    "gh で読み取りだけのつもりなら、view・list などの読み取りのサブコマンドや gh api の GET で実行し直すと確認なしで通ります。"
)

BLOCK_GUIDANCE = (
    "gh repo delete は禁止されています。 (matched: {reason})\n"
    "リポジトリの削除は取り消せないため、対象と理由をユーザーに伝え、ユーザー自身に実行してもらってください。"
)

RM_BLOCK_GUIDANCE = (
    "消す先を確かめられない rm は止めます。 (matched: {reason})\n"
    "作り直しのために消すのなら、消さずに新しい名前のフォルダ(`mktemp -d` など)を使ってください。"
    "消す必要があるなら、変数・cd・glob・波括弧を使わない絶対パスで書き直してください(スクラッチパッドの下なら確認なしで通ります)。"
    "スクラッチパッドの外を消す必要があるなら、ユーザーに `!` での実行を頼み、同じ削除を別の書き方ですり抜けようとしないでください。"
)

UNPARSED_GUIDANCE = "Hookがこのコマンドを解析できなかったため、やり直せない操作を含みうるとして承認を求めます。 (error: {error})"

# gh groups whose read actions pass; an alias can't take a built-in name, so these are gh's own.
GH_GROUPS = {
    "pr", "issue", "run", "release", "repo", "workflow", "label", "gist", "cache",
    "secret", "variable", "ruleset", "project", "codespace", "extension", "ext",
    "alias", "config", "auth", "org", "gpg-key", "ssh-key", "attestation",
    "agent-task", "preview",
}
GH_READ_ACTIONS = {
    "view", "list", "ls", "diff", "checks", "status", "download", "watch",
    "checkout", "get", "check", "verify", "field-list", "item-list",
}
# clone reads only where it copies to this machine; gh label clone writes labels.
GH_GROUP_READ_ACTIONS = {"repo": {"clone"}, "gist": {"clone"}}
GH_READ_TOP = {"search", "status", "version", "help", "completion"}
EDIT_UNDOABLE = {"--add-label", "--remove-label", "--add-assignee", "--remove-assignee"}
# Coding agents' logins; "copilot" is matched as a part of the name instead.
CODING_AGENTS = {"claude", "codex", "anthropic-code-agent", "openai-code-agent"}
# gh project item-edit's options whose value may come from an expansion.
ITEM_EDIT_VALUE = {
    "--id", "--project-id", "--field-id", "--value", "--single-select-option-id",
    "--iteration-id", "--number", "--date", "--text", "--owner", "--url", "--format",
    "--jq", "-q", "--template", "-t",
}
# Judged by ask-pr-evidence.py (create/new) and block-pr-write-actions.py (the rest).
PR_LEFT_TO_OTHERS = {"create", "new", "ready", "merge", "review", "comment"}
PASS, ASK, BLOCK = 0, 1, 2


def is_coding_agent(login: str) -> bool:
    name = login.strip().lower().removeprefix("app/").removeprefix("@").removesuffix("[bot]")
    return "copilot" in name or name in CODING_AGENTS


def only_labels_or_assignees(words: list) -> bool:
    """Whether gh pr/issue edit's words, without the group and action, only change labels or assignees."""
    changes, rest = False, iter(words)
    for word in rest:
        if word.unsafe:
            return False
        flag, eq, value = word.value.partition("=")
        if flag in EDIT_UNDOABLE or flag in ("-R", "--repo"):
            if not eq:
                word = next(rest, None)
                if word is None or word.unsafe:
                    return False
                value = word.value
            if flag == "--add-assignee" and any(map(is_coding_agent, value.split(","))):
                return False
            changes = changes or flag in EDIT_UNDOABLE
        elif flag.startswith("-") and not flag.startswith("-R"):  # -Ro/r is --repo
            return False
    return changes


def only_board_fields(words: list) -> bool:
    """Whether gh project item-edit's words leave a draft item's title and body alone."""
    before = ""
    for word in words:
        flag, eq, value = word.value.partition("=")
        if flag in ("--title", "--body"):
            return False
        field = value if flag == "--field" else word.value if before == "--field" else ""
        if field.strip().lower() in ("title", "body"):
            return False
        if word.unsafe and not (before in ITEM_EDIT_VALUE or eq and flag in ITEM_EDIT_VALUE):
            return False
        before = word.value
    return True


def judge_gh(argv: list) -> tuple[int, str]:
    args = argv[1:]
    at = shell_commands.gh_positionals([w.value for w in args])
    if not at:
        return PASS, ""
    group = args[at[0]].value
    if group in GH_READ_TOP:
        return PASS, ""
    if group == "api":
        path, method, _ = shell_commands.gh_api(args[at[0] + 1 :])
        if method == "GET" or shell_commands.is_pr_post(path, method):
            return PASS, ""
        return ASK, f"gh api {method} {path}"
    if group not in GH_GROUPS:
        return ASK, f"gh {group}"
    if len(at) < 2:
        return PASS, ""  # a group alone prints its help
    action = args[at[1]].value
    if group == "repo" and action == "delete":
        return BLOCK, "gh repo delete"
    if group == "pr" and action in PR_LEFT_TO_OTHERS:
        return PASS, ""
    if action in GH_READ_ACTIONS or action in GH_GROUP_READ_ACTIONS.get(group, ()):
        return PASS, ""
    words = [word for i, word in enumerate(args) if i not in at[:2]]
    if group in ("pr", "issue") and action == "edit" and only_labels_or_assignees(words):
        return PASS, ""
    if group == "project" and (action == "item-add" or action == "item-edit" and only_board_fields(words)):
        return PASS, ""
    return ASK, f"gh {group} {action}"


def target_problem(word, cwd: str | None) -> tuple[str, bool]:
    """Why deleting word's target needs the user ("" under the scratchpad), and whether it can't be read."""
    if word.unsafe:
        return "target built from an expansion or glob", True
    path = os.path.expanduser(word.value)
    if not os.path.isabs(path) and cwd is None:
        return "relative target after cd", True
    if "{}" in word.value:  # find -exec or xargs -I{} may fill it in
        return "whose targets are not in the command", False
    if not os.path.isabs(path):
        path = os.path.join(cwd, path)
    scratch = os.path.realpath(f"/tmp/claude-{os.getuid()}")
    if not os.path.realpath(path).startswith(scratch + "/"):
        return "outside the scratchpad", False
    return "", False


def judge_rm(argv: list, cwd: str | None) -> tuple[int, str]:
    options, targets = shell_commands.rm_words(argv[1:])
    if not any(re.fullmatch(r"--recursive|-[^-]*[rR].*", word.value) for word in options):
        return PASS, ""
    if not targets:
        return ASK, "rm -r whose targets are not in the command"
    verdict = (PASS, "")
    for word in targets:
        problem, unread = target_problem(word, cwd)
        if unread:
            return BLOCK, f"rm -r {problem}: {word.value}"
        if problem:
            verdict = (ASK, f"rm -r {problem}: {word.value}")
    return verdict


def judge_delete(argv: list, cwd: str | None) -> tuple[int, str]:
    """find -delete, truncate and shred."""
    name, args = shell_commands.plain_name(argv[0]), argv[1:]
    if name == "find":
        deletes, targets = shell_commands.find_deletion(args)
        if not deletes:
            return PASS, ""
    else:
        targets = shell_commands.file_operands(args)
        if targets is None:
            return PASS, ""
        if not targets:
            return ASK, f"{name} whose targets are not in the command"
    for word in targets:
        problem, _ = target_problem(word, cwd)
        if problem:
            return ASK, f"{name} {problem}: {word.value}"
    return PASS, ""


def judge_git(tokens: list[str]) -> tuple[int, str]:
    call = shell_commands.git_call(tokens, "")
    if not call or call[0] not in ("branch", "tag"):
        return PASS, ""
    sub, args = call[0], call[1][: call[1].index("--")] if "--" in call[1] else call[1]
    letters = "".join(a[1:] for a in args if a.startswith("-") and not a.startswith("--"))
    deletes = "--delete" in args
    if sub == "tag":
        return (ASK, "git tag -d") if deletes or "-d" in args else (PASS, "")
    forced = "f" in letters or "--force" in args
    if "D" in letters or (("d" in letters or deletes) and forced):
        return ASK, "git branch -D"
    return PASS, ""


def judge(command: str, cwd: str) -> tuple[int, str]:
    best = (PASS, "")
    cwd_known: str | None = cwd
    commands = shell_commands.parse(command)[0]
    # `command -v shred` names a command without running it.
    named = {id(word) for argv in commands if shell_commands.plain_name(argv[0]) == "command"
             and len(argv) > 1 and argv[1].value in ("-v", "-V") for word in argv[1:]}
    for argv in commands:
        plain = shell_commands.plain_name(argv[0])
        if plain in ("cd", "pushd", "popd"):
            cwd_known = None
            continue
        if plain == "gh":
            level, reason = judge_gh(argv)
        elif plain == "rm":
            level, reason = judge_rm(argv, cwd_known)
        elif (plain == "find" or plain in shell_commands.FILE_COMMANDS) and id(argv[0]) not in named:
            level, reason = judge_delete(argv, cwd_known)
        elif plain == "git":
            level, reason = judge_git([plain] + [w.value for w in argv[1:]])
        else:
            continue
        if level > best[0]:
            best = (level, f"{reason}: {' '.join(w.value for w in argv)}")
        if best[0] == BLOCK:
            return best
    return best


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
        level, reason = judge(command, data.get("cwd") or os.getcwd())
        if level == BLOCK:
            guidance = RM_BLOCK_GUIDANCE if reason.startswith("rm") else BLOCK_GUIDANCE
            print(guidance.format(reason=reason), file=sys.stderr)
            return 2
        if level == ASK:
            ask(ASK_GUIDANCE.format(reason=reason))
        return 0
    except Exception as e:
        # A bug must not stop every Bash call, only ones that may run what is judged here.
        if not re.search(r"gh|rm|git|delete|truncate|shred", command):
            return 0
        ask(UNPARSED_GUIDANCE.format(error=type(e).__name__))
        return 0


if __name__ == "__main__":
    sys.exit(main())
