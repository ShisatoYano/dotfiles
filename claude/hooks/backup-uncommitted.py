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
found within SEARCH_LIMIT are left out, and the user is told that some may be.

Tracked files come first, in every repository, so that they stay saved when the
untracked ones fail or run out of time. The exception is a nested repository in
an untracked folder that neither the cwd nor the command leads to: it is only
found by listing the untracked files of the one around it, so when that fails
or runs out of time, nothing of it is saved. Ignored files are not saved, nor
untracked ones over MAX_UNTRACKED_BYTES; of the rest, the smallest are, up to
MAX_UNTRACKED_TOTAL_BYTES and MAX_UNTRACKED_FILES per repository. A record
names the first MAX_RECORDED_UNSAVED of what could not be saved, and counts all.

Layout: STATE_DIR/<day>/<repository>/ holds one <id>.json per backup, the git
objects they share and an index of the untracked files last saved, by which
the next backup skips reading the unchanged ones. A day is deleted as a whole
after RETENTION_DAYS, or before that, oldest first, when a backup starts with
more than MAX_STATE_BYTES stored. Today is never deleted: when it alone is over
that, untracked files are no longer saved.

The repository is only read: git works on a copy of the index and writes
objects to STATE_DIR. A failure never stops the command and gives no
permission decision; it is shown to the user once per session, and again when
it comes back after a backup that worked.
"""
import errno
import glob
import hashlib
import itertools
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress

import shell_commands

STATE_DIR = os.path.expanduser("~/.local/state/claude-code/uncommitted-backups")
RESTORE_COMMAND = "python3 ~/dotfiles/claude/scripts/restore_uncommitted.py"
RETENTION_DAYS = 30
MAX_UNTRACKED_BYTES = 50 * 1024 * 1024
MAX_UNTRACKED_TOTAL_BYTES = 100 * 1024 * 1024
# Many small files take longer than their size suggests: 80,000 of 1 KB don't fit in TIME_LIMIT.
MAX_UNTRACKED_FILES = 20_000
MAX_STATE_BYTES = 5 * 1024 ** 3
# A scratch folder this old was left by a hook that was killed: none runs longer than its timeout in settings.json.
ABANDONED_SECONDS = 3600
# Below the hook's timeout in settings.json: a timed-out hook's output is discarded, so it could not say it failed.
TIME_LIMIT = 10.0
MAX_LISTED = 5
# The names of all the untracked files left out can take tens of MB, in every record.
MAX_RECORDED_UNSAVED = 100
PACKERS = 4
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
GITLINK = "160000"
UNTRACKED_INDEX = "untracked.index"
UNTRACKED_PENDING = "未追跡ファイル(追跡中の変更を保存した後、処理が途中で終わった)"
SEPARATORS = re.compile(r"[\s;&|()<>'\"`]+")
# Assignments are read from the text, quoted scripts and heredocs included: parse leaves them out.
ASSIGNMENT = re.compile(r"""(?<![\w$./-])([A-Za-z_]\w*)=((?:"[^"]*"|'[^']*'|\\.|[^\s;&|()<>"'`\\])+)""")
VARIABLE = re.compile(r"\$(?:([A-Za-z_]\w*)|\{([A-Za-z_]\w*)\})")
# Bounds on expansion: a longer text is no path, and P=$P$P in a row would grow without end.
MAX_PATH_LENGTH = 4096
MAX_EXPANSIONS = 32
# Seconds to look for paths: cds between folders that hold folders of the same names can lead to ever more places.
SEARCH_LIMIT = 0.5
# Settings under which git would run other programs, write to .git or refuse a file.
GIT_OPTIONS = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.splitIndex=false",
               "-c", "core.autocrlf=false", "-c", "core.safecrlf=false", "-c", "core.attributesFile=/dev/null",
               # core.ignoreStat would hide later edits of the files in UNTRACKED_INDEX.
               "-c", "core.ignoreStat=false",
               # The scratch objects are compressed when they are packed into the store.
               "-c", "core.looseCompression=0"]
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
        commands = [[w.value for w in argv] for argv in shell_commands.parse(command)[0]]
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
    # The paths written in the text too: a script in a heredoc may change files there.
    yield False, SEPARATORS.split(command)


