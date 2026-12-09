# 書き込み系アクション承認ゲート

外部に影響する書き込み系アクション(Notionページへの書き込み、PRへのレビュー送信・返信、Issueへのコメント・起票)は、内容を先にユーザーへ提示し、明示的な承認を得てから実行する(`~/dotfiles/claude/principles/gate-direction-and-visible-writes.md`)。

方向決め(実装方針の確定、原因を確定して修正に入ること)も同じく承認を得る。

このセッションで作ったブランチのpushと、そのブランチからのPR作成は例外で、承認を待たずに行い、行った後に報告する(`~/dotfiles/claude/principles/never-block-on-the-human.md`。条件は下の「確認なしで進める操作」)。

- **MUST**: 実行前に対象内容(実装方針・影響範囲・テスト方針、Notion追記内容、レビュー・返信の本文など)をそのまま提示する
- **MUST**: ユーザーの明示的な承認を得るまで実行しない。コンテキスト圧縮直前の自動サマリ等、急ぐ状況でも省かない
- **MUST NOT**: 承認された範囲を超える変更を無断でしない(`~/dotfiles/claude/principles/stay-within-approved-scope.md`)

## hookとの役割分担

PreToolUse hook(`~/dotfiles/claude/hooks/`)は、承認前にコマンド自体が実行されないようにする最終防波堤。判定の細部と止まったときの回避方法は、各hookのdocstringとブロック・確認時のメッセージにある。ルール全体とhook・テストの対応は`~/dotfiles/claude/rules/enforcement-map.md`にあり、下の表はそのうち承認ゲートに関わるhookの詳細である。

| hook | ブロック | 実行ごとに承認プロンプト |
| --- | --- | --- |
| `block-pr-write-actions.py` | PRの状態を変える`gh`操作と、`gh api`での`pulls`・`issues`以下への書き込み(レビュー送信・返信のPOSTを除く) | `--match-head-commit <sha>`付きの`gh pr merge` |
| `block-git-push.py` | default branchへのpush(dotfilesを除く)・force push・リモートブランチ削除・全ブランチをまとめたpush・宛先を決められないpush | 下の確認なしの条件に当たらないpush |
| `block-discard-changes.py` | 作業ツリーの変更を破棄するgitコマンド | なし |
| `ask-branch-checkout.py` | なし | 下の確認なしの条件に当たらないブランチの作成・切替 |
| `ask-worktree-creation.py` | なし | 決めた置き場所の外へのworktreeの作成 |
| `ask-pr-evidence.py` | なし | 証拠(画像か`no-figure`)の無いPR作成 |

## 確認なしで進める操作

次の操作は、コマンド全体がその操作(と`git fetch [<remote>]`、絶対パスか`~/`で始まる`cd`)を`&&`でつないだだけのとき、hookが確認なしで通す。ほかのコマンド、環境変数の前置、`git -c`などの前置オプション、リダイレクト、変数展開が混ざると確認になる。行った操作は`git-ops-journal.py`が記録し、`report-git-ops.py`がターンの終わりに取り消し方とともに報告させるので、その一覧を最後の報告に載せる。

- ブランチの作成: `git switch -c <name> origin/<本流>`(起点を明示する。積むPRなら起点はこのセッションで作った親のブランチ)。同じ名前のブランチがローカルにもリモートにも無く、追跡しているファイルに未コミットの変更が無いこと
- ブランチの切替: このセッションで作ったブランチか、セッション開始時のブランチへ。追跡しているファイルに未コミットの変更が無いこと
- push: リモートとブランチを明示し(`-u origin <branch>`)、このセッションで作ったブランチを同じ名前でpushし、送るコミットがすべて`Co-Authored-By: Claude`付きであること。持ち越したブランチ、自分のPRへの指摘の修正(feedback-fix)のpushは確認になる
- PR作成: このセッションで作ったブランチがheadで、本文に証拠があること。PRはreadyで作る
- worktreeの作成: `git worktree add [--detach] <絶対パス> <commit-ish>`で`~/.cache/claude-code/worktrees/`か`pr-worktrees/`の下に作る。`EnterWorktree`も確認なし(こちらは記録・報告の対象外で、片付けは`ExitWorktree`で行う)

- 承認プロンプトはhookが出すものであり、会話上の承認の代わりにはならない。確認なしの条件に当たらないpush・PR作成は、内容を提示して承認を得たうえで実行する
- 実装方針の承認やNotion書き込みの承認は、「実際にユーザーに提示したか」をhookでは検証できない性質のため、hook化せずSkillの手順として守る
- PRへのレビュー送信・返信は、`pr-workflow`が使うためhookで許可されており承認プロンプトも出ない。承認は`pr-workflow`の「下書きと送信」の手順で守る。指摘なしの`APPROVE`も、ブランチ保護の必須承認を満たすので承認なしでは送らない
