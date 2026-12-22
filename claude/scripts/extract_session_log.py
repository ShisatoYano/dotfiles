#!/usr/bin/env python3
"""Print what a later session needs from a Claude Code session log.

    extract_session_log.py ~/.claude/projects/<slug>/<session_id>.jsonl > out.txt

One block per item, oldest first, headed `=== ログ行<n> <kind> ===` with the
line number in the log, and a last line `=== 抽出の末尾 ===` so a reader can
tell it has reached the end. Items are printed whole, however long, except for
system-reminder blocks, and heredoc bodies and result lines of git/gh calls as
described below:

- what the user typed: prompts, input queued while Claude was working, slash
  commands, `!` commands and their output, interrupts and the reason given
  when rejecting a tool
- AskUserQuestion: the questions with their options, and the results
- the assistant's text
- compaction summaries
- Bash calls that run git commit/push or a state-changing `gh pr` command: the
  whole command without its heredoc bodies, with the lines of the result that
  name commits, refs and PRs (the whole result when it failed)

Everything else is left out: meta input (skill bodies, hook feedback),
system-reminder blocks, task notifications, messages from other agents,
thinking, other tool calls and their results, and sidechains. A line that is
not valid JSON is reported in the output and on stderr, and skipped.
"""
import json
import re
import sys

END = "=== 抽出の末尾 ==="
REMINDER = re.compile(r"^<system-reminder\b[^>]*>.*?^</system-reminder\b[^>]*>[ \t]*\n?", re.M | re.S)
REJECTED = "The user doesn't want to proceed with this tool use"
# A heredoc body is data; what follows `<<EOF` on its line is still a command.
HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n.*?^[ \t]*\2[ \t]*$", re.M | re.S)
# Quoted text and comments are not commands, apart from `$(` in double quotes.
QUOTED = re.compile(r"""\\.|'[^']*'|"(?:\\.|[^"\\])*"|(?<![^\s;&|()])#[^\n]*""", re.S)
SUBSTITUTION = re.compile(r"(?<!\\)\$\([^()]*")
# git or gh where a command starts, so that an argument "git push" is not one.
OPERATION = re.compile(
    r"(?:^|[;&|(){\n])[ \t]*"
    r"(?:(?:then|do|else|elif|if|while|until|time|sudo|env|nohup|command|!)[ \t]+"
    r"|\w+=\S*[ \t]+|timeout[ \t]+\S+[ \t]+)*"
    r"(?:git(?:[ \t]+-[Cc][ \t]+\S+|[ \t]+--?[\w-]+(?:=\S+)?)*[ \t]+(?:commit|push)"
    r"|gh(?:[ \t]+(?:-R|--repo)(?:[ \t]+|=)\S+)*[ \t]+pr(?:[ \t]+(?:-R|--repo)(?:[ \t]+|=)\S+)*"
    r"[ \t]+(?:create|ready|merge|close|reopen|edit|comment|review))(?![\w-])"
)
RESULT_LINE = re.compile(
    r"^\[[^\]\n]+ [0-9a-f]{7,40}\]"
    r"|^\s*(?:[0-9a-f]+\.\.\.?[0-9a-f]+|\* \[new \w+\]|\+ |! \[|- \[deleted\]).*->"
    r"|^\s*- \[deleted\]|^[0-9a-f]{7,40} "
    r"|^(?:MERGED|OPEN|CLOSED)\b|/pull/\d+|[Pp]ull request \S*#\d+"
    r"|^(?:error|fatal):"
)


def content_text(content: object) -> str:
    if isinstance(content, str):
        return content
    parts = []
    for block in content or []:
        if block.get("type") == "text":
            parts.append(block.get("text", ""))
        elif block.get("type") == "image":
            parts.append("[画像]")
    return "\n".join(parts)


def tag(name: str, text: str) -> str:
    found = re.search(rf"<{name}>(.*?)</{name}>", text, re.S)
    return found.group(1).strip() if found else ""


def user_text(text: str) -> str:
    text = REMINDER.sub("", text).strip()
    if text.startswith(("<local-command-", "<bash-stdout>", "<bash-stderr>", "<task-notification>", "<agent-message")):
        return ""
    if text.startswith(("<command-name>", "<command-message>")):
        return f"{tag('command-name', text)} {tag('command-args', text)}".strip()
    if text.startswith("<bash-input>"):
        return f"! {tag('bash-input', text)}"
    return text


def shell_output(text: str) -> str:
    """What a `!` command of the user printed; the log holds it HTML-escaped."""
    parts = []
    for name, label in (("bash-stdout", "標準出力"), ("bash-stderr", "標準エラー")):
        found = re.search(rf"<{name}>(.*?)</{name}>", text, re.S)
        body = found.group(1).strip("\n") if found else ""
        if body:
            body = body.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&")
            parts.append(f"[{label}]\n{body}")
    return "\n".join(parts)


