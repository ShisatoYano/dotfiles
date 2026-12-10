---
name: session-pickup
description: Use when the user asks to continue work an earlier session in the same directory left off ("続きから", "さっきの続き", "前のセッションの続きをやって"), including after the SessionStart reminder lists recent work notes. Starting a new task is `task-workflow`.
---

# Session Pickup

前のセッションが残した作業メモ(無ければセッションログ)から再開地点を組み立て、合意を得て続きの作業を対応するSkillへ渡す。作業メモは`~/.claude/CLAUDE.md`の「運用」の決まりで各セッションが区切りごとに更新しているもの。

## 前提

- 読むのは今の作業ディレクトリのメモとログだけ。ほかのプロジェクトのものは、ユーザーに指定されたときだけ読む
- 前回の記録の扱いは`~/dotfiles/claude/principles/externalize-state-for-resumption.md`に従う

## 再開地点の組み立て

1. 作業メモを探す: `~/.local/state/claude-code/session-notes/`のうち、1行目が`cwd: <今の作業ディレクトリの絶対パス>`のものを更新の新しい順に見る(このセッションのメモは除く)。候補が複数あれば、更新時刻と`task:`行を示して`AskUserQuestion`で選んでもらう
2. メモが無いか、内容が足りない(最後の更新より後のコミットがある、次の一手が書かれていない等)なら、前のセッションのログ`~/.claude/projects/<slug>/<session_id>.jsonl`(`<slug>`は作業ディレクトリの絶対パスの英数字以外を`-`にしたもの。`ls ~/.claude/projects`で実在を確かめる。メモのファイル名が`<session_id>`。メモが無ければ、このセッションを除いて更新が新しいもの)を1つの`Explore`サブエージェントに読ませる。経緯の読み取りに判断が要るので`model`は呼び出し元と同じもの(Fableの扱いは`~/dotfiles/claude/guides/skill-authoring.md`の「サブエージェントへの委譲」)を明示し、返させるのは`~/.claude/skills/notion-task-workflow/references/progress-record-format.md`の構成の要約と、最後のユーザーの指示・承認済みの方針・ユーザーの判断待ちだった事項だけにする(ログ本文をメインに載せない)
3. 実際の状態と突き合わせる: メモの「コードの状態」にあるリポジトリごとに、`git -C <path>`で`branch --show-current`・`log --oneline -5`・`status --short`を確かめる。メモに無いコミットや未コミットの変更は`~/dotfiles/claude/principles/respect-unowned-changes.md`に従う
4. 再開地点を提示する: 前回どこで止まったか、引き継いだもの、実際の状態との食い違い、最初の一手。ユーザーの判断待ちだった事項があれば、先にそれを聞く

## 続きの作業

1. 合意を得たら、引き継いだ内容をこのセッションの作業メモに書いてから続ける(次の圧縮・引き継ぎに備えるため)
2. タスクの途中なら`task-workflow`の該当工程から続ける: 方針が承認済みなら「委譲」(単独時は`task-execution`)、未承認なら「方針と完了条件の提示・承認」から。タスクでない作業は、メモの「次にやること」から続ける
