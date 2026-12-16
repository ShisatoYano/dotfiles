"""Lint for claude/skills/*/SKILL.md (synced/ is left out).

Principles: 原則5「失敗はルールではなく仕組みで防ぐ」

Checks the parts of guides/skill-authoring.md a script can judge: the
frontmatter reads as YAML and its name matches the directory, the
description is English and within MAX_DESCRIPTION characters, guides are referenced by their
~/dotfiles/claude/guides/ path, the `references/...`, `tasks/...` and `~/...` paths
exist (a `tasks/<カテゴリ>.md` placeholder is skipped), each `skill`の「節名」 points at a heading or numbered step label
of that skill, a SKILL.md stays within MAX_CHARS, no skill calls a
disable-model-invocation skill with the Skill tool, and the body has the
guide's shape (shape_problems).

Run from the repository root:
    python3 -m unittest discover -s claude/tests -v
"""
import glob
import os
import re
import tempfile
import unittest

import yaml

REPO = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), os.pardir, os.pardir, os.pardir))

# How the global paths written in skills map into this repository. Other ~/.claude
# paths are per-machine files (task-sources.json etc.) that the repository doesn't hold.
HOME_PATHS = [
    ("~/.claude/skills/", "claude/skills/"),
    ("~/.claude/CLAUDE.md", "claude/CLAUDE.md"),
    ("~/dotfiles/", ""),
]

CODE_SPAN = re.compile(r"`([^`\n]+)`")
KEBAB_CASE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
GUIDES_PATH = re.compile(r"[^\s`'\"(「]*guides/[\w.-]+\.md")
SECTION_REF = re.compile(r"`([a-z0-9-]+)`の「([^」]+)」")
# skill-authoring's way to point at another skill's file: `other`の`references/b.md` (or `tasks/b.md`)
CROSS_REFERENCE = re.compile(r"`([a-z0-9-]+)`の`((?:references|tasks)/[^`\s]+)`")
# A word in a code span that stands for many paths: <名前>, *.md, {a,b}, guides/...
PLACEHOLDER = re.compile(r"[<>*{}]|\.\.\.")
SKILL_FOLDERS = ("references/", "tasks/")
CODE_FENCE = re.compile(r"^```.*?^```[^\n]*$", re.M | re.S)
HEADING = re.compile(r"^#{1,6}\s+(.*)$", re.M)
# Steps are referred to by their label too: "2. レビューコメント対応支援: ..." under a heading.
STEP_LABEL = re.compile(r"^\s*\d+\.\s+([^:：\n]+)[:：]", re.M)
JAPANESE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uff66-\uff9f]")
QUOTED = re.compile(r'"[^"]*"')
INNER_PARENS = re.compile(r"\([^()]*\)")
SKILL_TOOL = "Skillツール"
# A negation counts only up to the end of its clause: 呼ばせる, or 呼ばないと動かない, is still a call.
SKILL_TOOL_CALL = re.compile(
    re.escape(SKILL_TOOL) + r"(?!(?:では|で|を)(?:呼ば(?:ない|ず)|使わ(?:ない|ず)|起動(?:しない|せず))(?:[)）、,。.]|$))"
)
H2 = re.compile(r"^## +(.*?) *$", re.M)
NUMBERED_STEP = re.compile(r"^\d+\. ", re.M)
# A heading, list item, table, quote or code fence is not the sentence that states the role.
NOT_PROSE = re.compile(r"#|[-*+] |\d+\. |[|>]|```")
# A lowercase word in the H1, other than the short ones Title Case leaves so between two words.
NOT_TITLE_CASE = re.compile(
    r"^# [a-z]| (?!(?:a|an|the|and|but|or|nor|as|at|by|for|from|in|into|of|on|per|to|via|vs|with) )[a-z]")
RESULT_SECTION = "返すもの"
# "only when the user asks" and the like, which the frontmatter's invocation fields say instead.
INVOCATION_PROSE = re.compile(
    r"ユーザー(?:が|から|に(?:頼まれ|依頼され|指示され|言われ|求められ))[^、。\n]*(?:とき|時|場合)に?(?:だけ|のみ|限[りる])"
    r"|ユーザー[はが]直接(?:呼ば|呼び出さ|起動し)ない"
    r"|\bonly (?:when|if) the user (?:\w+ly )?(?:asks|requests|calls|invokes|runs)\b", re.I)

MAX_CHARS = 6000
MAX_DESCRIPTION = 300


