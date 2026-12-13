---
name: pull-request
description: Use when your own change goes out as a PR ("PR出して", "PRにして"), to decide how to split it and what evidence to show before the plan is agreed, create it as a draft with images, watch CI and ask before marking it ready. Reviewing someone else's PR is `task-workflow`.
---

# Pull Request

自分の変更を PR で出す。分け方と載せる証拠を開始前の合意で決め、ドラフトで作り、CI を確かめ、オープンしてよいかをユーザーに確かめる。

## 合意の前に決めること

1. PR テンプレートを`git ls-files | grep -i pull_request_template`で探す(GitHub はファイル名の大文字・小文字を区別せず、ルート・`.github/`・`docs/`と`PULL_REQUEST_TEMPLATE/`を認めるので、決め打ちのパスでは見落とす)。テンプレートと貢献ガイド(`CONTRIBUTING.md`など)から必須事項(画像・ログの添付、Issue へのリンクの書き方など)を確かめ、作成が要るものを成果物に含める
2. 分け方を`references/pr-split.md`で決め、その「提示する形」で開始前の合意に含める。決めた分け方は作業・レビュー・作成でもそのまま使う
3. 載せる証拠を決める。PR を作る段になってから決めると、変更前を取り直す手間で図が省かれるため、ここで決める
   - 変更の効果を読み手が見て分かる形を1つ以上決める。挙動・数値が変わるなら変更前後を重ねた図や表、画面・可視化が変わるなら前後のスクリーンショット、出力が変わるならコマンドと出力の抜粋の前後比較にする
   - 変更前の側(ベース)をいつ・どう取るかを進め方に入れ、実装の前に取るのを基本にする
   - 図が要らない変更(文書だけ・振る舞いを変えないリファクタリングなど)は、図なしの理由を書いて合意を受ける
   - 決めた証拠を作ることを完了条件に含める

## 作成

1. 自分の PR への指摘を直したときは、新しい PR を作らず、同じブランチにコミットを足す
2. 変更がコミットされていることを確かめる
3. 本文はテンプレートがあれば、コメントに書かれた必須事項も含めて従う。無ければ`## Why`・`## What changed`・`## Scope`(対象の範囲と対象外にしたもの)・`## Tradeoffs`(採らなかった案のうち、書かないとレビュアーが尋ねてくるものだけ)・`## Blast Radius`・`## Verification`をこの順に下書きし、書くことの無い見出しは省く。レビュアーが1分で読める長さ(目安40行未満)にする
4. どちらの場合も、`notion-task-workflow`の`references/task-sources.md`の「PR本文に入れるリンク」を入れる
5. `## Verification`(テンプレートなら確認結果の欄)には、テストの意図の表の行ごとに、無ければ完了条件ごとに、実行したコマンド・証拠・判定を書く。テスト結果は CI の結果だけで数えない。合意した証拠を判断基準と並べて載せ、図を見て判断したなら判断に使った図(ベースラインと重ねたものがあればそれ)も載せる
6. 図なしと合意したなら、本文に`<!-- no-figure: <理由> -->`を書く(`ask-pr-evidence.py`が、画像もこの宣言も無い`gh pr create`で確認を挟むため)。図が多い・ログや表が長いときは、本文には判断に要るものだけを載せ、残りは PR コメントに置いて本文から参照する
7. 画像は作成の前に`references/github-image-upload.md`で URL にして本文に入れる(作成時のチェックで落ちないため)
8. push し、`gh pr create --draft --body-file <file>`でドラフトの PR を作る。ドラフトの作成はユーザーに確認せずに行う。積んだ PR は`references/pr-split.md`の「積んだ PR の出し方」に従う
9. 作った PR の URL とタイトル・本文をそのまま報告し、貼った画像のパスと見出しを添える

## CI とオープン

1. `gh pr checks <番号> --watch`をバックグラウンドで実行して CI の結果を待つ。CI が無ければその旨を報告に書く
2. CI が失敗したらログで原因を確かめ、この変更によるものなら`task-workflow`の「修正」に戻る
3. CI が Green になり、やるべきことが一通り終わったら、オープンしてよいかを`AskUserQuestion`でユーザーに確かめ、承認されたら`gh pr ready <番号>`を実行する(オープンした時点でレビュー依頼が届きうるため)
4. 出どころが`notion`なら、すべての PR の CI が Green になってから`notion-task-workflow`の「タスク完了」で完了にする

## 返すもの

- PR の URL・タイトル・本文と、貼った画像のパスと見出し
- 分けたなら PR の一覧(マージする順)と依存関係
- CI の結果(無ければその旨)
- オープンの確認の結果
