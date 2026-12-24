#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that asks the user before Bash commands
that can't be taken back: every gh command that is not a read, a recursive
rm, find -delete, truncate or shred outside the scratchpad, `git branch -D`
and `git tag -d`. `gh repo delete` and a recursive rm whose targets can't be
read are blocked.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

Root cause this guards against: the hooks listed the writes to stop one by
one (gh pr merge/review/comment, git push, ...), so every write nobody had
listed went through without a prompt: gh issue close, gh repo delete,
gh api -X DELETE, gh secret set, rm -rf, git branch -D. CLAUDE.md's
「人間をボトルネックにさせない」 asks the user before such operations, so for gh
the list is turned around: only reads pass, and anything else asks, a gh
subcommand added later included.

gh passes when it reads: a known group (pr, issue, run, repo, ...) with
view, list, ls, diff, checks, status, download, watch, checkout, get,
check, verify, field-list or item-list, and repo clone and gist clone (gh
label clone writes labels); search, status, version, help and completion;
gh alone or a group without an action (help). gh api passes for a GET
(-X/--method GET, or none and no -f/-F/--field/--raw-field/--input, which
make gh send a POST) and for a graphql query that is not a mutation and is
written out (not -F query=@file, $(...) or --input); graphql is the endpoint
graphql or /graphql, or a URL whose path is /graphql or /api/graphql, not a
REST path ending in /graphql. Anything else asks, and so does a gh whose
group or action, or a word before them, is built from an expansion, glob or
braces, a gh with a flag before the action other than -R/--repo, -h/--help
and --version (cobra reads any other --flag or -x as taking the next word,
so gh --title search pr edit runs pr edit), and a gh api with a word that
word splitting or braces may turn into flags (an endpoint in quotes, as in
"repos/$R/pulls", is read). A command word built from an expansion is taken
as gh when it spells gh or a gh group follows it.

Left to the other hooks, so their verdicts stand: gh pr create/new
(ask-pr-evidence.py lets some drafts with evidence from a session branch through)
and gh pr ready/merge/review/comment (block-pr-write-actions.py). A gh api
write to a pull request or issue asks here too; block-pr-write-actions.py
blocks the ones it doesn't allow, and a block wins over an ask.

rm with -r/-R/--recursive (alone, in a group such as -rf, or --recursive cut
to a prefix such as --rec, which GNU rm takes) passes when every target is
under /tmp/claude-<uid>/ (the scratchpad), after symlinks and .. are
resolved, and asks when one is outside it or there is none (xargs rm -rf
adds them from its input) or one is the {} that find -exec fills in. It is
blocked when a target or flag is built from an expansion, glob or braces (a
word before -- that starts with one may be -r), or a target is relative
after a cd, pushd or popd (before them it is read from the hook's cwd). A
command word built from an expansion ($RM, $X) is judged as rm when it
spells rm or gets a recursive flag, and asks where rm would be blocked. A
recursive rm is also blocked when the same command makes a link (ln, or cp
with -s or --symbolic-link cut to a prefix such as --sy), before or after it
(a loop runs it again): the link doesn't exist yet when its target is
resolved. Run apart, the link is followed.
find with -delete (or -rm), truncate and shred pass when every target is under
the scratchpad, resolved as for rm, and otherwise ask, never block: also when a
target can't be read (expansion, glob, braces, {}, relative after a cd), a word
may split into more, or the same command makes a link or has a word that names
xargs or parallel (which may add targets). find's targets are its starting points (the cwd
without one), read as GNU find and as bfs, which Claude Code's shell runs as
find and which takes them after the expression too and as -f PATH; it asks with
-L (alone or grouped, as in -EL), -follow or -files0-from, which reach paths the
command doesn't name, and with an unquoted glob or braces in any word, which
may add starting points. truncate and shred pass with --help or --version.
Other removals pass: rm without a recursive flag (unless a word may become
one, as above), overwriting with >, dd or another program, a command name or
-delete built by an expansion, busybox, a relative path under find -execdir
(it is read from the cwd), and a quoted expansion that adds find starting points
(-name "${a[@]}" or "$@").

