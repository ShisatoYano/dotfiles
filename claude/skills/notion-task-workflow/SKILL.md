---
name: notion-task-workflow
description: Use to record progress on a Notion task ("進捗記録して", or when pausing it), mark one complete ("タスク完了"), or write the day's summary to daily-task-logs, asked for or when the user says the day is over ("今日の業務はこれで終了です"; ask first). Starting a task is `task-workflow`.
---

# Notion Task Workflow

Notion のタスクページを軸に、進捗記録、タスク完了、終業時のまとめを行う。

## 準備

1. Notion へは公式リモート MCP(`mcp__notion__*`)で触り、専用スクリプトは使わない。MCP が未登録なら`claude mcp add --transport http notion https://mcp.notion.com/mcp --scope user`の実行を、未認証なら`/mcp`での認証をユーザーに促す
2. タスク DB の URL・データソース ID はスキルに書かず、手元の`~/.claude/notion-tasks.json`(`{"database": "<DBのURL>", "data_source": "collection://..."}`。dotfiles に入らないので業務の URL を書いてよい)から読む。auto memory はサブエージェントや別リポジトリのセッションに渡らないので、メモリに頼らない
3. `notion-tasks.json`が無いか`fetch`で解決できなければ、ユーザーに確認するか Notion 検索で探し、内容を示して承認を得てからファイルに書く
4. プロパティ(`担当者`・`優先度`・`期限`・`ステータス`・`種類`)の名前や値が食い違えば、Notion MCP でスキーマ(名前・型・完了に当たる値)を確かめ直す
5. 日次まとめは`nb`の notebook`daily-task-logs`に、`references/daily-log-write.md`の手順で保存する

## 進捗記録

1. 材料はこのセッションの作業メモにする
2. 対象タスクは会話から決め、不明ならタスク名か URL をユーザーに確認するか Notion 検索で決める
3. ページを取得し、既存の進捗記録(前回の現状セクションか、旧形式の日付ごとの追記)と今回の作業を統合して、`session-pickup`の`references/progress-record-format.md`の書き方で`## 現状 (<YYYY-MM-DD> 時点)`の1セクションを作る。進捗は最新状態の1セクションに置き換える(旧内容は Notion のページ履歴から戻せる)
4. 作ったセクションと、置き換えで消える範囲(削除する見出し)をユーザーに示し、承認を得てから置き換える。置き換えるのは進捗部分だけで、進捗以外の内容は残す
5. 置き換えた後にページを取得し直して反映を確かめる
6. 中断が理由なら、要点を`daily-task-logs`の当日ファイルに`## 途中経過(<HH:MM>、中断)`で書き、同じ日の同じタスクの途中経過は差し替える。詳細は Notion ページに任せ、再開に要る次の一手と環境の注意だけを書く。翌日以降は`references/task-sources.md`の「前回までの進捗」としてこれを読む

## タスク完了

1. 完了時の最終まとめ(実施内容・成果物へのリンク)を、`## 完了まとめ (<YYYY-MM-DD>)`のセクションとして作る
2. `ステータス`は通常`Done`にする。成功の完了でなければ`Stale`・`Cancel`など合う値をユーザーに確認する
3. まとめ・消える範囲・ステータスの値を示し、承認を得てから置き換えとステータスの更新を行う

## 終業時のまとめ

1. 終業を示す発言(「今日の業務はこれで終了です」)では勝手に作らず、「今日のまとめを作成しましょうか」と先に確認する。明示的に「まとめ作って」と頼まれたら、この確認は要らない
2. その日のタスクは会話の記憶に頼らず(別セッションから呼ばれる前提)、`担当者`=`me`の rows 取得(ステータスの条件なし)と担当者の検証で取り、`Last edited time`が今日のものに絞る
3. `~/.claude/task-sources.json`で`github`のリポジトリは、`gh issue list --repo <owner/repo> --assignee @me --state all --search "updated:>=<今日>" --json number,title,url,state`で今日触った Issue も拾う
4. 拾った各タスクの状態(完了・進行中・ブロック)を集計する
5. まとめを`references/daily-log-write.md`で保存する。当日の途中経過はまとめに統合してファイル全体を置き換え、最新のまとめだけを残す

## 返すもの

- 進捗記録: 置き換えたセクションと、取得し直して確かめた結果
- タスク完了: 完了まとめと、更新したステータスの値
- 終業時のまとめ: 集計と、保存した`daily-task-logs`のファイル