def skill_files(repo: str) -> list[str]:
    return sorted(
        p for p in glob.glob(os.path.join(repo, "claude", "skills", "*", "SKILL.md"))
        if os.path.basename(os.path.dirname(p)) != "synced"
    )


def frontmatter(text: str) -> tuple[dict[str, str | bool], str | None]:
    """The frontmatter's string and boolean fields read as YAML, as Claude Code reads it, and
    what is wrong with it (None if nothing)."""
    lines = text.replace("\r\n", "\n").split("\n")
    if lines[0] != "---":
        return {}, "no frontmatter between --- lines at the top"
    if "---" not in lines[1:]:
        return {}, "frontmatter has no closing --- line"
    end = lines.index("---", 1)
    try:
        data = yaml.safe_load("\n".join(lines[1:end]))
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        where = f" at line {mark.line + 2}" if mark else ""
        return {}, f"frontmatter is not valid YAML{where}: {getattr(e, 'problem', None) or e}"
    except ValueError as e:  # safe_load raises it, not YAMLError, when a typed value fails (2024-02-30)
        return {}, f"frontmatter is not valid YAML: {e}"
    if not isinstance(data, dict):
        return {}, "frontmatter is not a mapping of fields"
    # null, numbers and lists are left out, so a field holding one counts as missing.
    return {k: v for k, v in data.items() if isinstance(v, (str, bool))}, None


def english_only(description: str) -> bool:
    """Japanese is allowed only inside "..." (user phrases) and (...) (glosses); symbols such as the em dash are fine."""
    text = QUOTED.sub("", description)
    while INNER_PARENS.search(text):
        text = INNER_PARENS.sub("", text)
    return not JAPANESE.search(text)


def manual_only_skills(repo: str) -> set[str]:
    """Skills with disable-model-invocation: true, which the Skill tool cannot start."""
    names = set()
    for path in skill_files(repo):
        with open(path, encoding="utf-8") as f:
            fields, _ = frontmatter(f.read())
        if fields.get("disable-model-invocation") is True:
            names.add(os.path.basename(os.path.dirname(path)))
    return names


def resolve(path: str, skill_dir: str, repo: str) -> str | None:
    """Repository path for a path written in a skill, or None if it is outside the repository."""
    if path.startswith(SKILL_FOLDERS):
        return os.path.join(skill_dir, path)
    for prefix, target in HOME_PATHS:
        if path.startswith(prefix):
            return os.path.join(repo, target + path[len(prefix):])
    return None


def shape_problems(text: str, name: str, description: str) -> list[str]:
    """Where the body departs from the guide's 型: the H1, the role, the numbered steps, 返すもの."""
    body = CODE_FENCE.sub("```", re.sub(r"\A---\n.*?^---\n", "", text, flags=re.M | re.S))
    title, _, rest = body.lstrip().partition("\n")
    intro, *parts = H2.split(rest)
    sections = list(zip(parts[::2], parts[1::2]))
    problems = []
    if title.lower() != f"# {name.replace('-', ' ')}".lower() or NOT_TITLE_CASE.search(title):
        problems.append(f"the body starts with {title!r}, not with the skill's name in Title Case as its H1")
    if not intro.strip() or NOT_PROSE.match(intro.strip()):
        problems.append("no sentence under the H1 states the role")
    steps = [(heading, section) for heading, section in sections if heading != RESULT_SECTION]
    if not steps:
        problems.append("no section of steps")
    problems += [f"section {heading!r} has no numbered step" for heading, section in steps if not NUMBERED_STEP.search(section)]
    if not sections or sections[-1][0] != RESULT_SECTION or not sections[-1][1].strip():
        problems.append(f"the last section is not a filled-in {RESULT_SECTION!r}")
    # Only where a skill says when it starts; a step may well depend on what the user asked for.
    if found := INVOCATION_PROSE.search(f"{description}\n{intro}"):
        problems.append(f"{found.group(0)!r} says in prose when the skill starts; use the frontmatter fields")
    return problems


