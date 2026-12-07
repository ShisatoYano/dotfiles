#!/usr/bin/env bash
# PRの一覧を、作業ディレクトリのリポジトリとそのサブモジュールに絞って返す。LLMを使わずに変化の有無も判定する
# usage: pr-scope.sh list|check|done [dir|--all]
#        pr-scope.sh pr-status|pr-size|rereview|review-state|new-comments|since-review|merge-gate <owner/repo> <number>
#   list : 対象リポジトリのPR一覧(自分のPR・レビュー依頼・レビュー済み)と、対象外の件数をJSONで出す
#   check: PRの状態の指紋を前回と比べて changed / unchanged を出し、巡回時刻(heartbeat)を書く
#   done : 巡回を最後まで処理できたときだけ、checkの指紋を「前回」として保存する
#   pr-status: 自分のPRのdraft・レビュー判定・マージ状態・CIの結論別の件数・レビュアーごとの最新状態・未回答のレビュアー・会話欄の件数
#   pr-size: 追加行・削除行と、新規追加のファイル・既存ファイルの変更(行数付き)
#   rereview: レビュー済みPRの、レビュー後のコミット追加・自分のスレッドへの返信・会話欄の作成者の発言
#   review-state: head、自分の最新レビュー(state・commit)、未解決スレッド
#   new-comments: 自分のPRへの新着(未解決で最後が自分以外のスレッド、自分の最後の発言より後の会話欄・レビュー本文)
#                 COMMENTED/CHANGES_REQUESTEDの本文はスレッドにも会話欄にも出ないので、レビュー本文も見る
#   since-review: 自分のレビュー時点からの変化 none / same / ahead / rewritten、そのレビューのstate、今の差分のpatch-id
#   merge-gate: 他人の有効な承認ごとに今の変更を覆っているか(covers)、ベースとデフォルトブランチ
# gitリポジトリの外か --all のときは全リポジトリを対象にする
set -euo pipefail
# 既定ではコマンド置換の中で-eが外れ、ghの失敗が空の結果として素通りするため
shopt -s inherit_errexit

cmd="${1:-}"
dir="${2:-$PWD}"
state_dir="${XDG_STATE_HOME:-$HOME/.local/state}/claude-code/pr-watch"

# 1件のPRについて答えるサブコマンド。jqは--jqではなくここで通す(偽のghでテストするため)
pr_graphql() {
  local repo="$1" number="$2" query="$3"
  gh api graphql -F owner="${repo%%/*}" -F name="${repo#*/}" -F number="$number" -f query="$query"
}

STATE_QUERY='query($owner:String!,$name:String!,$number:Int!){viewer{login} repository(owner:$owner,name:$name){defaultBranchRef{name} pullRequest(number:$number){headRefOid baseRefName reviews(last:100){nodes{author{login} state body commit{oid}}} reviewThreads(first:100){nodes{isResolved isOutdated path line comments(first:1){nodes{databaseId author{login} body}}}}}}}'

# 自分の最新のレビュー。latestReviewsはスレッドへの返信(本文が空のCOMMENTED)でもcommitが進むので使わない
MY_REVIEW='.data.viewer.login as $me | [.data.repository.pullRequest.reviews.nodes[] | select(.author.login == $me
  and (.state == "APPROVED" or .state == "CHANGES_REQUESTED" or (.state == "COMMENTED" and .body != "")))
  | {state, commit: .commit.oid}] | last'