git branch asks with -D, or -d/--delete with -f/--force; git tag with
-d/--delete. A long option counts in any prefix git's parse-options takes
(--del, --forc); a prefix of several options (--fo: --force or --format)
makes git fail, so it doesn't count. A git subcommand built from an
expansion asks when word splitting may build it (git $SUB), or when -d, -D
or --delete follows ("$SUB" may be branch or tag), and so does a command
word built from an expansion that is followed by those ($GIT branch -D).
(git worktree remove --force is blocked by block-discard-changes.py.)

Commands are read the way bash runs them (shell_commands.runnable_words:
subshells, braces, &, wrappers such as env, xargs, find -exec, sh -c and
$(...) included), so text that merely mentions a command, such as a commit
message, doesn't ask.

Printing permissionDecision "ask" on stdout prompts the user even in auto
mode, and exit 2 blocks (Claude Code PreToolUse hook contract). Running past
shell_commands.MAX_DEPTH or TIME_LIMIT asks, and so does an unexpected error
when the command contains gh, rm, git, delete, truncate or shred (others pass,
so a bug in this script can't break every Bash call).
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
    "リンクを作るコマンド(ln・cp -s)と rm -r は、別の Bash 呼び出しに分ければ作ったリンクを辿って判定します。"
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
# Judged by ask-pr-evidence.py (create/new) and block-pr-write-actions.py (the rest).
PR_LEFT_TO_OTHERS = {"create", "new", "ready", "merge", "review", "comment"}
GH_GLOBAL_VALUE = {"-R", "--repo"}
# Flags cobra knows take no value; any other flag before the action takes the next word.
GH_BOOL = {"-h", "--help"}
GH_ROOT_BOOL = GH_BOOL | {"--version"}

# gh api's value-taking flags (-i is --include, a boolean).
API_SHORT_VALUE = set("XfFHpqtR")
API_LONG_VALUE = {"method", "raw-field", "field", "header", "input", "preview", "jq",
                  "template", "cache", "hostname", "repo"}
MUTATION = re.compile(r"\bmutation\b")

# git branch / git tag flags that take a value, so a group stops at them.
BRANCH_VALUE = set("u")
TAG_VALUE = set("muF")
# Long options of git branch / git tag (git 2.43, --git-completion-helper-all), which
# parse-options also takes abbreviated when the prefix names only one of them.
BRANCH_LONGS = {
    "verbose", "quiet", "track", "set-upstream", "set-upstream-to", "unset-upstream", "color",
    "remotes", "contains", "no-contains", "with", "without", "abbrev", "all", "delete", "move",
    "omit-empty", "copy", "list", "show-current", "create-reflog", "edit-description", "force",
    "merged", "no-merged", "column", "sort", "points-at", "ignore-case", "recurse-submodules",
    "format", "no-verbose", "no-quiet", "no-track", "no-set-upstream", "no-set-upstream-to",
    "no-unset-upstream", "no-color", "no-abbrev", "no-delete", "no-move", "no-omit-empty",
    "no-copy", "no-list", "no-show-current", "no-create-reflog", "no-edit-description",
    "no-force", "no-column", "no-sort", "no-points-at", "no-ignore-case",
    "no-recurse-submodules", "no-format",
}
TAG_LONGS = {
    "list", "delete", "verify", "annotate", "message", "file", "edit", "sign", "cleanup",
    "local-user", "force", "create-reflog", "column", "contains", "no-contains", "with",
    "without", "merged", "no-merged", "omit-empty", "sort", "points-at", "format", "color",
    "ignore-case", "no-annotate", "no-file", "no-edit", "no-sign", "no-cleanup",
    "no-local-user", "no-force", "no-create-reflog", "no-column", "no-omit-empty", "no-sort",
    "no-points-at", "no-format", "no-color", "no-ignore-case",
}
GIT_GLOBAL_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path",
                    "--super-prefix", "--config-env"}

