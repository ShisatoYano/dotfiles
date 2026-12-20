#!/usr/bin/env python3
"""Count the size of the documents and code at a git ref.

    count_size.py [--repo DIR] [--path claude ...] REF [HEAD]

With REF alone, prints a row per file tracked under the paths (repository
relative, default `claude`) at REF: kind, chars, lines, rules, path. Then one
total per kind, `doc` (.md), `code` (.py, .sh) and `other`: the documents'
measure is chars and rules, the code's is lines. Files are listed with `git -c core.quotepath=off ls-tree
-r -z --full-tree`, so a name such as tasks/検証.md is counted as it is, and
the result does not depend on the directory the script runs from.

- chars: len() of the text decoded as UTF-8 (the measure of the SKILL.md
  size limit)
- lines: the number of lines, a last line without a newline included
- rules: in a .md file, the list items (a line starting with `-`, `*`, `+` or
  `1.` and a space, at any indent) outside fenced code blocks and the
  frontmatter, since the skills write steps and rules as list items. Table
  rows and prose paragraphs are not counted

With REF and HEAD, the rows and totals are those of HEAD, followed by the
change from REF: chars and rules as differences, and the added and deleted
lines from `git diff --numstat --no-renames REF HEAD`.
"""
import argparse
import re
import subprocess
import sys
from collections import Counter, defaultdict

LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+\.)\s")
FENCE = re.compile(r"^\s*(```|~~~)")
CODE_SUFFIXES = (".py", ".sh")


def git(root: str, *args: str, data: bytes | None = None) -> bytes:
    r = subprocess.run(["git", "-c", "core.quotepath=off", "-C", root, *args], input=data, capture_output=True)
    if r.returncode:
        sys.exit(f"git {' '.join(args)}: {r.stderr.decode(errors='replace').strip()}")
    return r.stdout


def kind(path: str) -> str:
    return "doc" if path.endswith(".md") else "code" if path.endswith(CODE_SUFFIXES) else "other"


def count_rules(text: str) -> int:
    rules, fenced = 0, False
    lines = text.splitlines()
    if lines and lines[0] == "---":
        end = next((i for i, line in enumerate(lines[1:], 1) if line == "---"), 0)
        lines = lines[end + 1:]
    for line in lines:
        if FENCE.match(line):
            fenced = not fenced
        elif not fenced and LIST_ITEM.match(line):
            rules += 1
    return rules


def measure(root: str, ref: str, paths: list[str]) -> dict[str, dict]:
    """{path: {kind, chars, lines, rules}} for the blobs under paths at ref."""
    listing = git(root, "ls-tree", "-r", "-z", "--full-tree", ref, "--", *paths).decode().split("\0")
    blobs = [(entry.split("\t", 1)[1], entry.split()[2]) for entry in listing if entry and entry.split()[1] == "blob"]
    if not blobs:
        return {}
    out = git(root, "cat-file", "--batch", data="".join(f"{oid}\n" for _, oid in blobs).encode())
    sizes, pos = {}, 0
    for path, _ in blobs:
        header_end = out.index(b"\n", pos)
        size = int(out[pos:header_end].split()[2])
        text = out[header_end + 1:header_end + 1 + size].decode(errors="replace")
        pos = header_end + 1 + size + 1
        sizes[path] = {"kind": kind(path), "chars": len(text), "lines": len(text.splitlines()),
                       "rules": count_rules(text) if kind(path) == "doc" else 0}
    return sizes


def numstat(root: str, base: str, head: str, paths: list[str]) -> dict[str, tuple[int, int]]:
    out = git(root, "diff", "--numstat", "--no-renames", "-z", base, head, "--", *paths).decode()
    stats = {}
    for entry in filter(None, out.split("\0")):
        added, deleted, path = entry.split("\t", 2)
        stats[path] = (int(added) if added != "-" else 0, int(deleted) if deleted != "-" else 0)
    return stats


def report_refs(root: str, refs: list[str], paths: list[str]) -> None:
    head = measure(root, refs[-1], paths)
    base = measure(root, refs[0], paths) if len(refs) == 2 else None
    stats = numstat(root, refs[0], refs[1], paths) if base is not None else {}
    columns = ["kind", "chars", "lines", "rules"] + (["Δchars", "Δrules", "added", "deleted"] if base is not None else [])
    print("\t".join(columns + ["path"]))
    totals = defaultdict(Counter)
    for path in sorted(set(head) | set(base or {})):
        now = head.get(path) or {"kind": kind(path), "chars": 0, "lines": 0, "rules": 0}
        row = {**now}
        if base is not None:
            before = base.get(path, {"chars": 0, "rules": 0})
            row["Δchars"], row["Δrules"] = now["chars"] - before["chars"], now["rules"] - before["rules"]
            row["added"], row["deleted"] = stats.get(path, (0, 0))
        totals[row["kind"]].update({k: v for k, v in row.items() if k != "kind"}, files=int(path in head))
        print("\t".join(str(row[c]) for c in columns) + f"\t{path}")
    for k in ("doc", "code", "other"):
        t = totals[k]
        fields = [f"files={t['files']:,}"] + [f"{c}={t[c]:,}" for c in columns[1:]]
        print(f"total {k}: " + " ".join(fields))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("refs", nargs="*", metavar="REF")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--path", action="append", dest="paths")
    args = parser.parse_args()
    if len(args.refs) not in (1, 2):
        parser.error("give REF, or REF and HEAD")
    root = git(args.repo, "rev-parse", "--show-toplevel").decode().strip()
    report_refs(root, args.refs, args.paths or ["claude"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
