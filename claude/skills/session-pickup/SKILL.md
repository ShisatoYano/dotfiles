---
name: session-pickup
description: Use when the user asks to continue work an earlier session in the same directory left off ("続きから", "さっきの続き", "前のセッションの続きをやって"), including after the SessionStart reminder lists recent work notes. Starting a new task is `task-workflow`.
---

# Session Pickup

前のセッションの作業メモ(無ければセッションログ)から再開地点を組み立て、合意を得て続きの作業を渡す。作業メモの書式は`references/progress-record-format.md`。

## 再開地点の組み立て

1. 読むのは今の作業ディレクトリのメモとログだけにし、ほかのプロジェクトのものは指定されたときだけ読む。前回の記録を正とし、済んだ調査をやり直さない。疑うのは実際の状態と食い違う所だけ
2. `~/.local/state/claude-code/session-notes/`のうち、1行目が`cwd: <今の絶対パス>`のものを新しい順に見る(このセッションのものは除く)。候補が複数なら、更新時刻と`task:`行を示して`AskUserQuestion`で選んでもらう
3. メモが無いか足りない(最後の更新より後のコミットがある、次の一手が無いなど)なら、前のセッションのログ`~/.claude/projects/<slug>/<session_id>.jsonl`を読む。`<slug>`は絶対パスの英数字以外を`-`にしたもので、`ls ~/.claude/projects`で実在を確かめる。`<session_id>`はメモのファイル名で、メモが無ければ、このセッションを除いて更新が新しいログにする
4. ログは1つの`Explore`サブエージェントに(`model`は`haiku`を指定して)読ませる。返させるのは`~/.claude/skills/session-pickup/references/progress-record-format.md`の構成の要約と、最後のユーザーの指示・承認済みの方針・判断待ちの事項だけにする(ログ本文をメインに載せない)
5. メモの「コードの状態」にある各リポジトリで、`git -C <path>`の`branch --show-current`・`log --oneline -5`・`status --short`を確かめる
6. 再開地点(前回止まった所・引き継いだもの・実際の状態との食い違い・最初の一手)を示す。ユーザーの判断待ちだった事項があれば先に聞く

## 続きの作業

1. 合意を得たら、引き継いだ内容をこのセッションの作業メモに書いてから続ける(次の圧縮・引き継ぎに備えるため)
2. タスクの途中なら、`task-workflow`の止まった段から続ける: 方針が未承認なら「開始前の合意」、承認済みなら「作業」「後片付け」「レビュー」「修正」「ユーザーの判断」のうち止まった段。レビュー以降で止まっていたら、前のレビュー役はセッションをまたいで続けられないので、新しい`reviewer`エージェントで全体をレビューし直す
3. タスクでない作業は、メモの「次にやること」から続ける

## 返すもの

- 再開地点(前回止まった所・引き継いだもの・実際の状態との食い違い・最初の一手)
- 続ける段か、続ける「次にやること」
