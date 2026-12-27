# claude/

Claude Code の設定一式。どこに何を置くかを「置き場所」の表で決め、今の構成にした理由を「設計判断」に残す。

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
| `hooks/` | `settings.json` か `agents/` の frontmatter から配線され、Claude Code のイベント(ツール実行の前後・セッション開始・圧縮・停止など)で走るスクリプトと、その補助モジュール | テスト、文書の lint | `settings.json` から実行される。`agents/` の frontmatter から配線したものは、そのサブエージェントの中だけで実行される |
| `tests/` | テストを種類ごとのディレクトリに分けて置く。`hooks/` は hook のテスト(`CLAUDE.md` の「やり直せない操作」と照らすものを含む)と `hook_runner.py`、`scripts/` は `scripts/` のテスト、`lint/` は文書の lint と設定の構文 | テスト対象のコード | `python3 -m unittest discover -s claude/tests` |
| `scripts/` | スキル・エージェントから実行する道具と、手で実行する道具 | スキルの手順そのもの | `~/dotfiles/claude/scripts/<名前>` の絶対パスで実行する |
| `settings.json`・`statusline-command.sh` | Claude Code の設定とステータスライン | | `~/.claude` へリンクし、Claude Code が読む |
| `README.md` | この地図と設計判断 | | `claude/` の置き場所を決める・足すときと、設計を変えるときに読む |

### スキル間の流れ

矢印は、スキル・エージェントが本文で相手のスキル・節・ファイル・エージェントを使うこと。description と、相手を主語にした線引きの文(「`task-workflow`が行う」)は矢印にしない。`task-workflow` がタスクの入口で、カテゴリごとの手順は `task-workflow` の `tasks/` にある。

```mermaid
flowchart LR
  pickup["session-pickup"] -->|"途中の工程から"| tw["task-workflow"]
  tw -->|"作業メモの手順の行の書式"| pickup
  tw -->|"確認の範囲、実機テストフロー"| test["verification"]
  tw -->|"出どころ、進捗の記録・完了"| notion["notion-task-workflow"]
  tw -->|"方針を立てる前"| design["design"]
  tw -->|"作業・修正 (毎回新しく起動)"| worker["worker (エージェント)"]
  tw -->|"レビュー・再レビュー (同じエージェントに SendMessage、仕切り直しでは新しく起動)"| reviewer["reviewer (エージェント)"]
  tw -->|"分け方・載せる証拠、作成・CI・オープン"| pr["pull-request"]
  tw -->|"書き終えたら (文書作成・調査のカテゴリ)"| wc["writing-check"]
  pr -->|"PR本文に入れるリンク、完了"| notion
  pr -->|"PR本文を記録と照らす"| reviewer
  pr -->|"CI の失敗を直す「修正」、指摘への対応で直す「作業」から"| tw
  notion -->|"進捗の記録の書き方"| pickup
  pickup -->|"全体のレビューのやり直し"| reviewer
```

## 設計判断

理由がファイルの中から読み取りにくい判断だけを載せる。変えるときは、書いてある理由が今も当てはまるかを確かめ、この節も直す。

