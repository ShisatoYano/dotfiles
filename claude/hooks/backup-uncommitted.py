#!/usr/bin/env python3
"""PreToolUse hook (matcher: Bash) that saves uncommitted changes outside the
repository before the command runs.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則4「人間をボトルネックにさせない」

block-discard-changes.py sees only the command line, so a script that runs
`git reset --hard` or deletes files passes it. This hook stops nothing; it
keeps a copy that ~/dotfiles/claude/scripts/restore_uncommitted.py lists and
extracts, even after the repository itself is gone.

Saved: changed tracked files, staged content and untracked files of the
repositories that hold the cwd or an existing path named in the command, and
of the submodules and nested repositories inside them. A path may be the value
of an assignment, or use $VAR or ${VAR} with a value from an assignment in the
command or from the environment; nothing is run to learn a value. Paths not
found within SEARCH_LIMIT are left out. Ignored files, and untracked ones over
MAX_UNTRACKED_BYTES, are not.

Layout: STATE_DIR/<day>/<repository>/ holds one <id>.json per backup and the
git objects they share. A day is deleted as a whole after RETENTION_DAYS.

The repository is only read: git works on a copy of the index and writes
objects to STATE_DIR. A failure never stops the command and gives no
permission decision; it is shown to the user once per session, and again when
it comes back after a backup that worked.
"""
import glob
import hashlib
import itertools
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor

import shell_commands

STATE_DIR = os.path.expanduser("~/.local/state/claude-code/uncommitted-backups")
RESTORE_COMMAND = "python3 ~/dotfiles/claude/scripts/restore_uncommitted.py"
RETENTION_DAYS = 30
MAX_UNTRACKED_BYTES = 50 * 1024 * 1024
# Below the hook's timeout in settings.json: a timed-out hook's output is discarded, so it could not say it failed.
TIME_LIMIT = 10.0
MAX_LISTED = 5
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
GITLINK = "160000"
SEPARATORS = re.compile(r"[\s;&|()<>'\"`]+")
# Assignments are read from the text, quoted scripts and heredocs included: runnable_words leaves them out.
ASSIGNMENT = re.compile(r"""(?<![\w$./-])([A-Za-z_]\w*)=((?:"[^"]*"|'[^']*'|\\.|[^\s;&|()<>"'`\\])+)""")
VARIABLE = re.compile(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})")
# Bounds on expansion: a longer text is no path, and P=$P$P in a row would grow without end.
MAX_PATH_LENGTH = 4096
MAX_EXPANSIONS = 32
# Seconds to look for paths: cds between folders that hold folders of the same names can lead to ever more places.
SEARCH_LIMIT = 0.5
# Settings under which git would run other programs, write to .git or refuse a file.
GIT_OPTIONS = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.splitIndex=false",
               "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "-c", "core.attributesFile=/dev/null"]
# Attributes are read from an empty tree, so that filters and line-ending rules don't alter the saved bytes.
# See also without_attributes.
GIT_ENV = {"LC_ALL": "C", "GIT_ATTR_SOURCE": EMPTY_TREE, "GIT_ATTR_NOSYSTEM": "1"}
deadline = time.monotonic() + TIME_LIMIT


class GitError(Exception):
    pass


def git(cwd: str, *args: str, env: dict | None = None, data: bytes | None = None, ok: tuple = (0,)) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", "-C", cwd, *GIT_OPTIONS, *args], input=data, capture_output=True,
                       env={**os.environ, **GIT_ENV, **(env or {})}, timeout=max(deadline - time.monotonic(), 0.01))
    if r.returncode not in ok:
        raise GitError(f"git {args[0]}: {os.fsdecode(r.stderr).strip()}")
    return r


def nul_separated(raw: bytes) -> list[str]:
    return [os.fsdecode(part) for part in raw.split(b"\0") if part]


def nul_joined(paths: list[str]) -> bytes:
    return b"\0".join(map(os.fsencode, paths))


def expanded(text: str, values: dict[str, dict[str, None]]) -> list[str]:
    """text with its variables replaced, once for each value they may have. One without a known value stays."""
    if len(text) > MAX_PATH_LENGTH or "$" not in text:
        return [text]
    names = [name for name in dict.fromkeys(a or b for a, b in VARIABLE.findall(text)) if values.get(name)]
    results = []
    for chosen in itertools.islice(itertools.product(*(values[name] for name in names)), MAX_EXPANSIONS):
        value = dict(zip(names, chosen))
        result = VARIABLE.sub(lambda m: value.get(m[1] or m[2], m[0]), text)
        if len(result) <= MAX_PATH_LENGTH:
            results.append(result)
    return results


