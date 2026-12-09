# claude/

Claude Code の設定一式。どこに何を置くかを下の表で決める。置き場所を足す・消すときは、この表も直す。

## 置き場所

| 置き場所 | 置くもの | 置かないもの | 読まれ方 |
| --- | --- | --- | --- |
| `CLAUDE.md` | 全プロジェクト共通の指示、柱と原則の索引、運用、応答スタイル | 原則の本文、手順 | 毎セッション自動で読まれる(`~/.claude/CLAUDE.md` へリンク) |
| `principles/` | 原則1つにつき1ファイル。何を・なぜ・使う場面 | 手順、書式、操作の具体 | `CLAUDE.md` の索引から名前で引き、使う場面で読む |
| `guides/` | 複数のスキルにまたがる種類別の規定。その種類のものを書く・操作するときの具体(SKILL.md の書き方、人が読む成果物の書き方、承認と確認なしで進める操作) | 原則の書き直し、`claude/` 全体の強制手段の一覧 | 自動では読まれない。`CLAUDE.md`・`principles/`・SKILL.md・`agents/` から `~/dotfiles/claude/guides/` の絶対パスで参照する |
| `skills/<名前>/SKILL.md` | 手順(いつ・何をするか) | 増減する観点・判定基準 | 利用者が `/名前` で、またはSkillツールで呼ぶ(`~/.claude/skills` へリンク) |
| `skills/<名前>/references/` | そのスキルの手順だけの具体(書式、ブリーフ、判定表、外部サービスの操作) | 原則の書き直し | SKILL.md から参照する。他のスキルからは持ち主のパスで指す |
| `skills/<名前>/scripts/` | そのスキルが実行する道具 | 手で実行する道具 | SKILL.md の手順から実行する |
| `skills/synced/`・`skills/.trash/` | claude.ai から同期されるスキルと、Claude Code の退避先(どちらも `.gitignore` 済み) | 手で書くスキル | Claude Code が置く |
| `roles/` | 分業時に人が起動するセッション(司令塔・実装役)への指示(`.md`)と権限(`.json`) | サブエージェントの定義 | `wezterm/config/roles.lua` が起動時に渡す |
| `agents/` | Agentツールで起動するサブエージェントの定義 | 対等なセッションの役割 | `~/.claude/agents` へリンクし、`subagent_type` として登録される |
| `hooks/` | `settings.json` から配線され、Claude Code のイベント(ツール実行の前後・セッション開始・圧縮・停止など)で走るスクリプトと、その補助モジュール。そのテストは `hooks/tests/` | 文書の lint | `settings.json` から実行される。テストは `python3 -m unittest discover -s claude/hooks/tests` |
| `tests/` | 文書の lint、設定の構文、`scripts/` と `skills/<名前>/scripts/` のテスト | hook のテスト | `python3 -m unittest discover -s claude/tests` |
| `scripts/` | 手で実行する道具 | スキルが実行する道具 | 手で実行する |
| `settings.json`・`statusline-command.sh` | Claude Code の設定とステータスライン | | `~/.claude` へリンクし、Claude Code が読む |
| `README.md` | この地図 | | `claude/` の置き場所を決める・足すときに読む |
| `enforcement-map.md` | ルールと、それを強制する hook・テスト・権限設定の対応表 | | hook・テストを足すときに読む(`tests/test_enforcement_map.py` が追従を確かめる) |

roles/ と agents/ はどちらも役割を書くが、roles/ は人が起動して SendMessage でやり取りする対等なセッション、agents/ は呼び出し元が Agent ツールで起動して結果を受け取るサブエージェントに使う。
