#!/usr/bin/env python3
"""Stop hook that shows the user the git changes git-ops-journal.py journaled
since the last report, each with the command that undoes it, and the branch
each repository is on now against the one it was on at the session's start.

Principles: 原則4「人間をボトルネックにさせない」

Root cause this guards against: once branch switches, pushes and PR creation
run without per-call approval, the user no longer sees each one; a wrong base,
a push of the wrong commits or a repository left on another branch would go
unnoticed. Reporting at the end of every turn that changed something keeps
each change in front of the user while it is still cheap to undo.

A systemMessage, not a block: having the model repeat the list buried its
completion report. Built before the count is saved, so an error leaves the
entries unreported; any error fails open (exit 0, no output).

Says nothing while the cwd is a temporary directory (temp_dirs.py), leaving the
entries to a later stop.
"""
import json
import os
import shlex
import sys

import git_ops_state as state
import temp_dirs

MESSAGE = (
    "このターンの git 操作と取り消し方です。取り消すかはユーザーが決めます。"
    "force push・リモートブランチの削除はhookで止まるので、`!<コマンド>` で実行してください。\n\n"
    "{entries}\n\n今の状態:\n{status}"
)
REBASE_NOTE = "セッション開始時に rebase 中だった(か記録がない)ため、戻すコマンドは出しません。git status で確かめ、その rebase は abort しないでください"


def short(sha: str | None) -> str:
    return sha[:8] if sha else "(なし)"


def q(word: str) -> str:
    return shlex.quote(word)


def back_to(branch: str | None, head: str | None) -> str:
    """switch arguments returning to a branch, or to the commit when it was detached."""
    return q(branch) if branch else f"--detach {head}" if head else "<元のブランチ>"


def return_command(repo: str | None, detached: bool, branch: str | None, head: str | None) -> tuple[str, str]:
    """The command returning to a branch or commit, and a note on what it discards.
    git refuses to switch while a rebase is stopped, so a HEAD it detached is returned by aborting it."""
    g = f"git -C {q(repo)}" if repo else "git"
    switch = f"{g} switch {back_to(branch, head)}"
    rebase = state.stopped_rebase(repo) if repo and detached else None
    if not rebase:
        return switch, ""
    to_branch, to_head = rebase
    there = to_branch == branch and (branch is not None or to_head == head)
    abort = f"{g} rebase --abort"
    return abort if there else f"{abort} && {switch}", "(rebase 停止後の競合の解消と commit、追跡ファイルの未コミットの変更(add した新規ファイルを含む)は破棄されます)"


def rebase_predates(repo: str | None, start: dict) -> bool:
    """Whether a rebase may be older than the session, and so not ours to abort.
    A start recorded without the state counts as one while a rebase is stopped: only then can aborting lose work."""
    recorded = start.get(repo, {}).get("rebasing")
    return recorded if recorded is not None else bool(repo) and state.is_rebasing(repo)


def push_url(g: str, e: dict) -> str:
    """The push URL as a command's word, asked of git for a named remote so a token in it is not shown."""
    if e["remote"] in (state.git(e["repo"], "remote") or "").split():
        return f'"$({g} remote get-url --push {q(e["remote"])})"'
    return q(state.push_urls(e["repo"], e["remote"])[0])


def no_push_command(e: dict) -> str:
    """Why no command can safely undo this push, "" when one can."""
    if e.get("moved"):
        return "呼び出し中にpush先の設定が変わり、push前の値を確かめられていないため"
    count = e.get("destinations", 0)
    if count > 1:
        return "push先が複数あるため"
    if count:  # the command names the remote, so it goes where git would push now
        urls = state.push_destinations(*state.remote_urls(e["repo"], e["remote"]))
        if not urls or len(urls) != count:
            return "push後にpush先の設定が変わったため"
        if not state.reads_as_written(e["repo"], urls[0]):
            return "push先のURLがinsteadOfでもう一度書き換えられて読めないため"
    if "fetched" in e:
        return (
            f"push先とfetch元のURLが違い、呼び出し中に取り込んだ {short(e['fetched'])} と呼び出し前の {short(e['before'])} の"
            "どちらをpushが置き換えたか分からないため"
        )
    return ""