def assigned_values(cwd: str, command: str) -> tuple[dict[str, dict[str, None]], dict[str, None]]:
    """The values each variable may have anywhere in the command, up to MAX_EXPANSIONS, and every value it assigns.
    The dicts' keys are ordered sets."""
    values = {name: {value: None} for name, value in {**os.environ, "PWD": cwd}.items()}
    assigned = {}
    for name, raw in ASSIGNMENT.findall(command):
        found = expanded(re.sub(r"\\(.)|[\"']", lambda m: m[1] or "", raw), values)
        assigned.update(dict.fromkeys(found))
        known = values.setdefault(name, {})
        known.update(dict.fromkeys(found[:MAX_EXPANSIONS - len(known)]))
    return values, assigned


def with_parts(texts: Iterable[str]) -> list[str]:
    """The texts and the words in each, since bash splits a value that holds several."""
    return list(dict.fromkeys(part for text in texts for part in (text, *SEPARATORS.split(text))))


def named_texts(cwd: str, command: str) -> Iterator[tuple[bool, list[str]]]:
    """What each of the command's words, and then the values it assigns, may stand for, and whether it is a cd's."""
    try:
        shell_commands.start_clock()
        commands = [[w.value for w in argv] for argv in shell_commands.runnable_words(command)]
    except Exception:
        commands = [SEPARATORS.split(command)]  # unreadable as shell, but the paths in it still count
    values, assigned = assigned_values(cwd, command)
    for words in commands:
        for word in words:
            texts = expanded(word, values)
            # The word itself stays: in single quotes a $ is part of the name.
            yield words[0] in ("cd", "pushd"), texts if texts == [word] else [word, *with_parts(texts)]
    for value in assigned:
        yield False, with_parts([value, *expanded(value, values)])


def named_paths(cwd: str, command: str) -> list[str]:
    """The cwd and the existing paths among the command's words and the values it assigns, also as seen from where
    its cds lead. Of several ways its cds spell a place, one is used. After SEARCH_LIMIT, those found so far."""
    paths = [cwd]
    # By both ways to read a "..", which differ after a link: places equal in both lead to the same repositories.
    bases = {(os.path.abspath(cwd), os.path.realpath(cwd)): cwd}
    tried = {}  # how many of the bases each text was looked up from
    limit = None
    for is_cd, texts in named_texts(cwd, command):
        limit = limit or time.monotonic() + SEARCH_LIMIT  # the parsing before the first text has its own limit
        if time.monotonic() > limit:  # also here, since replacing variables takes time even in words already tried
            return paths
        for text in filter(None, (t for whole in texts for t in (whole, whole.partition("=")[2]))):  # --repo=path
            start, tried[is_cd, text] = tried.get((is_cd, text), 0), len(bases)
            for base in list(bases.values())[start:]:
                if time.monotonic() > limit:
                    return paths
                path = os.path.join(base, os.path.expanduser(text))
                if os.path.lexists(path):
                    paths.append(path)
                    if is_cd:
                        bases.setdefault((os.path.abspath(path), os.path.realpath(path)), path)
    return paths


def enclosing_repository(path: str) -> str | None:
    while not os.path.lexists(os.path.join(path, ".git")):
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent
    return os.path.realpath(path)


def repositories(cwd: str, command: str) -> list[str]:
    # A link belongs to one repository and what it points to may belong to another.
    places = {p for path in named_paths(cwd, command) for p in (os.path.abspath(path), os.path.realpath(path))}
    return sorted({root for p in places if (root := enclosing_repository(p))})


def without_attributes(common: str, mirror: str) -> str:
    """Make mirror a stand-in for the .git directory common that lacks info/attributes, which no setting turns off."""
    os.makedirs(os.path.join(mirror, "info"))
    for folder in ("", "info"):
        for name in os.listdir(os.path.join(common, folder)):
            if os.path.join(folder, name) not in ("info", "info/attributes", "config"):
                os.symlink(os.path.join(common, folder, name), os.path.join(mirror, folder, name))
    # A copy with the real one included: a relative include.path in it, say to set core.excludesFile, only works from there.
    real = os.path.realpath(os.path.join(common, "config"))
    with open(shutil.copyfile(real, os.path.join(mirror, "config")), "a") as f:
        f.write(f"\n[include]\n\tpath = {json.dumps(real, ensure_ascii=False)}\n")
    return mirror


def changes(root: str, base: str, env: dict) -> list[list[str]]:
    """[status, mode, blob, path] of each file that differs between base and the index in env."""
    raw = nul_separated(git(root, "diff-index", "--cached", "-z", "--no-renames", "--no-abbrev", base, "--", env=env).stdout)
    found = []
    for meta, path in zip(raw[::2], raw[1::2]):
        _, mode, _, blob, status = meta.split()
        if mode != GITLINK and status != "U":  # U: a conflict; the file in the working tree is saved instead
            found.append([status, mode, blob, path])
    return found


