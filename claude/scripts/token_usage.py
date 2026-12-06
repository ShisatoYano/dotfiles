#!/usr/bin/env python3
"""Claude Codeの会話ログ(~/.claude/projects)から、トークン消費の内訳を集計する。

使い方:
    python3 ~/dotfiles/claude/scripts/token_usage.py [--days 14] [--root ~/.claude/projects]

割合はAPI単価で重み付けした目安(入力=1、キャッシュ書込5分=1.25・1時間=2、キャッシュ読込=0.1、出力=5に、
モデル比 opus=1・fable=2・sonnet=0.6・haiku=0.2を掛ける)。5時間・週の上限の計上方法は非公開なので、
内訳の比較に使い、絶対量の見積もりには使わない。
"""
import argparse
import collections
import datetime as dt
import glob
import json
import os
import re

MODEL_WEIGHT = {"opus": 1.0, "fable": 2.0, "sonnet": 0.6, "haiku": 0.2}
REVIEW_RE = re.compile(r"レビュー|[Rr]eview|反証|見解")


def model_weight(model):
    return next((w for k, w in MODEL_WEIGHT.items() if k in model), 1.0)


def cost_parts(usage, model):
    w = model_weight(model)
    cc = usage.get("cache_creation") or {}
    if cc:
        write = 1.25 * cc.get("ephemeral_5m_input_tokens", 0) + 2 * cc.get("ephemeral_1h_input_tokens", 0)
    else:
        write = 1.25 * usage.get("cache_creation_input_tokens", 0)
    return {
        "input": w * usage.get("input_tokens", 0),
        "cache_write": w * write,
        "cache_read": w * 0.1 * usage.get("cache_read_input_tokens", 0),
        "output": w * 5 * usage.get("output_tokens", 0),
    }


def context_size(usage):
    return sum(usage.get(k, 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))


def assistant_turns(path, since):
    """(model, usage, message, timestamp) を返す。userの行はmodelがNone。

    1応答は内容ブロックごとに複数行に分かれ、行ごとに同じusageを持つ。usageは最初の行だけに付け、
    2行目以降はusageをNoneにして返す(Skillのtool_useが後ろの行にあるため、行自体は捨てない)。
    """
    seen = set()
    with open(path, errors="ignore") as f:
        for line in f:
            try:
                d = json.loads(line)
            except ValueError:
                continue
            msg = d.get("message") or {}
            if d.get("type") == "user":
                yield None, None, msg, None
                continue
            if d.get("type") != "assistant" or not d.get("timestamp"):
                continue
            t = dt.datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00"))
            key = msg.get("id") or d.get("requestId")
            usage, model = msg.get("usage"), msg.get("model", "?")
            if t < since or model == "<synthetic>":
                continue
            if key in seen:
                usage = None
            seen.add(key)
            yield model, usage, msg, t


class Report:
    def __init__(self):
        self.by = collections.defaultdict(lambda: collections.defaultdict(collections.Counter))
        self.parts = collections.Counter()

    def add(self, usage, model, keys):
        parts = cost_parts(usage, model)
        self.parts.update(parts)
        c = sum(parts.values())
        for dim, key in keys.items():
            b = self.by[dim][key]
            b["cost"] += c
            b["calls"] += 1

    @property
    def total(self):
        return sum(self.parts.values()) or 1.0


def band(ctx):
    b = min(int(ctx // 100_000), 5)
    return f"{b * 100}k-" + ("" if b == 5 else f"{(b + 1) * 100}k")


def scan_main(path, since, report, skills):
    proj = os.path.basename(os.path.dirname(path))
    skill = "(なし)"
    for model, usage, msg, t in assistant_turns(path, since):
        if model is None:
            content = msg.get("content")
            m = re.search(r"<command-name>/([\w:-]+)</command-name>", content if isinstance(content, str) else "")
            if m and m.group(1) == "clear":
                skill = "(なし)"
            elif m and m.group(1) in skills:  # 組み込みコマンド(/context等)では帰属を変えない
                skill = "/" + m.group(1)
            continue
        for blk in msg.get("content") or []:
            if isinstance(blk, dict) and blk.get("type") == "tool_use" and blk.get("name") == "Skill":
                skill = blk.get("input", {}).get("skill", "?")
        if not usage:
            continue
        local = t.astimezone()
        report.add(usage, model, {
            "スレッド": "main",
            "プロジェクト(メインのみ)": proj,
            "スキル(メインのみ)": skill,
            "モデル": model,
            "メインの文脈長": band(context_size(usage)),
            "日付": local.strftime("%m-%d"),
            "5時間枠": local.replace(hour=local.hour - local.hour % 5).strftime("%m-%d %H時"),
        })


def scan_sub(path, since, report):
    meta_path = path[:-len(".jsonl")] + ".meta.json"
    meta = json.load(open(meta_path)) if os.path.exists(meta_path) else {}
    agent = meta.get("agentType", "?")
    purpose = "レビュー・反証" if REVIEW_RE.search(meta.get("description", "")) else "その他"
    for model, usage, _, t in assistant_turns(path, since):
        if model is None or not usage:
            continue
        local = t.astimezone()
        report.add(usage, model, {
            "スレッド": "sub",
            "モデル": model,
            "サブエージェント(種別 x モデル)": f"{agent} {model}",
            "サブエージェント(用途)": purpose,
            "日付": local.strftime("%m-%d"),
            "5時間枠": local.replace(hour=local.hour - local.hour % 5).strftime("%m-%d %H時"),
        })


def collect(root, days, skills_dir=os.path.expanduser("~/.claude/skills")):
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)
    report = Report()
    skills = set(os.listdir(skills_dir)) if os.path.isdir(skills_dir) else set()
    for path in glob.glob(os.path.join(root, "*", "*.jsonl")):
        if os.path.getmtime(path) < since.timestamp():
            continue
        scan_main(path, since, report, skills)
        for sub in glob.glob(os.path.join(path[:-len(".jsonl")], "subagents", "*.jsonl")):
            scan_sub(sub, since, report)
    return report


def render(report, days, top):
    total = report.total
    lines = [f"直近{days}日 合計(API換算、入力トークン相当): {total / 1e6:.1f}M", "", "## 成分"]
    lines += [f"  {k:12s} {100 * v / total:5.1f}%" for k, v in report.parts.most_common()]
    for dim, buckets in report.by.items():
        lines += ["", f"## {dim}"]
        order = sorted(buckets.items(), key=lambda x: x[0] if dim == "メインの文脈長" else -x[1]["cost"])
        n = 25 if dim == "5時間枠" else top
        lines += [f"  {100 * b['cost'] / total:5.1f}%  calls={b['calls']:6d}  {k}" for k, b in order[:n]]
    return "\n".join(lines)


def main():
    p = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    p.add_argument("--days", type=int, default=14)
    p.add_argument("--root", default=os.path.expanduser("~/.claude/projects"))
    p.add_argument("--top", type=int, default=15)
    a = p.parse_args()
    print(render(collect(a.root, a.days), a.days, a.top))


if __name__ == "__main__":
    main()
