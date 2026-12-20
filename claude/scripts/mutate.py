#!/usr/bin/env python3
"""Run mutation tests on throwaway clones and list the mutations no test caught.

Each mutation is applied alone to a fresh clone of the repository's HEAD
commit (uncommitted changes are not in it) under --tmp, and its test command
runs there with the shell, from the top of the clone. A mutation survives when
the command exits 0. Before that, each test command runs once on an unmutated
clone, since a test that already fails would count every mutation as caught.
The repository itself is only read: its working tree, index and HEAD stay as
they are.

Exits 1 when a mutation survives, 2 when the list cannot be read, a baseline
test fails, a file is missing or its `before` text is not in it exactly once,
or git fails, 0 when every mutation is caught. A test still running after
TIMEOUT seconds is killed with its child processes and counts as failing.

    mutate.py [--repo .] [--tmp DIR] MUTATIONS.json

MUTATIONS.json is a list of objects with these keys, `file` relative to the
top of the repository:

    [{"file": "src/x.py", "before": "a < b", "after": "a <= b",
      "test": "python3 -m pytest -q"}]
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import tempfile

KEYS = ("file", "before", "after", "test")
TIMEOUT = 600


class MutationError(Exception):
    pass


def git(repo: str, *args: str) -> str:
    r = subprocess.run(["git", "-C", repo, *args], capture_output=True, text=True)
    if r.returncode != 0:
        raise MutationError(f"git {' '.join(args)}: {r.stderr.strip()}")
    return r.stdout.strip()


def clone(top: str, commit: str, tmp: str | None) -> tempfile.TemporaryDirectory:
    work = tempfile.TemporaryDirectory(prefix="mutate-", dir=tmp)
    git(work.name, "clone", "-q", "--no-checkout", top, "repo")
    git(os.path.join(work.name, "repo"), "checkout", "-q", "--detach", commit)
    return work


def passes(test: str, cwd: str) -> bool:
    # Its own session, so a timeout kills what the shell started too; DEVNULL, so no pipe outlives it.
    p = subprocess.Popen(test, shell=True, cwd=cwd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        return p.wait(timeout=TIMEOUT) == 0
    except subprocess.TimeoutExpired:
        os.killpg(p.pid, signal.SIGKILL)
        p.wait()
        return False


def apply(root: str, mutation: dict) -> None:
    path = os.path.join(root, mutation["file"])
    with open(path, encoding="utf-8", newline="") as f:
        text = f.read()
    count = text.count(mutation["before"])
    if count != 1:
        raise MutationError(f"{mutation['file']}: `before` found {count} times, not once: {mutation['before']!r}")
    with open(path, "w", encoding="utf-8", newline="") as f:
        f.write(text.replace(mutation["before"], mutation["after"]))


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description="Run mutation tests on throwaway clones.")
    parser.add_argument("--repo", default=".", help="path to the repository (default: .)")
    parser.add_argument("--tmp", help="directory for the clones (default: the system's)")
    parser.add_argument("mutations", metavar="MUTATIONS.json", help="list of {file, before, after, test}")
    args = parser.parse_args(argv)

    survived = []
    try:
        with open(args.mutations, encoding="utf-8") as f:
            mutations = json.load(f)
        if not isinstance(mutations, list) or not all(isinstance(m, dict) and set(KEYS) <= set(m) for m in mutations):
            raise MutationError(f"{args.mutations}: expected a list of objects with keys {', '.join(KEYS)}")
        top = git(args.repo, "rev-parse", "--show-toplevel")
        commit = git(args.repo, "rev-parse", "HEAD")
        for test in dict.fromkeys(m["test"] for m in mutations):
            with clone(top, commit, args.tmp) as work:
                if not passes(test, os.path.join(work, "repo")):
                    raise MutationError(f"baseline: the test fails without any mutation: {test}")
        for i, m in enumerate(mutations, 1):
            with clone(top, commit, args.tmp) as work:
                apply(os.path.join(work, "repo"), m)
                caught = not passes(m["test"], os.path.join(work, "repo"))
            print(f"{i}. {'caught' if caught else 'SURVIVED'}: {m['file']}: {m['before']!r} -> {m['after']!r}")
            if not caught:
                survived.append(f"{i}. {m['file']}: {m['before']!r} -> {m['after']!r} ({m['test']})")
    except (OSError, ValueError, MutationError) as e:
        print(e, file=sys.stderr)
        return 2

    print(f"survived ({len(survived)}):")
    print("".join(f"  {s}\n" for s in survived), end="")
    return 1 if survived else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
