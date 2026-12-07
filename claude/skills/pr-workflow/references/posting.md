# PRへの書き込みの形

`pr-workflow`の「下書きと送信」の送信と「マージ」で使う。`pr-watch`も同じ形で送る。

- 書き込みは`gh api -X POST`の`repos/<owner>/<repo>/pulls/<number>/reviews`(レビュー送信)・`pulls/<number>/comments/<id>/replies`(スレッドへの返信)・`issues/<number>/comments`(会話欄への返信)だけがhook(`claude/hooks/block-pr-write-actions.py`)で許可されている
- マージは`gh pr merge`に`--match-head-commit <sha>`を付けた形だけが、hookの出す承認ダイアログを通して許可される(チェック後のpushが紛れ込まないよう、head固定なしやAPI経由はブロック)
- 本文はスクラッチパッドのファイルにWriteツールで書き、`--input <file>`/`-F body=@<file>`で渡す(本文中の文字列がhookに誤検知されず、クォートも崩れないため)。末尾に空行を挟んで`🤖 Generated with [Claude Code](https://claude.com/claude-code)`を付ける(本文を送らない`APPROVE`を除く)
- 書き込みの`gh api -X POST ...`は`cd`・`&&`・`;`・`|`とつながず単独で実行する(settings.jsonの許可ルールはコマンド全体で照合されるため、つなぐと一致せずauto modeで拒否される。hookもこの形を止める)
- スクラッチパッドが無い環境(`claude -p`等)では、`mktemp -d`で作ったディレクトリをスクラッチパッドとして使い、そのパスを示す
