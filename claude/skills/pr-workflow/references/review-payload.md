# レビューの送信用JSON

`pr-workflow`の「レビュー実施」の「送信内容の作成」で、サブエージェントが返したブロックから送信用JSON(送り先は`repos/<owner>/<repo>/pulls/<number>/reviews`)を組み立てるときの対応。

- `commit_id`: ブリーフに渡した`head`(付けないと最新のheadに付き、レビュー後のpushで行がずれ、`since-review`の基準もレビューしていないコミットになるため)
- `event`: `references/review-criteria.md`の「送信イベント」で決める
- `APPROVE`は指摘なしのときだけなので、`body`(フッターを含む)を付けない
- 【投稿用】の各項目(反証で外したものを除く): `<path>:<line>`を`comments`の`path`・`line`・`side`(`L<line>`なら`LEFT`、それ以外は`RIGHT`)にし、項目の残りの全文を本文にする。`path`・`line`はブロックの`path:line`をそのまま写す(ハンク内かどうかはサブエージェントが`references/review-criteria.md`に従って保証している)
- `(diff外)`の項目: レビューの`body`に`path:line`付きで入れる
- `REQUEST_CHANGES`の`body`は空にしない(GitHub APIの必須項目で、空だと422になる)。`(diff外)`の項目が無ければフッターだけを入れる
