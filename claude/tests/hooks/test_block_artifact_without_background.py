"""Tests for block-artifact-without-background.py.

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」, 原則1「完了と判断できる十分な証拠を出す」

Expected verdicts come from the hook's docstring, not from its code.

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import os
import tempfile
import unittest

from .hook_runner import hook_path, run_hook, run_hook_process

HOOK = hook_path("block-artifact-without-background.py", "BLOCK_ARTIFACT_WITHOUT_BACKGROUND_HOOK")
FILES = "mcp__claude-artifacts__publish_files"
VERSION = "mcp__claude-artifacts__publish_version"


def page(style: str = "", body: str = "<body>", head: str = "") -> str:
    return f'<!doctype html><html><head>{head}<style>{style}</style></head>{body}<p>x</p></body></html>'


DENIED = {
    "text color only": page("body{color:#222}"),
    "no style at all": page(),
    "background on other elements only": page("pre{background:#eee} .card-body{background:#fff} tbody{background:#fff}"),
    "background on a pseudo-element": page("body::before{background:#fff}"),
    "background on a descendant of body": page("body .box{background:#fff}"),
    "rule in a CSS comment": page("/* body{background:#fff} */"),
    "custom property only": page("body{--background:#fff}"),
    "style attribute without background": page(body='<body style="color:#222">'),
    "external stylesheet only": page(head='<link rel="stylesheet" href="https://example.com/font.css">'),
}

PASSED = {
    "background": page("body{margin:0;background:#fff;color:#222}"),
    "background-color": page("body {\n  background-color: white;\n}"),
    "style attribute": page(body='<body class="a" style="margin:0; background: #fff">'),
    "selector list": page("html, body { background: #fff }"),
    "CSS variable": page(":root{--bg:#fff} body{background:var(--bg)}"),
    "body with a class": page("body.light{background:#fff}"),
    "inside a media query": page("@media screen { body { background:#fff } }"),
    "after an at-statement": page("@import url('https://example.com/f?a;b');\nbody{background:#fff}"),
    "fragment without body": "<div style='color:#222'>x</div>",
    "body tag only in a comment": "<!-- <body> --><div>x</div>",
}


class BlockArtifactWithoutBackgroundTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, name, text):
        path = os.path.join(self.dir, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        return path

    def publish(self, *files, **extra):
        entries = [{"as": name, "path": self.write(name, text)} for name, text in files]
        return run_hook(HOOK, {"tool_name": FILES, "tool_input": {"files": entries, **extra}, "cwd": self.dir})

    def version(self, content):
        return run_hook(HOOK, {"tool_name": VERSION, "tool_input": {"content": content}})

    def test_pages_without_background_are_denied(self):
        for why, html in DENIED.items():
            with self.subTest(why):
                self.assertEqual(self.publish(("index.html", html)), "deny")
                self.assertEqual(self.version(html), "deny")

    def test_pages_with_background_or_without_body_pass(self):
        for why, html in PASSED.items():
            with self.subTest(why):
                self.assertEqual(self.publish(("index.html", html)), "pass")
                self.assertEqual(self.version(html), "pass")

    def test_the_reason_names_the_page_and_the_fix(self):
        path = self.write("sub.html", page())
        r = run_hook_process(HOOK, {"tool_name": FILES, "tool_input": {"files": [
            {"as": "index.html", "path": self.write("index.html", page("body{background:#fff}"))},
            {"as": "sub.html", "path": path},
        ]}})
        self.assertIn("matched: sub.html", r.stdout.encode().decode("unicode_escape"))
        self.assertIn("body{background:", r.stdout)

    def test_linked_local_stylesheet(self):
        html = page(head='<link rel="stylesheet" href="css/a.css">')
        css = "body{background:#fff}"
        self.assertEqual(self.publish(("index.html", html), ("css/a.css", css)), "pass")
        # Published before and left unchanged, so only the page is in the call.
        self.assertEqual(self.publish(("index.html", html)), "pass")
        self.assertEqual(self.publish(("index.html", html), ("css/a.css", "p{color:red}")), "deny")

    def test_stylesheet_that_cannot_be_read_passes(self):
        html = page(head='<link rel="stylesheet" href="none.css">')
        self.assertEqual(self.publish(("index.html", html)), "pass")
        self.assertEqual(self.version(html), "pass")

    def test_what_is_not_a_page_passes(self):
        self.assertEqual(self.publish(("notes.md", page())), "pass")
        self.assertEqual(self.publish(remove=["old.html"]), "pass")
        for why, tool_input in [
            ("a missing file", {"files": [{"as": "a.html", "path": os.path.join(self.dir, "none.html")}]}),
            ("files is not a list of entries", {"files": "a.html"}),
        ]:
            with self.subTest(why):
                self.assertEqual(run_hook(HOOK, {"tool_name": FILES, "tool_input": tool_input}), "pass")

    def test_other_tools_pass(self):
        payload = {"tool_name": "mcp__claude-artifacts__edit_version", "tool_input": {"content": page()}}
        self.assertEqual(run_hook(HOOK, payload), "pass")


if __name__ == "__main__":
    unittest.main()
