# マージ可否チェックリスト

`pr-workflow`の「マージ可否チェック」から参照される、判定観点。

- `reviewDecision`が`APPROVED`
- `bash ~/.claude/skills/pr-task-planning/scripts/pr-scope.sh merge-gate <owner/repo> <number>`の`approvals`がすべて`covers: true`(`false`は承認後に中身が変わったか確かめられない承認で、`reviewDecision`は承認後のpushで外れないことがあるため、再承認を依頼する)
- 同じ出力の`base`が`defaultBranch`と一致する(ブランチの自動削除が無効だと、積んだPRは親のマージ後もベースが親ブランチのまま残るので、ベースを本流に変えてから)
- `statusCheckRollup`が全て成功
- `mergeStateStatus`が`CLEAN`(コンフリクトなし)
- 未解決のレビュースレッドが残っていない(`gh pr view`では取れないため、`pr-workflow`の「前提」のレビュー状態クエリで確認する。`isOutdated`のスレッドも未解決なら対象)
- `latestReviews`を確認し、コメントのみで承認していないレビュアーが残っていないか(`reviewDecision`は必須承認数の充足を見ているだけで、全員の承認を意味しない)
- `comments`の中でユーザー自身が対応を約束した発言があれば、それが実際にコミットへ反映されているか(コメント日時と最新コミット日時、diffの内容を突き合わせて確認する)