GH_WORD = re.compile(r"(?<![A-Za-z0-9_])gh(?![A-Za-z0-9_-])")
# cp's short options that take a value, so a group stops at them (cp -tdirs is no -s).
CP_VALUE = set("St")
RM_WORD = re.compile(r"(?<![A-Za-z0-9_])rm(?![A-Za-z0-9_-])")

# find's words that take the next one as their value (GNU find and bfs; -fprintf takes two).
FIND_VALUE = re.compile(
    r"-([aBcm](min|newer|since|time)|newer[aBcm][aBcmt]|newer|samefile|i?(name|path|regex|wholename|lname)"
    r"|type|xtype|size|user|group|uid|gid|perm|inum|links|used|fstype|context|flags|xattrname|regextype"
    r"|maxdepth|mindepth|limit|printf|fls|fprint0?|D|S)"
)
FIND_OPERATORS = {"(", ")", "!", ","}
# -L, also among other short flags (bfs -EL).
FIND_FOLLOW = re.compile(r"-[A-Za-z0-9]*L[A-Za-z0-9]*")
FILE_OPTIONS_WITH_VALUE = {
    "truncate": ("sr", ("size", "reference")),
    "shred": ("ns", ("iterations", "size", "random-source")),
}

PASS, ASK, BLOCK = 0, 1, 2


def may_be_flag(word) -> bool:
    """bash may turn word into words starting with "-": word splitting, braces,
    an expansion at its start ("$F" may be -r) or among flag letters (-"$X")."""
    return word.injects or word.starts_expanded or word.flag_expanded or (word.glob and word.lead == "-")


def judge_gh(argv: list) -> tuple[int, str]:
    args = argv[1:]
    positional, i = [], 0
    # Words up to the action decide what gh does, so none of them may expand.
    while i < len(args) and len(positional) < 2:
        word, value = args[i], args[i].value
        if word.unsafe or word.injects:
            return ASK, "gh subcommand built from an expansion"
        i += 1
        if value == "--":
            return ASK, "gh subcommand after --"
        if value.startswith("-") and value != "-":
            if value in GH_GLOBAL_VALUE:
                if i < len(args):
                    if args[i].unsafe or args[i].injects:
                        return ASK, "gh subcommand built from an expansion"
                    i += 1
                continue
            # --repo=o/r and -Ro/r carry their value; cobra takes no word after them.
            if value.startswith("--repo=") or (value.startswith("-R") and len(value) > 2):
                continue
            if value in (GH_BOOL if positional else GH_ROOT_BOOL):
                continue
            # cobra reads any other --flag or -x as taking the next word, which may be a subcommand.
            return ASK, f"gh flag before the subcommand may take it as a value: {value}"
        positional.append(value)
        if positional[0] in GH_READ_TOP or positional[0] == "api":
            break
    if not positional:
        return PASS, ""
    group = positional[0]
    if group in GH_READ_TOP:
        return PASS, ""
    if group == "api":
        return judge_api(args[i:])
    if group not in GH_GROUPS:
        return ASK, f"gh {group}"
    if len(positional) < 2:
        return PASS, ""  # a group alone prints its help
    action = positional[1]
    if group == "repo" and action == "delete":
        return BLOCK, "gh repo delete"
    if group == "pr" and action in PR_LEFT_TO_OTHERS:
        return PASS, ""
    if action in GH_READ_ACTIONS or action in GH_GROUP_READ_ACTIONS.get(group, ()):
        return PASS, ""
    return ASK, f"gh {group} {action}"


