"""Tests for claude/scripts/check_scope.py.

Principles: 原則2「作業役自身に評価をさせない」, 原則3「追加の前に削除ができないかを検討する」

Each case builds a throwaway repo with a base commit and a branch, then runs
the script as the reviewer agent does and reads its sections (a), (b) and (c).

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import subprocess
import sys
import tempfile
import unittest

SCRIPT = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, "scripts", "check_scope.py"
)

BASE_TEST = """import unittest


class T(unittest.TestCase):
    def test_one(self):
        self.assertEqual(1, 1)

    def test_two(self):
        self.assertTrue(True)
"""


def git(cwd, *args):
    env = dict(os.environ, GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    r = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com", "-C", cwd, *args],
        check=True,
        capture_output=True,
        text=True,
        env=env,
    )
    return r.stdout.strip()


def write(repo, path, text):
    full = os.path.join(repo, path)
    os.makedirs(os.path.dirname(full), exist_ok=True)
    with open(full, "w") as f:
        f.write(text)


def sections(stdout):
    """Map each section letter to the lines listed under it."""
    out, key = {}, None
    for line in stdout.splitlines():
        if line.startswith("("):
            key = line[1]
            out[key] = []
            if "skipped" in line:
                out[key] = None
        elif key and line.startswith("  "):
            out[key].append(line.strip())
    return out


class CheckScopeTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.repo = self._tmp.name
        git(self.repo, "init", "-q", "-b", "main")
        write(self.repo, "src/app.py", "x = 1\n")
        write(self.repo, "docs/readme.md", "doc\n")
        write(self.repo, "tests/test_app.py", BASE_TEST)
        git(self.repo, "add", ".")
        git(self.repo, "commit", "-q", "-m", "base")
        git(self.repo, "checkout", "-q", "-b", "work")

    def tearDown(self):
        self._tmp.cleanup()

    def commit(self, path, text):
        write(self.repo, path, text)
        git(self.repo, "add", path)
        git(self.repo, "commit", "-q", "-m", path)

    def run_script(self, *args):
        r = subprocess.run(
            [sys.executable, SCRIPT, "--repo", self.repo, *args], capture_output=True, text=True
        )
        return r.returncode, sections(r.stdout)

    def test_changes_inside_the_scope_pass(self):
        self.commit("src/app.py", "x = 2\n")
        code, out = self.run_script("--base", "main", "src/**")
        self.assertEqual((code, out["a"], out["b"]), (0, [], []))

    def test_single_star_stays_within_one_directory(self):
        # Why: a scope of src/* must not let a change in a subdirectory through.
        self.commit("src/sub/deep.py", "y = 1\n")
        code, out = self.run_script("--base", "main", "src/*")
        self.assertEqual((code, out["a"]), (1, ["src/sub/deep.py"]))

    def test_uncommitted_and_untracked_files_outside_the_scope_are_listed(self):
        write(self.repo, "docs/readme.md", "edited\n")
        write(self.repo, "notes/new.txt", "untracked\n")
        write(self.repo, "src/new.py", "in scope\n")
        code, out = self.run_script("--base", "main", "src/**")
        # Why: (b) is for the reviewer to judge, so it must not fail the check by itself.
        self.assertEqual(code, 0)
        self.assertEqual(sorted(out["b"]), ["docs/readme.md", "notes/new.txt"])

    def test_working_tree_is_skipped_for_another_head(self):
        self.commit("src/app.py", "x = 2\n")
        write(self.repo, "notes/new.txt", "untracked\n")
        code, out = self.run_script("--base", "main", "--head", "work", "src/**")
        self.assertEqual((code, out["a"], out["b"]), (0, [], None))

    def test_changed_expectation_is_a_candidate(self):
        self.commit("tests/test_app.py", BASE_TEST.replace("assertEqual(1, 1)", "assertEqual(1, 2)"))
        _, out = self.run_script("--base", "main", "**")
        self.assertTrue(any("changed expectation" in c for c in out["c"]), out["c"])

    def test_uncommitted_skip_is_a_candidate(self):
        # Why: a worker can leave a skip uncommitted; the reviewer runs on HEAD with the working tree.
        write(self.repo, "tests/test_app.py", BASE_TEST.replace("    def test_two", "    @unittest.skip('x')\n    def test_two"))
        _, out = self.run_script("--base", "main", "**")
        self.assertTrue(any("added skip" in c for c in out["c"]), out["c"])

    def test_added_test_is_not_a_candidate(self):
        self.commit("tests/test_app.py", BASE_TEST + "\n    def test_three(self):\n        self.assertTrue(True)\n")
        _, out = self.run_script("--base", "main", "**")
        self.assertEqual(out["c"], [])

    def test_new_test_file_is_not_a_candidate(self):
        # Why: (c) checks existing tests; a file the branch adds has no old version to weaken.
        self.commit("tests/test_new.py", '@unittest.skip("x")\ndef test_a():\n    assert 1 == 1\n')
        write(self.repo, "tests/test_untracked.py", '@unittest.skip("x")\ndef test_b():\n    pass\n')
        _, out = self.run_script("--base", "main", "**")
        self.assertEqual(out["c"], [])

    def test_skip_in_names_and_strings_is_not_a_candidate(self):
        # Why: a bare "skip" in a function name, string or comment does not disable a test.
        added = (
            "\n    def test_skipped_section_is_listed(self):\n"
            '        # the skip case\n'
            '        self.assertIn("skipped", "(b) skipped: x")\n'
        )
        self.commit("tests/test_app.py", BASE_TEST + added)
        _, out = self.run_script("--base", "main", "**")
        self.assertEqual(out["c"], [])

    def test_move_into_the_scope_keeps_the_old_path(self):
        # Why: read as a rename, moving an out-of-scope file into src/ showed only the in-scope path.
        git(self.repo, "mv", "docs/readme.md", "src/readme.md")
        _, staged = self.run_script("--base", "main", "src/**")
        self.assertIn("docs/readme.md", staged["b"])
        git(self.repo, "commit", "-q", "-m", "move")
        code, committed = self.run_script("--base", "main", "src/**")
        self.assertEqual((code, committed["a"]), (1, ["docs/readme.md"]))

    def test_removed_test_in_a_moved_file_is_a_candidate(self):
        git(self.repo, "mv", "tests/test_app.py", "tests/test_moved.py")
        self.commit("tests/test_moved.py", BASE_TEST.split("    def test_two")[0])
        _, out = self.run_script("--base", "main", "**")
        self.assertTrue(any("removed test definition" in c and "test_two" in c for c in out["c"]), out["c"])

    def test_directory_scopes_cover_their_contents(self):
        self.commit("src/sub/deep.py", "y = 1\n")
        for scope in ("src/", "src", "./src/**"):
            with self.subTest(scope):
                code, out = self.run_script("--base", "main", scope)
                self.assertEqual((code, out["a"]), (0, []))

    def test_deleted_directory_scope_covers_its_files(self):
        # Why: the directory is gone from the working tree, so it can't be recognized by looking there.
        git(self.repo, "rm", "-q", "-r", "docs")
        git(self.repo, "commit", "-q", "-m", "drop docs")
        code, out = self.run_script("--base", "main", "docs")
        self.assertEqual((code, out["a"]), (0, []))

    def test_submodule_path_scope_covers_its_pointer(self):
        first = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "update-index", "--add", "--cacheinfo", f"160000,{first},libs/sub")
        git(self.repo, "commit", "-q", "-m", "add submodule")
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "update-index", "--cacheinfo", f"160000,{base},libs/sub")
        git(self.repo, "commit", "-q", "-m", "bump submodule")
        os.makedirs(os.path.join(self.repo, "libs", "sub"))  # a checked-out submodule is a directory here
        code, out = self.run_script("--base", base, "libs/sub")
        self.assertEqual((code, out["a"]), (0, []))

    def test_dot_scope_covers_everything(self):
        self.commit("src/app.py", "x = 2\n")
        self.commit("docs/readme.md", "changed\n")
        for scope in (".", "./"):
            with self.subTest(scope):
                code, out = self.run_script("--base", "main", scope)
                self.assertEqual((code, out["a"]), (0, []))

    def test_directory_only_on_another_head_is_covered(self):
        self.commit("newdir/a.txt", "a\n")
        git(self.repo, "checkout", "-q", "main")
        code, out = self.run_script("--base", "main", "--head", "work", "newdir")
        self.assertEqual((code, out["a"]), (0, []))

    def test_bracket_in_a_scope_path_is_a_plain_character(self):
        self.commit("app/[slug]/page.tsx", "x\n")
        code, out = self.run_script("--base", "main", "app/[slug]")
        self.assertEqual((code, out["a"]), (0, []))

    def test_newline_in_a_file_name_stays_in_scope(self):
        self.commit("docs/a\nb.md", "x\n")
        for scope in ("docs", "docs/**"):
            with self.subTest(scope):
                code, _ = self.run_script("--base", "main", scope)
                self.assertEqual(code, 0)

    def test_more_test_file_and_definition_forms_are_read(self):
        files = {
            "app/tests.py": "def test_a():\n    pass\n",
            "app/model_tests.py": "def test_b():\n    pass\n",
            "cc/foo_unittest.cc": "TYPED_TEST(Foo, Bar) {\n}\n",
        }
        for path, text in files.items():
            self.commit(path, text)
        base = git(self.repo, "rev-parse", "HEAD")
        for path in files:
            self.commit(path, "\n")
        _, out = self.run_script("--base", base, "**")
        for path in files:
            with self.subTest(path):
                self.assertTrue(any(c.startswith(path + ":") and "removed test definition" in c for c in out["c"]), out["c"])

    def test_more_skip_markers_are_candidates(self):
        markers = [
            "        raise unittest.SkipTest('x')",
            "pytestmark = pytest.mark.skip(reason='x')",
            "    @mark.skip",
            "it.skip.each([1])('x', () => {})",
            "    this.skip();",
        ]
        for marker in markers:
            with self.subTest(marker):
                self.commit("tests/test_app.py", BASE_TEST + marker + "\n")
                _, out = self.run_script("--base", "main", "**")
                self.assertTrue(any("added skip" in c for c in out["c"]), out["c"])

    def test_shrunk_existing_test_file_is_a_candidate(self):
        # Why: a multi-line expectation can change without any line the patterns know.
        self.commit("tests/test_app.py", BASE_TEST.replace("import unittest\n", "import unittest\nVALUE = 1\n"))
        base = git(self.repo, "rev-parse", "HEAD")
        self.commit("tests/test_app.py", BASE_TEST.replace("import unittest\n", "import unittest\nVALUE = 2\n"))
        _, out = self.run_script("--base", base, "**")
        self.assertIn("modified existing test file: tests/test_app.py (-1 lines)", out["c"])

    def test_paths_with_spaces_and_quotes_are_printed_as_is(self):
        path = 'tests/test a"b.py'
        self.commit(path, BASE_TEST)
        base = git(self.repo, "rev-parse", "HEAD")
        self.commit(path, BASE_TEST.split("    def test_two")[0])
        _, out = self.run_script("--base", base, "**")
        self.assertTrue(any(c.startswith(path + ":") and "test_two" in c for c in out["c"]), out["c"])
        self.assertTrue(all("\t" not in c for c in out["c"]), out["c"])

    def test_debugging_leftovers_are_candidates_not_a_failure(self):
        # Why: a trial edit left inside the scope passes (a)-(c); (d) is the only place it shows.
        self.commit("src/app.py", "x = 2\nbreakpoint()\n# TODO: drop\n")
        write(self.repo, "src/trial.js", "console.log(x);\n")
        code, out = self.run_script("--base", "main", "src/**")
        self.assertEqual(code, 0)
        self.assertEqual(out["d"], ["src/app.py:2 breakpoint()", "src/app.py:3 # TODO: drop", "src/trial.js:1 console.log(x);"])

    def test_plain_print_and_lines_already_in_the_base_are_not_candidates(self):
        # Why: scripts print on purpose, and a leftover the base already has is not this branch's.
        self.commit("src/app.py", "# TODO: old\n")
        base = git(self.repo, "rev-parse", "HEAD")
        self.commit("src/app.py", "# TODO: old\nprint(x)\n")
        _, out = self.run_script("--base", base, "src/**")
        self.assertEqual(out["d"], [])

    def test_moved_or_reindented_base_lines_are_not_candidates(self):
        # Why: a rename or reindent re-adds the base's lines, which are not this branch's leftovers.
        self.commit("src/app.py", "def f():\n    # TODO: old\n")
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "mv", "src/app.py", "src/moved.py")
        self.commit("src/moved.py", "def f():\n        # TODO: old\n")
        _, out = self.run_script("--base", base, "src/**")
        self.assertEqual(out["d"], [])

    def test_odd_paths_and_bytes_do_not_break_the_report(self):
        # Why: a non-UTF-8 line crashed with exit 1 (read as an (a) failure), and [ab] was read as a glob.
        self.commit("src/app.py", "x = 1\nconsole.log(1)\n")
        self.commit("src/[ab].py", "y\n")
        write(self.repo, "src/latin.c", "")
        with open(os.path.join(self.repo, "src/latin.c"), "wb") as f:
            f.write(b"/* caf\xe9 */\n")
        code, out = self.run_script("--base", "main", "src/**")
        self.assertEqual((code, out["d"]), (0, ["src/app.py:2 console.log(1)"]))

    def test_leftovers_are_found_from_a_subdirectory(self):
        # Why: git reads paths relative to the cwd, but the script lists them from the root.
        self.commit("src/app.py", "x = 1\nbreakpoint()\n")
        write(self.repo, "src/trial.py", "breakpoint()\n")
        r = subprocess.run([sys.executable, SCRIPT, "--base", "main", "**"], cwd=os.path.join(self.repo, "src"), capture_output=True, text=True)
        self.assertEqual(sections(r.stdout)["d"], ["src/app.py:2 breakpoint()", "src/trial.py:1 breakpoint()"])

    def test_lost_markdown_lines_are_listed_unless_moved_or_agreed(self):
        # Why: a worker dropped rules nobody agreed to remove; moved and agreed lines are not losses.
        self.commit("docs/rules.md", "# Rules\n\n- keep\n- moved\n- agreed\n- lost\n---\n- 一つ目。二つ目。\n- 残す。落とす。\n")
        self.commit("docs/手順.md", "1. 日本語の行\n")
        self.commit("src/app.py", "x = 1\nold code\n")
        base = git(self.repo, "rev-parse", "HEAD")
        self.commit("docs/rules.md", "# Rules\n\n- keep\n- 一つ目。\n- 二つ目。残す。\n")
        self.commit("docs/other.md", "Text with moved inside.\n")
        self.commit("docs/手順.md", "1. 別の行\n")
        self.commit("src/app.py", "x = 1\n")
        removals = os.path.join(self.repo, ".git", "removals.txt")
        write(self.repo, ".git/removals.txt", "docs/rules.md:5\n")
        expected = ["docs/rules.md:6 lost", "docs/rules.md:9 落とす。", "docs/手順.md:1 日本語の行"]
        elsewhere = tempfile.TemporaryDirectory()
        self.addCleanup(elsewhere.cleanup)
        worktree = os.path.join(elsewhere.name, "wt")
        git(self.repo, "worktree", "add", "-q", "--detach", worktree)
        runs = {
            "top": (self.repo, []),
            "subdirectory": (os.path.join(self.repo, "docs"), []),
            "--repo from elsewhere": (elsewhere.name, ["--repo", os.path.join(self.repo, "src")]),
            "another worktree": (worktree, []),
        }
        for name, (cwd, repo_args) in runs.items():
            with self.subTest(name):
                r = subprocess.run(
                    [sys.executable, SCRIPT, *repo_args, "--base", base, "--removals", removals, "**"],
                    cwd=cwd, capture_output=True, text=True,
                )
                self.assertEqual((r.returncode, sections(r.stdout)["e"]), (0, expected), r.stderr)

    def test_lost_markdown_lines_on_another_head_and_in_a_deleted_file(self):
        self.commit("docs/gone.md", "only here\n")
        base = git(self.repo, "rev-parse", "HEAD")
        git(self.repo, "rm", "-q", "docs/gone.md", "docs/readme.md")
        git(self.repo, "commit", "-q", "-m", "drop")
        write(self.repo, ".git/removals.txt", "docs/readme.md\n")
        git(self.repo, "checkout", "-q", "main")
        write(self.repo, "docs/stray.md", "only here\n")  # the working tree is not --head's
        removals = os.path.join(self.repo, ".git", "removals.txt")
        _, out = self.run_script("--base", base, "--head", "work", "--removals", removals, "**")
        self.assertEqual(out["e"], ["docs/gone.md:1 only here"])

    def test_lost_markdown_lines_are_listed_even_if_the_words_stay_elsewhere(self):
        # Why: a removed item whose words appear in an untouched file or inside an added word was missed.
        self.commit("docs/worker.md", "## 返すもの\n\n- 状態\n- やったこと\n- 成果物\n- a\n- moved away\n")
        self.commit("docs/other.md", "成果物を出す。\n- a\n")
        base = git(self.repo, "rev-parse", "HEAD")
        self.commit("docs/worker.md", "## 返すもの\n\n- 状態\n- banana\n")
        write(self.repo, "docs/new.md", "- moved away\n")  # untracked lines count as added
        _, out = self.run_script("--base", base, "**")
        self.assertEqual(out["e"], ["docs/worker.md:4 やったこと", "docs/worker.md:5 成果物", "docs/worker.md:6 a"])

    def test_reformatted_markdown_is_not_a_lost_line(self):
        # Why: realigned tables, rewrapped paragraphs, fence languages and rules lose no words.
        self.commit("docs/fmt.md", "| Name | Value |\n| a     | 1     |\n\nThis paragraph is wrapped\n"
                    "at a narrow width here.\n\n```bash\necho hi\n```\n\n___\n")
        base = git(self.repo, "rev-parse", "HEAD")
        self.commit("docs/fmt.md", "| Name   | Value  |\n| a | 1 |\n\nThis paragraph is wrapped at a\n"
                    "narrow width here.\n\n```sh\necho hi\n```\n\n***\n")
        _, out = self.run_script("--base", base, "**")
        self.assertEqual(out["e"], [])

    def test_main_against_itself_is_an_error(self):
        self.commit("src/app.py", "x = 2\n")
        git(self.repo, "checkout", "-q", "main")
        r = subprocess.run([sys.executable, SCRIPT, "--repo", self.repo, "--base", "main", "src/**"], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertIn("--head", r.stderr)
        self.assertIn("no uncommitted change", r.stderr)
        write(self.repo, "untracked.txt", "x\n")
        r = subprocess.run([sys.executable, SCRIPT, "--repo", self.repo, "--base", "main", "--head", "main", "src/**"], capture_output=True, text=True)
        self.assertEqual((r.returncode, r.stdout), (2, ""))
        self.assertNotIn("uncommitted", r.stderr)

    def test_unknown_base_is_an_error(self):
        code, _ = self.run_script("--base", "no-such-ref", "**")
        self.assertEqual(code, 2)
