# 書き込み系アクション承認ゲート

外部に影響する書き込み系アクション(実装方針の確定、Notionページへの書き込み、push・PR作成、PRへのレビュー送信・返信)は、内容を先にユーザーへ提示し、明示的な承認を得てから実行する。

- **MUST**: 実行前に対象内容(実装方針・影響範囲・テスト方針、Notion追記内容、PR下書き、レビュー・返信の本文など)をそのまま提示する。要約や省略をしない
- **MUST**: ユーザーの明示的な承認を得るまで実行しない。コンテキスト圧縮直前の自動サマリ等、急ぐ状況でもこの手順を省略しない
- **MUST NOT**: 承認された範囲を超える変更が必要になった場合、無断で拡大せず、その旨を報告して方針の見直しを確認する

## hookとの役割分担

PreToolUse hook(`~/dotfiles/claude/hooks/`)は、承認前にコマンド自体が実行されないようにする最終防波堤。判定の細部と止まったときの回避方法は、各hookのdocstringとブロック・確認時のメッセージにある。ルール全体とhook・テストの対応は`~/dotfiles/claude/rules/enforcement-map.md`にあり、下の表はそのうち承認ゲートに関わるhookの詳細である。

| hook | ブロック | 実行ごとに承認プロンプト |
| --- | --- | --- |
| `block-pr-write-actions.py` | PRの状態を変える`gh`操作と、`gh api`での`pulls`・`issues`以下への書き込み(レビュー送信・返信のPOSTを除く) | `--match-head-commit <sha>`付きの`gh pr merge` |
| `block-git-push.py` | default branchへのpush(dotfilesを除く)・force push・リモートブランチ削除・全ブランチをまとめたpush・宛先を決められないpush | それ以外のpush |
| `block-discard-changes.py` | 作業ツリーの変更を破棄するgitコマンド | なし |
| `ask-branch-checkout.py` | なし | ブランチの作成・切替 |
| `ask-worktree-creation.py` | なし | worktreeの作成 |

- 承認プロンプトはhookが出すものであり、会話上の承認の代わりにはならない。push等は内容を提示して承認を得たうえで実行する
- 実装方針の承認やNotion書き込みの承認は、「実際にユーザーに提示したか」をhookでは検証できない性質のため、hook化せずSkillの手順として守る
- PRへのレビュー送信・返信は、`pr-workflow`が使うためhookで許可されており承認プロンプトも出ない。承認は`pr-workflow`の「下書きと送信」の手順で守る。例外は同手順の「自動送信」で、見落としが残りうる条件を除いた指摘なしの`APPROVE`だけを承認なしで送り、事後報告する
