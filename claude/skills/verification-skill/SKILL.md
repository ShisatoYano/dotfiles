---
name: verification-skill
description: Run via `/verification-skill` to create or maintain a project's verification skill (`.claude/skills/verify-*`) that captures how to launch, check, drive, record and tear down a simulation or log-replay check. Running tests is `testing-workflow`; writing the files is `task-workflow`.
disable-model-invocation: true
---

# Verification Skill

対象リポジトリの検証用スキル(`<対象リポジトリ>/.claude/skills/verify-<名前>/`)を作る・保守する。検証用スキルは、シミュレーションや記録データ再生での検証の「起動・状態確認・操作・証拠の保存・片付け」と、確かめる機能の一覧をまとめたもので、`testing-workflow`の「ローカルテストフロー」が起動方法の出どころとして使う。このSkillは調べて設計やずれを提示するところまでを行い、書き込みと実際の通し実行は対象リポジトリでの`task-workflow`の1タスクとして渡す。

## 前提

- このSkillの中で行うのは読み取りと提示、読み取り専用のサブエージェントへの委譲だけ。ファイルの編集・コマンドの実行による検証はしない(司令塔のセッションからも使えるようにするため)
- 対象リポジトリで開いたセッションから使う。外で呼ばれたら、対象リポジトリのパスを聞く
- 検証用スキルは対象リポジトリに置かれる。dotfiles(公開リポジトリ)へは`~/dotfiles/claude/principles/keep-private-out-of-public.md`に従う
- 生成する検証用スキルの形は`references/skill-template.md`(SKILL.md)と`references/feature-template.md`(機能1件)に従う
- 検証用スキルはSkillツールで呼ばず、`.claude/skills/verify-*/SKILL.md`を読んで手順に従う(分業時の実装役も使えるようにするため)

## サブワークフロー1: 作成(create)

1. 対象リポジトリの`.claude/skills/verify-*`を確かめる。作りたい面を扱うものが既にあれば、サブワークフロー2を案内して終える
2. 対象リポジトリをコードから調べ、ユーザーには調べても分からないこと(現場の事情、使える計算機など)だけを聞く。調べること:
   - 検証の面(シミュレーション・記録データ再生)と、それぞれで確かめられる機能
   - 起動方法: launchファイル、ビルドとsourceの手順、必要な環境変数、準備完了をどう判定できるか
   - 操作の手段: シナリオの指定方法、記録データの再生方法(区間の切り出し、レートの指定)
   - 観測できる証拠: トピックの記録、ログ、画像
   - 並走できるか: `ROS_DOMAIN_ID`などで別のインスタンスと分けられるか。分けられないならそう書く
3. 調べた結果から設計をユーザーに提示し、承認を得る。設計は、`references/skill-template.md`の各節を埋めた案と、機能の一覧の最初の3〜5件(`references/feature-template.md`の項目を埋めたもの)にする。`~/dotfiles/claude/principles/cite-primary-sources.md`に従い事実と推測を分けて書く
4. 承認した設計を、対象リポジトリでの`task-workflow`の1タスク(種類は実装)として渡す。完了条件と中断条件には次を入れる(通していない手順は、書いた時点で誤りを含んでいても気付けないため):
   - 完了条件: 生成した検証用スキルのSKILL.mdを読んでその手順どおりに、起動 → 状態確認 → 機能の一覧の1件を操作 → 証拠の保存 → 片付けを1回通し、片付けの後も証拠が残っていること。代わりの環境で通した場合は、本番の環境と違う手順を「未確認」として書き残す
   - 中断条件: 通せない(届かない計算機など)とき。SKILL.mdの冒頭に下書きであることと、通せなかった手順・理由を書いたうえで止めて相談する

## サブワークフロー2: 保守(maintain)

1. 対象の検証用スキル(`.claude/skills/verify-*`)を特定する。複数あればどれを保守するかユーザーに聞き、1つも無ければサブワークフロー1を案内して終える
2. SKILL.mdの「機能の一覧」の索引と、`features/`配下の実ファイルの食い違い(索引にだけある、ファイルにだけある、名前が違う)を確かめる
3. 機能ごとに`Explore`サブエージェントを並列で立てる(`~/dotfiles/claude/rules/context-delegation.md`に従う)。ソースから動きを推論させるので、Agentツールの`model`に呼び出し元と同じモデル(Fableの扱いは`guard-the-context-window`)を明示する。機能が10件を超えたら、立てる前に件数を示して、全部やるか絞るかをユーザーに確認する(以降は調べた機能だけを扱う)。プロンプトには検証用スキルのパスと機能ファイルのパスを渡し、次の3つを返させる:
   - ソースから読んだ、その機能の動き
   - 機能ファイルとのずれ(根拠のファイル:行付き)
   - 今の手順で動作を確かめる手順を1つ
4. ずれを仕分け、3で調べた機能をすべて実際に1回ずつ動かすこと(検証用スキルのSKILL.mdを読んで手順どおりに)を完了条件にして、対象リポジトリでの`task-workflow`の1タスクとして渡す。仕分け:
   - 説明のずれ: 機能の一覧と機能ファイルを直す
   - 動かせない(操作の手段が足りない): 検証用スキル側(手順・補助スクリプト)を直す
   - 製品の不具合: 直さずに報告し、別タスクの下書きにする(検証用スキルのディレクトリの外は触らないため)
5. 渡したタスクの結果を受けて、「問題なし / 修正あり / 中断(理由)」のどれかでユーザーに報告する