def named_paths(cwd: str, command: str) -> tuple[list[str], bool]:
    """The cwd and the existing paths among the command's words and the values it assigns, also as seen from where
    its cds lead. Of several ways its cds spell a place, one is used. After SEARCH_LIMIT, those found so far.
    Also whether the search was finished."""
    paths = [cwd]
    # By both ways to read a "..", which differ after a link: places equal in both lead to the same repositories.
    bases = {(os.path.abspath(cwd), os.path.realpath(cwd)): cwd}
    tried = {}  # how many of the bases each text was looked up from
    limit = None
    for is_cd, texts in named_texts(cwd, command):
        limit = limit or time.monotonic() + SEARCH_LIMIT  # the parsing before the first text has its own limit
        if time.monotonic() > limit:  # also here, since replacing variables takes time even in words already tried
            return paths, False
        for text in filter(None, (t for whole in texts for t in (whole, whole.partition("=")[2]))):  # --repo=path
            start, tried[is_cd, text] = tried.get((is_cd, text), 0), len(bases)
            for base in list(bases.values())[start:]:
                if time.monotonic() > limit:
                    return paths, False
                path = os.path.join(base, os.path.expanduser(text))
                if os.path.lexists(path):
                    paths.append(path)
                    if is_cd:
                        bases.setdefault((os.path.abspath(path), os.path.realpath(path)), path)
    return paths, True


def enclosing_repository(path: str) -> str | None:
    while not os.path.lexists(os.path.join(path, ".git")):
        parent = os.path.dirname(path)
        if parent == path:
            return None
        path = parent
    return os.path.realpath(path)


def repositories(cwd: str, command: str) -> tuple[list[str], bool]:
    """The repositories of the named paths, and whether the search for those was finished."""
    paths, finished = named_paths(cwd, command)
    # A link belongs to one repository and what it points to may belong to another.
    places = {p for path in paths for p in (os.path.abspath(path), os.path.realpath(path))}
    return sorted({root for p in places if (root := enclosing_repository(p))}), finished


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


def warnings(stderr: bytes) -> list[str]:
    return re.findall(r"^(?:error: |warning: (?=could not open))(?!unable to index file)(.+)$", os.fsdecode(stderr), re.M)


def stage_tracked(root: str, env: dict, on_submodules: Callable[[list[str]], None]) -> list[str]:
    """Stage the tracked files in the index copy; return what could not be. The submodules are passed on before the slow part."""
    submodules, unflagged = [], {"--no-assume-unchanged": [], "--no-skip-worktree": []}
    for entry in nul_separated(git(root, "ls-files", "-s", "-v", "-z", env=env).stdout):
        meta, path = entry.split("\t", 1)
        tag, mode = meta.split()[:2]
        if mode == GITLINK:
            submodules.append(path)
        elif tag.islower():
            unflagged["--no-assume-unchanged"].append(path)
        elif tag == "S" and os.path.lexists(os.path.join(root, path)):
            unflagged["--no-skip-worktree"].append(path)
    on_submodules(submodules)
    # git add skips files with these flags, though reset --hard or a deletion loses their edits.
    for flag, paths in unflagged.items():
        if paths:
            git(root, "update-index", flag, "-z", "--stdin", env=env, data=nul_joined(paths))
    pathspecs = [".", *(f":(exclude,literal){path}" for path in submodules)]
    r = git(root, "add", "-u", "--sparse", "--ignore-errors", "--pathspec-from-file=-", "--pathspec-file-nul",
            env=env, data=nul_joined(pathspecs), ok=(0, 1))
    errors = warnings(r.stderr)
    if r.returncode and not errors:
        raise GitError(f"git add: {os.fsdecode(r.stderr).strip()}")
    return errors