- 原則の中身はスキルや guides に書き写さず、原則N「見出し」で指す。写すと、原則を変えるたびに写しを探して直すことになるため
- 検証だけのタスクも `task-workflow` から始める。検証のスキルが直接引き受けていたときは、方針の承認もレビューも通らなかったため
- 入口のスキルの名前は、`session-notes.py` がセッションの開始・再開・`/clear`・圧縮のたびに出す。description だけで選ばせると飛ばされやすいため
- スキルの description には手順を書かず、300字以下にする。全スキルの description が毎セッション読み込まれるため
- 文脈の使用率が50%を超えても、セッションを切り替えずに作業メモを更新して続ける。50%で引き継ぐ方式は、作業の流れを切ったためやめた
- タスクの完了時や切り替えでも `/clear` は勧めない。圧縮と再開の後は、作業メモと今の段の手順の中身を `restore-context.py` が添付する。「Read して」と指示するだけでは読まれないことがあり、`tasks/`・`references/` は圧縮で抜けるため。1つの hook の出力は10,000字で切られるので、部分ごとに分けて配線する。再開したことのあるセッションでは、呼んだスキルの本文が圧縮で抜けるので、圧縮の後も `SKILL.md` を添付する。自動圧縮の窓(`autoCompactWindow`)は 200,000 にする。`/clear` をやめると会話が伸びて消費が増えるので、既定(約367Kで圧縮)より早く圧縮して抑える。推定では、`/clear` で区切る運用に比べた入力は 200K で -17〜+6%、既定の窓で +7〜13% 以上で、節約になるとは言えず、代わりに圧縮の回数が約5倍になる。設定一式を変えた PR のマージ後の `/clear` は、動いているセッションが前の設定を読んだままになるので残す
- Notion には区切りごとの進捗を書かない。書き込みのたびに承認が要り、作業が止まるため
- 作業役に push・PR・gh をさせない決まりは、hook があっても `worker.md` に残す。hook はドラフト PR の作成と作業ブランチへの push を止めないため
- レビューの指摘が2回の修正で直らなければ、3回目に入らず仕切り直す。残り続けるのは方針の前提が外れている疑いがあるためで、試行に関わっていないエージェントに前提を見直させる。試した変更は古いブランチに残して新しいブランチで作り直し、新しい作業役とレビュー役には新方針だけを渡す。失敗した試行の差分や経緯を読むと、そのやり方に引っ張られるため。古いブランチは、途中で消すと確認でユーザーを待たせるので、成果物を出す段でまとめて消す
- エージェントの `tools` に Grep と Glob を書かない。今使っている Claude Code のビルドに無いため
- gh と MCP の操作は、読み取りの一覧に無ければ確認する。書き込みを並べる方式(`settings.json` の `permissions.ask` を含む)では、載せ忘れた操作と後から増えた操作が確認なしで通ったため。意図した例外(証拠つきのドラフト PR の作成、Artifact の公開など)は、`ask-pr-evidence.py`・`block-pr-write-actions.py`・`ask-mcp-writes.py` の docstring にある。ラベルと担当の付け外しだけの `gh pr edit`・`gh issue edit` と、ボードへの追加と欄の変更(`gh project item-add`・`item-edit`)も確認しない。外せば(戻せば)元になり、確認が何度も出て作業が止まったため。条件は `ask-irreversible-commands.py` の docstring にある
- 図や比べたものの宣言が無い PR の作成と、ドラフトでない作成は、確認ではなく `ask-pr-evidence.py` が止めて差し戻す。本文かコマンドを直せば作業役だけで通せるので、ユーザーを待たせないため
- ブランチの切り替えと worktree の作成には、確認の hook を付けない。git の操作で戻せるため
- hook は珍しい形(変数で組んだコマンド名、展開で増える引数、省略形、知らないラッパー、パイプで渡すスクリプトなど)を読まない。読む方式では、止めや確認の多くが読み取りや本文中の言及から出て作業が止まったため
- 作業フォルダが一時ディレクトリの呼び出しでは、作業メモを読み書きしない(`temp_dirs.py`)。試行が本物の記録置き場に書くと、後の試行と `session-pickup` がそのメモを読んで結果が汚れたため
- スクリプトの中から呼ばれた破棄(`git reset --hard`・`git clean`・ファイルの削除)は、止めずに戻せるようにする。`block-discard-changes.py` はコマンドの文字列しか見ないので、`backup-uncommitted.py` が Bash の直前に未コミットの変更をリポジトリの外へ退避し、`restore_uncommitted.py` で取り出す。スクリプトの中身まで検査する方式を試すと、例文に書かれた git コマンドを誤って止め、組み立てた引数や `shutil.rmtree` は通したため
- 背景色の指定が無い HTML の公開は `block-artifact-without-background.py` で止める。公開し直せば直る見た目の不具合だが、公開したページがスマホのダークモードで黒地に黒字になったことがあるため
- テストは hook やスクリプトの隣に置かず、`tests/` に集める。1つのコマンドですべて流すため

## 設定を変えるとき