def lint(path: str, repo: str) -> list[str]:
    with open(path, encoding="utf-8") as f:
        text = f.read()
    skill_dir = os.path.dirname(path)
    rel = os.path.relpath(path, repo)
    problems = []

    fields, error = frontmatter(text)
    name = os.path.basename(skill_dir)
    if error:
        problems.append(f"{rel}: {error}")
    else:
        if fields.get("name") != name:
            problems.append(f"{rel}: frontmatter name {fields.get('name')!r} is not the directory name {name!r}")
        if not isinstance(fields.get("name"), str) or not KEBAB_CASE.match(fields["name"]):
            problems.append(f"{rel}: frontmatter name {fields.get('name')!r} is not kebab-case")
        description = fields.get("description", "")
        if not isinstance(description, str) or not description or not english_only(description):
            problems.append(f"{rel}: description is missing or has Japanese outside quotes and parentheses")
        elif len(description) > MAX_DESCRIPTION:
            problems.append(f"{rel}: description is {len(description)} characters, over {MAX_DESCRIPTION}")

    if not error:
        problems += [f"{rel}: {p}" for p in shape_problems(text, name, str(fields.get("description", "")))]

    if len(text) > MAX_CHARS:
        problems.append(f"{rel}: {len(text)} characters, over {MAX_CHARS}")

    for other in sorted(manual_only_skills(repo) - {name}):
        word = re.compile(rf"(?<![A-Za-z0-9_-]){re.escape(other)}(?![A-Za-z0-9_-])")
        for line in text.splitlines():
            if SKILL_TOOL_CALL.search(line) and word.search(line):
                problems.append(f"{rel}: calls {other} with the Skill tool, but it has disable-model-invocation: true")
                break

    for m in GUIDES_PATH.finditer(text):
        if not m.group(0).startswith("~/dotfiles/claude/guides/"):
            problems.append(f"{rel}: guides referenced as {m.group(0)!r}, not by ~/dotfiles/claude/guides/...")

    for skill, ref in CROSS_REFERENCE.findall(text):
        other_dir = os.path.join(repo, "claude", "skills", skill)
        if not os.path.isdir(other_dir):
            problems.append(f"{rel}: `{skill}`の`{ref}` names a skill that does not exist")
        elif not os.path.exists(os.path.join(other_dir, ref)):
            problems.append(f"{rel}: `{skill}`の`{ref}` does not exist")
    # Its references/ path belongs to the other skill, so it is not checked again as this skill's.
    for span in CODE_SPAN.findall(CROSS_REFERENCE.sub("", text)):
        for word in span.split():
            if not word.startswith(SKILL_FOLDERS + ("~/",)):
                continue
            # A placeholder is skipped only under tasks/; one under references/ is still checked.
            if word.startswith("tasks/") and PLACEHOLDER.search(word):
                continue
            target = resolve(word, skill_dir, repo)
            if target and not os.path.exists(target):
                problems.append(f"{rel}: {word} does not exist ({os.path.relpath(target, repo)})")

    for skill, section in SECTION_REF.findall(text):
        other = os.path.join(repo, "claude", "skills", skill, "SKILL.md")
        if not os.path.exists(other):
            continue  # agents, other repositories' skills (pr-review) and the like
        with open(other, encoding="utf-8") as f:
            other_text = CODE_FENCE.sub("", f.read())
        names = HEADING.findall(other_text) + STEP_LABEL.findall(other_text)
        if not any(section in n for n in names):
            problems.append(f"{rel}: `{skill}`の「{section}」 has no matching heading or step in {skill}")
    return problems


