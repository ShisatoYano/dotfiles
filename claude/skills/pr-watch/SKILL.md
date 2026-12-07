---
name: pr-watch
description: Use only when the user explicitly runs `/pr-watch` (or a `/loop` tick fires `/pr-watch`) to monitor PRs of the current repository and its submodules unattended in a dedicated session. For interactive PR checks use `pr-workflow` instead.
---

# PR Watch

専用セッションで`/pr-watch`と打つだけで、PR対応を1巡処理したうえで30分ごとの`/loop`を自分で登録し、以降は無人で新着を処理し続ける。PRへの書き込みは巡回では行わず、下書きとして示してユーザーの承認後に送る。レビュー実施・返信・マージ可否チェックの中身は`pr-workflow`の各手順をそのまま使い、一覧取得は`pr-task-planning`に委譲する。

## 前提

- `pr-workflow`の「前提」(書き込みの許可範囲、投稿本文の渡し方、`gh`の取得方法)にすべて従う
- **MUST**: レビュー送信(本文なしの`APPROVE`を含む)・スレッドや会話欄への返信は、巡回の中では送らない。`pr-workflow`の「下書きと送信」の下書きを作って5の一覧に載せるまでを行い、ユーザーが承認したものだけを「承認後の送信」で送る
- 無人で回るため`AskUserQuestion`は使わない。判断が要るものは通知し、ユーザーがこのセッションで応答するのを待つ
- `/loop`は7日で自動失効し、セッション終了でも止まる。止まったら`/pr-watch`を打ち直せば再開する

## 1巡の処理(watch-pass)

0. 変化の確認: `bash ~/.claude/skills/pr-task-planning/scripts/pr-scope.sh` `check`を実行する。`unchanged`なら「新着なし」とだけ出し、7(ループ登録)だけ行って終える(前回の巡回から対象のPRに動きが無く、一覧取得のサブエージェントもPRごとのGraphQLも要らないため)。`changed`か、スクリプトが失敗したら1へ進む
1. 一覧取得: `pr-task-planning`の「自分が出したPRの一覧・優先度整理」と「自分にアサインされたレビューの一覧・優先度整理」を、1つの`Explore`サブエージェント(`model: haiku`)に委譲して実行する(`~/dotfiles/claude/rules/context-delegation.md`参照。長時間回すセッションのコンテキストを節約するため)
2. アサインされたレビュー: 新規依頼は全件、ユーザーの選択を挟まずに`pr-workflow`の「レビュー実施」を行い、再レビュー候補は全件「レビュー後のフォロー」を行う。同「送信内容の作成」で作ったものを下書きにする。`bash ~/.claude/skills/pr-task-planning/scripts/pr-scope.sh since-review <owner/repo> <number>`の`patch`で、5の`draft:<patch>`が記録済みのPRは再レビューしない(承認待ちのまま一覧に残り続けるため。headで比べるとrebaseだけで全体を読み直す)。添付画像・動画はブラウザを開かず、未確認として通知に含める
3. 自分のPRへの新着コメント: 各PRに`bash ~/.claude/skills/pr-task-planning/scripts/pr-scope.sh new-comments <owner/repo> <number>`を実行し、`threads`(未解決で最後の発言が自分以外)・`comments`(自分の最後の発言より後の会話欄コメント)・`reviews`(自分の最後の発言より後の、本文のあるレビュー)を新着とする
   - 回答: PR本文・コード(`path:line`)を根拠に答えられる質問は、根拠を示した回答を書き、`pr-workflow`の「レビューコメント対応支援」と同じ宛先(`reviews`は会話欄)への返信を下書きにする
   - 反論: セキュリティ・権限・データ・並行処理以外の指摘で(この4つは、反論の下書きをそのまま承認されると高くつくので要対応に回す)、主張をコードで確かめ、成り立たないことを`path:line`で示せるものは、その根拠を書いた返信を同じ宛先に下書きにする。示すのにテストの実行が要るものは要対応に回す(PRブランチのチェックアウトが要るため)
   - 要対応: 主張が成り立つ・修正方針の判断が要る指摘・根拠を示せない質問は、返信せず、指摘の要約と方針案を通知する。`isOutdated`のスレッドは指摘のあとで該当箇所が変わっているので、直し済みの可能性として`originalLine`(`line`は空になる)と添える
