---
name: task-execution
description: Use when carrying out an approved plan — in a worker session after a work order from the lead, or from `task-workflow` when working alone — and for investigation checks the lead asks for before approval. Not for starting a task — that is `task-workflow`.
---

# Task Execution

承認済みの方針(分業時は司令塔からの作業指示書)に沿って、理解確認・作業・自己レビュー・完了条件の確認・コミット・報告までを行う。分業時は実装役(worker)が使い、単独のセッションでは`task-workflow`の「委譲」から呼ばれる。種類ごとの完了条件の確かめ方と観点は`~/.claude/skills/task-workflow/references/task-kinds.md`に従い、コードのテストは`testing-workflow`の「ローカルテストフロー」を使う。

## 前提

- コードを書く作業は`~/.claude/CLAUDE.md`の「柱と原則」の柱2「もともとの意図から外れない」・柱5「読む人の負担を最小にする」・柱6「守らせたいことは仕組みにする」、テストは同柱4「本物で確かめる」と`~/dotfiles/claude/principles/verify-locally-first.md`と`~/dotfiles/claude/principles/laziness-protocol.md`に従う
- 分業時、計画の承認者と相談先は司令塔で、確認したいことは司令塔へのメッセージ(SendMessage)で送る。役割の決まりは`~/dotfiles/claude/roles/worker.md`
- push・GitHub操作・Notionなど外部への書き込みはしない(`task-workflow`の担当)
- 長い処理(ビルド・テスト一式・解析など)はバックグラウンドで実行して出力をファイルに書く。タイムアウトが効かないので、自分で上限時刻を決める(手順は「作業」の4)
- 対象リポジトリの外(サブモジュール等)へ`git`を向けるときは`cd <path> && git ...`ではなく`git -C <path> ...`を使う(`cd`を挟むとリポジトリのhookが実行されうるとしてツール側の確認が挟まるため)

## 調査用の指示書

`task-workflow`の「調査」から、方針の承認前の確認(ログ追加・テスト追加・再現用の改造など)を頼まれた場合(指示書の「目的」が「調査用」で始まる)は、以降の「作業」〜「報告」の代わりにこれを行う。

1. 理解確認(次節)だけ行い、合格したら確認を実行して結果を報告する
2. コミットはしない。加えた変更は、報告後に指示書の「制約」の指定どおり戻すか残す(指定が無ければ戻す)

## 理解確認

分業時のみ行う。

1. 作業指示書を受け取ったら、着手前に理解を司令塔へ返す(目的・種類・触るファイル・成果物・完了条件の確かめ方・不明点)。「完了条件の確かめ方」は、完了条件ごとに実際に行う実行(コマンド・設定・範囲)で返す。指示書の中で両立しない箇所(例: 完了条件を確かめる実行が進め方や制約に反する)は、自分で解釈せず不明点に挙げる(どちらかを優先して進めると、司令塔の意図と違う動きになるため)
2. 合格の返事を待ってから着手する

## 作業

1. 方針(指示書)に沿って作業する。既存に合わせ(`~/dotfiles/claude/principles/match-existing-conventions.md`)、流用できる既存の実装・文書・スクリプトを先に探す(`~/dotfiles/claude/principles/laziness-protocol.md`)
2. 範囲は`~/dotfiles/claude/principles/stay-within-approved-scope.md`に従う。範囲外が必要になったとき、または指示書(方針)の中で両立しない箇所を作業中に見つけたときは、手を止めて相談する(分業時は司令塔、単独時はユーザー)
3. 承認済みの中断条件に当たったら、または同じ失敗が2回続いたら、3回目を試す前に手を止める(共通の前提は`~/dotfiles/claude/principles/attack-the-premise.md`に従って確かめる)。分業時は司令塔へ`状態: 相談`で報告し、単独時は`task-workflow`の「委譲」の6に従う
4. 長い処理を始めたら、分業時は何を・終了見込み・上限時刻・ログのパスを1行で司令塔に報告する。終了を待つのとは別に、上限時刻まで待って終わるコマンド(`sleep`など)をバックグラウンドで実行して見張りにする(バックグラウンドに回した後は待機になり、処理が終わるまで起こされないため)。見張りで起こされた時点で処理が終わっていなければ、止めるか続けるかを決めて報告する(分業時は司令塔、単独時はユーザー)。続けるなら上限時刻を決め直して見張りを張り直し、新しい終了見込みと上限時刻を報告に書く(張り直さないと、延長した後は誰も起こされないため)
5. 試して外した変更(外れた仮説の修正・試しに変えたパラメータ・調査用のログなど)は、外した時点で戻し(`~/dotfiles/claude/principles/revert-failed-experiments.md`)、作業メモの「試して外した変更」にファイルと内容を1行ずつ書く。受け入れ検証で、差分に残っていないかを照合するため(圧縮の後は、外したことを覚えていないため)

