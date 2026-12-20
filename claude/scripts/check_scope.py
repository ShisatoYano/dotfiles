#!/usr/bin/env python3
"""Check a branch's changes against the scope of a work order.

Lists (a) files changed in <base>...<head> outside the scope globs,
(b) uncommitted or untracked files outside the scope (only when --head is
HEAD, since the working tree says nothing about another ref), and
(c) test changes worth a look in the same diff: removed test definitions,
added skips, changed expectations, and every existing test file in the
scope that lost lines. (c) is a language-agnostic heuristic that lists
candidates to check, not a verdict. It misses tests disabled by added lines
alone, such as Rust's #[ignore] or an early return.
(d) lists added lines that look like debugging leftovers (breakpoints,
console.log, std::cout, dbg!, TODO/FIXME/XXX). Also candidates, not a
verdict: plain print() is left out because scripts print on purpose.
(e) lists the sentences of lines removed from Markdown files (*.md,
*.markdown) that no Markdown line the same diff adds contains, unless
--removals lists the line. Also candidates, not a verdict: a sentence kept
inside a reworded one is not listed. A line is split after 。！？ and loses
its list or heading marker first, runs of whitespace count as one space (the
added lines are joined, so a rewrapped paragraph matches), an ASCII letter or
digit at either end of a sentence must not touch another in the added text,
and fence lines and pieces with no letter or digit (`_` is neither) are left
out. Line numbers are the base's.

Exits 1 when (a) is not empty, 2 when git fails, the --removals file cannot
be read or there is nothing to check (no commit in <base>..<head> and, when
--head is HEAD, no uncommitted change), 0 otherwise.

    check_scope.py --base origin/main [--head HEAD] [--repo .] [--removals FILE] 'claude/hooks/**' 'docs/*.md'

FILE lists the agreed removals, one per line, by the base's path and lines:
docs/a.md (the whole file), docs/a.md:12 or docs/a.md:12-20.

Globs match repository-relative paths: `*` and `?` stay within one path
segment, `**` spans any number of segments. A leading ./ is dropped, . covers
everything, and a path without glob characters (with or without a trailing /)
covers itself and everything under it.
"""
import argparse
import re
import subprocess
import sys

TEST_PATH = re.compile(
    r"(^|/)(tests?|__tests__|spec)/"
    r"|(^|/)test_[^/]*$"
    r"|_tests?\.[^/]+$"
    r"|(^|/)tests\.py$"
    r"|_unittest\.(cc|cpp)$"
    r"|\.(test|spec)\.[^/]+$"
    r"|(^|/)[^/]*Tests?\.[^/]+$"
)
TEST_DEFINITION = re.compile(
    r"^\s*(async\s+)?def\s+test"
    r"|\b(it|test|describe)\s*\("
    r"|\b(TYPED_)?TEST(_F|_P)?\s*\("
    r"|@Test\b"
    r"|\bfunc\s+Test"
)
# Only the markers that disable a test: a bare "skip" also hits names, comments and strings.
SKIP = re.compile(
    r"@(?:unittest\.)?skip(?:If|Unless)?\b"
    r"|@(?:unittest\.)?expectedFailure\b"
    r"|@pytest\.mark\.(?:skip|skipif|xfail)\b"
    r"|\bpytest\.(?:skip|xfail)\s*\("
    r"|\.skipTest\s*\("
    r"|\b(?:it|describe|test)\.skip(?:\.each)?\s*\("
    r"|\bthis\.skip\s*\("
    r"|\braise\s+(?:unittest\.)?SkipTest\b"
    r"|\bpytestmark\s*=.*\bskip"
    r"|@mark\.(?:skip|skipif|xfail)\b"
    r"|\b(?:xit|xdescribe|xtest)\s*\("
    r"|\bGTEST_SKIP\b|\bDISABLED_|@Disabled\b|@Ignore\b"
    r"|\bt\.Skip(?:Now|f)?\s*\("
)
EXPECTATION = re.compile(r"\bassert|\bexpect|\bEXPECT_|\bASSERT_|\bshould\b|\bverify\s*\(", re.IGNORECASE)
# Plain print/printf are left out: scripts and CLIs print on purpose, so they would bury the rest.
DEBUG_TRACE = re.compile(
    r"\bbreakpoint\s*\(\s*\)"
    r"|\b(?:i?pdb|pudb)\.set_trace\s*\("
    r"|^\s*import\s+(?:i?pdb|pudb)\b"
    r"|^\s*debugger\s*;?\s*$"
    r"|\bconsole\.(?:log|debug|trace)\s*\("
    r"|\bstd::(?:cout|cerr)\b"
    r"|\bdbg!\s*\("
    r"|\b(?:TODO|FIXME|XXX)\b"
)
SENTENCE_END = re.compile(r"(?<=[。！？])")
MARKER = re.compile(r"^\s*(?:[-*+>]|\d+[.)]|#+)\s+")
FENCE = re.compile(r"^\s*(?:```|~~~)")
HUNK = re.compile(r"^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@")