def list_untracked(root: str, env: dict) -> tuple[list[str], list[str], list[str]]:
    """The untracked files to save, what can't be, and the repositories among the untracked folders."""
    r = git(root, "ls-files", "-o", "--exclude-standard", "-z", env=env)
    sizes, nested, too_big, errors = [], [], [], warnings(r.stderr)
    for path in nul_separated(r.stdout):
        if path.endswith("/"):
            nested.append(path.rstrip("/"))
            continue
        full = os.path.join(root, path)
        try:
            info = os.lstat(full)
            # git update-index would give up on all the files at one it can't read.
            if not stat.S_ISLNK(info.st_mode) and not os.access(full, os.R_OK):
                raise PermissionError(errno.EACCES, os.strerror(errno.EACCES))
        except FileNotFoundError:
            continue
        except OSError as e:
            errors.append(f"{path}: {e.strerror}")
            continue
        if info.st_size > MAX_UNTRACKED_BYTES:
            too_big.append(f"{path} ({MAX_UNTRACKED_BYTES >> 20}MBを超える未追跡ファイル)")
        else:
            sizes.append((info.st_size, path))
    chosen, over, total = [], [], 0
    for count, (size, path) in enumerate(sorted(sizes), 1):
        total += size
        if total <= MAX_UNTRACKED_TOTAL_BYTES and count <= MAX_UNTRACKED_FILES:
            chosen.append(path)
        else:
            over.append(f"{path} (未追跡ファイルの合計{MAX_UNTRACKED_TOTAL_BYTES >> 20}MB・{MAX_UNTRACKED_FILES}件の枠に入らない)")
    return chosen, errors + too_big + over[::-1], nested


def stage_untracked(root: str, paths: list[str], env: dict) -> dict[str, list[str]]:
    """Bring the index in env, which holds untracked files only, to the paths; return [mode, blob] of each."""
    # --remove: a file may have gone since it was listed. --replace: a folder may have taken the place of a file.
    git(root, "update-index", "--add", "--remove", "--replace", "-z", "--stdin", env=env, data=nul_joined(paths))
    entries = (entry.split("\t", 1) for entry in nul_separated(git(root, "ls-files", "-s", "-z", env=env).stdout))
    found = {path: meta.split()[:2] for meta, path in entries}
    stale = found.keys() - set(paths)
    if stale:
        # Their objects don't go into the next store, so the index must not vouch for them.
        git(root, "update-index", "--force-remove", "-z", "--stdin", env=env, data=nul_joined(sorted(stale)))
    return {path: entry for path, entry in found.items() if path not in stale}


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
    # git compresses in one thread, which for thousands of files is most of the time a backup takes.
    parts = [missing[i::PACKERS] for i in range(PACKERS)] if len(missing) > 100 else [missing]

    def pack(part: list[str]) -> None:
        git(root, "pack-objects", "-q", "--window=0", "--compression=1", os.path.join(store, "pack", "pack"),
            env=env, data="\n".join(part).encode())

    if missing:
        with ThreadPoolExecutor(PACKERS) as pool:
            list(pool.map(pack, parts))


def unsaved_part(unsaved: list[str]) -> dict:
    """What a record says of the things that could not be saved."""
    return {"unsaved": unsaved[:MAX_RECORDED_UNSAVED], "unsaved_count": len(unsaved)}


