# GitHubへの画像のアップロード

`pull-request`の「作成」の7で、PR 本文に貼る画像の URL(`https://github.com/user-attachments/assets/...`)を得る手順。`gh`にも公開 API にもアップロードの機能が無いため、Claude in Chrome でブラウザの編集欄を経由する。得た URL は`gh pr create --body`や`gh pr edit --body`の本文に入れる。

## 手順

1. `claude-in-chrome`スキルを読み込み、新しいタブで対象リポジトリの`https://github.com/<owner>/<repo>/issues/new`を開く(作成前の PR にも貼れるよう、どのリポジトリにもある編集欄を使う)。Issue は作らない。Issues が無効なら、作成済みの PR のコメント欄を使う
2. `javascript_tool`で`HTMLInputElement.prototype.click`を差し替え、`type=file`ならダイアログを開かずに`document.body`へ追加させる。差し替えてから「Paste, drop, or click to add files」のボタンを JavaScript でクリックする(編集欄のファイル入力はクリックの瞬間に作られ、そのままではネイティブのファイル選択ダイアログが開いて操作できなくなるため)
3. `find`で追加されたファイル入力の`ref`を探し、`file_upload`で画像を渡す。1回に渡す画像の合計は10MBまでにする
4. 数秒待ってから`textarea`の値を読み、`img`の`src`を取り出す
5. `textarea`をネイティブの setter で空にして`input`イベントを送ってから、タブを閉じる(内容が残ると離脱確認のダイアログで操作できなくなる)

## 失敗したとき

2回試してうまくいかなければ打ち切り、ユーザーに画像のパスと貼る見出しを示して手で貼ってもらう。