class GitError(Exception):
    pass


def git(repo: str, *args: str) -> str:
    r = subprocess.run(["git", "-c", "core.quotePath=false", "-C", repo, *args], capture_output=True, text=True, errors="replace")
    if r.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout


def glob_to_regex(pattern: str) -> re.Pattern:
    out = []
    i = 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif pattern[i] == "*":
            out.append("[^/]*")
            i += 1
        elif pattern[i] == "?":
            out.append("[^/]")
            i += 1
        else:
            out.append(re.escape(pattern[i]))
            i += 1
    return re.compile("".join(out) + r"\Z", re.DOTALL)


def scope_regex(pattern: str) -> re.Pattern:
    while pattern.startswith("./"):
        pattern = pattern[2:]
    if pattern in ("", "."):
        return re.compile(".*", re.DOTALL)
    # Only * and ? are glob characters here: glob_to_regex reads [ as itself (app/[slug]).
    if not any(c in pattern for c in "*?"):
        # Not checked against the working tree: a deleted directory, a submodule or a dir only on --head still counts.
        return re.compile(re.escape(pattern.rstrip("/")) + r"(?:/.*)?\Z", re.DOTALL)
    return glob_to_regex(pattern + "**" if pattern.endswith("/") else pattern)


def outside(paths: list[str], scope: list[re.Pattern]) -> list[str]:
    return [p for p in paths if not any(r.match(p) for r in scope)]


def committed_changes(repo: str, base: str, head: str) -> list[str]:
    return git(repo, "diff", "--no-renames", "--name-only", "-z", f"{base}...{head}").split("\0")[:-1]


def working_tree_changes(repo: str) -> list[str]:
    entries = git(repo, "status", "--porcelain", "-z", "--no-renames", "--untracked-files=all").split("\0")[:-1]
    return [entry[3:] for entry in entries]


def test_change_candidates(path: str, diff: str) -> list[str]:
    """Scan a -U0 diff of one test file for removed tests, added skips and changed expectations."""
    found = []
    removed, added = [], []

    def flush():
        added_text = {text.strip() for _, text in added}
        for line, text in removed:
            if text.strip() in added_text:
                continue  # moved, not changed
            if TEST_DEFINITION.search(text):
                found.append(f"{path}:{line} removed test definition: {text.strip()}")
            elif EXPECTATION.search(text):
                found.append(f"{path}:{line} changed expectation (old line): {text.strip()}")
        removed_text = {text.strip() for _, text in removed}
        for line, text in added:
            if SKIP.search(text) and text.strip() not in removed_text:
                found.append(f"{path}:{line} added skip: {text.strip()}")
        removed.clear()
        added.clear()

    old = new = 0
    in_hunk = False
    for line in diff.splitlines():
        if m := HUNK.match(line):
            flush()
            in_hunk = True
            old, new = int(m.group(1)), int(m.group(2))
        elif not in_hunk:
            continue  # file header; the path comes from the caller, not from its quoted form here
        elif line.startswith("-"):
            removed.append((old, line[1:]))
            old += 1
        elif line.startswith("+"):
            added.append((new, line[1:]))
            new += 1
    flush()
    return found


