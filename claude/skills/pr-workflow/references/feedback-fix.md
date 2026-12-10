# 自分のPRへの指摘を直す

`pr-workflow`の「レビューコメント対応支援」と`pr-watch`の「承認後の送信」で、ユーザーが「直す」を選んだ指摘を、Claudeが直してPRのブランチにpushし、直したコミットを示して返信する手順。修正そのものは`task-workflow`の1タスクとして行い、ここではPRのブランチで作業するための差分だけを決める。マージは今までどおりユーザーが行う。

## 準備

1. `gh pr view <number> --repo <owner/repo> --json headRefName,headRefOid,headRepositoryOwner,isCrossRepository`で、headが同じリポジトリのブランチかを確かめる。forkからのPRは扱わず、その旨を報告して止まる
2. ローカルクローン(`ghq list -p -e github.com/<owner>/<repo>`)で`git -C <クローン> fetch origin <headRefName>`し、`git -C <クローン> worktree add --detach ~/.cache/claude-code/pr-worktrees/<owner>-<repo>-<number> origin/<headRefName>`でPRのheadを取り出す(ローカルブランチを使うと、ユーザーがチェックアウト中だったり古かったりして失敗するため。クローンの中に置くと、ユーザーの`git status`に未追跡として出る)。取り出したcommitが`headRefOid`と違えば、worktreeを「提出」4の手順で消して1から1回だけやり直し、それでも違えば止めてユーザーに相談する(rebase・reset・force-pushはしない)。同じパスにworktreeが残っていたら、消してから取り出す

## 修正

`task-workflow`の流れで、出どころを`none`、種類を不具合か実装として進める。作業ディレクトリは2のworktreeにし、ブランチは作らず切り替えもせずdetachedのまま作業する(`task-workflow`の「委譲」1は行わない。同名のローカルブランチに切り替えると、ユーザーの未pushの作業まで一緒にpushされるため)。

- 方針の提示: 選ばれた指摘ごとに、指摘の要約・直し方・範囲(触るファイル)・完了条件を示して承認を得る(「レビューコメント対応支援」で選んだ方針をここで具体化する)。範囲は選ばれた指摘に関わるファイルだけにする
- 完了条件: 指摘の主張を再現できるものは、再現が失敗から成功に変わることにする。再現できないもの(命名・説明の追記など)は、変更箇所と確かめ方を示す
- 受け入れ検証: `task-workflow`の「受け入れ検証」どおりレビューと反証を行い、範囲は`task-workflow`の`references/acceptance-review.md`の「範囲の照合」で、ベースを`<headRefOid>`にして照らす。`references/review-criteria.md`の「高くつく領域」の指摘は、レビューの深さを重点にする
- コミット: 指摘1件につき1コミットにする(返信ごとに直したコミットを示せるようにするため)

## 提出

1. 下書きの提示: コミットごとの差分(`git -C <worktree> show <sha>`)と、各指摘への返信の下書き(「<短いSHA>で直しました: <何をどう直したか>」)をまとめて示し、`pr-workflow`の「下書きと送信」と同じく承認を得る
2. push: 承認されたら、まず`gh pr view`でPRが開いていて`headRefOid`が準備のときから動いていないことを確かめる(マージ済みのブランチに足しても本流に入らないため)。一部のコミットだけが承認されたら、worktreeを「準備」2で取り出し直し、承認されたコミットだけを`git cherry-pick`する。そのうえで`git -C <worktree> push origin HEAD:<headRefName>`で通常のpushをする。ほかの人のpushが先に入っていて拒否されたら、rebaseせずに状況を報告して止まる
3. 返信: `gh pr view <number> --repo <owner/repo> --json commits`に各コミットのSHAが載ったのを確かめてから、承認済みの返信を「下書きと送信」の送信の手順で送る(pushされていない修正を直したと書かないため)
4. 後片付け: `git -C <クローン> worktree remove <worktree>`でworktreeを消す。サブモジュールや未追跡ファイルがあって消せなければ、`--force`を付けずにパスと理由を報告し、ユーザーに任せる。中断したときも、未pushのコミットが残るならそのSHAを報告してから消す(detachedなので、消すとブランチからは辿れなくなる)
