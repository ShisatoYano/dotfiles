---
name: session-pickup
description: Use when the user asks to continue work an earlier session in the same directory left off ("続きから", "さっきの続き", "前のセッションの続きをやって"), including after the SessionStart reminder lists recent work notes. Starting a new task is `task-workflow`.
---

# Session Pickup

前のセッションの作業メモ(無ければセッションログ)から再開地点を組み立て、合意を得て続きの作業を渡す。作業メモの書式は`references/progress-record-format.md`。

## 再開地点の組み立て

1. 読むのは今の作業ディレクトリのメモとログだけにし、ほかのプロジェクトのものは指定されたときだけ読む。前回の記録を正とし、済んだ調査をやり直さない。疑うのは実際の状態と食い違う所だけ
2. `~/.local/state/claude-code/session-notes/`のうち、1行目が`cwd: <今の絶対パス>`のものを新しい順に見る(このセッションのものは除く)。候補が複数なら、更新時刻と`task:`行を示して`AskUserQuestion`で選んでもらう
3. メモが無いか足りない(最後の更新より後のコミットがある、次の一手が無いなど)なら、前のセッションのログ`~/.claude/projects/<slug>/<session_id>.jsonl`で補う。`<slug>`は絶対パスの英数字以外を`-`にしたもので、`ls ~/.claude/projects`で実在を確かめる。`<session_id>`はメモのファイル名で、メモが無ければ、このセッションを除いて更新が新しいログにする
4. ログは`~/dotfiles/claude/scripts/extract_session_log.py <ログ> > <スクラッチパッド>/session-log.txt`で抽出し、1つの`Explore`サブエージェントに(`model`は`haiku`を指定して)抽出結果を要約させる(ログを直接読ませると、回答の読み飛ばしや切り詰めが起きるため)。プロンプトには抽出結果の絶対パスと、`~/.claude/skills/session-pickup/references/log-summary-brief.md`を読んで従うことを書く。メインは返ってきた要約を使い、ログと抽出結果を読み込まない
5. メモの「コードの状態」にある各リポジトリで、`git -C <path>`の`branch --show-current`・`log --oneline -5`・`status --short`を確かめる。`CronList`(遅延ツールなので`ToolSearch`で読み込む)も確かめ、前のメモを指す job や重複した見張りの job は`CronDelete`で止める
6. 再開地点(前回止まった所・引き継いだもの・実際の状態との食い違い・最初の一手)を示す。ユーザーの判断待ちだった事項があれば先に聞く

## 続きの作業

1. 合意を得たら、引き継いだ内容をこのセッションの作業メモに書いてから続ける(次の圧縮・引き継ぎに備えるため)
2. タスクの途中なら、`task-workflow`の止まった段から続ける: 方針が未承認なら「開始前の合意」、承認済みなら「作業」「後片付け」「レビュー」「修正」「ユーザーの判断」のうち止まった段。レビュー以降で止まっていたら、前のレビュー役はセッションをまたいで続けられないので、新しい`reviewer`エージェントで全体をレビューし直す
3. タスクでない作業は、メモの「次にやること」から続ける

## 返すもの

- 再開地点(前回止まった所・引き継いだもの・実際の状態との食い違い・最初の一手)
- 続ける段か、続ける「次にやること」
