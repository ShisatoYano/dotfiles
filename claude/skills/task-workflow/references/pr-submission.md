# PRでの提出

`task-workflow`の「成果物の提出」の1で、成果物をPRで出すときの手順。自分のPRへの指摘を直したときは、新しいPRを作らず`~/.claude/skills/pr-workflow/references/feedback-fix.md`の「提出」に従う。

1. 変更がコミットされていることを確かめる。分業時は実装役のコミットを使う。単独時に未コミットなら、作業用ブランチが無ければ既存の命名規則で作り、既存のスタイルでコミットする
2. PRテンプレートを`git ls-files | grep -i pull_request_template`で探す(GitHubはファイル名の大文字・小文字を区別せず、ルート・`.github/`・`docs/`と`PULL_REQUEST_TEMPLATE/`ディレクトリを認めるため、決め打ちのパスでは見落とす)。あればコメントに書かれた必須事項も含めて従う。無ければ既存のPRのスタイルでタイトル・本文を下書きする。本文には作業内容・確認の結果と、出どころの「PR本文に入れるリンク」を入れる
3. 画像を貼るなら、下書きの承認時に貼る画像のパスと見出しも示す。PR作成の前に`references/github-image-upload.md`の手順でURLにして本文に入れる(作成直後のチェックで落ちないように)
4. 下書きを提示し、承認を得てからpush・PR作成(`gh pr create`)を行う。PRの作成者はユーザー自身のアカウントになり、Claudeの関与はコミットの`Co-Authored-By`トレイラーで表す。積んだPRは`references/pr-split.md`の「積んだPRの出し方」に従う
5. 作成後は`gh pr checks <番号> --watch`をバックグラウンドで実行してCIの結果を待つ(CIが無ければその旨を報告に書く)。失敗したらログで原因を確かめ、この変更によるものなら`task-workflow`の「委譲」の6と同じく「調査」に戻る。Greenになったら、`notion`なら`task-workflow`の「タスクの記録」の2の「完了」を行う