class SkillLintTest(unittest.TestCase):
    def test_current_skills_pass(self):
        files = skill_files(REPO)
        # No files would mean the glob broke, not that every skill is clean.
        self.assertGreater(len(files), 0)
        for path in files:
            with self.subTest(os.path.relpath(path, REPO)):
                self.assertEqual(lint(path, REPO), [])

    # A clean sample: every check has something to look at, and each case below breaks one thing.
    GOOD = (
        "---\nname: sample\ndescription: Use when asked to test.\n---\n\n"
        "# Sample\n\nTests a sample.\n\n## 手順\n\n1. 準備: set up.\n\n"
        "Follow `~/dotfiles/claude/guides/style.md` and `references/a.md`, then `sample`の「手順」.\n\n"
        "## 返すもの\n\n- The result.\n"
    )

    def lint_sample(self, text, name="sample"):
        with tempfile.TemporaryDirectory() as repo:
            skill_dir = os.path.join(repo, "claude", "skills", name)
            os.makedirs(os.path.join(skill_dir, "references"))
            os.makedirs(os.path.join(skill_dir, "tasks"))
            os.makedirs(os.path.join(repo, "claude", "guides"))
            open(os.path.join(skill_dir, "references", "a.md"), "w").close()
            open(os.path.join(skill_dir, "tasks", "t.md"), "w").close()
            open(os.path.join(repo, "claude", "guides", "style.md"), "w").close()
            other_dir = os.path.join(repo, "claude", "skills", "other")
            os.makedirs(os.path.join(other_dir, "references"))
            open(os.path.join(other_dir, "references", "b.md"), "w").close()
            with open(os.path.join(other_dir, "SKILL.md"), "w", encoding="utf-8") as f:
                f.write("---\nname: other\n---\n\n# Other\n\n## 手順\n\n```\n## 例の見出し\n```\n")
            manual_dir = os.path.join(repo, "claude", "skills", "manual")
            os.makedirs(manual_dir)
            with open(os.path.join(manual_dir, "SKILL.md"), "w", encoding="utf-8") as f:
                f.write("---\nname: manual\ndescription: Use when asked.\ndisable-model-invocation: true\n---\n")
            path = os.path.join(skill_dir, "SKILL.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            return lint(path, repo)

    def test_allowed_forms_pass(self):
        description = "description: Use when asked to test."
        cases = [
            ("the clean sample", self.GOOD),
            ("a user phrase in quotes", self.GOOD.replace(description, 'description: Use when asked ("テストして").')),
            ("a heading name in parentheses", self.GOOD.replace(description, "description: Use for checks (実機 included).")),
            ("a symbol such as an em dash", self.GOOD.replace(description, "description: Use when testing — locally.")),
            ("a reference to a numbered step label", self.GOOD + "Then `sample`の「準備」.\n"),
            ("a name in YAML quotes", self.GOOD.replace("name: sample", 'name: "sample"')),
            ("another skill's references file", self.GOOD + "Use `other`の`references/b.md`.\n"),
            ("its own tasks file", self.GOOD + "Read `tasks/t.md`.\n"),
            ("a placeholder for a tasks file", self.GOOD + "Read `tasks/<カテゴリ>.md`.\n"),
            ("another skill's tasks file", self.GOOD + "Use `sample`の`tasks/t.md`.\n"),
            ("a project's own .claude/rules", self.GOOD + "Follow `.claude/rules/testing.md` if the project has it.\n"),
            ("a description of exactly 300 characters", self.GOOD.replace(description, "description: " + "a" * 300)),
            ("a manual-only skill named without the Skill tool", self.GOOD + "Suggest `manual` to the user.\n"),
            ("a longer skill name that contains a manual-only one", self.GOOD + "Skillツールでmanual-moreを起動する.\n"),
            ("a manual-only skill with a negated Skill tool", self.GOOD + "検証用スキルがあればその手順に従い(Skillツールでは呼ばない)、無ければ`/manual`での作成を提案する.\n"),
            ("a step that depends on what the user asked for", self.GOOD.replace("set up.", "ユーザーが頼んだときだけ set up.")),
            ("a step of showing the user something", self.GOOD.replace("Tests a sample.", "結果をユーザーに見せるときだけ整形する。")),
            ("a role that asks the user for something", self.GOOD.replace("Tests a sample.", "確認をユーザーに求めるときだけ止まり、ほかは続けて進める。")),
            ("a description of when the user asks", self.GOOD.replace("when asked to test", "when the user asks to test")),
            ("a heading inside a code fence", self.GOOD.replace("set up.\n", "set up.\n\n```\n## Title\n```\n")),
        ]
        for why, text in cases:
            with self.subTest(why):
                self.assertEqual(self.lint_sample(text), [])
        for title, count in (("# How to Deploy", 0), ("# How to deploy", 1)):
            self.assertEqual(len(shape_problems(self.GOOD.replace("# Sample", title), "how-to-deploy", "")), count, title)

    def test_each_check_catches_its_violation(self):
        description = "description: Use when asked to test."
        cases = [
            ("name differs from the directory", self.GOOD.replace("name: sample", "name: other"), "frontmatter name"),
            ("Japanese outside quotes and parentheses", self.GOOD.replace("Use when", "テスト時に use when"), "has Japanese"),
            ("guides by a relative path", self.GOOD + "See `claude/guides/style.md`.\n", "guides referenced"),
            ("guides under ~/.claude", self.GOOD + "See `~/.claude/guides/style.md`.\n", "guides referenced"),
            ("missing references file", self.GOOD + "See `references/missing.md`.\n", "does not exist"),
            ("missing tasks file", self.GOOD + "Read `tasks/missing.md`.\n", "does not exist"),
            ("a tasks file missing from another skill", self.GOOD + "Use `other`の`tasks/t.md`.\n", "does not exist"),
            ("missing ~/ path", self.GOOD + "See `~/.claude/skills/sample/references/gone.md`.\n", "does not exist"),
            ("name in neither a heading nor a step label", self.GOOD + "Run `sample`の「存在しない節」.\n", "no matching heading"),
            ("Japanese in a description wrapped in YAML quotes", self.GOOD.replace(description, 'description: "テスト時に使う"'), "has Japanese"),
            ("a heading only inside a code fence", self.GOOD + "Run `other`の「例の見出し」.\n", "no matching heading"),
            ("a file missing from the other skill's references", self.GOOD + "Use `other`の`references/a.md`.\n", "does not exist"),
            ("a references file of a skill that does not exist", self.GOOD + "Use `typo`の`references/b.md`.\n", "names a skill"),
            ("guides by a bare guides/ path", self.GOOD + "See `guides/style.md`.\n", "guides referenced"),
            ("a manual-only skill called with the Skill tool", self.GOOD + "Call `manual` with the Skillツール.\n", "disable-model-invocation"),
            # \w matches Japanese, so the name's boundary must hold next to Japanese text too.
            ("a manual-only skill after Japanese text", self.GOOD + "Skillツールでmanualを起動する.\n", "disable-model-invocation"),
            ("a manual-only skill before Japanese text", self.GOOD + "manualスキルをSkillツールで呼ぶ.\n", "disable-model-invocation"),
            ("a negated and a real Skill tool call on one line", self.GOOD + "Skillツールでは呼ばず、Skillツールでmanualを起動する.\n", "disable-model-invocation"),
            ("a negation that the rest of its clause turns into a call", self.GOOD + "manualを起動するにはSkillツールを使わないといけない.\n", "disable-model-invocation"),
            ("a description of 301 characters", self.GOOD.replace(description, "description: " + "a" * 301), "over 300"),
            ("over the size limit", self.GOOD + "x" * (MAX_CHARS - len(self.GOOD) + 1), "over 6000"),
            ("a Japanese H1", self.GOOD.replace("# Sample", "# サンプル"), "Title Case"),
            ("no role under the H1", self.GOOD.replace("Tests a sample.\n\n", ""), "states the role"),
            ("a section of steps without numbers", self.GOOD.replace("1. 準備", "- 準備"), "no numbered step"),
            ("no 返すもの", self.GOOD.replace("## 返すもの\n\n- The result.\n", ""), "filled-in"),
            *[("a start condition in the role", self.GOOD.replace("Tests a sample.", role), "in prose") for role in (
                "ユーザーが頼んだときだけ使う。", "ユーザーに頼まれたときだけ使う。", "ユーザーは直接呼び出さない。", "ユーザーが依頼した場合に限り使う。")],
            ("a start condition in the description", self.GOOD.replace("Use when asked", "Use only when the user asks"), "in prose"),
        ]
        for why, text, expected in cases:
            with self.subTest(why):
                problems = self.lint_sample(text)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(expected, problems[0])

    def test_name_must_be_kebab_case(self):
        # The directory has the same name, so only the kebab-case check can catch it.
        problems = self.lint_sample(self.GOOD.replace("name: sample", "name: Sample_Skill").replace("# Sample", "# Sample_Skill"), name="Sample_Skill")
        self.assertEqual(len(problems), 1, problems)
        self.assertIn("kebab-case", problems[0])

    def test_frontmatter_is_read_as_yaml(self):
        # Claude Code reads the frontmatter as YAML, so what YAML rejects or reads differently is a violation.
        description = "description: Use when asked to test."
        cases = [
            ("an unclosed quote", self.GOOD.replace(description, 'description: "Use when asked to test.'), "not valid YAML at line 3"),
            ("': ' inside an unquoted value", self.GOOD.replace(description, "description: Use when: testing."), "not valid YAML at line 3"),
            ("a continuation line indented with a tab", self.GOOD.replace(description, "description: Use when\n\tasked to test."), "not valid YAML"),
            ("no closing ---", self.GOOD.replace("---\n\n# Sample", "\n# Sample"), "no closing ---"),
            ("description: null", self.GOOD.replace(description, "description: null"), "description is missing"),
            ("a date that does not exist", self.GOOD.replace(description, description + "\ncreated: 2024-02-30"), "not valid YAML"),
        ]
        for why, text, expected in cases:
            with self.subTest(why):
                problems = self.lint_sample(text)
                self.assertEqual(len(problems), 1, problems)
                self.assertIn(expected, problems[0])
        with self.subTest("a trailing comment"):
            self.assertEqual(self.lint_sample(self.GOOD.replace("name: sample", "name: sample # x")), [])
