---
name: notion-task-workflow
description: Use to record progress on a Notion task ("進捗記録して", or when pausing it), mark one complete ("タスク完了"), or write the day's summary to daily-task-logs, asked for or when the user says the day is over ("今日の業務はこれで終了です"; ask first). Choosing tasks is `daily-task-workflow`.
---

# Notion Task Workflow

Notion上の担当タスクページを軸にした業務フロー(作業中の進捗記録 → タスク完了 → 終業時のまとめ)を支援する。その日どのタスクに取り組むかの選定は`daily-task-workflow` Skill(の`task-planning`サブステップ)が行う。

## 前提

- Notionへのアクセスは公式リモートMCP(`mcp__notion__*`ツール)経由で行う。専用スクリプトは使わない。MCPサーバーが未登録の場合は`claude mcp add --transport http notion https://mcp.notion.com/mcp --scope user`の実行を、登録済みだが未認証の場合は`/mcp`での認証をユーザーに促す
- タスクDB(ユーザーが日常的に更新するプロパティは`担当者`・`優先度`・`期限`・`ステータス`。加えて`種類`が`Issue (Fix)`の場合は不具合系タスクを表す)のURL/データソースIDはこのSkillにハードコードせず、手元のファイル`~/.claude/notion-tasks.json`(`{"database": "<DBのURL>", "data_source": "collection://..."}`。dotfilesに入らないので業務のURLを書いてよい)から読む(サブエージェントや別リポジトリのセッションにはauto memoryが渡らないため、メモリには頼らない)。ファイルが無い、または`fetch`で解決できなければ、ユーザーに確認するかNotion検索で探し、内容を示して承認を得てからファイルに書く。プロパティ名や値がここに書いた内容と食い違う場合は、対象データベースをNotion MCPで検索してスキーマ(実際のプロパティ名・型、ステータスの完了に相当する値)を確認し直す。DB側の変更に追従できなくなるのを避けるため
- 日次まとめの保存にはこのdotfilesの`nb`(ノート管理CLI)のnotebook`daily-task-logs`を使う。書き込みは`references/daily-log-write.md`の手順で行う
- Notionページへの書き込み(進捗記録・ステータス更新)は、承認を得てから実行する(`~/dotfiles/claude/guides/write-approval.md`参照)
- 進捗は`externalize-state-for-resumption`に従い最新状態の1セクションに置き換える。書き方は`references/progress-record-format.md`に従う(旧内容はNotionのページ履歴から戻せる)

## サブワークフロー1: 進捗記録(progress-record)

トリガー例: 「進捗記録して」。加えて、Notionタスクに紐づく作業をユーザーの指示で途中で止める際(`task-workflow`の「タスクの記録」の1)も、この手順でNotionページに残す。材料にはこのセッションの作業メモ(`~/.claude/CLAUDE.md`の「運用」)を使う。

1. 対象タスクを特定する。会話内で明らかならそれを使う。不明なら、タスク名やNotionページURLをユーザーに確認するか、Notion検索で解決する
2. 対象ページを取得し、既存の進捗記録(前回の`現状`セクション、または旧形式の日付ごとの追記)と今回の作業内容を統合して、`references/progress-record-format.md`の構成で最新状態の`現状`セクションを作る
3. 作ったセクションと、置き換えで消える範囲(どの見出しを削除するか)をユーザーに提示し、承認を得てから対象タスクのNotionページの進捗部分を置き換える(進捗以外の内容は残す)。置き換え後にページを取得し直して反映を確認する
4. 中断が理由の場合、3の要点を`daily-task-logs`の当日ファイルにも`## 途中経過(<HH:MM>、中断)`という見出しで書く。同じ日に同じタスクの途中経過がすでにあれば差し替える。詳細はNotionページを参照する形にし、再開に必要な次の一手と環境の注意だけを書く。手順は`references/daily-log-write.md`。翌日以降の`task-workflow`の「事前準備」の4がこれを読む

## サブワークフロー2: タスク完了(task-complete)

トリガー例: 「タスク完了」

1. 完了時の最終まとめ(実施内容・成果物へのリンクなど)を、`references/progress-record-format.md`の`完了まとめ`セクションとして作成する
2. `ステータス`の更新後の値を決める。通常は`Done`。中断・見送りなど成功完了ではない場合は`Stale`/`Cancel`など状況に合う値をユーザーに確認する
3. まとめの内容・置き換えで消える範囲・ステータス更新後の値をユーザーに提示し、承認を得てから進捗部分の`完了まとめ`への置き換えとステータスプロパティの更新を行う

## サブワークフロー3: 終業時のまとめ(daily-summary)

トリガー例: 「今日のまとめ作って」。加えて、「今日の業務はこれで終了です」等、終業を示唆する発言があった場合も、明示的な依頼がなくてもこのサブワークフローの対象にする(ただし勝手に作り始めず、先に「今日のまとめを作成しましょうか」とユーザーに確認する)

1. (終業を示唆する発言がトリガーの場合のみ)まとめを作成してよいかユーザーに確認する。明示的に「まとめ作って」と依頼された場合はこの確認は不要
2. その日扱ったタスクを特定する。会話内で明らかならそれも使えるが、この手順は別セッション(タスクごとのセッション)から呼ばれることを前提に、それだけに頼らない。自分のタスク一覧を`task-planning`の「手順」2〜3と同じ方法(`担当者`=`me`のrowsモード取得と担当者の検証。ただし今日完了したタスクも拾うためステータスの条件は付けない)で取得し、`Last edited time`が今日のものに絞り込むことで、進捗記録・タスク完了で実際に触れたタスクを会話の記憶に依存せず特定する
3. GitHub Issuesで管理しているリポジトリ(`~/.claude/task-sources.json`で`github`のもの)は、`gh issue list --repo <owner/repo> --assignee @me --state all --search "updated:>=<今日の日付>" --json number,title,url,state`で今日触ったIssueも特定する(翌朝の`task-planning`が持ち越しのIssueをここから読むため)
4. 2・3で特定した各タスクの状態(完了/進行中/ブロック)を集計する
5. まとめ本文を作成し、`references/daily-log-write.md`の手順で`daily-task-logs`に保存する。中断時の途中経過が既に当日ファイルにある場合は、その内容をまとめに統合し、途中経過のセクションは残さずファイル全体を置き換える。翌朝の`daily-task-workflow`(の`task-planning`サブステップ)がこれを読んで持ち越しを把握するため、最新のまとめだけが残るようにする