def added_lines(diff: str):
    """(line number, text) of each line a -U0 diff adds."""
    new = 0
    in_hunk = False
    for line in diff.splitlines():
        if m := HUNK.match(line):
            in_hunk = True
            new = int(m.group(2))
        elif in_hunk and line.startswith("+"):
            yield new, line[1:]
            new += 1


def removed_texts(diff: str) -> set[str]:
    """Stripped text of every line a -U0 diff of many files removes."""
    found = set()
    in_hunk = False
    for line in diff.splitlines():
        if line.startswith("diff --git "):
            in_hunk = False
        elif HUNK.match(line):
            in_hunk = True
        elif in_hunk and line.startswith("-"):
            found.add(line[1:].strip())
    return found


def removed_lines(diff: str):
    old = 0
    in_hunk = False
    for line in diff.splitlines():
        if m := HUNK.match(line):
            in_hunk = True
            old = int(m.group(1))
        elif in_hunk and line.startswith("-"):
            yield old, line[1:]
            old += 1


def read_removals(path: str) -> dict[str, set[int] | None]:
    """The agreed removals by path: a set of base line numbers, or None for the whole file."""
    agreed: dict[str, set[int] | None] = {}
    with open(path, encoding="utf-8") as f:
        for entry in filter(None, (line.strip() for line in f)):
            m = re.fullmatch(r"(.+):(\d+)(?:-(\d+))?", entry)
            if not m:
                agreed[entry] = None
            elif agreed.get(m[1], set()) is not None:
                agreed.setdefault(m[1], set()).update(range(int(m[2]), int(m[3] or m[2]) + 1))
    return agreed


def kept(sentence: str, added: str) -> bool:
    pattern = re.escape(sentence)
    if re.match(r"[A-Za-z0-9]", sentence):
        pattern = r"(?<![A-Za-z0-9])" + pattern
    if re.search(r"[A-Za-z0-9]\Z", sentence):
        pattern += r"(?![A-Za-z0-9])"
    return re.search(pattern, added) is not None


def lost_markdown_lines(path: str, lines, added: str, agreed: dict) -> list[str]:
    found = []
    for n, text in lines:
        if path in agreed and (agreed[path] is None or n in agreed[path]) or FENCE.match(text):
            continue
        for sentence in SENTENCE_END.split(MARKER.sub("", text)):
            sentence = " ".join(sentence.split())
            if re.search(r"[^\W_]", sentence) and not kept(sentence, added):
                found.append(f"{path}:{n} {sentence}")
    return found


def debug_trace_candidates(path: str, lines, removed: set[str]) -> list[str]:
    # A line the branch removed elsewhere was moved or reindented, so it is the base's, not this branch's.
    return [f"{path}:{n} {text.strip()}" for n, text in lines if DEBUG_TRACE.search(text) and text.strip() not in removed]


