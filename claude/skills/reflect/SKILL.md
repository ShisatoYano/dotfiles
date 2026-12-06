---
name: reflect
description: Use only when the user explicitly asks to reflect on past work and pick up lessons (`/reflect`, "振り返って教訓を拾って") — never start it on your own. Reads the current session or a project's conversation logs for a given period, sorts each lesson into a mechanism (hook, test or script), a wording change to a skill or rule, or discard, and presents the list for approval. Approved items are handed to `task-workflow` as one task; this skill edits nothing itself.
---

# Reflect

会話や作業記録から教訓を拾い、「仕組みへ / 文言へ / 捨てる」に振り分けて、採用する案をユーザーに選んでもらう。文章のルールは破っても何も失敗しないので、hook・テスト・スクリプトで防げないかを先に検討する。採用した案の反映(編集・受け入れ検証・PR)は`task-workflow`に1タスクとして渡し、このSkillの中ではファイルを編集しない。

## 前提

- ユーザーが明示的に頼んだときだけ使う。ほかのSkillの途中や完了時に自分から始めない
- このSkillの中で行うのは読み取りと提示だけ。ファイルの編集、Notion・GitHubへの書き込みはしない
- 拾った教訓はdotfiles(公開リポジトリ)のスキル・ルールに書かれうるので、非公開プロジェクトの固有名・構成は提示の前に除く(`~/.claude/CLAUDE.md`の「扱っているプロジェクト」)

## 教訓の洗い出し

1. 対象を決める
   - (a) 今のセッション: メインスレッドで会話を読み、3を当てはめてから4へ進む
   - (b) 会話記録: ユーザーにプロジェクトと期間を指定してもらい、`~/.claude/projects/<slug>/*.jsonl`から該当するものを選ぶ(`<slug>`は作業ディレクトリの絶対パスの`/`を`-`にしたもの。例: `/home/me/dotfiles`は`-home-me-dotfiles`)。ほかのプロジェクトの記録は、指定されたときだけ読む
   - (b)で対象が10件を超えたら、読む前に件数を示して、全部読むか絞るかをユーザーに確認する(コンテキストとトークンを使いすぎないため)
2. (b)は記録1件ごとに`Explore`サブエージェントへ委譲し、要約だけを受け取る(`~/dotfiles/claude/rules/context-delegation.md`に従う)。拾う内容に判断が要るので、Agentツールの`model`に呼び出し元と同じモデルを明示する(省くとエージェント定義側の軽いモデルで動く)。プロンプトには記録のパスを渡し、拾う基準は言い換えずに`~/.claude/skills/reflect/SKILL.md`の「教訓の洗い出し」の3を直接読ませる(Skillツールで呼ばせると5以降まで進んでしまうため)。返させるのは教訓の候補と、根拠になった出来事・紐づきそうな節だけで、4以降はさせない
3. 拾うもの: ユーザーの訂正、手戻り、受け入れ検証で見つかった不合格、後から見つかった不具合、使われるべきだったのに使われなかったスキル・手順
4. メインスレッドで紐づく節を実際に読み、次の3つに照らす。満たさない基準があるものは落とさず、その基準を理由に添えて5の「捨てる」に回す。既に書いてあるものも、書いてある場所を添えて「捨てる」に回す
   - 半年後も成り立つ(一度きりのもの、SHA・件数など古くなる情報は満たさない)
   - 次の作業の行動を変える
   - 既存のスキル・ルールの特定の節に紐づく

## 振り分けと提示

5. すべての教訓を次の3つに振り分ける。4で「捨てる」に回したもの以外は、仕組みへに当たらないかを先に検討する
   - 仕組みへ: hook・テスト・スクリプトで防げるもの。`~/dotfiles/claude/rules/enforcement-map.md`の「強制できる候補」に足す行の案、またはhook・テストの案
   - 文言へ: 判断が要るもの。該当するスキル・ルールの節と、変更前後の文
   - 捨てる: 4で基準を満たさなかったもの(満たさない基準を添える)と、既に書いてあるもの(書いてある場所を添える)
6. 非公開プロジェクト由来の教訓は、固有名・構成を除いた一般形に書き直す(dotfilesは公開リポジトリのため)
7. 3分類の一覧を`~/.claude/CLAUDE.md`の「応答スタイル」に従って示し(大きい表はArtifact)、採用する案を`AskUserQuestion`の`multiSelect`で選んでもらう

## 反映

8. 承認された案を、`task-workflow`の1タスクとして渡す(Issue・Notionのタスクは無い、その場の依頼として)。種類(文言はドキュメント、hook・テストは実装)は`task-workflow`の「事前準備」で決まる。編集・受け入れ検証・PRはそちらで行う(司令塔が作業ツリーを編集しない分担を守り、変更に受け入れ検証を通すため)
9. 採用されなかった案と捨てた教訓は、どこにも書かずに終える