def judge_api(args: list) -> tuple[int, str]:
    for word in args:
        if may_be_flag(word):
            return ASK, "gh api argument may become flags"
    flags, positional, i = [], [], 0
    while i < len(args):
        word, value = args[i], args[i].value
        i += 1
        if value == "--":
            positional.extend(args[i:])
            break
        if value == "-" or not value.startswith("-"):
            positional.append(word)
            continue
        if value.startswith("--"):
            name, eq, text = value[2:].partition("=")
            if name not in API_LONG_VALUE:
                continue
            if eq:
                flags.append((name, text, word))
            elif i < len(args):
                flags.append((name, args[i].value, args[i]))
                i += 1
            continue
        rest = value[1:]
        while rest:
            if rest[0] not in API_SHORT_VALUE:
                rest = rest[1:]
                continue
            name = {"X": "method", "f": "raw-field", "F": "field"}.get(rest[0], rest[0])
            # pflag: -X=PUT drops the "=", -fX=GET gives -f the value "X=GET".
            if len(rest) > 2 and rest[1] == "=":
                flags.append((name, rest[2:], word))
            elif len(rest) > 1:
                flags.append((name, rest[1:], word))
            elif i < len(args):
                flags.append((name, args[i].value, args[i]))
                i += 1
            break
    if not positional:
        return PASS, ""  # gh api without an endpoint only fails
    endpoint = positional[0].value
    url = re.match(r"[A-Za-z][A-Za-z0-9+.-]*://[^/]*", endpoint)
    path = re.split(r"[?#]", endpoint[url.end():] if url else endpoint, 1)[0].strip("/")
    fields = [(text, word) for name, text, word in flags if name in ("field", "raw-field")]
    has_input = any(name == "input" for name, _, _ in flags)
    # graphql, /graphql, or a URL to it (https://api.github.com/graphql, https://<host>/api/graphql).
    if path == "graphql" or (url and path == "api/graphql"):
        if has_input:
            return ASK, "gh api graphql --input"
        for text, word in fields:
            if text.startswith("query="):
                query = text[len("query="):]
                if word.unsafe or query.startswith("@") or MUTATION.search(query):
                    return ASK, "gh api graphql mutation or a query that can't be read"
        return PASS, ""
    methods = [(text, word) for name, text, word in flags if name == "method"]
    if methods:
        text, word = methods[-1]
        if word.unsafe:
            return ASK, "gh api method built from an expansion"
        method = text.upper()
    else:
        method = "POST" if fields or has_input else "GET"
    if method == "GET":
        return PASS, ""
    return ASK, f"gh api {method} {endpoint}"


def rm_recursive(value: str) -> bool:
    """Whether an rm argument turns on -r: -r/-R in a group, or --recursive
    abbreviated to any prefix (GNU rm takes --rec; no other option starts with r)."""
    if value.startswith("--"):
        return len(value) > 2 and "recursive".startswith(value[2:])
    return value.startswith("-") and value != "-" and ("r" in value or "R" in value)


def rm_words(args: list) -> tuple[list, list, list]:
    """rm's words before --, its options (GNU rm reads them anywhere before --) and its targets."""
    end = next((k for k, word in enumerate(args) if word.value == "--"), len(args))
    options = [word for word in args[:end] if word.value.startswith("-") and word.value != "-"]
    return args[:end], options, [word for word in args[:end] if word not in options] + args[end + 1 :]


def has_rm_recursive(args: list) -> bool:
    return any(rm_recursive(word.value) for word in rm_words(args)[1])


def makes_link(argv: list) -> bool:
    """ln, or cp with -s in a group or --symbolic-link cut to a prefix GNU cp takes (--sy)."""
    plain = shell_commands.plain_name(argv[0])
    if plain == "ln":
        return True
    if plain != "cp":
        return False
    for word in argv[1:]:
        value = word.value
        if value == "--":
            break
        if value.startswith("--"):
            name = value[2:].partition("=")[0]
            if len(name) >= 2 and "symbolic-link".startswith(name):
                return True
        elif value.startswith("-") and value != "-":
            for c in value[1:]:
                if c == "s":
                    return True
                if c in CP_VALUE:
                    break  # the rest of the group is the flag's value
    return False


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


def judge_rm(argv: list, cwd: str | None, links: bool) -> tuple[int, str]:
    before, options, targets = rm_words(argv[1:])
    if any(may_be_flag(word) for word in before):
        return BLOCK, "rm argument may become flags"
    if not any(rm_recursive(word.value) for word in options):
        return PASS, ""
    if links:
        return BLOCK, "rm -r in the same command as ln or cp -s, whose link isn't made yet"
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