def stage_everything(root: str, env: dict) -> tuple[list[str], list[str]]:
    """Stage the working tree in the index copy; return what could not be, and the repositories inside root."""
    unsaved, nested, unflagged = [], [], {"--no-assume-unchanged": [], "--no-skip-worktree": []}
    for entry in nul_separated(git(root, "ls-files", "-s", "-v", "-z", env=env).stdout):
        meta, path = entry.split("\t", 1)
        tag, mode = meta.split()[:2]
        if mode == GITLINK:
            nested.append(path)
        elif tag.islower():
            unflagged["--no-assume-unchanged"].append(path)
        elif tag == "S" and os.path.lexists(os.path.join(root, path)):
            unflagged["--no-skip-worktree"].append(path)
    # git add skips files with these flags, though reset --hard or a deletion loses their edits.
    for flag, paths in unflagged.items():
        if paths:
            git(root, "update-index", flag, "-z", "--stdin", env=env, data=nul_joined(paths))

    too_big = []
    for path in nul_separated(git(root, "ls-files", "-o", "--exclude-standard", "-z", env=env).stdout):
        if path.endswith("/"):
            nested.append(path.rstrip("/"))
        elif os.path.lexists(full := os.path.join(root, path)) and os.lstat(full).st_size > MAX_UNTRACKED_BYTES:
            too_big.append(path)
            unsaved.append(f"{path} ({MAX_UNTRACKED_BYTES >> 20}MBを超える未追跡ファイル)")

    # Without the excludes, a nested repository that has no commit makes git add fail.
    pathspecs = [".", *(f":(exclude,literal){path}" for path in nested + too_big)]
    r = git(root, "add", "-A", "--sparse", "--ignore-errors", "--pathspec-from-file=-", "--pathspec-file-nul",
            env=env, data=nul_joined(pathspecs), ok=(0, 1))
    errors = re.findall(r"^(?:error: |warning: (?=could not open))(?!unable to index file)(.+)$", os.fsdecode(r.stderr), re.M)
    if r.returncode and not errors:
        raise GitError(f"git add: {os.fsdecode(r.stderr).strip()}")
    inside = [os.path.join(root, path) for path in nested]
    return unsaved + errors, [os.path.realpath(p) for p in inside if os.path.lexists(os.path.join(p, ".git"))]


def latest_record(key: str) -> tuple[dict, str | None]:
    """The repository's last backup and the directory it is in."""
    paths = glob.glob(os.path.join(STATE_DIR, "*", key, "*.json"))
    if not paths:
        return {}, None
    path = max(paths, key=os.path.basename)
    with open(path) as f:
        return json.load(f), os.path.dirname(path)


def store_blobs(root: str, blobs: set[str], store: str, env: dict) -> None:
    """Copy the blobs the store lacks, also those the repository has, so that they outlive it."""
    names = "\n".join(sorted(blobs)).encode()
    known = git(root, "cat-file", "--batch-check", env={"GIT_OBJECT_DIRECTORY": store}, data=names).stdout.decode()
    missing = re.findall(r"^(\w+) missing$", known, re.M)
    if missing:
        git(root, "pack-objects", "-q", "--window=0", "--compression=1", os.path.join(store, "pack", "pack"),
            env=env, data="\n".join(missing).encode())