def git_operation(command: str) -> str:
    """The command without heredoc bodies if it runs git/gh operations, else ""."""
    command = HEREDOC.sub(r"\3", command)

    def mask(found: re.Match) -> str:
        if found[0].startswith("#"):
            return ""
        return "_" + "".join(SUBSTITUTION.findall(found[0]) if found[0].startswith('"') else [])

    bare = QUOTED.sub(mask, command.replace("\\\n", " "))
    return command.strip() if OPERATION.search(bare) else ""


def question_text(tool_input: dict) -> str:
    lines = []
    for q in tool_input.get("questions") or []:
        lines.append(f"Q: {q.get('question', '')}" + (" (複数選択可)" if q.get("multiSelect") else ""))
        lines += [f"  - {o.get('label', '')}: {o.get('description', '')}" for o in q.get("options") or []]
    return "\n".join(lines)


def operation_text(command: str, result: dict, entry: dict) -> str:
    output = REMINDER.sub("", content_text(result.get("content"))).strip()
    failed = bool(result.get("is_error"))
    if not failed:
        output = "\n".join(line for line in output.splitlines() if RESULT_LINE.search(line))
    lines = [f"$ {command}", f"結果: {'失敗' if failed else '成功'}"]
    tool_result = entry.get("toolUseResult")
    if isinstance(tool_result, dict) and tool_result.get("gitOperation"):
        lines.append(f"gitOperation: {json.dumps(tool_result['gitOperation'], ensure_ascii=False)}")
    if output:
        lines.append(output)
    return "\n".join(lines)


def extract(lines) -> tuple[list[tuple[int, str, str]], list[int]]:
    """(line number, kind, text) for each item, and the unreadable lines."""
    items, broken = [], []
    tools: dict[str, tuple[str, str]] = {}  # tool_use id -> (name, git/gh command)

    def add(number: int, kind: str, text: str) -> None:
        if text:
            items.append((number, kind, text))

    for number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
            if not isinstance(entry, dict):
                raise ValueError
        except ValueError:
            broken.append(number)
            add(number, "壊れた行", "JSON として読めないため飛ばした")
            continue
        if entry.get("isSidechain"):
            continue
        kind = entry.get("type")
        if kind == "attachment":
            attached = entry.get("attachment") or {}
            origin = (attached.get("origin") or {}).get("kind")
            if attached.get("type") == "queued_command" and origin == "human" and not attached.get("isMeta"):
                add(number, "ユーザー(途中入力)", user_text(content_text(attached.get("prompt"))))
            continue
        if kind not in ("user", "assistant"):
            continue
        content = (entry.get("message") or {}).get("content")
        blocks = content if isinstance(content, list) else []
        if kind == "assistant":
            for block in blocks:
                if block.get("type") == "text":
                    add(number, "アシスタント", block.get("text", "").strip())
                elif block.get("type") == "tool_use":
                    name, tool_input = block.get("name", ""), block.get("input") or {}
                    command = git_operation(tool_input.get("command", "")) if name == "Bash" else ""
                    tools[block.get("id")] = (name, command)
                    if name == "AskUserQuestion":
                        add(number, "AskUserQuestion 質問", question_text(tool_input))
            continue
        for block in blocks:
            if block.get("type") != "tool_result":
                continue
            name, command = tools.get(block.get("tool_use_id"), ("", ""))
            output = content_text(block.get("content"))
            if name == "AskUserQuestion":
                add(number, "AskUserQuestion 回答", REMINDER.sub("", output).strip())
                continue
            if block.get("is_error") and output.startswith(REJECTED):
                add(number, f"ユーザーが {name} の実行を拒否", REMINDER.sub("", output).strip())
            elif command:
                add(number, "git/gh", operation_text(command, block, entry))
        if any(b.get("type") == "tool_result" for b in blocks):
            continue
        if entry.get("isCompactSummary"):
            add(number, "圧縮の要約", REMINDER.sub("", content_text(content)).strip())
        elif not entry.get("isMeta") and (entry.get("origin") or {}).get("kind") in (None, "human"):
            typed = content_text(content)
            if REMINDER.sub("", typed).strip().startswith(("<bash-stdout>", "<bash-stderr>")):
                add(number, "ユーザーの ! コマンドの出力", shell_output(typed))
            else:
                add(number, "ユーザー", user_text(typed))
    return items, broken


def main() -> None:
    if len(sys.argv) != 2:
        sys.exit("usage: extract_session_log.py LOG.jsonl")
    try:
        with open(sys.argv[1], encoding="utf-8", errors="replace") as log:
            items, broken = extract(log)
    except OSError as e:
        sys.exit(f"extract_session_log: {e}")
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for number, kind, text in items:
        print(f"=== ログ行{number} {kind} ===\n{text}\n")
    print(END)
    if broken:
        print(f"extract_session_log: 読めない行を飛ばした: {', '.join(map(str, broken))}", file=sys.stderr)


if __name__ == "__main__":
    main()