4. 止まっているPRとマージ可否: 「コンフリクト」「CI失敗中」に分類されたPRは、コンフリクトか`gh pr checks <number> --repo <owner/repo>`で失敗したチェック名とリンクを要対応として通知する(直すpushと再実行はユーザーが行う)。CI失敗は、未通知の`blocked:<head>`だけ`Explore`サブエージェント(`model: haiku`)に切り分けさせ、結果を通知に添える。ブリーフは対象PRと失敗したチェックのリンクで、`gh run view <run-id> --log-failed`の失敗箇所(数行)、このPRの変更ファイルとの関係、ベースブランチの同じワークフローの直近の結果(`gh run list --branch <base> --workflow <name> --limit 3`)から「PR由来 / ベースでも失敗 / 不明(flake疑い)」を返させる。GitHub Actions以外のチェックはrun-idが無いので不明とする(ログをこのセッションに載せないため)。「全員承認済み」に分類されたPRに`pr-workflow`の「マージ可否チェック」を行い、マージ可能なら通知する
5. 通知: 2〜4で処理・検出したものがあれば`PushNotification`で件数を知らせる。結果は画面に並べず(次の巡回や通知で上に流れ、承認待ちが見えなくなるため)、スクラッチパッドの`pr-watch-inbox.md`を丸ごと書き直す(作業ディレクトリの外に書くと、巡回のたびに許可確認で止まるため)。書き直す前に今の一覧を読み、片付いていない項目は引き継ぐ。PRがマージ・クローズされた項目と、同じPR(返信は同じスレッド・会話欄)の新しい下書きで置き換わった項目は消す。一覧は承認待ちの下書き(レビュー・返信)・要対応・マージ可能に分け、項目ごとに`<owner/repo>#<number>`・種類・要点1行・全文のファイル(レビューは`pr-workflow`の`references/review-display.md`のブロックと送信用JSON、返信は本文ファイル)のパスを書く。画面には「新着N件、一覧の項目計M件」と一覧のパスの2行だけを出す。`pr-workflow`の`references/approval-audit.md`の監査の時期なら、新着の有無によらず1回だけ画面に1行添える(`pr-watch-notified.txt`に`audit:<日付>`を記録する)。何も無ければ通知せず「新着なし」とだけ出す。下書き・要対応・マージ可能の通知は、スクラッチパッドの`pr-watch-notified.txt`に`<owner/repo>#<number>`と`draft:<patch>`/`last`/`id`(`reviews`なら`review:<id>`、マージ可能なら`merge:<head>`、止まっているPRなら`blocked:<head>`)を記録し、記録済みのものは再通知しない(GitHub側の状態が変わらず毎回検出されるため)
6. 巡回の完了記録: 1〜5を最後まで処理でき、取得やレビューに失敗したPRが無かったときだけ`bash ~/.claude/skills/pr-task-planning/scripts/pr-scope.sh` `done`を実行する(途中で止まった巡回を、次の回が「変化なし」で飛ばさないため)
7. ループ登録: `CronList`でこのセッションに`/pr-watch`を実行するジョブがあるか確認し、無ければ`loop` SkillをSkillツールで`30m /pr-watch`を引数に呼び出して登録する(`/loop`は初回が30分後になるため、1巡を先に済ませてから登録する。ループからの起動時は登録済みなので何もしない)

## 承認後の送信(follow-up)

送った・送らないと決まった項目は、そのつど一覧から消して書き直す。方針が決まった項目は、消さずに次の段階(修正中・返信の下書き)の項目に置き換える。

- 一覧の項目を見せる・送るよう言われたら、まずその送る中身を`pr-workflow`の「下書きと送信」の1と`pr-workflow`の`references/review-display.md`の形で画面に出し直し(一覧を読んだだけでは送る中身をそのまま見せたことにならないため)、改めて承認を得る。出し直す前に、PRが開いていて、返信なら`new-comments`にその指摘がまだ出ることを確かめ、片付いていれば送らずに一覧から消して知らせる(GitHub上で手で返信済みのものを二重に送らないため)。承認されたら同「下書きと送信」の送信の手順で送る。修正指示なら反映して出し直し、改めて承認を得る。直す・送らないの指示なら、同2と同じく却下の記録を行う
- 要対応の方針を指示されたら、`pr-workflow`の「レビューコメント対応支援」の手順で返信を書き、同じく承認を得てから投稿する。「直す」の指示なら、このセッションで`pr-workflow`の`references/feedback-fix.md`を行う(その間の巡回は、終わるまで待たされる)
- マージ可能と通知したPRのマージを指示されたら、通知時から状態が変わりうるため`pr-workflow`の「マージ可否チェック」からやり直し、マージ可能なら同「マージ」を行う。巡回(1巡の処理)の中ではマージしない(承認ダイアログで応答待ちになると以降の巡回も止まるため)