class Backup:
    """The backup of one repository, in two steps, so that every repository's tracked files come before any untracked ones."""

    def __init__(self, root: str, command: str, on_repository_found: Callable[[str], None]):
        self.root, self.command = root, command
        self.on_repository_found = on_repository_found
        self.tracked_saved = False
        self.id = None
        self.scratch = None

    def save_tracked(self) -> None:
        """Save the changes to tracked files unless the last backup has them, and list what is untracked."""
        root = self.root
        r = git(root, "rev-parse", "--path-format=absolute", "--git-path", "index", "--git-path", "objects", "--git-common-dir",
                "HEAD^{tree}", ok=(0, 128))
        # Without a commit the last line is not a hash, and git fails after it has printed the others.
        index, objects, common, base = [*os.fsdecode(r.stdout).splitlines(), *[""] * 4][:4]
        if not common:
            raise GitError(f"git rev-parse: {os.fsdecode(r.stderr).strip()}")
        if r.returncode:
            base = EMPTY_TREE
        self.key = hashlib.sha1(os.fsencode(root)).hexdigest()[:12]
        self.last, self.last_folder = latest_record(self.key)
        os.makedirs(STATE_DIR, exist_ok=True)
        self.scratch = tempfile.TemporaryDirectory(prefix="tmp-", dir=STATE_DIR)
        scratch = self.scratch.name
        # The last backup's objects are looked up too, so that an unchanged big file is not compressed on every call.
        known = [objects] + ([os.path.join(self.last_folder, "objects")] if self.last_folder else [])
        self.env = env = {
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
        self.staged = changes(root, base, env)
        self.errors = stage_tracked(root, env, self.report_nested)
        self.files = changes(root, base, env)
        if not (self.in_last("files", self.files) and self.in_last("staged", self.staged)):
            self.write({"files": self.files, "staged": self.staged, **unsaved_part([UNTRACKED_PENDING, *self.errors])})
        self.tracked_saved = True
        self.untracked, self.not_chosen, nested = list_untracked(root, env)
        self.report_nested(nested)

    def save_untracked(self, full: bool) -> list[str]:
        """Complete the backup with the untracked files; return what could not be saved."""
        found, index = {}, os.path.join(self.scratch.name, UNTRACKED_INDEX)
        if self.untracked:
            if self.last_folder and os.path.exists(saved := os.path.join(self.last_folder, UNTRACKED_INDEX)):
                shutil.copy2(saved, index)
            found = stage_untracked(self.root, self.untracked, {**self.env, "GIT_INDEX_FILE": index})
        refused = [f"{path}: git が扱えない名前" for path in self.untracked
                   if path not in found and os.path.lexists(os.path.join(self.root, path))]
        # A file that was only taken out of the index is both deleted and untracked.
        files = {f[3]: f for f in self.files}
        files |= {path: ["M" if path in files else "A", *entry, path] for path, entry in found.items()}
        unsaved = self.errors + refused + self.not_chosen
        content = {"files": sorted(files.values(), key=lambda f: os.fsencode(f[3])), "staged": self.staged,
                   **unsaved_part(unsaved)}
        last = {"unsaved_count": len(self.last.get("unsaved", [])), **self.last}  # older records lack the count
        if any(content.values()) and content != {k: last.get(k) for k in content}:
            if found and full:
                raise GitError(f"今日の退避だけで保存先の上限{MAX_STATE_BYTES >> 30}GBを超えた")
            self.write(content, index if found else None)
        return unsaved

    def report_nested(self, paths: list[str]) -> None:
        for path in paths:
            if os.path.lexists(os.path.join(self.root, path, ".git")):
                self.on_repository_found(os.path.realpath(os.path.join(self.root, path)))

    def in_last(self, part: str, files: list[list[str]]) -> bool:
        """Whether the last backup has the files, maybe among others. A deleted one has no content to compare."""
        last = {f[3]: f for f in self.last.get(part, [])}
        return all(f[3] in last and (f[0] == "D" or f[1:] == last[f[3]][1:]) for f in files)

    def write(self, content: dict, untracked_index: str | None = None) -> None:
        """Write the record, in place of the one this backup wrote before, after the objects it needs."""
        if not self.id:
            now = time.time()
            self.id = f"{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}-{int(now * 1e6) % 10**6:06}-{self.key[:4]}"
        folder = os.path.join(STATE_DIR, self.id[:8], self.key)
        store = os.path.join(folder, "objects")
        os.makedirs(os.path.join(store, "pack"), exist_ok=True)
        blobs = {blob for status, _, blob, _ in content["files"] + content["staged"] if status != "D"}
        if blobs:
            store_blobs(self.root, blobs, store, self.env)
        if untracked_index:
            os.rename(untracked_index, os.path.join(folder, UNTRACKED_INDEX))
        written = os.path.join(self.scratch.name, "record")
        with open(written, "w") as f:
            json.dump({"id": self.id, "root": self.root, "command": self.command[:200], **content}, f)
        os.rename(written, os.path.join(folder, self.id + ".json"))


def back_up_all(cwd: str, command: str, full: bool) -> dict[str, str]:
    """Back up every repository concerned, and those inside them; return a line for each, empty if all was saved,
    and under "" one for the search for them, empty if it was finished. full: the store has no room for untracked files."""
    problems = {}

    def attempt(backup: Backup, step: Callable[[], list[str] | None]) -> bool:
        root = backup.root
        try:
            unsaved = step() or []
        except Exception as e:
            what = "未追跡ファイルの退避に失敗" if backup.tracked_saved else "退避に失敗"
            reason = f"{TIME_LIMIT:.0f}秒で終わらなかった" if isinstance(e, subprocess.TimeoutExpired) else str(e) or type(e).__name__
            # The scratch folder's random name would make every repeat of a problem look new.
            problems[root] = f"{root}: {what}: {re.sub(r'tmp-[^/]+', 'tmp', reason)}"
            return False
        problems[root] = ""
        if unsaved:
            more = f" ほか{len(unsaved) - MAX_LISTED}件" if len(unsaved) > MAX_LISTED else ""
            problems[root] = f"{root}: 一部を退避できなかった: {', '.join(unsaved[:MAX_LISTED])}{more}"
        return True

    def finish(backup: Backup, tracked_worked: bool) -> None:
        if tracked_worked:
            attempt(backup, lambda: backup.save_untracked(full))
        if backup.scratch:
            backup.scratch.cleanup()

    backups, started, lock = {}, [], threading.Lock()

    def start(root: str) -> None:
        with lock:
            if root not in backups:
                backups[root] = Backup(root, command, start)
                started.append(pool.submit(attempt, backups[root], backups[root].save_tracked))

    with ThreadPoolExecutor(8) as pool:
        roots, finished = repositories(cwd, command)
        problems[""] = "" if finished else (
            f"コマンドに書かれたパスの一部を退避できていない可能性がある: パス探しが{SEARCH_LIMIT}秒で終わらなかった")
        for root in roots:
            start(root)
        # The list grows meanwhile, but always before the repository that a new one is in is done.
        worked = [future.result() for future in started]
        list(pool.map(finish, backups.values(), worked))
    return problems


def stored_bytes(folder: str) -> int:
    total = 0
    for top, _, names in os.walk(folder):
        for name in names:
            with suppress(OSError):  # another hook may be deleting it
                total += os.lstat(os.path.join(top, name)).st_size
    return total


def prune() -> bool:
    """Delete the days that are too old or too many and what killed hooks left; return whether today alone is over the limit.
    Only before a backup: after it, a deleted day could be the one that holds what the backup found already saved."""
    for scratch in glob.glob(os.path.join(STATE_DIR, "tmp-*")):
        with suppress(OSError):
            if os.lstat(scratch).st_mtime < time.time() - ABANDONED_SECONDS:
                shutil.rmtree(scratch, ignore_errors=True)
    oldest, today = (time.strftime("%Y%m%d", time.localtime(time.time() - age * 86400)) for age in (RETENTION_DAYS, 0))
    sizes = {}
    for day in sorted(glob.glob(os.path.join(STATE_DIR, "[0-9]*"))):
        if os.path.basename(day) < oldest:
            shutil.rmtree(day, ignore_errors=True)
        else:
            sizes[day] = stored_bytes(day)
    total = sum(sizes.values())
    for day, size in sizes.items():
        if total > MAX_STATE_BYTES and os.path.basename(day) < today:
            shutil.rmtree(day, ignore_errors=True)
            total -= size
    return total > MAX_STATE_BYTES


def unseen(session: str, problems: dict[str, str]) -> list[str]:
    """The problems this session has not been shown since the last backup of that repository without them."""
    # Not in STATE_DIR, which may be what can't be written.
    folder = os.path.join(tempfile.gettempdir(), f"claude-code-backup-warnings-{os.getuid()}")
    new = []
    for root, problem in sorted(problems.items()):
        # With a lot of untracked files the number of those left out changes all the time.
        lasting = re.sub(r" ほか\d+件$", " ほか", problem)
        about, what = (hashlib.sha1(text.encode(errors="replace")).hexdigest() for text in (f"{session}\n{root}", lasting))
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
        full = prune()
        problems = back_up_all(data["cwd"], data["tool_input"]["command"], full)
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