pr_status() {
  gh pr view "$2" --repo "$1" --json isDraft,reviewDecision,mergeStateStatus,statusCheckRollup,latestReviews,reviewRequests,comments |
    jq -c '{draft: .isDraft, decision: .reviewDecision, merge: .mergeStateStatus,
      checks: ([.statusCheckRollup[] | if (.conclusion // "") != "" then .conclusion else (.state // .status) end]
        | group_by(.) | map({key: .[0], value: length}) | from_entries),
      reviewers: ([.latestReviews[] | {(.author.login): .state}] | add),
      pending: [.reviewRequests[] | .login // .name], comments: (.comments | length)}'
}

# gh pr viewのfilesには追加と変更の区別が無いので、GraphQLのchangeTypeを使う
pr_size() {
  pr_graphql "$1" "$2" 'query($owner:String!,$name:String!,$number:Int!){repository(owner:$owner,name:$name){pullRequest(number:$number){additions deletions files(first:100){nodes{path changeType additions deletions}}}}}' |
    jq -c '.data.repository.pullRequest | {additions, deletions,
      added: [.files.nodes[] | select(.changeType == "ADDED") | .path],
      modified: [.files.nodes[] | select(.changeType != "ADDED") | {path, lines: (.additions + .deletions)}]}'
}

# 返信は自分の最後の発言(レビューか会話欄)より後のものだけ数える。resolve済みのスレッドも含める
rereview() {
  pr_graphql "$1" "$2" 'query($owner:String!,$name:String!,$number:Int!){viewer{login} repository(owner:$owner,name:$name){pullRequest(number:$number){url author{login} headRefOid latestReviews(first:50){nodes{author{login} commit{oid}}} reviews(last:50){nodes{author{login} submittedAt}} reviewThreads(first:100){nodes{path first:comments(first:1){nodes{author{login}}} last:comments(last:1){nodes{author{login} createdAt}}}} comments(last:50){nodes{author{login} createdAt}}}}}' |
    jq -c '.data.viewer.login as $me | .data.repository.pullRequest | .author.login as $author
      | ([.reviews.nodes[] | select(.author.login == $me) | .submittedAt]
         + [.comments.nodes[] | select(.author.login == $me) | .createdAt] | max) as $myLast
      | {pr: .url,
         newCommits: (([.latestReviews.nodes[] | select(.author.login == $me) | .commit.oid] | first) != .headRefOid),
         repliedThreads: [.reviewThreads.nodes[] | select(.first.nodes[0].author.login == $me
           and .last.nodes[0].author.login != $me and .last.nodes[0].createdAt > $myLast) | .path],
         authorComments: ([.comments.nodes[] | select(.author.login == $author and .createdAt > $myLast)] | length)}'
}

review_state() {
  pr_graphql "$1" "$2" "$STATE_QUERY" | jq -c "($MY_REVIEW) as \$mine"' | .data.repository.pullRequest
    | {head: .headRefOid,
       myReview: $mine,
       openThreads: [.reviewThreads.nodes[] | select(.isResolved | not)
         | {id: .comments.nodes[0].databaseId, by: .comments.nodes[0].author.login, path, line, isOutdated,
            body: .comments.nodes[0].body[:120]}]}'
}

new_comments() {
  pr_graphql "$1" "$2" 'query($owner:String!,$name:String!,$number:Int!){viewer{login} repository(owner:$owner,name:$name){pullRequest(number:$number){reviewThreads(first:100){nodes{isResolved isOutdated path line originalLine first:comments(first:1){nodes{databaseId}} last:comments(last:1){nodes{databaseId author{__typename login} body}}}} comments(last:30){nodes{databaseId createdAt author{__typename login} body}} reviews(last:30){nodes{databaseId submittedAt state author{__typename login} body}}}}}' |
    jq -c '.data.viewer.login as $me | .data.repository.pullRequest
      | ([.comments.nodes[] | select(.author.login == $me) | .createdAt]
         + [.reviews.nodes[] | select(.author.login == $me) | .submittedAt] | max) as $myLast
      | {threads: [.reviewThreads.nodes[] | select((.isResolved | not) and .last.nodes[0].author.login != $me
            and .last.nodes[0].author.__typename != "Bot")
          | {id: .first.nodes[0].databaseId, last: .last.nodes[0].databaseId, by: .last.nodes[0].author.login, path, line, originalLine, isOutdated,
             body: .last.nodes[0].body[:200]}],
         comments: [.comments.nodes[] | select(.author.login != $me and .author.__typename != "Bot" and .createdAt > ($myLast // ""))
           | {id: .databaseId, by: .author.login, body: .body[:200]}],
         reviews: [.reviews.nodes[] | select(.author.login != $me and .author.__typename != "Bot" and .body != ""
             and .submittedAt > ($myLast // ""))
           | {id: .databaseId, by: .author.login, state, body: .body[:200]}]}'
}

# --stableは空白を無視するので、インデントだけの修正(Pythonのブロック移動など)を見逃す
patch_id() { git patch-id --verbatim | cut -d' ' -f1; }

# 自分のレビュー時点からPRの変更がどう変わったか。headのSHAではなく変更内容(patch-id)で比べる。
# 3点compareは共通祖先から比べるので、rebaseやmainのマージがあるとPR外の変更が混ざる
since_review() {
  local repo="$1" number="$2" raw head base reviewed state now old cmp status
  raw=$(pr_graphql "$repo" "$number" "$STATE_QUERY")
  head=$(jq -r '.data.repository.pullRequest.headRefOid' <<<"$raw")
  base=$(jq -r '.data.repository.pullRequest.baseRefName' <<<"$raw")
  reviewed=$(jq -r "($MY_REVIEW).commit // \"\"" <<<"$raw")
  state=$(jq -r "($MY_REVIEW).state // \"\"" <<<"$raw")
  # 300ファイルを超えるPRはdiffが406で取れない。巡回を止めないよう、patchの代わりにheadを変化の鍵にする
  now=$(gh pr diff "$number" --repo "$repo" 2>/dev/null | patch_id || true)
  if [ -z "$reviewed" ]; then
    status=none
  elif [ "$reviewed" = "$head" ]; then
    status=same
  else
    # レビューしたcommitがforce-pushで消えているとcompareは失敗する。その場合は書き換えとして扱う
    cmp=$(gh api "repos/$repo/compare/$reviewed...$head" 2>/dev/null || echo '{}')
    old=$(gh api -H 'Accept: application/vnd.github.diff' "repos/$repo/compare/$base...$reviewed" 2>/dev/null | patch_id || true)
    if [ -n "$old" ] && [ "$old" = "$now" ]; then
      status=same
    elif jq -e '.status == "ahead" and ([.commits[] | select((.parents | length) > 1)] | length) == 0' <<<"$cmp" >/dev/null; then
      status=ahead
    else
      status=rewritten
    fi
  fi
  jq -nc --arg status "$status" --arg reviewed "$reviewed" --arg state "$state" --arg head "$head" \
    --arg patch "${now:-head:$head}" '{status: $status, reviewed: (if $reviewed == "" then null else $reviewed end),
      state: (if $state == "" then null else $state end), head: $head, patch: $patch}'
}

# 古い承認を取り消す設定が無いと、承認後のpushでもreviewDecisionはAPPROVEDのままなので、patch-idで比べる
merge_gate() {
  local repo="$1" number="$2" raw head base now approvals
  raw=$(pr_graphql "$repo" "$number" "$STATE_QUERY")
  # 取得に失敗した応答を「承認なし」として返さないよう、nullなら-eで止める
  head=$(jq -er '.data.repository.pullRequest.headRefOid' <<<"$raw")
  base=$(jq -r '.data.repository.pullRequest.baseRefName' <<<"$raw")
  now=$(gh pr diff "$number" --repo "$repo" 2>/dev/null | patch_id || true)
  # COMMENTEDは承認を取り消さないので、人ごとの最後の判定から外す
  approvals='[]'
  while IFS=$'\t' read -r by commit; do
    [ -n "$by" ] || continue
    local covers=false old
    if [ "$commit" = "$head" ]; then
      covers=true
    elif [ -n "$now" ]; then
      old=$(gh api -H 'Accept: application/vnd.github.diff' "repos/$repo/compare/$base...$commit" 2>/dev/null | patch_id || true)
      if [ "$old" = "$now" ]; then covers=true; fi
    fi
    approvals=$(jq -c --arg by "$by" --arg commit "$commit" --argjson covers "$covers" \
      '. + [{by: $by, commit: $commit, covers: $covers}]' <<<"$approvals")
  done < <(jq -r '.data.viewer.login as $me | [.data.repository.pullRequest.reviews.nodes[]
      | select(.author.login != $me and (.state == "APPROVED" or .state == "CHANGES_REQUESTED" or .state == "DISMISSED"))]
    | group_by(.author.login) | map(last) | .[] | select(.state == "APPROVED") | [.author.login, .commit.oid] | @tsv' <<<"$raw")
  jq -nc --arg head "$head" --arg base "$base" --argjson approvals "$approvals" \
    --arg default "$(jq -r '.data.repository.defaultBranchRef.name' <<<"$raw")" \
    '{head: $head, base: $base, defaultBranch: $default, approvals: $approvals}'
}

case "$cmd" in
  pr-status | pr-size | rereview | review-state | new-comments | since-review | merge-gate)
    if [ $# -ne 3 ] || ! [[ "$2" =~ ^[^/]+/[^/]+$ && "$3" =~ ^[0-9]+$ ]]; then
      echo "usage: pr-scope.sh $cmd <owner/repo> <number>" >&2
      exit 2
    fi
    "${cmd//-/_}" "$2" "$3"
    exit 0
    ;;
esac

# github.comのURLを owner/repo にする(github.com以外は空)
slug_of_url() {
  local url="${1%/}"
  url="${url%.git}"
  case "$url" in
    git@github.com:*) echo "${url#git@github.com:}" ;;
    https://github.com/* | http://github.com/*) echo "${url#*://github.com/}" ;;
    ssh://git@github.com/*) echo "${url#ssh://git@github.com/}" ;;
  esac
}

# サブモジュールの相対URL(../foo.git)を、親リポジトリのowner/repoを基準に解決する
resolve_url() {
  local parent="$1" url="$2"
  case "$url" in
    ../*)
      local base="$parent" out
      while [ "${url#../}" != "$url" ]; do
        url="${url#../}"
        if [[ "$base" == */* ]]; then base="${base%/*}"; else base=""; fi
      done
      out="${base:+$base/}${url%.git}"
      if [[ "$out" =~ ^[^/]+/[^/]+$ ]]; then echo "$out"; fi
      ;;
    *) slug_of_url "$url" ;;
  esac
}

# .gitmodulesを再帰的にたどる。未初期化のサブモジュールも.gitmodulesのURLは拾い、中は初期化済みのものだけ見る
collect_submodules() {
  local repo_dir="$1" parent="$2" key url path slug
  [ -f "$repo_dir/.gitmodules" ] || return 0
  while read -r key url; do
    path=$(git config -f "$repo_dir/.gitmodules" --get "${key%.url}.path" || true)
    slug=$(resolve_url "$parent" "$url")
    [ -n "$slug" ] || continue
    echo "$slug"
    if [ -n "$path" ] && [ -e "$repo_dir/$path/.git" ]; then
      collect_submodules "$repo_dir/$path" "$slug"
    fi
  done < <(git config -f "$repo_dir/.gitmodules" --get-regexp '^submodule\..*\.url$' || true)
}

root=""
if [ "$dir" != "--all" ]; then
  root=$(git -C "$dir" rev-parse --show-toplevel 2>/dev/null || true)
fi
scope_json='[]'
key=all
note=""
if [ -n "$root" ]; then
  origin=$(slug_of_url "$(git -C "$root" remote get-url origin 2>/dev/null || true)")
  if [ -n "$origin" ]; then
    # URLは小文字で書かれがちだが、ghは正式な表記(大文字を含む)で返すため、小文字にそろえて比べる
    scope_json=$({ echo "$origin"; collect_submodules "$root" "$origin"; } | tr '[:upper:]' '[:lower:]' | sort -u | jq -R . | jq -sc .)
    key=$(tr '[:upper:]' '[:lower:]' <<<"${origin/\//+}")
  else
    note="originがgithub.comのURLとして読めないため、全リポジトリを対象にした"
  fi
fi
LIMIT=100

list_json() {
  local fields=number,repository,title,url,isDraft,updatedAt mine review reviewed
  mine=$(gh search prs --author @me --state open --limit "$LIMIT" --json "$fields")
  review=$(gh search prs --review-requested @me --state open --sort updated --order asc --limit "$LIMIT" --json "$fields")
  reviewed=$(gh search prs --reviewed-by @me --state open --limit "$LIMIT" --json "$fields" -- -author:@me)
  jq -n --argjson scope "$scope_json" --arg root "$root" --arg key "$key" --arg note "$note" --argjson limit "$LIMIT" \
    --argjson mine "$mine" --argjson review "$review" --argjson reviewed "$reviewed" '
    def slim: map({repo: .repository.nameWithOwner, number, title, url, isDraft, updatedAt});
    def hit: (.repo | ascii_downcase) as $r | $scope | index($r);
    def inscope: if ($scope | length) == 0 then . else map(select(hit)) end;
    def outscope: if ($scope | length) == 0 then [] else map(select(hit | not)) end;
    ($mine | slim) as $m | ($review | slim) as $rq
    | ($reviewed | slim | map(select(. as $p | $rq | any(.repo == $p.repo and .number == $p.number) | not))) as $rv
    | {repo_root: $root, key: $key, generated_at: (now | floor), scope: $scope, all: (($scope | length) == 0),
       mine: ($m | inscope), review_requested: ($rq | inscope), reviewed_by: ($rv | inscope),
       others: {mine: ($m | outscope | length), review_requested: ($rq | outscope | length)},
       # 件数が上限に達した検索は、絞り込む前に対象のPRが欠けている可能性がある
       truncated: ([["mine", $mine], ["review_requested", $review], ["reviewed_by", $reviewed]]
                   | map(select((.[1] | length) >= $limit) | .[0]))}
    + (if $note == "" then {} else {note: $note} end)'
}

# CIの完了ではPRの更新時刻が変わらないことがあるため、自分のPRはhead・CI・レビュー判定まで指紋に入れる
fingerprint() {
  local list="$1" repo number detail details='[]'
  while read -r repo number; do
    detail=$(gh pr view "$number" --repo "$repo" --json headRefOid,statusCheckRollup,reviewDecision,mergeStateStatus \
      --jq '{head: .headRefOid, decision: .reviewDecision, merge: .mergeStateStatus,
             checks: ([.statusCheckRollup[] | if (.conclusion // "") != "" then .conclusion else (.state // .status) end] | sort)}')
    details=$(jq -c --arg repo "$repo" --argjson n "$number" --argjson d "$detail" '. + [{repo: $repo, number: $n} + $d]' <<<"$details")
  done < <(jq -r '.mine[] | "\(.repo) \(.number)"' <<<"$list")
  # 検索結果の並び順が変わっただけでchangedにならないよう、並べ替えてから指紋にする
  jq -cS --argjson details "$details" 'def key: sort_by(.repo, .number); {
      mine: ([.mine[] | {repo, number, updatedAt}] | key), details: ($details | key),
      review: ([.review_requested[] | {repo, number, updatedAt}] | key),
      reviewed: ([.reviewed_by[] | {repo, number, updatedAt}] | key)}' <<<"$list" |
    sha256sum | cut -d' ' -f1
}

case "$cmd" in
  list) list_json ;;
  check)
    mkdir -p "$state_dir"
    # heartbeatは巡回が動いていることを示すので、ghの失敗より先に書く
    date +%s >"$state_dir/$key.heartbeat"
    # 前の回の失敗で残ったpendingを、この回のdoneが保存しないよう先に消す
    rm -f "$state_dir/$key.pending"
    list=$(list_json)
    [ -n "$list" ] || { echo "pr-scope: empty PR list" >&2; exit 1; }
    fp=$(fingerprint "$list")
    echo "$fp" >"$state_dir/$key.pending"
    if [ "$fp" = "$(cat "$state_dir/$key.fp" 2>/dev/null || true)" ]; then echo unchanged; else echo changed; fi
    ;;
  done)
    if [ -f "$state_dir/$key.pending" ]; then mv "$state_dir/$key.pending" "$state_dir/$key.fp"; fi
    ;;
  *)
    echo "usage: pr-scope.sh list|check|done [dir|--all]" >&2
    exit 2
    ;;
esac
