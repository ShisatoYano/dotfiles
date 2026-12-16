"""Shared helpers for the hook tests: run a hook as Claude Code does and make
throwaway git repositories under a temporary HOME."""
import json
import os
import subprocess
import sys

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
