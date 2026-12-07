# daily-task-logsへの書き込み

`notion-task-workflow`のサブワークフロー1(中断時)と3(終業時)から使う、`daily-task-logs`の当日ファイル(`daily/<YYYY-MM-DD>.md`)への書き込み手順。1日に複数回書き込まれうるが、同じタスクのセクションは積み重ねず最新の1つに差し替える。

1. notebookが無ければ(`nb notebooks`に無ければ)`nb notebooks add daily-task-logs`で作る
2. `nb ls daily-task-logs:daily/<YYYY-MM-DD>.md`の終了コードで、当日のファイルがあるか確かめる
3. 書き込む本文をWriteツールでスクラッチパッドの一時ファイルに書く。`nb add --content`/`nb edit --content`には渡さない(AI生成のMarkdownはバッククォートや引用符を含みやすく、シェル経由で渡すとコマンド置換やクォート不整合でハング・内容破損を起こすため)。既存ファイルに同じタスクのセクション(または置き換え対象の途中経過)があれば、既存ファイルを読み、そのセクションを差し替えたファイル全体を書く
4. ファイルが無い(終了コード非0)なら`nb add daily-task-logs:daily/<YYYY-MM-DD>.md < <一時ファイル>`で作る
5. ファイルがある(終了コード0)なら`nb edit`を使う(`nb add`は同名ファイルに上書きせず`-1.md`という別ファイルを作るため)
   - 3でファイル全体を組み立てたなら`nb edit daily-task-logs:daily/<YYYY-MM-DD>.md --overwrite < <一時ファイル>`で置き換える(`--overwrite`をファイル指定より前に置くと失敗する)
   - 新しいセクションを足すだけなら`--overwrite`なしの`nb edit`で追記する
6. 反映を確かめたら一時ファイルを消す
