# 再レビューで読む範囲

`pr-workflow`の「レビュー後のフォロー」で、`bash ~/.claude/skills/pr-task-planning/scripts/pr-scope.sh since-review <owner/repo> <number>`の`status`から、サブエージェントに読ませる範囲を決める。どの場合も、自分のスレッド・会話欄への作成者の返信を優先して確認させる。

- `same`: 変更内容が前回と同じ(rebaseだけを含む)。コードは見直さず返信を確認させる
- `ahead`: `gh api -H 'Accept: application/vnd.github.diff' repos/<owner>/<repo>/compare/<reviewed>...<head>`の差分に限定する
- `rewritten`: rebase・ベースのマージ等で上の差分にPR外の変更が混ざるので、`gh pr diff`の全体を対象にする
- 前回の`state`が`CHANGES_REQUESTED`なら、前回のMustの反映を確かめさせ、未反映はMustに再掲させる(「既存の指摘を繰り返さない」の例外。`same`で`APPROVE`にしないため)