def find_deletion(args: list) -> tuple[bool, list]:
    """Whether find deletes, and its starting points."""
    deletes, paths, i = False, [], 0
    while i < len(args):
        value = args[i].value
        i += 1
        if value in shell_commands.FIND_EXEC:  # its command ends at ; or at the + after {}
            start = i
            while i < len(args) and args[i].value != ";" and not (
                args[i].value == "+" and i > start and args[i - 1].value == "{}"
            ):
                i += 1
            i += 1
        elif value == "-f":
            paths += args[i : i + 1]
            i += 1
        elif value == "-fprintf":
            i += 2
        elif FIND_VALUE.fullmatch(value):
            i += 1
        elif value in ("-delete", "-rm"):
            deletes = True
        elif not value.startswith("-") and value not in FIND_OPERATORS:
            paths.append(args[i - 1])
    return deletes, paths


def file_operands(name: str, args: list) -> list | None:
    """The files truncate or shred writes over, or None when it only prints help or its version."""
    short, longs = FILE_OPTIONS_WITH_VALUE[name]
    files, i = [], 0
    while i < len(args):
        value = args[i].value
        i += 1
        if value == "--":
            return files + args[i:]
        if value.startswith("--"):
            option, eq, _ = value[2:].partition("=")
            if "help".startswith(option) or (len(option) >= 4 and "version".startswith(option)):
                return None
            if not eq and any(long.startswith(option) for long in longs):
                i += 1
        elif value.startswith("-") and value != "-":
            for k, c in enumerate(value[1:], 1):
                if c in short:
                    i += k == len(value) - 1  # else the rest of the group is the value
                    break
        else:
            files.append(args[i - 1])
    return files


def judge_delete(argv: list, cwd: str | None, links: bool, fed: bool) -> tuple[int, str]:
    """find -delete, truncate and shred."""
    name, args = shell_commands.plain_name(argv[0]), argv[1:]
    if name == "find":
        deletes, targets = find_deletion(args)
        if not deletes:
            return PASS, ""
        if any(word.value in ("-follow", "-files0-from") or FIND_FOLLOW.fullmatch(word.value) for word in args):
            return ASK, "find -delete whose targets are not in the command"
        if not targets:
            dot = shell_commands.Word()
            dot.chars.append(".")
            targets = [dot]
    else:
        targets = file_operands(name, args)
        if targets is None:
            return PASS, ""
    if fed:
        return ASK, f"{name} in the same command as xargs or parallel, which may add targets"
    # find takes any number of starting points, so a glob or braces anywhere may add one.
    if any(word.injects or (name == "find" and (word.glob or word.brace)) for word in args):
        return ASK, f"{name} argument may become more targets"
    if links:
        return ASK, f"{name} in the same command as ln or cp -s, whose link isn't made yet"
    for word in targets:
        problem, _ = target_problem(word, cwd)
        if problem:
            return ASK, f"{name} {problem}: {word.value}"
    return PASS, ""


def long_option(value: str, options: set) -> str | None:
    """The option a --word names in git's parse-options: itself, or the one
    option it is a prefix of (an ambiguous prefix makes git fail)."""
    name = value[2:].partition("=")[0]
    if name in options:
        return name
    matches = [o for o in options if o.startswith(name)]
    return matches[0] if len(matches) == 1 else None