def back_up(root: str, command: str) -> tuple[list[str], list[str]]:
    """Save root's uncommitted changes unless the last backup has them.
    Returns what could not be saved and the repositories inside root."""
    out = git(root, "rev-parse", "--path-format=absolute", "--git-path", "index", "--git-path", "objects", "--git-common-dir").stdout
    index, objects, common = os.fsdecode(out).splitlines()
    key = hashlib.sha1(os.fsencode(root)).hexdigest()[:12]
    last, last_folder = latest_record(key)
    os.makedirs(STATE_DIR, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="tmp-", dir=STATE_DIR) as scratch:
        # The last backup's objects are looked up too, so that an unchanged big file is not compressed on every call.
        known = [objects] + ([os.path.join(last_folder, "objects")] if last_folder else [])
        env = {
            "GIT_INDEX_FILE": os.path.join(scratch, "index"),
            "GIT_OBJECT_DIRECTORY": os.path.join(scratch, "objects"),
            "GIT_ALTERNATE_OBJECT_DIRECTORIES": ":".join(json.dumps(p, ensure_ascii=False) for p in known),
        }
        os.mkdir(env["GIT_OBJECT_DIRECTORY"])
        if os.path.lexists(os.path.join(common, "info", "attributes")):
            env["GIT_COMMON_DIR"] = without_attributes(common, os.path.join(scratch, "common"))
        if os.path.exists(index):
            # copy2 keeps the mtime, by which git notices a file edited right after the index was written.
            shutil.copy2(index, env["GIT_INDEX_FILE"])
        head = git(root, "rev-parse", "--verify", "-q", "HEAD^{tree}", ok=(0, 1)).stdout.decode().strip()
        base = head or EMPTY_TREE
        staged = changes(root, base, env)
        unsaved, nested = stage_everything(root, env)
        content = {"files": changes(root, base, env), "staged": staged, "unsaved": unsaved}
        if any(content.values()) and content != {k: last.get(k) for k in content}:
            now = time.time()
            stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
            folder = os.path.join(STATE_DIR, stamp[:8], key)
            store = os.path.join(folder, "objects")
            os.makedirs(os.path.join(store, "pack"), exist_ok=True)
            blobs = {blob for status, _, blob, _ in content["files"] + staged if status != "D"}
            if blobs:
                store_blobs(root, blobs, store, env)
            record = {"id": f"{stamp}-{int(now * 1e6) % 10**6:06}-{key[:4]}", "root": root, "command": command[:200], **content}
            written = os.path.join(scratch, "record")
            with open(written, "w") as f:
                json.dump(record, f)
            os.rename(written, os.path.join(folder, record["id"] + ".json"))
    return unsaved, nested


def back_up_all(cwd: str, command: str) -> dict[str, str]:
    """Back up every repository concerned, and those inside them; return a line for each, empty if all was saved."""
    problems = {}

    def attempt(root: str) -> list[str]:
        try:
            unsaved, nested = back_up(root, command)
        except Exception as e:
            reason = f"{TIME_LIMIT:.0f}秒で終わらなかった" if isinstance(e, subprocess.TimeoutExpired) else str(e) or type(e).__name__
            # The scratch folder's random name would make every repeat of a problem look new.
            problems[root] = f"{root}: 退避に失敗: {re.sub(r'tmp-[^/]+', 'tmp', reason)}"
            return []
        problems[root] = ""
        if unsaved:
            more = f" ほか{len(unsaved) - MAX_LISTED}件" if len(unsaved) > MAX_LISTED else ""
            problems[root] = f"{root}: 一部を退避できなかった: {', '.join(unsaved[:MAX_LISTED])}{more}"
        return nested

    done, todo = set(), set(repositories(cwd, command))
    with ThreadPoolExecutor(8) as pool:
        while todo:
            done |= todo
            todo = {root for nested in pool.map(attempt, sorted(todo)) for root in nested} - done
    return problems


def prune() -> None:
    oldest = time.strftime("%Y%m%d", time.localtime(time.time() - RETENTION_DAYS * 86400))
    for day in glob.glob(os.path.join(STATE_DIR, "[0-9]*")):
        if os.path.basename(day) < oldest:
            shutil.rmtree(day, ignore_errors=True)


def unseen(session: str, problems: dict[str, str]) -> list[str]:
    """The problems this session has not been shown since the last backup of that repository without them."""
    # Not in STATE_DIR, which may be what can't be written.
    folder = os.path.join(tempfile.gettempdir(), f"claude-code-backup-warnings-{os.getuid()}")
    new = []
    for root, problem in sorted(problems.items()):
        about, what = (hashlib.sha1(text.encode(errors="replace")).hexdigest() for text in (f"{session}\n{root}", problem))
        mark = os.path.join(folder, f"{about}-{what}")
        try:
            for old in glob.glob(os.path.join(glob.escape(folder), f"{about}-*")):
                if old != mark:
                    os.remove(old)
        except OSError:
            pass
        if not problem:
            continue
        try:
            os.makedirs(folder, exist_ok=True)
            os.close(os.open(mark, os.O_CREAT | os.O_EXCL))
        except FileExistsError:
            continue
        except OSError:
            pass
        new.append(problem)
    return new


def main() -> int:
    os.umask(0o077)
    session = ""
    try:
        data = json.load(sys.stdin)
        session = data.get("session_id", "")
        prune()
        problems = {"": "", **back_up_all(data["cwd"], data["tool_input"]["command"])}
    except Exception as e:
        problems = {"": f"退避に失敗: {type(e).__name__}: {e}"}
    problems = unseen(session, problems)
    if problems:
        lines = ["未コミットの変更の自動退避に問題があります(Bash は止めていません)。", *(f"- {p}" for p in problems),
                 f"退避済みの一覧: {RESTORE_COMMAND}"]
        print(json.dumps({"systemMessage": "\n".join(lines).encode(errors="replace").decode()}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
