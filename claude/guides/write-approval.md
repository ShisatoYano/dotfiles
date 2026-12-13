# 書き込み系アクション承認ゲート

他人に見える書き込みと方向決めの承認は`gate-direction-and-visible-writes`、承認された範囲は`stay-within-approved-scope`に従う。このファイルには、承認を支えるhookの分担と、確認なしで進める操作の条件を書く。

push・PR作成のうち下の「確認なしで進める操作」の条件に当たるものは、`never-block-on-the-human`に従う。

## hookとの役割分担

PreToolUse hook(`~/dotfiles/claude/hooks/`)は、承認前にコマンド自体が実行されないようにする最終防波堤。判定の細部と止まったときの回避方法は、各hookのdocstringとブロック・確認時のメッセージにある。ルール全体とhook・テストの対応は`~/dotfiles/claude/enforcement-map.md`にあり、下の表はそのうち承認ゲートに関わるhookの詳細である。

| hook | ブロック | 実行ごとに承認プロンプト |
| --- | --- | --- |
| `block-pr-write-actions.py` | `gh pr`の`merge`・`review`・`comment`、`gh api`での`pulls`・`issues`以下への書き込み(単独で実行するレビュー送信・返信のPOSTを除く)とGraphQLのmutation、`gh alias`の設定。`gh pr`の`close`・`edit`・`reopen`などは止めない | `--match-head-commit <sha>`付きの`gh pr merge`、単独で実行するレビュー送信・返信のPOST(`reviews`・`comments/<id>/replies`・`issues/<n>/comments`)、`gh pr ready`(`--undo`でドラフトに戻すのは確認なし) |
| `block-git-push.py` | default branchへのpush(dotfilesを除く)・force push・リモートブランチ削除・全ブランチをまとめたpush・宛先を決められないpush | 下の確認なしの条件に当たらないpush |
| `block-discard-changes.py` | 作業ツリーの変更を破棄するgitコマンド | なし |
| `ask-branch-checkout.py` | なし | 下の確認なしの条件に当たらないブランチの作成・切替 |
| `ask-worktree-creation.py` | なし | 下の確認なしの条件に当たらないworktreeの作成(置き場所の外、`<commit-ish>`の省略、ほかのコマンドとの組み合わせ) |
| `ask-pr-evidence.py` | なし | 証拠(画像か`no-figure`)の無いPR作成、ドラフトでないPR作成(証拠があっても) |

## 確認なしで進める操作

次の操作は、コマンド全体がその操作(と`git fetch [<remote>]`、絶対パスか`~/`で始まる`cd`)を`&&`でつないだだけのとき、hookが確認なしで通す。ほかのコマンド、環境変数の前置、`git -c`などの前置オプション、リダイレクト、変数展開が混ざると確認になる。行った操作は`git-ops-journal.py`が記録し、`report-git-ops.py`がターンの終わりに取り消し方とともに報告させるので、その一覧を最後の報告に載せる。

- ブランチの作成: `git switch -c <name> origin/<本流>`(起点を明示する。積むPRなら起点はこのセッションで作った親のブランチ)。同じ名前のブランチがローカルにもリモートにも無く、追跡しているファイルに未コミットの変更が無いこと
- ブランチの切替: このセッションで作ったブランチか、セッション開始時のブランチへ。追跡しているファイルに未コミットの変更が無いこと
- push: リモートとブランチを明示し(`-u origin <branch>`)、このセッションで作ったブランチを同じ名前でpushし、送るコミットがすべて`Co-Authored-By: Claude`付きであること。持ち越したブランチ、自分のPRへの指摘の修正(feedback-fix)のpushは確認になる
- PR作成: このセッションで作ったブランチがheadで、本文に証拠があり、`--draft`を付けたドラフトであること。ドラフトの解除(`gh pr ready`)は確認になる
- worktreeの作成: `git worktree add [--detach] <絶対パス> <commit-ish>`で`~/.cache/claude-code/worktrees/`か`~/.cache/claude-code/pr-worktrees/`の下に作る。`EnterWorktree`も確認なし(こちらは記録・報告の対象外で、片付けは`ExitWorktree`で行う)

- 承認プロンプトはhookが出すものであり、会話上の承認の代わりにはならない。確認なしの条件に当たらないpush・PR作成は、内容を提示して承認を得たうえで実行する
- 実装方針の承認やNotion書き込みの承認は、「実際にユーザーに提示したか」をhookでは検証できない性質のため、hook化せずSkillの手順として守る(Notion・Slackへの書き込みとGmailの送信・返信・転送は、settings.jsonの`permissions.ask`で実行ごとに承認プロンプトが出る。Slack・Gmailの下書きと、Notionのお気に入り・サイドバーのような本人だけの設定は除く)
- PRへのレビュー送信・返信は、`pr-workflow`が使うためhookでブロックせず、実行ごとに承認プロンプトを出す。承認プロンプトは会話上の承認の代わりにならないため、承認は`pr-workflow`の「下書きと送信」の手順で守る。指摘なしの`APPROVE`も、ブランチ保護の必須承認を満たすので承認なしでは送らない
