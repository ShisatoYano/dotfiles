# daily-task-logs への書き込み

`notion-task-workflow`の「進捗記録」(中断時)と「終業時のまとめ」から、`daily-task-logs`の当日ファイル`daily/<YYYY-MM-DD>.md`に書く。同じタスクのセクションは積まずに最新の1つに差し替える。

## 手順

1. notebook が`nb notebooks`に無ければ、`nb notebooks add daily-task-logs`で作る
2. 当日のファイルがあるかを`nb ls daily-task-logs:daily/<YYYY-MM-DD>.md`の終了コードで確かめる
3. 本文は Write でスクラッチパッドの一時ファイルに書き、`nb add --content`・`nb edit --content`には渡さない(バッククォートや引用符でハングや内容の破損が起きるため)。既存ファイルに同じタスクのセクション(か置き換える途中経過)があれば、読んで差し替えたファイル全体を書く
4. ファイルが無ければ`nb add daily-task-logs:daily/<YYYY-MM-DD>.md < <一時ファイル>`で作る
5. ファイルがあれば`nb edit`を使う(`nb add`は同名に上書きせず`-1.md`の別ファイルを作るため)
   - ファイル全体を組み立てたなら`nb edit daily-task-logs:daily/<YYYY-MM-DD>.md --overwrite < <一時ファイル>`で置き換える(`--overwrite`をファイル指定より前に置くと失敗する)
   - セクションを足すだけなら`--overwrite`なしの`nb edit`で追記する
6. 反映を確かめたら一時ファイルを消す

## 返すもの

- 書いたファイルと、差し替えたか追記したか