def literal(path: str) -> str:
    """A root-relative path as a pathspec, matched as is: git reads one relative to -C's dir and as a glob."""
    return f":(top,literal){path}"


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Check a branch's changes against the scope of a work order.")
    parser.add_argument("--base", required=True, help="ref the branch started from")
    parser.add_argument("--head", default="HEAD", help="ref to check (default: HEAD)")
    parser.add_argument("--repo", default=".", help="path to the repository (default: .)")
    parser.add_argument("--removals", metavar="FILE", help="agreed removals, one path[:N[-M]] per line")
    parser.add_argument("globs", nargs="+", metavar="GLOB", help="files the work order allows")
    args = parser.parse_args(argv)

    try:
        agreed = read_removals(args.removals) if args.removals else {}
    except OSError as e:
        print(f"--removals: {e}", file=sys.stderr)
        return 2
    try:
        changed = committed_changes(args.repo, args.base, args.head)
        on_head = args.head == "HEAD"
        uncommitted = working_tree_changes(args.repo) if on_head else []
        if not uncommitted and not git(args.repo, "rev-list", "--max-count=1", f"{args.base}..{args.head}"):
            no_uncommitted = ", and no uncommitted change was found" if on_head else ""
            print(f"nothing to check: {args.head} has no commit that {args.base} lacks{no_uncommitted}; "
                  "is --head the branch to check?", file=sys.stderr)
            return 2
        # With --head HEAD the diff runs to the working tree, so uncommitted test edits count too.
        merge_base = git(args.repo, "merge-base", args.base, args.head).strip()
        diff_args = ["diff", "--no-renames", "--no-color", "--no-ext-diff", merge_base]
        if not on_head:
            diff_args.append(args.head)
        # (c) is about existing tests, so files the branch adds (committed, staged or untracked) are left out.
        added = set(git(args.repo, *diff_args, "--name-only", "-z", "--diff-filter=A").split("\0")[:-1])
        # --full-name and :/ so the paths match status --porcelain's when run from a subdirectory.
        untracked = set(git(args.repo, "ls-files", "-z", "--others", "--exclude-standard", "--full-name", ":/").split("\0")[:-1]) if on_head else set()
        added |= untracked
        scope = [scope_regex(g) for g in args.globs]
        test_files = sorted(p for p in set(changed) | set(uncommitted) if TEST_PATH.search(p) and p not in added)
        candidates = []
        for path in test_files:
            candidates += test_change_candidates(path, git(args.repo, *diff_args, "-U0", "--", literal(path)))
            # Multi-line expectations slip past the patterns, so every shrunk test file in scope gets read.
            numstat = git(args.repo, *diff_args, "--numstat", "-z", "--", literal(path)).split("\t")
            deleted = int(numstat[1]) if len(numstat) > 1 and numstat[1].isdigit() else 0
            if deleted and not outside([path], scope):
                candidates.append(f"modified existing test file: {path} (-{deleted} lines)")
        traces, diffs, added_markdown = [], {}, []
        top = git(args.repo, "rev-parse", "--show-toplevel").strip()
        removed = removed_texts(git(args.repo, *diff_args, "-U0"))
        for path in sorted(set(changed) | set(uncommitted)):
            markdown = path.lower().endswith((".md", ".markdown"))
            if path in untracked:
                try:
                    with open(f"{top}/{path}", encoding="utf-8", errors="replace") as f:
                        text = f.read()
                except OSError:
                    continue  # a directory (submodule) or vanished file has no lines to scan
                traces += debug_trace_candidates(path, enumerate(text.splitlines(), 1), removed)
                added_markdown += [text] if markdown else []
            else:
                diff = git(args.repo, *diff_args, "-U0", "--", literal(path))
                traces += debug_trace_candidates(path, added_lines(diff), removed)
                if markdown:
                    diffs[path] = diff
                    added_markdown += (text for _, text in added_lines(diff))
        added_text = " ".join(" ".join(added_markdown).split())
        lost = []
        for path, diff in diffs.items():
            lost += lost_markdown_lines(path, removed_lines(diff), added_text, agreed)
    except GitError as e:
        print(e, file=sys.stderr)
        return 2

    out_committed = outside(changed, scope)
    print(f"(a) committed changes outside the scope ({len(out_committed)}):")
    print("".join(f"  {p}\n" for p in out_committed), end="")
    if on_head:
        out_uncommitted = outside(uncommitted, scope)
        print(f"(b) uncommitted or untracked changes outside the scope ({len(out_uncommitted)}):")
        print("".join(f"  {p}\n" for p in out_uncommitted), end="")
    else:
        print(f"(b) skipped: --head is {args.head}, not HEAD, so the working tree is not checked")
    print(f"(c) test changes to check ({len(candidates)}):")
    print("".join(f"  {c}\n" for c in candidates), end="")
    print(f"(d) added lines that look like debugging leftovers ({len(traces)}):")
    print("".join(f"  {t}\n" for t in traces), end="")
    print(f"(e) removed Markdown sentences in no added Markdown line, on lines not in --removals ({len(lost)}):")
    print("".join(f"  {t}\n" for t in lost), end="")
    return 1 if out_committed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
