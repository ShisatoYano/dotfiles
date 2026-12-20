"""Tests for .githooks/commit-msg, the git hook that checks a commit subject's
type and emoji against git-cz's defaults.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Expected pairs come from git-cz's dist/cz.js, not from the hook. Each end-to-end
case commits in a throwaway repo whose core.hooksPath is .githooks, as ansible
sets it in the dotfiles repo.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

HOOK = os.environ.get("COMMIT_MSG_HOOK") or os.path.normpath(
    os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir, ".githooks", "commit-msg")
)

# git-cz's default types (dist/cz.js, git-cz 4.9.0).
PAIRS = {
    "chore": "🤖", "ci": "🎡", "docs": "✏️", "feat": "🎸", "fix": "🐛",
    "perf": "⚡️", "refactor": "💡", "release": "🏹", "style": "💄", "test": "💍",
}

# Subjects the hook lets through. (why, message)
PASSES = [
    *((f"{t} with {e}", f"{t}: {e} Do something") for t, e in PAIRS.items()),
    ("git-cz's scope", "feat(git): 🎸 Add a hook"),
    ("a body after the subject", "fix: 🐛 Fix it\n\nchore: 🔥 in the body is not the subject\n"),
    ("comment lines before the subject, as an editor leaves them", "# Please enter\n\ndocs: ✏️ Write\n# comment\n"),
    ("git merge's subject", "Merge branch 'topic'"),
    ("a GitHub merge commit", "Merge pull request #1 from owner/topic"),
    ("git revert's subject, committed by hand after a conflict", 'Revert "fix: 🐛 Fix it"'),
    ("git revert of a revert, continued after a conflict (git 2.43)", 'Reapply "fix: 🐛 Fix it"'),
    ("git commit --fixup, folded away by rebase --autosquash", "fixup! docs: 📝 Old subject"),
    ("git commit --squash", "squash! feat: 🎸 Add a hook"),
    ("git commit --fixup=amend:", "amend! feat: 🎸 Add a hook"),
]

# Subjects the hook stops. (why, message)
FAILS = [
    ("the gitmoji 🔥 for chore (failure note of 2026-12-19)", "chore: 🔥 Remove a file"),
    ("the gitmoji 📝 for docs", "docs: 📝 Write"),
    ("the gitmoji 🧪 for test", "test: 🧪 Add a test"),
    ("the gitmoji ✨ for feat", "feat: ✨ Add a hook"),
    ("another type's emoji", "fix: 🎸 Fix it"),
    ("✏️ without U+FE0F", "docs: ✏ Write"),
    ("a type git-cz does not have", "wip: 🎸 Try"),
    ("an upper-case type", "Feat: 🎸 Add a hook"),
    ("no emoji", "feat: Add a hook"),
    ("no space after the colon", "feat:🎸 Add a hook"),
    ("no subject after the emoji", "feat: 🎸"),
    ("no type", "Add a hook"),
    ("a revert without git's quote", "Revert fix: 🐛 Fix it"),
]


def run_hook(message: str) -> subprocess.CompletedProcess:
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix="COMMIT_EDITMSG", delete=False) as f:
        f.write(message)
    try:
        # As after an editor: git's default cleanup then strips '#' lines.
        env = dict(os.environ, GIT_EDITOR="editor", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        return subprocess.run([sys.executable, HOOK, f.name], capture_output=True, text=True, timeout=30, env=env)
    finally:
        os.unlink(f.name)


def git(cwd: str, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", cwd, *args],
        capture_output=True, text=True, timeout=30, env=env,
    )


class TestJudgement(unittest.TestCase):
    def test_passes(self):
        for why, message in PASSES:
            with self.subTest(why):
                r = run_hook(message)
                self.assertEqual(r.returncode, 0, r.stderr)

    def test_fails(self):
        for why, message in FAILS:
            with self.subTest(why):
                r = run_hook(message)
                self.assertEqual(r.returncode, 1, f"{message!r} passed")
                self.assertIn("commit-msg:", r.stderr)

    def test_pairs_match_installed_git_cz(self):
        """When git-cz is installed, its types are the ones in PAIRS."""
        exe = shutil.which("git-cz")
        cz = exe and os.path.join(os.path.dirname(os.path.realpath(exe)), os.pardir, "dist", "cz.js")
        if not cz or not os.path.exists(cz):
            self.skipTest("git-cz is not installed")
        with open(cz, encoding="utf-8") as f:
            text = f.read()
        types = dict(re.findall(r"(\w+): \{\s*description: '[^']*',\s*emoji: '([^']+)'", text))
        self.assertEqual(types, PAIRS)


class TestInRepo(unittest.TestCase):
    """The relative core.hooksPath works from wherever git commit runs."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp)
        self.repo = os.path.join(self.tmp, "repo")
        os.makedirs(os.path.join(self.repo, ".githooks"))
        os.makedirs(os.path.join(self.repo, "sub"))
        open(os.path.join(self.repo, "sub", "keep"), "w").close()
        shutil.copy(HOOK, os.path.join(self.repo, ".githooks", "commit-msg"))
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "--local", "core.hooksPath", ".githooks")
        git(self.repo, "add", "-A")
        self.assertEqual(git(self.repo, "commit", "-q", "-m", "chore: 🤖 Start").returncode, 0)
        self.worktree = os.path.join(self.tmp, "wt")
        git(self.repo, "worktree", "add", "-q", "-b", "topic", self.worktree)
        self.count = 0

    def commit(self, where: str, subject: str | None, *args: str) -> int:
        """git commit run from a working directory (cwd) or with -C (C), in repo or worktree."""
        base = self.worktree if "worktree" in where else self.repo
        cwd = os.path.join(base, "sub") if "sub" in where else base
        self.count += 1
        with open(os.path.join(base, f"f{self.count}"), "w") as f:
            f.write(subject or "")
        git(base, "add", "-A")
        cmd = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
        if where.startswith("-C"):
            cmd += ["-C", cwd]
        env = dict(os.environ, GIT_EDITOR="sed -i '1i # lead\\nfeat: 🎸 Edit'", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
        r = subprocess.run(
            [*cmd, "commit", "-q", *(["-m", subject] if subject else []), *args],
            cwd=self.tmp if where.startswith("-C") else cwd, capture_output=True, text=True, timeout=30, env=env,
        )
        return r.returncode

    def test_everywhere(self):
        for where in ("top", "sub", "-C top", "-C sub", "worktree", "worktree sub", "-C worktree"):
            with self.subTest(where):
                self.assertNotEqual(self.commit(where, "chore: 🔥 Remove a file"), 0)
                self.assertEqual(self.commit(where, "chore: 🤖 Remove a file"), 0)

    def test_cleanup(self):
        """'#' lines go only after an editor, unless commit.cleanup keeps them. --cleanup is not seen (accepted limit)."""
        msg = os.path.join(self.tmp, "msg")
        with open(msg, "w", encoding="utf-8") as f:
            f.write("# lead\nfeat: 🎸 File\n")
        for subject, args, rc in [("# chore: 🔥 Hidden", (), 1), ("#wip", ("-m", "feat: 🎸 Body"), 1),
                                  (None, ("--file", msg), 1), (None, (), 0), (None, ("--cleanup=verbatim",), 0),
                                  ("#wip", ("-m", "feat: 🎸 Body", "--cleanup=strip"), 1)]:
            with self.subTest(subject=subject, args=args):
                self.assertEqual(self.commit("top", subject, *args) != 0, bool(rc))
        git(self.repo, "config", "commit.cleanup", "verbatim")
        self.assertNotEqual(self.commit("top", None), 0)

    def test_merge(self):
        self.assertEqual(self.commit("worktree", "feat: 🎸 Add a hook"), 0)
        r = git(self.repo, "merge", "--no-ff", "--no-edit", "topic")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(git(self.repo, "log", "-1", "--format=%s").stdout.strip(), "Merge branch 'topic'")


if __name__ == "__main__":
    unittest.main()
