# 新着コメントとCI失敗の仕分け

`pr-watch`の「1巡の処理」の3(自分のPRへの新着コメント)と4(止まっているPR)で、返信を下書きにするか要対応として通知するかを決める基準。

## 新着コメント

`pr-workflow`の`references/feedback-triage.md`で事実を確かめて仕分ける(`reviews`は会話欄の指摘として渡す)。回答・反論は、事実の根拠を書いた返信を下書きにする。要対応は返信せず、返ってきたブロック(事実と人に決めてほしいこと)を通知する。

## CI失敗の切り分け

未通知の`blocked:<head>`だけ、`Explore`サブエージェント(`model: haiku`)に切り分けさせ、結果を通知に添える(ログをこのセッションに載せないため)。

- ブリーフは対象PRと失敗したチェックのリンク
- `gh run view <run-id> --log-failed`の失敗箇所(数行)、このPRの変更ファイルとの関係、ベースブランチの同じワークフローの直近の結果(`gh run list --branch <base> --workflow <name> --limit 3`)から「PR由来 / ベースでも失敗 / 不明(flake疑い)」を返させる
- GitHub Actions以外のチェックはrun-idが無いので不明とする