def judge_git(argv: list) -> tuple[int, str]:
    i = 1
    while i < len(argv) and argv[i].value.startswith("-"):
        value = argv[i].value
        i += 2 if value in GIT_GLOBAL_VALUE else 1
    if i >= len(argv):
        return PASS, ""
    if argv[i].injects:
        return ASK, "git subcommand that word splitting may build"
    if argv[i].unsafe:
        sub = ""  # an expansion decides it: judged as branch or tag, whichever deletes
    elif argv[i].value in ("branch", "tag"):
        sub = argv[i].value
    else:
        return PASS, ""
    args = argv[i + 1 :]
    value_letters = {"branch": BRANCH_VALUE, "tag": TAG_VALUE}.get(sub, set())
    longs_of = [BRANCH_LONGS] if sub == "branch" else [TAG_LONGS] if sub == "tag" else [BRANCH_LONGS, TAG_LONGS]
    letters, longs = "", set()
    for word in args:
        value = word.value
        if value == "--":
            break
        if may_be_flag(word):
            return ASK, f"git {sub or '<expansion>'} argument may become flags"
        if value.startswith("--"):
            longs.update(long_option(value, options) for options in longs_of)
        elif value.startswith("-") and value != "-":
            for c in value[1:]:
                letters += c
                if c in value_letters:
                    break  # the rest of the group is the flag's value
    deletes = "d" in letters or "delete" in longs
    if not sub:
        return (ASK, "git subcommand from an expansion with -d/-D") if deletes or "D" in letters else (PASS, "")
    if sub == "tag":
        return (ASK, "git tag -d") if deletes else (PASS, "")
    forced = "f" in letters or "force" in longs
    if "D" in letters or (deletes and forced):
        return ASK, "git branch -D"
    return PASS, ""


def judge(command: str, cwd: str) -> tuple[int, str]:
    best = (PASS, "")
    cwd_known: str | None = cwd
    commands = shell_commands.runnable_words(command)
    links = any(makes_link(argv) for argv in commands)
    # Any word, as run_positions reads it: flock k xargs shred, $HOME/bin/xargs shred.
    fed = any(word.value.rsplit("/", 1)[-1] in ("xargs", "parallel") for argv in commands for word in argv)
    # `command -v shred` names a command without running it.
    named = {id(word) for argv in commands if shell_commands.plain_name(argv[0]) == "command"
             and len(argv) > 1 and argv[1].value in ("-v", "-V") for word in argv[1:]}
    for argv in commands:
        name = argv[0]
        plain = shell_commands.plain_name(name)
        if plain in ("cd", "pushd", "popd"):
            cwd_known = None
            continue
        expansion = name.unsafe and name.value not in ("[", "[[")  # a lone [ is no glob
        verdicts = []
        if plain == "gh" or (
            expansion and (GH_WORD.search(name.value) or (len(argv) > 1 and argv[1].value in GH_GROUPS | {"api"}))
        ):
            verdicts.append(judge_gh(argv))
        # A name built from an expansion ($RM, $X) is taken as rm when it gets a
        # recursive flag, and judged as git: that asks only for branch/tag deletes.
        if plain == "rm" or (expansion and (RM_WORD.search(name.value) or has_rm_recursive(argv[1:]))):
            level, reason = judge_rm(argv, cwd_known, links)
            verdicts.append((level if plain == "rm" else min(level, ASK), reason))
        if (plain == "find" or plain in FILE_OPTIONS_WITH_VALUE) and id(name) not in named:
            verdicts.append(judge_delete(argv, cwd_known, links, fed))
        if plain == "git" or expansion:
            verdicts.append(judge_git(argv))
        for level, reason in verdicts:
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
        shell_commands.start_clock()
        level, reason = judge(command, data.get("cwd") or os.getcwd())
        if level == BLOCK:
            guidance = RM_BLOCK_GUIDANCE if reason.startswith("rm") else BLOCK_GUIDANCE
            print(guidance.format(reason=reason), file=sys.stderr)
            return 2
        if level == ASK:
            ask(ASK_GUIDANCE.format(reason=reason))
        return 0
    except Exception as e:
        # A bug must not stop every Bash call, only ones that may run what is judged here;
        # past the depth or time limit, unread text may run them under any spelling.
        if not re.search(r"gh|rm|git|delete|truncate|shred", command) and type(e).__name__ not in ("TooDeep", "OutOfTime"):
            return 0
        ask(UNPARSED_GUIDANCE.format(error=type(e).__name__))
        return 0


if __name__ == "__main__":
    sys.exit(main())
