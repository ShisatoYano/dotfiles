# claude/

Claude Code の設定一式。どこに何を置くかを下の表で決める。置き場所を足す・消すときは、この表も直す。

## 置き場所

| 置き場所 | 置くもの | 置かないもの | 読まれ方 |
| --- | --- | --- | --- |
| `CLAUDE.md` | 全プロジェクト共通の指示、柱と原則の索引、運用、応答スタイル | 原則の本文、手順 | 毎セッション自動で読まれる(`~/.claude/CLAUDE.md` へリンク) |
| `principles/` | 原則1つにつき1ファイル。何を・なぜ・使う場面、手順の置き場所(「手順:」の1行) | 手順、書式、操作の具体 | `CLAUDE.md` の索引から名前で引き、使う場面で読む |
| `guides/` | 複数のスキルにまたがる種類別の規定。その種類のものを書く・操作するときの具体(SKILL.md の書き方、人が読む成果物の書き方、承認と確認なしで進める操作) | 原則の書き直し、`claude/` 全体の強制手段の一覧 | 自動では読まれない。`CLAUDE.md`・SKILL.md・`roles/`・`agents/` から `~/dotfiles/claude/guides/` の絶対パスで参照し、`principles/` からは「手順:」の行で指す |
| `skills/<名前>/SKILL.md` | 手順(いつ・何をするか) | 増減する観点・判定基準 | 利用者が `/名前` で、またはSkillツールで呼ぶ(`~/.claude/skills` へリンク) |
| `skills/<名前>/references/` | そのスキルの手順だけの具体(書式、ブリーフ、判定表、外部サービスの操作) | 原則の書き直し | SKILL.md から参照する。他のスキルからは持ち主のパスで指す |
| `skills/synced/`・`skills/.trash/` | claude.ai から同期されるスキルと、Claude Code の退避先(どちらも `.gitignore` 済み) | 手で書くスキル | Claude Code が置く |
| `roles/` | 分業時に人が起動するセッション(司令塔・実装役)への指示(`.md`)と権限(`.json`) | サブエージェントの定義 | `wezterm/config/roles.lua` が起動時に渡す |
| `agents/` | Agentツールで起動するサブエージェントの定義 | 対等なセッションの役割 | `~/.claude/agents` へリンクし、`subagent_type` として登録される |
| `hooks/` | `settings.json` から配線され、Claude Code のイベント(ツール実行の前後・セッション開始・圧縮・停止など)で走るスクリプトと、その補助モジュール。そのテストは `hooks/tests/` | 文書の lint | `settings.json` から実行される。テストは `python3 -m unittest discover -s claude/hooks/tests` |
| `tests/` | 文書の lint、設定の構文、`scripts/` のテスト | hook のテスト | `python3 -m unittest discover -s claude/tests` |
| `scripts/` | スキル・guides・wezterm から実行する道具と、手で実行する道具 | スキルの手順そのもの | `~/dotfiles/claude/scripts/<名前>` の絶対パスで実行する |
| `settings.json`・`statusline-command.sh` | Claude Code の設定とステータスライン | | `~/.claude` へリンクし、Claude Code が読む |
| `README.md` | この地図 | | `claude/` の置き場所を決める・足すときに読む |
| `enforcement-map.md` | ルールと、それを強制する hook・テスト・権限設定の対応表 | | hook・テストを足すときに読む(`tests/test_enforcement_map.py` が追従を確かめる) |

roles/ と agents/ はどちらも役割を書くが、roles/ は人が起動して SendMessage でやり取りする対等なセッション、agents/ は呼び出し元が Agent ツールで起動して結果を受け取るサブエージェントに使う。

## 参照の向き

原則を正とし、手順の層は原則を名前で引く。原則の本文は、手順の層を知らなくても読めるようにする。

