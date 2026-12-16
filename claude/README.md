# claude/

Claude Code の設定一式。どこに何を置くかを「置き場所」の表で決める。

## 置き場所

| 置き場所 | 置くもの | 置かないもの | 読まれ方 |
| --- | --- | --- | --- |
| `CLAUDE.md` | 全プロジェクト共通の指示、目的・原則・ルール、運用、応答スタイル | 手順 | 毎セッション自動で読まれる(`~/.claude/CLAUDE.md` へリンク) |
| `guides/` | 複数のスキルにまたがる種類別の規定。その種類のものを書く・操作するときの具体(SKILL.md の書き方) | 原則の書き直し、`claude/` 全体の強制手段の一覧 | 自動では読まれない。`CLAUDE.md`・SKILL.md から `~/dotfiles/claude/guides/` の絶対パスで参照する |
| `skills/<名前>/SKILL.md` | 手順(いつ・何をするか) | 増減する観点・判定基準 | 利用者が `/名前` で、またはSkillツールで呼ぶ(`~/.claude/skills` へリンク) |
| `skills/<名前>/references/` | そのスキルの手順だけの具体(書式、ブリーフ、判定表、外部サービスの操作) | 原則の書き直し | SKILL.md から参照する。他のスキルからは「参照の向き」の書き方で指す |
| `skills/<名前>/tasks/` | 入口のスキル(`task-workflow`)が振り分ける、カテゴリごとの固有の手順と返すもの | カテゴリに共通の流れ | SKILL.md からファイル名で振り分け、作業役には絶対パスで渡す |
| `skills/synced/`・`skills/.trash/` | claude.ai から同期されるスキルと、Claude Code の退避先(どちらも `.gitignore` 済み) | 手で書くスキル | Claude Code が置く |
| `agents/<名前>.md` | サブエージェントの定義(作業役 `worker`、レビュー役 `reviewer`)。役割、使えるツール、決まり、返すもの | 呼び出し側の手順 | Agentツールの `subagent_type` で起動する(`~/.claude/agents` へリンク) |
| `hooks/` | `settings.json` から配線され、Claude Code のイベント(ツール実行の前後・セッション開始・圧縮・停止など)で走るスクリプトと、その補助モジュール | テスト、文書の lint | `settings.json` から実行される |
| `tests/` | テストを種類ごとのディレクトリに分けて置く。`hooks/` は hook のテストと `hook_runner.py`、`scripts/` は `scripts/` のテスト、`lint/` は文書の lint と設定の構文 | テスト対象のコード | `python3 -m unittest discover -s claude/tests` |
| `scripts/` | スキル・エージェントから実行する道具と、手で実行する道具 | スキルの手順そのもの | `~/dotfiles/claude/scripts/<名前>` の絶対パスで実行する |
| `settings.json`・`statusline-command.sh` | Claude Code の設定とステータスライン | | `~/.claude` へリンクし、Claude Code が読む |
| `README.md` | この地図 | | `claude/` の置き場所を決める・足すときに読む |

### スキル間の流れ

矢印は、スキル・エージェントが本文で相手のスキル・節・ファイル・エージェントを使うこと。description と、相手を主語にした線引きの文(「`task-workflow`が行う」)は矢印にしない。`task-workflow` がタスクの入口で、カテゴリごとの手順は `task-workflow` の `tasks/` にある。`reflect` はユーザーが `/名前` で呼んだときだけ動く。

```mermaid
flowchart LR
  pickup["session-pickup"] -->|"途中の工程から"| tw["task-workflow"]
  reflect["reflect (手動)"] -->|"承認した案を1タスクに"| tw
  tw -->|"確認の範囲、実機テストフロー"| test["verification"]
  tw -->|"出どころ、進捗の記録・完了"| notion["notion-task-workflow"]
  tw -->|"方針を立てる前"| design["design"]
  tw -->|"作業・修正 (毎回新しく起動)"| worker["worker (エージェント)"]
  tw -->|"レビュー・再レビュー (同じエージェントに SendMessage)"| reviewer["reviewer (エージェント)"]
  tw -->|"分け方・載せる証拠、作成・CI・オープン"| pr["pull-request"]
  tw -->|"書き終えたら (文書作成・調査のカテゴリ)"| wc["writing-check"]
  pr -->|"PR本文に入れるリンク、完了"| notion
  pr -->|"CI の失敗を直す「修正」"| tw
  notion -->|"進捗の記録の書き方"| pickup
  pickup -->|"全体のレビューのやり直し"| reviewer
```

## 設定を変えるとき

### 参照の向き

| 参照する側 | 参照してよいもの | 書き方 | しないこと |
| --- | --- | --- | --- |
| `CLAUDE.md` | guides、スキル、スキルの `references/` | スキルは名前、guides と `references/` は絶対パス | |
| `guides/` | 他の guides、スキルとその節・ファイル、hook、`scripts/` | guides・`scripts/`・hook の置き場所は絶対パス、スキルの節は「`<スキル>`の「<節名>」」、スキルのファイルは「`<スキル>`の`references/<ファイル>`」、個々の hook はファイル名 | |
| `skills/<名前>/SKILL.md`・`references/`・`tasks/` | guides、他のスキルとその節・ファイル、エージェント、`CLAUDE.md`、`README.md`、hook、`scripts/` | guides・`scripts/`・`README.md` は絶対パス、他のスキルの節は「`<スキル>`の「<節名>」」、ファイルは「`<スキル>`の`references/<ファイル>`」(`tasks/` も同じ)。エージェントは名前、`CLAUDE.md` は絶対パスか原則N「見出し」、hook はファイル名 | |
| `hooks/` | guides、スキルとそのファイル、`CLAUDE.md` の節(docstring と止めたときのメッセージで根拠として)、他の hook、`settings.json`、`statusline-command.sh` | スキルは名前、guides とスキルのファイルは絶対パス、`CLAUDE.md` は節名を添える、他の hook と設定のファイルはファイル名 | 文書の手順を hook の中に書き写すこと |
| `agents/` | 他のエージェント、`scripts/`、`CLAUDE.md`、`README.md` | エージェントは名前、`scripts/`・`CLAUDE.md` は絶対パス、`README.md` は対象リポジトリの中のパス | |
| `scripts/` | スキルのファイル | リポジトリ直下からのパス | |
| `settings.json`・`statusline-command.sh` | hook、`scripts/`、`statusline-command.sh` | `settings.json` は絶対パス、`statusline-command.sh` はファイル名 | |

- サブエージェントに読ませるファイルは、委譲先がそのまま開けるように、スキルのファイルでも絶対パスで書く

### 変えたあと

1. 置き場所を足す・消したときは「置き場所」の表を直す。スキルかエージェントを足す・消したときは「スキル間の流れ」の図も直す
2. リポジトリ直下でテストを流す。`claude/tests/lint/` の `test_layout.py` は置き場所の表と図のノードを、`test_readme_refs.py` は図の矢印と、参照の向きの表の「参照してよいもの」を、実物と照らす

   ```bash
   python3 -m unittest discover -s claude/tests
   ```

   種類ごとに絞るときは `python3 -m unittest discover -s claude/tests/hooks -t claude/tests` のように `-t claude/tests` を付ける

3. `~/.claude` へのリンクを足すときは、`ansible/group_vars/all.yml` の `dotfile_links` に足し、`~/dotfiles/scripts/setup.sh --tags links` で作る
