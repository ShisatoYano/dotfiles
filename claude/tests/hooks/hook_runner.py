"""Shared helpers for the hook tests: run a hook as Claude Code does and make
throwaway git repositories under a temporary HOME."""
import json
import os
import subprocess
import sys
from typing import NamedTuple

HOOKS_DIR = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "hooks"))


def hook_path(name: str, env_var: str) -> str:
    """The hook under test; env_var points at a modified copy when checking that the tests can fail."""
    return os.environ.get(env_var) or os.path.join(HOOKS_DIR, name)


def run_hook_process(hook: str, payload: dict, home: str | None = None) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    if home:
        env["HOME"] = home
    return subprocess.run(
        [sys.executable, hook],
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=30,
        env=env,
    )


def run_hook(hook: str, payload: dict, home: str | None = None) -> str:
    """Return "block", "ask", "pass" or "exit <code>" by the PreToolUse contract."""
    r = run_hook_process(hook, payload, home)
    if r.returncode == 2:
        return "block"
    if r.returncode == 0 and r.stdout:
        return json.loads(r.stdout)["hookSpecificOutput"]["permissionDecision"]
    return "pass" if r.returncode == 0 else f"exit {r.returncode}"


def bash(command: str, cwd: str) -> dict:
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": cwd}


def git(cwd: str, *args: str) -> str:
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    r = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", cwd, *args],
        capture_output=True,
        text=True,
        check=True,
        env=env,
    )
    return r.stdout.strip()


def make_repo(path: str, branches: tuple[str, ...] = ()) -> str:
    """A repo on main with one commit, an origin remote, and the given extra branches."""
    os.makedirs(path)
    git(path, "init", "-q", "-b", "main")
    with open(os.path.join(path, "file.txt"), "w") as f:
        f.write("x\n")
    git(path, "add", "file.txt")
    git(path, "commit", "-q", "-m", "init")
    for b in branches:
        git(path, "branch", b)
    bare = path + ".git"
    git(os.path.dirname(path), "init", "-q", "--bare", bare)
    git(path, "remote", "add", "origin", bare)
    git(path, "push", "-q", "origin", "--all")
    git(path, "fetch", "-q", "origin")
    return path


# The ways a command may name the repository it runs in, and the places it may run from. A hook that works out
# which repository a command acts on is tested over every pair (claude/tests/lint/test_location_matrix.py).
SPELLINGS = (".", "./", ".git", "relative", "absolute", "file-url", "remote-dot", "insteadof")
PLACES = ("top", "sub", "-C", "worktree", "bare")


class Place(NamedTuple):
    name: str  # top, sub, -C, worktree or bare
    cwd: str  # the cwd the hook is given
    git: str  # how the command calls git there
    repo: str  # the repository git works on: its main worktree, or the bare repository itself


def location_places(base: str) -> list[Place]:
    """Make, under base, a repository with a subfolder, a second worktree and a bare one; return a place in each.
    Each has the remote "self" whose URL is "." and the insteadOf alias "me:" for itself."""
    repo = make_repo(os.path.join(base, "r"))
    os.makedirs(os.path.join(repo, "sub"))
    worktree = os.path.join(base, "wt")
    git(repo, "worktree", "add", "-q", "-b", "wt", worktree)
    bare = repo + ".git"
    git(bare, "symbolic-ref", "HEAD", "refs/heads/main")
    for own in (repo, bare):
        git(own, "config", "remote.self.url", ".")
        git(own, "config", f"url.{own}.insteadOf", "me:")
    return [
        Place("top", repo, "git", repo),
        Place("sub", os.path.join(repo, "sub"), "git", repo),
        Place("-C", base, "git -C r/sub", repo),
        Place("worktree", worktree, "git", repo),
        Place("bare", bare, "git", bare),
    ]


def spell(place: Place, spelling: str) -> str:
    """How spelling names place's own repository; git reads a relative path from the top of the worktree."""
    return {
        "relative": os.path.join("..", os.path.basename(place.repo)),
        "absolute": place.repo,
        "file-url": "file://" + place.repo,
        "remote-dot": "self",
        "insteadof": "me:",
    }.get(spelling, spelling)


def location_cases(base: str) -> list[tuple[Place, str, str]]:
    """Every (place, spelling, how it is spelled there)."""
    return [(p, s, spell(p, s)) for p in location_places(base) for s in SPELLINGS]


def has_branch(repo: str, branch: str) -> bool:
    return subprocess.run(["git", "-C", repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"], capture_output=True).returncode == 0
