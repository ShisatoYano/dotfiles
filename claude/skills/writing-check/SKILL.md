---
name: writing-check
description: Use when writing or checking a deliverable people read (slides, an Artifact, a document or report, a PR body, a commit message) for AI-sounding patterns before showing it. Not for terminal replies or code comments; SKILL.md and agent definitions follow skill-authoring.md instead.
---

# Writing Check

人が読む成果物を`~/.claude/skills/writing-check/references/style-rules.md`の規約に沿って書き、機械的な検出と通読で直してから示す。

## 書く前

1. 当てるのは人が読む成果物(スライド・Artifact・ドキュメント・レポート・PR 本文・コミットメッセージ)で、ターミナルの応答・コードコメント・SKILL.md と agent 定義には当てない
2. フォント・配色・構成・語り口は、ユーザーの指定、既存資料(アドオン・テンプレート・過去の資料を含む)、汎用の規則の順で決め、最後に`~/.claude/skills/writing-check/references/style-rules.md`に従う。指定されなかった部分をツールやモデルの初期値に任せない
3. 図や写真は本物(実測データ・実際の画面・撮影した写真)を使い、生成画像は使わない

## 書き終えたら

1. `python3 ~/dotfiles/claude/scripts/check_prose.py <ファイル>`で機械的に分かるもの(絵文字・末尾の「→」・「〜とは?」型の見出し・英大文字のラベル・全項目が太字ラベルの箇条書き・英文の AI 語彙の一部・語をつなぐダッシュ)を検出して直す
2. コミットメッセージは`git log -1 --format=%B | python3 ~/dotfiles/claude/scripts/check_prose.py -`で確かめる
3. 通読して`~/.claude/skills/writing-check/references/style-rules.md`のパターンに当たる箇所を直してから示す

## 返すもの

- `check_prose.py`の出力(検出が0件か、残した検出とその理由)
- 通読で直した箇所
