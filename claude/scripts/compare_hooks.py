#!/usr/bin/env python3
"""Run the same Bash commands through the PreToolUse hooks of two git refs and
list where the verdict changes, so a hook change can be checked for what it
lets through that BASE stopped, on the paths decided by the command and the
cwd alone.

    compare_hooks.py [--repo DIR] [--cases FILE] [--jobs N] BASE HEAD

The hooks are the PreToolUse entries whose matcher matches Bash in each ref's
claude/settings.json, run from that ref's claude/hooks (taken with git
archive, so the working tree is not used). A hook missing from one ref counts
as pass there. A hook whose command, file and helper modules (the .py files
in claude/hooks without a dash in the name) are the same in both refs gives
the same verdicts in both, so it is not run.

The commands are gathered from both refs' claude/tests/hooks/test_*.py: every
string literal whose first word is a shell builtin or a program on PATH (so
the test tables' commands, not their descriptions), plus the lines of --cases
(`\\n` in a line is a newline, a line starting with # is skipped). Each one is
also run after `cd sub && ` and `env `, the cd and wrapper forms that hooks
have judged differently before. Every command runs with the cwd in a throwaway
repository (one commit, a folder sub/) and a fresh HOME per command and ref,
so state a hook keeps does not carry over.

Limits: every run has an empty HOME and the session_id "compare", so a path
decided by session records or by what is in HOME is not reached. Such a
change shows no difference here, for example ask-pr-evidence.py's allow for a
branch the session made (and its exclusion of -R/--web), and block-git-push.py's
check of the repository against ~/dotfiles. Those paths need the hook's unit
tests in claude/tests/hooks, and the last line of the output says so.

A verdict is block (exit 2), the permissionDecision on stdout (allow, ask,
deny), message (other output), pass (no output) or `exit N`. Strictness is
allow < pass = exit N < message < ask < deny = block. Prints one line per
command and hook whose verdict differs, as LOOSER, STRICTER or CHANGED (same
strictness), then the counts and a line on the limits above. Exits 1 when
something is LOOSER, 2 when git fails, 0 otherwise. The result does not
depend on the directory it runs from.
"""
import argparse
import ast
import glob
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from concurrent.futures import ThreadPoolExecutor

RANK = {"allow": -1, "pass": 0, "message": 1, "ask": 2, "deny": 3, "block": 3}
BUILTINS = {"cd", "command", "eval", "exec", "export", "source", ".", "for", "if", "while", "{", "(", "!"}
VARIANTS = ("{}", "cd sub && {}", "env {}")
LIMITS = ("not reached: paths decided by session records or by what is in HOME (empty here); "
          "check them with the hooks' unit tests in claude/tests/hooks")


def git(root: str, *args: str) -> bytes:
    r = subprocess.run(["git", "-c", "core.quotepath=off", "-C", root, *args], capture_output=True)
    if r.returncode:
        print(f"git {' '.join(args)}: {r.stderr.decode(errors='replace').strip()}", file=sys.stderr)
        sys.exit(2)
    return r.stdout


def extract(root: str, ref: str, dest: str) -> None:
    paths = [p for p in ("claude/hooks", "claude/settings.json", "claude/tests/hooks")
             if git(root, "ls-tree", "--full-tree", ref, "--", p)]
    with tarfile.open(fileobj=io.BytesIO(git(root, "archive", ref, "--", *paths))) as tar:
        tar.extractall(dest, filter="data")


def bash_hooks(tree: str) -> list[str]:
    try:
        with open(os.path.join(tree, "claude", "settings.json"), encoding="utf-8") as f:
            entries = json.load(f).get("hooks", {}).get("PreToolUse", [])
    except FileNotFoundError:
        return []
    return [h["command"] for e in entries if re.fullmatch(e.get("matcher") or ".*", "Bash")
            for h in e.get("hooks", []) if h.get("type", "command") == "command"]


def test_commands(tree: str) -> set[str]:
    found = set()
    for path in glob.glob(os.path.join(tree, "claude", "tests", "hooks", "test_*.py")):
        with open(path, encoding="utf-8") as f:
            module = ast.parse(f.read())
        for node in ast.walk(module):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.strip():
                first = re.split(r"[\s;&|]", node.value.strip(), maxsplit=1)[0]
                if first in BUILTINS or (re.fullmatch(r"[\w.+-]+", first) and shutil.which(first)):
                    found.add(node.value)
    return found


