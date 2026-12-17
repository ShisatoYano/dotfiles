#!/usr/bin/env python3
"""List the backups backup-uncommitted.py made, and extract one into a folder.

    restore_uncommitted.py [--repo DIR] [--all]   the backups, newest first
    restore_uncommitted.py ID                     the files in one backup
    restore_uncommitted.py ID FOLDER              write them under FOLDER, which must be new or empty

FOLDER/worktree/ gets the files as they were in the working tree, and
FOLDER/staged/ the staged content that differed from them. Nothing is written
to the repository: compare and copy back by hand.

Exit status: 0 done, 1 something could not be extracted, 2 wrong arguments.
"""
import argparse
import glob
import json
import os
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import BinaryIO

STATE_DIR = os.path.expanduser("~/.local/state/claude-code/uncommitted-backups")
DEFAULT_LISTED = 20
CHUNK_BYTES = 1024 * 1024
STATUS = {"A": "追加", "M": "変更", "T": "種類の変更", "D": "削除"}


def records() -> list[dict]:
    """Every backup, newest first."""
    found = []
    for path in glob.glob(os.path.join(STATE_DIR, "*", "*", "*.json")):
        with open(path) as f:
            found.append({**json.load(f), "store": os.path.join(os.path.dirname(path), "objects")})
    return sorted(found, key=lambda r: r["id"], reverse=True)


def unsaved_count(record: dict) -> int:
    """How many things could not be saved. The record names only the first ones; older records name all and lack the count."""
    return record.get("unsaved_count", len(record["unsaved"]))


def print_list(found: list[dict], show_all: bool) -> None:
    shown = found if show_all else found[:DEFAULT_LISTED]
    for r in shown:
        counts = " ".join(f"{name}{n}" for status, name in STATUS.items() if (n := sum(f[0] == status for f in r["files"])))
        notes = [counts or "作業ツリーの変更なし"]
        notes += [f"ステージ済み{len(r['staged'])}"] if r["staged"] else []
        notes += [f"退避できなかったもの{unsaved_count(r)}"] if r["unsaved"] else []
        print(f"{r['id']}  {r['root']}  ({', '.join(notes)})\n    直後のコマンド: {' '.join(r['command'].split())[:100]}")
    if len(found) > len(shown):
        print(f"ほか{len(found) - len(shown)}件(--all で全部)")
    if not found:
        print("退避はありません")


def staged_apart(record: dict) -> list[list[str]]:
    """Staged files whose content is not the one in the working tree."""
    worktree = {path: (mode, blob) for _, mode, blob, path in record["files"]}
    return [f for f in record["staged"] if worktree.get(f[3]) != (f[1], f[2])]


def read_up_to(stream: BinaryIO, size: int) -> bytes:
    """Like stream.read(size), but takes no more memory than the bytes that come before the stream ends, since a
    damaged size can exceed the memory."""
    chunks = []
    while size > 0 and (chunk := stream.read(min(size, CHUNK_BYTES))):
        chunks.append(chunk)
        size -= len(chunk)
    return b"".join(chunks)


@contextmanager
def blob_reader(store: str) -> Iterator[Callable[[str], bytes]]:
    """A function that reads a blob of the store, through one git process for all of them."""
    batch = None

    def read(blob: str) -> bytes:
        nonlocal batch
        if not batch:
            # Over core.bigFileThreshold git streams a blob, and then loops forever when its size is damaged.
            batch = subprocess.Popen(["git", "-c", "core.bigFileThreshold=1000g", "cat-file", "--batch"],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                     env={**env, "GIT_OBJECT_DIRECTORY": store})
        batch.stdin.write(f"{blob}\n".encode())
        batch.stdin.flush()
        header = batch.stdout.readline().split()
        if len(header) == 3:
            data = read_up_to(batch.stdout, int(header[2]))
            if batch.stdout.read(1):
                return data
        if header[1:] != [b"missing"]:  # git ends at a damaged blob; the next one gets a new process
            batch.communicate()
            batch = None
        raise OSError(f"退避のデータが無いか壊れている: {blob}")

    # cat-file needs some repository; the original may be gone.
    with tempfile.TemporaryDirectory() as bare:
        env = {**os.environ, "GIT_DIR": bare}
        subprocess.run(["git", "init", "-q", "--bare"], check=True, env=env)
        try:
            yield read
        finally:
            if batch:
                batch.communicate()


def content(path: str) -> bytes | None:
    if os.path.islink(path):
        return os.fsencode(os.readlink(path))
    if not os.path.isfile(path):
        return None
    with open(path, "rb") as f:
        return f.read()


def write(target: str, mode: str, data: bytes) -> None:
    os.makedirs(os.path.dirname(target), exist_ok=True)
    if mode == "120000":
        os.symlink(data, os.fsencode(target))
        return
    with open(target, "xb") as f:
        f.write(data)
    os.chmod(target, 0o755 if mode == "100755" else 0o644)


def show(record: dict, folder: str | None) -> int:
    """Print each file of the backup and how it compares with the repository now; write it when folder is given."""
    failed = 0
    print(f"{record['id']}  {record['root']}")
    with blob_reader(record["store"]) as read_blob:
        for part, files in (("worktree", record["files"]), ("staged", staged_apart(record))):
            for status, mode, blob, path in files:
                line = f"  {part}/{path}  {STATUS.get(status, status)}"
                if status == "D":
                    print(f"{line}: 退避した時点で削除されていたので、取り出すものは無い(元の中身はコミットにある)")
                    continue
                try:
                    data = read_blob(blob)
                    if folder:
                        write(os.path.join(folder, part, path), mode, data)
                except OSError as e:
                    print(f"{line}: 取り出せなかった: {e}")
                    failed = 1
                    continue
                now = content(os.path.join(record["root"], path))
                print(f"{line}、今のリポジトリ: {'無い' if now is None else '同じ中身' if now == data else '違う中身'}")
    for reason in record["unsaved"]:
        print(f"  退避できなかった: {reason}")
    if (more := unsaved_count(record) - len(record["unsaved"])) > 0:
        print(f"  退避できなかった: ほか{more}件(名前は記録に無い)")
    if folder:
        print(f"取り出した先: {folder}(リポジトリには書き戻していない)")
    return failed


def main() -> int:
    # A file name need not be valid UTF-8.
    sys.stdout.reconfigure(errors="surrogateescape")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("id", nargs="?")
    parser.add_argument("folder", nargs="?")
    parser.add_argument("--repo", help="list only the backups of this repository")
    parser.add_argument("--all", action="store_true", help=f"list all, not only the newest {DEFAULT_LISTED}")
    args = parser.parse_args()
    found = records()
    if not args.id:
        root = args.repo and os.path.realpath(args.repo)
        print_list([r for r in found if not root or r["root"] == root], args.all)
        return 0
    record = next((r for r in found if r["id"] == args.id), None)
    if not record:
        parser.error(f"退避 {args.id} はありません")
    folder = args.folder and os.path.abspath(args.folder)
    if folder and os.path.lexists(folder) and not (os.path.isdir(folder) and not os.listdir(folder)):
        parser.error(f"{folder} は空のフォルダではありません。既存のファイルを上書きしないよう、新しいフォルダを指定してください")
    return show(record, folder)


if __name__ == "__main__":
    sys.exit(main())