| 参照する側 | 参照してよいもの | 書き方 | しないこと |
| --- | --- | --- | --- |
| `CLAUDE.md` | 原則、guides、スキル、スキルの `references/` | 原則とスキルは名前、guides と `references/` は絶対パス | 原則の本文の言い換え(索引の1行要約を除く) |
| `principles/` | 他の原則。他の層は本文冒頭の「- 手順:」の1行だけ(guides、スキルとその節・ファイル、agent 定義、`enforcement-map.md` などの手順の層) | 原則とスキルは名前、guides・agent 定義・`enforcement-map.md` は絶対パス、スキルの節とファイルはスキルの行と同じ。手順の側に原則の例外を書いたときも、この行で手順を指す | 本文の中で guides・スキル・agent 定義・hook・`enforcement-map.md` を指すこと、操作の具体を書くこと |
| `guides/` | 原則、他の guides、スキルとその節・ファイル、hook、`scripts/`、`enforcement-map.md` | 原則は名前、guides・`scripts/`・`enforcement-map.md`・hook の置き場所は絶対パス、スキルの節は「`<スキル>`の「<節名>」」、スキルのファイルは「`<スキル>`の`references/<ファイル>`」、個々の hook はファイル名 | 原則の中身(何を・なぜ・理由)の言い換え |
| `skills/<名前>/SKILL.md`・`references/` | 原則、柱、guides、他のスキルとその節・ファイル、agent、`roles/`、`CLAUDE.md`、`enforcement-map.md`、hook、`scripts/` | 原則と agent は名前。柱は「柱5「読む人の負担を最小にする」」のように番号と名前を一緒に書く。他のスキルの節は「`<スキル>`の「<節名>」」、ファイルは「`<スキル>`の`references/<ファイル>`」。`roles/`・`CLAUDE.md`・`enforcement-map.md` は絶対パス、hook はファイル名 | 原則の中身の言い換え、番号だけで柱を指すこと |
| `roles/`・`agents/` | スキルと同じ | スキルと同じ | スキルと同じ |
| `hooks/` | 原則、guides、スキルとそのファイル、`CLAUDE.md` の節(docstring と止めたときのメッセージで根拠として) | 原則とスキルは名前、guides とスキルのファイルは絶対パス、`CLAUDE.md` は節名を添える | 文書の手順を hook の中に書き写すこと |
| `enforcement-map.md` | すべての層(ルールの出典として) | `claude/` からの相対パス | |

- 原則を名前で引くときは名前だけを書き、中身を言い換えて添えない。言い換えた文は、原則を直したときに手順の側で古いまま残る
- サブエージェントに読ませるファイルは、委譲先がそのまま開けるように、スキルのファイルでも絶対パスで書く
- 柱を番号だけで指すと、柱を組み直したときに指す原則が黙って入れ替わる

## スキル間の流れ

実線は呼び出し(相手の節を使う)、点線は記録を介した受け渡し。`task-planning`・`pr-task-planning` は他のスキルの一部としてだけ使い、`reflect`・`verification-skill`・`pr-watch` はユーザーが `/名前` で呼んだときだけ動く。

```mermaid
flowchart LR
  daily["daily-task-workflow"] -->|"一覧 (Explore)"| tplan["task-planning"]
  daily -->|"選んだタスクを1件ずつ"| tw["task-workflow"]
  pickup["session-pickup"] -->|"途中の工程から"| tw
  pickup -->|"方針が承認済みで単独時"| te["task-execution"]
  reflect["reflect (手動)"] -->|"承認した案を1タスクに"| tw
  vskill["verification-skill (手動)"] -->|"設計を1タスクに"| tw
  tw -->|"単独時の作業"| te
  tw -->|"確認の方針、実機テストフロー"| test["testing-workflow"]
  te -->|"ローカルテストフロー"| test
  tw -->|"進捗の記録・完了 (出どころがnotion)"| notion["notion-task-workflow"]
  notion -.->|"daily-task-logs"| tplan
  prw["pr-workflow"] -->|"一覧・優先度"| prtp["pr-task-planning"]
  watch["pr-watch (手動)"] -->|"一覧 (Explore)"| prtp
  watch -->|"レビュー実施、下書きと送信、マージ可否"| prw
  prw -->|"指摘の修正 (feedback-fix)"| tw
```

PRは `task-workflow` の「成果物の提出」で作り、作った後の確認・レビュー・マージは `pr-workflow`・`pr-watch` が扱う。`task-workflow` は `pr-workflow` の `references/`(`review-criteria.md`・`feedback-fix.md`)を参照するが、`pr-workflow` を呼び出しはしない。`CLAUDE.md` の「運用」は、作業メモの書式として `notion-task-workflow` の `references/progress-record-format.md` を指し、タスクの完了時と別のタスクに移るときに `session-pickup` での再開を提案させる。