## 自己レビュー

1. 成果物を見直す。コードと設定の差分は次の観点、それ以外は`~/.claude/skills/task-workflow/references/task-kinds.md`の種類の「受け入れ検証の観点」に照らして直す
   - 意図しない変更(デバッグ用の記述の残存、無関係な差分など)と、作業メモの「試して外した変更」が差分に残っていないか(`~/dotfiles/claude/principles/revert-failed-experiments.md`)
   - 過剰な抽象化(`~/dotfiles/claude/principles/laziness-protocol.md`)・不要なエラーハンドリング(`~/dotfiles/claude/principles/boundary-discipline.md`)、コメント(`~/dotfiles/claude/principles/put-information-where-it-belongs.md`)
   - 既存テストを削除・skip・期待値の変更で通していないか。変えた場合、理由を報告の「既存テストの変更」に書く
   - 足したテストが`~/dotfiles/claude/principles/prove-it-works.md`と`~/dotfiles/claude/principles/test-behavior-not-implementation.md`に反していないか
   - 既存環境が依存している識別子(ファイルパス・ファイル名・設定キー)を必要もなく変えていないか。変える場合、旧識別子が残って衝突しないか
2. 差分でコードコメントを追加・変更したら、`comment-review`サブエージェントに対象(リポジトリとベース、またはファイル)だけを渡し、`model`を呼び出し元と同じ(Fableの扱いは`~/dotfiles/claude/guides/skill-authoring.md`の「サブエージェントへの委譲」)にして審査させる(書いた本人は自分のコメントを削りにくいため)。削除案・縮める案は、残す理由を自分で示せない限り受け入れて直す。コードで直せる箇所とテストの案は、承認した範囲に収まるものだけ直し、収まらないものは報告の「気になる点」に書く
3. 人が読む文書(Markdown・HTML・スライド。SKILL.mdとagent定義を除く)を書いたら、`python3 ~/dotfiles/claude/scripts/check_prose.py <ファイル>`を実行し、検出された箇所を`~/dotfiles/claude/guides/writing-style.md`に沿って直す。リポジトリの既存の書式に合わせた結果なら残す

## 完了条件の確認

1. 指示書(単独時は承認した方針)の完了条件と確認の方針を確かめる。コードや設定の変更は`testing-workflow`の「ローカルテストフロー」で行う
2. 満たせなかったら、`~/dotfiles/claude/principles/attack-the-premise.md`に従い「なぜ満たせなかったか」を整理する。分業時は司令塔へ`状態: 相談`で報告し、単独時は`task-workflow`の「委譲」の6に従って「調査」に戻る。判定不能(`~/.claude/skills/testing-workflow/references/evidence-checks.md`の1)はこの「満たせなかった」に含めず、同ファイルの1に従って検証の仕組みを直して取り直す
3. 満たせたときだけ、成果物がリポジトリの変更ならリポジトリの規約に合わせたコミットメッセージでコミットする。それ以外の成果物は、指示書の「成果物」の場所に置く(非公開と指定されたものは、公開リポジトリにコミットしない)

## 報告

分業時は、長い作業なら節目ごとに途中報告し、長い処理は開始時(「作業」の4の1行)と終了時(結果の要点)に報告する。着手前の報告(理解確認)と途中報告には、次の報告の見込み時刻を書く(30分より先にしない。経過時間には自分で気付けないので、司令塔が見込み時刻で見張れるようにするため)。完了したら次の書式で司令塔へ送る。単独時は、完了条件を満たしたら`task-workflow`の「受け入れ検証」に進む。

```
状態: 完了 / 途中 / 相談
やったこと:
成果物: (コミット、またはファイルのパス)
完了条件の結果: (コマンド・結果・ログのパス)
既存テストの変更: (削除・skip・期待値の変更の箇所と理由。無ければ「なし」)
設計思想と手本: (外れた箇所と理由、手本にしたコードと参照元。`read-the-design-intent`・`imitate-only-live-code`。コードを変えないなら省く)
試して外した変更: (「作業」の5の記録。無ければ「なし」)
次にやること(予告と、次の報告の見込み時刻):
気になる点: (範囲外の課題もここに書く)
```

ログ本文はメッセージに貼らず、ファイルのパスと要約だけを送る。