def describe(e: dict, start: dict) -> str:
    repo, op = e.get("repo"), e["op"]
    g = f"git -C {q(repo)}" if repo else "git"
    if op == "create_branch":
        delete = f"{g} branch -D {q(e['branch'])}"
        undo = f"{g} switch {back_to(e.get('from_branch'), e.get('from_head'))} && {delete}" if e.get("checked_out") else delete
        return f"ブランチ作成 {e['branch']}({short(e['head'])}、作成時のブランチ: {e.get('from_branch') or 'detached'}) / 取り消し: `{undo}`"
    if op == "switch":
        times = f"({e['count']}回)" if e.get("count", 1) > 1 else ""
        if e.get("from") and e.get("from") == e.get("to"):
            return f"切替{times} 最後は元の {e['from']} に戻っています(取り消し不要)"
        if rebase_predates(repo, start):
            return f"切替{times} {e.get('from') or 'detached'} → {e.get('to') or 'detached'} / {REBASE_NOTE}"
        undo, note = return_command(repo, not e.get("to"), e.get("from"), e.get("from_head"))
        return f"切替{times} {e.get('from') or 'detached'} → {e.get('to') or 'detached'} / 取り消し: `{undo}`{note}"
    if op == "push":
        ref = f"{e['remote']}:{e['branch']}"
        reason = no_push_command(e)
        if reason:
            return f"push {ref} → {short(e['after'])} / {reason}、取り消しコマンドは出しません。`{g} remote -v` のpush先を確かめてから戻し方を決めてください"
        source = push_url(g, e) if e.get("destinations") else q(e["remote"])
        if not e.get("verified"):
            origin = "追跡refの値で、push先の値とは限りません" if e.get("destinations") else "最後のfetch時点の値"
            return (
                f"push {ref} → {short(e['after'])} / リモートに問い合わせられず、push前のSHA({short(e.get('before'))}は{origin})を確かめられていません。"
                f"取り消すなら `{g} ls-remote {source}` でリモートを確かめてから戻し方を決めてください"
            )
        if e.get("before"):
            undo = f"{g} push --force-with-lease={q(e['branch'] + ':' + e['after'])} {q(e['remote'])} {q(e['before'] + ':refs/heads/' + e['branch'])}"
            if repo and not state.is_local_commit(repo, e["before"]):
                undo = f"{g} fetch {source} {e['before']} && {undo}"
            return f"push {ref} {short(e['before'])} → {short(e['after'])} / 取り消し: `{undo}`"
        return f"push {ref}(新規、{short(e['after'])}) / 取り消し: `{g} push {q(e['remote'])} --delete {q(e['branch'])}`"
    if op == "worktree_add":
        return f"worktree作成 {e['path']} / 取り消し: `{g} worktree remove {q(e['path'])}`"
    if op == "pr_create":
        return f"PR作成 {e['url']} / 取り消し: `gh pr close {e['url']}`(本文の修正は `gh pr edit {e['url']} --body-file <file>`)"
    return json.dumps(e, ensure_ascii=False)


def merge_switches(entries: list[dict]) -> list[dict]:
    """One switch per repository: where the first switch left from, where the last one went."""
    merged, first = [], {}
    for e in entries:
        if e["op"] != "switch":
            merged.append(e)
        elif e.get("repo") not in first:
            first[e.get("repo")] = dict(e, count=1)
            merged.append(first[e.get("repo")])
        else:
            first[e.get("repo")].update(to=e.get("to"), count=first[e.get("repo")]["count"] + 1)
    return merged


def status_lines(entries: list[dict], start: dict) -> list[str]:
    lines = []
    for repo in dict.fromkeys(e.get("repo") for e in entries):
        if not repo or not os.path.isdir(repo):
            continue
        now = state.git(repo, "symbolic-ref", "--quiet", "--short", "HEAD")
        first = start.get(repo, {})
        if now == first.get("branch") and (now or state.git(repo, "rev-parse", "HEAD") == first.get("head")):
            lines.append(f"- {repo}: 今のブランチ {now or 'detached'}(セッション開始時と同じ)")
        elif rebase_predates(repo, start):
            lines.append(f"- {repo}: 今のブランチ {now or 'detached'}(セッション開始時は {first.get('branch') or 'detached'}。{REBASE_NOTE})")
        else:
            undo, note = return_command(repo, not now, first.get("branch"), first.get("head"))
            lines.append(f"- {repo}: 今のブランチ {now or 'detached'}(セッション開始時は {first.get('branch') or 'detached'}。戻すなら `{undo}`{note})")
    return lines


def main() -> int:
    try:
        data = json.load(sys.stdin)
        session = data.get("session_id")
        if not session or temp_dirs.is_temp_trial(data.get("cwd"), state.STATE_DIR):
            return 0
        journal = state.read_journal(session)
        meta = state.load_json(state.meta_path(session), {})
        new = journal[meta.get("reported", 0) :]
        if not new:
            return 0
        start = meta.get("start", {})
        by_repo = {}
        for e in merge_switches(new):
            by_repo.setdefault(e.get("repo") or "(リポジトリの外)", []).append(f"- {describe(e, start)}")
        entries = "\n".join(f"[{repo}]\n" + "\n".join(lines) for repo, lines in by_repo.items())
        status = "\n".join(status_lines(new, start)) or "- (確かめるリポジトリなし)"
        meta["reported"] = len(journal)
        state.save_json(state.meta_path(session), meta)
    except Exception:
        return 0
    print(json.dumps({"systemMessage": MESSAGE.format(entries=entries, status=status)}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