def fingerprint(tree: str, hook: str) -> tuple:
    folder = os.path.join(tree, "claude", "hooks")
    files = [w.replace("~/dotfiles/", tree + "/") for w in shlex.split(hook) if w.startswith("~/dotfiles/")]
    files += sorted(glob.glob(os.path.join(folder, "*.py")))
    contents = []
    for path in files:
        if os.path.isfile(path) and (path in files[:1] or "-" not in os.path.basename(path)):
            with open(path, "rb") as f:
                contents.append((os.path.relpath(path, tree), f.read()))
    return hook, tuple(contents)


def verdict(tree: str, hook: str, command: str, cwd: str, home: str) -> str:
    argv = shlex.split(hook.replace("~/dotfiles/", tree + "/"))
    argv[0] = sys.executable if argv[0].startswith("python") else argv[0]
    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": command},
               "cwd": cwd, "session_id": "compare", "tool_use_id": "1"}
    try:
        r = subprocess.run(argv, input=json.dumps(payload), capture_output=True, text=True, cwd=cwd, timeout=60,
                           env={**os.environ, "HOME": home, "PYTHONDONTWRITEBYTECODE": "1"})
    except subprocess.TimeoutExpired:
        return "exit timeout"
    if r.returncode == 2:
        return "block"
    if r.returncode:
        return f"exit {r.returncode}"
    try:
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]
    except (ValueError, KeyError, TypeError):
        return "message" if r.stdout.strip() else "pass"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("base")
    parser.add_argument("head")
    parser.add_argument("--repo", default=".")
    parser.add_argument("--cases")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1)
    args = parser.parse_args()
    root = git(args.repo, "rev-parse", "--show-toplevel").decode().strip()
    refs = [git(root, "rev-parse", "--verify", f"{r}^{{commit}}").decode().strip() for r in (args.base, args.head)]
    commands = set()
    if args.cases:
        with open(args.cases, encoding="utf-8") as f:
            commands |= {line.rstrip("\n").replace("\\n", "\n") for line in f if line.strip() and not line.startswith("#")}
    with tempfile.TemporaryDirectory() as tmp:
        trees = [os.path.join(tmp, name) for name in ("base", "head")]
        hooks = []
        for ref, tree in zip(refs, trees):
            extract(root, ref, tree)
            hooks += [h for h in bash_hooks(tree) if h not in hooks]
            commands |= test_commands(tree)
        cwd = os.path.join(tmp, "repo")
        os.makedirs(os.path.join(cwd, "sub"))
        for step in (["init", "-q"], ["commit", "-q", "--allow-empty", "-m", "init"]):
            subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", cwd, *step], check=True)
        cases = sorted({v.format(c) for c in commands for v in VARIANTS})

        present = [set(bash_hooks(tree)) for tree in trees]
        same = {h for h in hooks if all(h in p for p in present) and fingerprint(trees[0], h) == fingerprint(trees[1], h)}

        def run(job: tuple[int, str]) -> list[list[str]]:
            n, command = job
            out = []
            for i, tree in enumerate(trees):
                home = os.path.join(tmp, f"home-{n}-{i}")
                os.makedirs(home)
                out.append(["same" if h in same else verdict(tree, h, command, cwd, home) if h in present[i]
                            else "pass" for h in hooks])
            return out

        with ThreadPoolExecutor(args.jobs) as pool:
            results = list(pool.map(run, enumerate(cases)))
    counts = {"LOOSER": 0, "STRICTER": 0, "CHANGED": 0}
    for command, (before, after) in zip(cases, results):
        for hook, b, a in zip(hooks, before, after):
            if a != b:
                rank_a, rank_b = (RANK.get(v, 0) for v in (a, b))
                tag = "LOOSER" if rank_a < rank_b else "STRICTER" if rank_a > rank_b else "CHANGED"
                counts[tag] += 1
                print(f"{tag}\t{hook.split('/')[-1]}\t{b} -> {a}\t{command!r}")
    print(f"cases={len(cases)} hooks={len(hooks)} run={len(hooks) - len(same)} " + " ".join(f"{k.lower()}={v}" for k, v in counts.items()))
    print(LIMITS)
    return 1 if counts["LOOSER"] else 0


if __name__ == "__main__":
    sys.exit(main())
