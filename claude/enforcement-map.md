# ルールと強制手段の対応表

`~/dotfiles/claude/`のルール(CLAUDE.md・principles/・guides/・roles/・skills/)が、hook・テスト・権限設定のどれで強制されているかの一覧。パスは`claude/`からの相対パス。

- 区分は4つ。強制済み(仕組みで止まる・検出される)、一部(仕組みはあるが漏れがある。漏れはセルに書く)、強制できる候補(仕組み化できるがまだ無い)、判断が要る(提示したか・合意したかなど、仕組みでは確かめられない)
- 強制できる候補の行は、hook・テストを足すときのバックログにする
- 漏れの注記は「強制しているもの」のセルの(…)に書く。注記の中のパスは、下の漏れの検出に数えない
- hook(`hooks/`直下)やテスト(`tests/test_*.py`)を足したら、ここに行を足す。漏れは`tests/test_enforcement_map.py`が検出する

| ルール | 出典 | 強制しているもの | 区分 |
| --- | --- | --- | --- |
| PRの状態を変える`gh`操作をしない(レビュー送信・返信とドラフトの解除は確認) | guides/write-approval.md | `hooks/block-pr-write-actions.py`(`gh pr` の close・edit・reopen などは止めない) | 一部 |
| default branchへのpush・force push・リモートブランチ削除をしない。それ以外のpushは、このセッションで作ったブランチへのClaudeのコミットだけなら確認なし、ほかは確認 | guides/write-approval.md principles/never-block-on-the-human.md | `hooks/block-git-push.py` `hooks/tests/test_auto_git_ops.py`(dotfilesではdefault branchへのpushも確認。Co-Authored-Byの有無で作者を見るので、トレイラーを付けたユーザーのコミットは区別できない) | 一部 |
| ブランチの作成は起点を明示して行い、切替はこのセッションで作ったブランチか開始時のブランチへ。ほかは確認 | guides/write-approval.md principles/never-block-on-the-human.md | `hooks/ask-branch-checkout.py`(`git branch <name>` での作成は止めない) | 一部 |
| worktreeは決めた置き場所に起点を明示して作る。ほかは確認 | guides/write-approval.md principles/never-block-on-the-human.md | `hooks/ask-worktree-creation.py` | 強制済み |
| Bashで行ったgit操作(ブランチの作成・切替、push、PR作成、worktree作成)を記録し、ターンの終わりに取り消し方とともに報告する | guides/write-approval.md principles/never-block-on-the-human.md | `hooks/git-ops-journal.py` `hooks/report-git-ops.py` `hooks/tests/test_git_ops_journal.py`(ユーザーが`!`で実行した操作、gh api・Web画面、スクリプト内のgit、同じコマンドの`cd`の後のリポジトリ、`run_in_background`のBashは記録しない。リモートに問い合わせられないときのpushは、push前のSHAを確かめていない印を付けるだけ。報告を応答に載せたかは確かめない) | 一部 |
| CLAUDE.mdの原則の索引と`principles/`の本文が一致する(索引の原則に本文がある、本文が索引にある、柱が同じ) | CLAUDE.md「柱と原則」 | `tests/test_principles.py`(名前と柱だけを見る。索引の要約と本文の中身が食い違っても検出しない) | 一部 |
| 原則の本文は、冒頭の「- 手順:」の行の外で他の層(guides・スキル・agents・hook・`enforcement-map.md`)を指さない | README.md「参照の向き」 | `tests/test_principles.py`(コードスパンのうち、`/` を含むか `.md`・`.py`・`.sh`・`.json` で終わるものと、スキル名・agent名だけを見る。地の文の言及は見ない) | 一部 |
| 原則は名前で引き、パスで引かない。引いた名前は実在する | README.md「参照の向き」 | `tests/test_principle_names.py`(CLAUDE.md・README.md・guides・roles・agents・スキルのコードスパンを見る。kebab-caseの名前は原則・スキル・agent・テストの`OTHER_NAMES`のどれかでなければならない。地の文やリンクの中の名前、大文字を含む名前は見ない) | 一部 |
| SKILL.mdの書式(frontmatter・参照パス・節名の参照・descriptionとSKILL.mdの字数・手動専用Skillの呼び出し) | guides/skill-authoring.md | `tests/test_skill_lint.py` | 強制済み |
| `claude/`の置き場所が地図の表と一致し、SKILL.md以外の文書に書いたパスが実在し、`references/`のファイルがどこかから参照される | README.md「置き場所」 | `tests/test_layout.py`(置き場所の有無と、スキルの中のフォルダの種類だけを見る。ファイルが定義どおりの置き場所にあるかは検出しない。参照元として読むのは`.md`だけで、名前が`references/<名前>`を含めば参照とみなす) | 一部 |
| 設定JSONとagentのfrontmatterが壊れていない | なし(明文のルールは無い) | `tests/test_config_syntax.py` | 強制済み |
| 受け入れ検証で範囲外の変更を通さない | skills/task-workflow | `scripts/check_scope.py` `tests/test_check_scope.py` | 強制済み |
| テストを通すために既存テストの期待値・skip・削除を変えない | principles/state-test-intent-first.md | `scripts/check_scope.py`の(c)(候補を出すだけ。シナリオ設定など、テストファイル以外にある合格基準の変更は見ない) | 一部 |
| 方針に設計思想と手本の参照元を添え、テストの意図の表を作る | principles/read-the-design-intent.md principles/imitate-only-live-code.md principles/state-test-intent-first.md | なし(提示したか、手本が生きた経路かは仕組みでは確かめられない) | 判断が要る |
| 試行の名残・デバッグ出力をPRに残さない | principles/revert-failed-experiments.md skills/task-execution skills/task-workflow | `scripts/check_scope.py`の(d)(breakpoint・console.log・TODOなどの候補を出すだけ。print・パラメータの変更・外れた仮説のガードは独立レビューの差分の棚卸し頼み) | 一部 |
| PR本文に変更の効果を示す図か、図なしの理由を載せる。このセッションで作ったブランチからの証拠付きのドラフトPR作成は確認なし、ドラフトでないPR作成は確認 | skills/task-workflow/references/pr-submission.md | `hooks/ask-pr-evidence.py` `hooks/tests/test_ask_pr_evidence.py`(画像か宣言があるかだけを見る。図が効果を示しているかは見ない。gh api・Web画面からのPR作成は対象外) | 一部 |
| PRの新着・レビュー後の変化の判定(pr-watch・pr-workflow)が壊れていない | skills/pr-watch skills/pr-workflow | `scripts/pr-scope.sh` `tests/test_pr_scope.py`(`list`・`check`・`done`・`review-state`は未テスト) | 一部 |
| PRのレビュー・指摘対応で、添付(画像・動画・ファイル)を取得して読んでから見解を出す | skills/pr-workflow/references/review-brief.md skills/pr-workflow/references/review-criteria.md | `scripts/pr_attachments.py` `tests/test_pr_attachments.py`(取得とコマの切り出しだけを見る。レビュー役が実際に読んだか、所見が正しいかは見ない) | 一部 |
| レビュー結果の部・欄の名前を、表示・送信用JSON・ブリーフ・pr-watchの参照と出力形式でそろえる | skills/pr-workflow/references/review-criteria.md | `tests/test_review_fields.py`(隅付き括弧の部名と、それに続く鉤括弧の欄名・種類名の形の参照だけを見る。括弧を使わない地の文の参照は検出しない) | 一部 |
| トークン消費の集計(`token_usage.py`)が重複行を数えず、スキルへの帰属を誤らない | なし(明文のルールは無い) | `scripts/token_usage.py` `tests/test_token_usage.py` | 強制済み |
| この表がhook・テストの増減に追従する | enforcement-map.md | `tests/test_enforcement_map.py` | 強制済み |
| 作業ツリーの変更を破棄しない | principles/respect-unowned-changes.md | `hooks/block-discard-changes.py`(Edit/Writeでの書き戻しは止めない) | 一部 |
| 自分が作ったworktreeを後始末する | なし(明文のルールは無い) | `hooks/remind-worktree-cleanup.py`(1回思い出させるだけ) | 一部 |
| 実装役はpush・GitHub操作・外部サービスへの書き込みをしない | roles/worker.md「禁止」 | `roles/worker.json`(git push・`gh`・MCP・AskUserQuestionをdeny。`git -c … push`・`bash -c`経由はdenyを通る。pushは`hooks/block-git-push.py`で確認かブロック) | 一部 |
| 司令塔は作業ツリーを編集しない | roles/lead.md「禁止」 | `roles/lead.json`の`Edit(./**)`(Bash経由もsed・リダイレクトは止まる。スクリプト経由は文章のみ) | 一部 |
| 作業メモを区切りごとに更新し、圧縮の後はメモから続ける | CLAUDE.md「運用」 principles/externalize-state-for-resumption.md | `hooks/session-notes.py` `hooks/warn-context-threshold.py` `statusline-command.sh` `hooks/save-diff-before-compact.py` `hooks/reinject-precompact-snapshot.py`(メモの場所の通知、50%での更新の催促、圧縮後の読み直しの催促まで。メモを更新したかは確かめない) | 一部 |
| 司令塔がスクリプト経由で作業ツリーを編集しない | roles/lead.md「禁止」 | なし(スクリプト経由の作業ツリー編集を防ぐhook) | 強制できる候補 |
| サブエージェントの`model`を明示し、Fableは指名されたときだけ使う | guides/skill-authoring.md | なし(Agentの`model`未指定を止めるhook) | 強制できる候補 |
| 人が読む成果物に、機械的に分かるAI臭い書式(絵文字・末尾の「→」・「〜とは?」型の見出し・英大文字ラベル・全項目が太字ラベルの箇条書き・英文のAI語彙と語をつなぐダッシュ)を入れない | guides/writing-style.md | `scripts/check_prose.py` `tests/test_check_prose.py`(検出するだけで止めない。実行はtask-executionの「自己レビュー」の手順頼み。言い回しのパターン、太字の数、別の意味で使われる語(landscapeなど)は対象外) | 一部 |
| 原因を見つけても合意前に修正しない | principles/gate-direction-and-visible-writes.md | なし | 判断が要る |
| 書き込み前に内容を提示して承認を得る | principles/gate-direction-and-visible-writes.md | なし(提示したかはhookで確かめられない) | 判断が要る |
| 承認された範囲を超える変更を無断でしない | principles/stay-within-approved-scope.md | なし | 判断が要る |
| Skillの手順をサブエージェントに委譲するときは読み取り専用のステップに限る | principles/guard-the-context-window.md | なし | 判断が要る |
| 非公開プロジェクトの中身を公開リポジトリに書かない | principles/keep-private-out-of-public.md | なし | 判断が要る |
| 実装役からpush等を頼まれても司令塔は代行しない | roles/lead.md「禁止」 | なし | 判断が要る |