### 参照の向き

| 参照する側 | 参照してよいもの | 書き方 | しないこと |
| --- | --- | --- | --- |
| `CLAUDE.md` | guides、スキル、スキルの `references/` | スキルは名前、guides と `references/` は絶対パス | |
| `guides/` | 他の guides、スキルとその節・ファイル、hook、`scripts/` | guides・`scripts/`・hook の置き場所は絶対パス、スキルの節は「`<スキル>`の「<節名>」」、スキルのファイルは「`<スキル>`の`references/<ファイル>`」、個々の hook はファイル名 | |
| `skills/<名前>/SKILL.md`・`references/`・`tasks/` | guides、他のスキルとその節・ファイル、エージェント、`CLAUDE.md`、`README.md`、hook、`scripts/` | guides・`scripts/`・`README.md` は絶対パス、他のスキルの節は「`<スキル>`の「<節名>」」、ファイルは「`<スキル>`の`references/<ファイル>`」(`tasks/` も同じ)。エージェントは名前、`CLAUDE.md` は絶対パスか原則N「見出し」、hook はファイル名 | |
| `hooks/` | guides、スキルとそのファイル、`CLAUDE.md` の節(docstring と止めたときのメッセージで根拠として)、他の hook、`scripts/`、`settings.json`、`statusline-command.sh`、`tests/` | スキルは名前、guides・`scripts/`・スキルのファイルは絶対パス、`CLAUDE.md` は節名を添える、他の hook と設定のファイルはファイル名 | 文書の手順を hook の中に書き写すこと |
| `agents/` | guides、他のエージェント、`scripts/`、`CLAUDE.md`、`README.md`、hook | エージェントは名前、`scripts/`・`CLAUDE.md` は絶対パス、guides・`README.md` は対象リポジトリの中のパス、hook は frontmatter の `hooks` から `settings.json` と同じ絶対パスで呼ぶ | |
| `scripts/` | スキルのファイル、hook、`settings.json`、`tests/` | スキルのファイル・`settings.json`・`tests/` はリポジトリ直下からのパス、hook はファイル名 | |
| `settings.json`・`statusline-command.sh` | hook、`scripts/`、`statusline-command.sh` | `settings.json` は絶対パス、`statusline-command.sh` はファイル名 | |

- サブエージェントに読ませるファイルは、委譲先がそのまま開けるように、スキルのファイルでも絶対パスで書く

### 変えたあと

1. 置き場所を足す・消したときは「置き場所」の表を直す。スキルかエージェントを足す・消したときは「スキル間の流れ」の図も直す
2. リポジトリ直下でテストを流す。`claude/tests/lint/` の `test_layout.py` は置き場所の表と図のノードを、`test_readme_refs.py` は図の矢印と、参照の向きの表の「参照してよいもの」を、実物と照らす。ほかに次も確かめる
   - `test_irreversible_operations.py`(`claude/tests/hooks/`): `CLAUDE.md` の原則4「人間をボトルネックにさせない」にある「やり直せない操作」を、配線した hook が止めること。一覧に項目を足したら、このテストに実例か、止めない理由を足す
   - `test_skill_lint.py`: SKILL.md が `~/dotfiles/claude/guides/skill-authoring.md` の型のうち、機械で判定できるものを満たすこと
   - `test_layout.py`: どこからも参照されないファイルが無いこと。`references/`・`tasks/` は、`claude/` の Markdown からの参照だけを数える。`guides/`・`scripts/` は、`claude/` の Markdown・コード・設定と `.github/workflows/` に書かれたパス、`scripts/` のスクリプトどうしの import を数える。この README、テスト、`settings.json` の `permissions` は、どちらでも参照に数えない

   ```bash
   python3 -m unittest discover -s claude/tests
   ```

   種類ごとに絞るときは `python3 -m unittest discover -s claude/tests/hooks -t claude/tests` のように `-t claude/tests` を付ける

3. `~/.claude` へのリンクを足すときは、`ansible/group_vars/all.yml` の `dotfile_links` に足し、`~/dotfiles/scripts/setup.sh --tags links` で作る
