#!/usr/bin/env python3
"""claude のトランスクリプトから、1件ごとのトークンと読み込みを集計する（scripts/migrate.sh usage）。推論は使わない。

  usage.py [--days N] [--slice <slice>] [--sessions]
    --days N           直近 N 日のセッション（既定 7）
    --slice <slice>    そのスライスのセッションだけに絞る（例: S01-service-categories）
    --sessions         1セッション1行の一覧も出す

読むもの: $CLAUDE_CONFIG_DIR（なければ ~/.claude）/projects/ のうち、このリポジトリと worker の作業ツリー
（var/worktrees/w<i>）のトランスクリプト（*.jsonl）。プロンプトに `ITEM: <仕事>` があるセッションだけを数える
（z-drive と /migrate-item のセッション）。通ったかどうかは、セッションのあいだに `Item: <仕事>` のコミットが
主ツリーのブランチにできたかで見る。
出すもの: 仕事の種類 × モデルごとの件数、通過率、トークン（入力、キャッシュの読み、キャッシュの書き、出力）、
Read の回数と、よく読まれたファイル。LADDER と START_RUNG（scripts/items.py）を見直す材料にする。
"""

import json
import os
import re
import subprocess
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from ea import ROOT


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True).stdout


def repo_root() -> Path:
    common = Path(git("rev-parse", "--git-common-dir").strip())
    return (ROOT / common).resolve().parent


def encode(p: Path) -> str:
    return re.sub(r"[^A-Za-z0-9]", "-", str(p))


def parse_ts(s):
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def kind_of(key: str) -> str:
    tail = key.split("/", 1)[-1]
    if key.startswith("_shared/"):
        return "global"
    for k in ("decide-DIV", "answer-", "fail"):
        if tail.startswith(k):
            return {"decide-DIV": "decide", "answer-": "answer"}.get(k, k)
    return tail


def read_session(path: Path):
    s = {"file": path.name, "item": None, "models": Counter(), "in": 0, "cache_read": 0, "cache_write": 0, "out": 0,
         "reads": Counter(), "tools": Counter(), "start": None, "end": None, "cost": None}
    with path.open(encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            ts = parse_ts(e.get("timestamp"))
            if ts:
                s["start"] = s["start"] or ts
                s["end"] = ts
            msg = e.get("message") or {}
            content = msg.get("content")
            if e.get("type") == "user" and s["item"] is None:
                text = content if isinstance(content, str) else " ".join(
                    c.get("text", "") for c in content or [] if isinstance(c, dict))
                # 仕事のキーは <スライス>/<種類> の形だけ数える（スクリプトを直す対話のセッションに出る ITEM: の文字列を拾わない）
                m = re.search(r"ITEM: ((?:S\d+[\w-]*|_shared)/[^\s（]+)", text)
                if m:
                    s["item"] = m.group(1)
            if e.get("type") == "assistant":
                u = msg.get("usage") or {}
                s["in"] += u.get("input_tokens", 0)
                s["cache_read"] += u.get("cache_read_input_tokens", 0)
                s["cache_write"] += u.get("cache_creation_input_tokens", 0)
                s["out"] += u.get("output_tokens", 0)
                if msg.get("model"):
                    s["models"][msg["model"]] += 1
                for c in content if isinstance(content, list) else []:
                    if isinstance(c, dict) and c.get("type") == "tool_use":
                        s["tools"][c.get("name")] += 1
                        if c.get("name") == "Read":
                            fp = (c.get("input") or {}).get("file_path", "")
                            fp = re.sub(r".*/var/worktrees/w\d+/", "", fp)
                            s["reads"][fp.split("ai-workflow/", 1)[-1]] += 1
            if e.get("type") == "result" and "total_cost_usd" in e:
                s["cost"] = e["total_cost_usd"]
    return s


def short_model(m: str) -> str:
    for k in ("fable", "opus", "sonnet", "haiku"):
        if k in m:
            return k
    return m or "?"


def main():
    args = sys.argv[1:]
    days = int(args[args.index("--days") + 1]) if "--days" in args else 7
    slc = None
    for n, a in enumerate(args):
        if a.startswith("--slice="):
            slc = a.split("=", 1)[1]
        elif a == "--slice" and n + 1 < len(args):
            slc = args[n + 1]
    since = time.time() - days * 86400
    base = Path(os.environ.get("CLAUDE_CONFIG_DIR", Path.home() / ".claude")) / "projects"
    prefix = encode(repo_root())
    dirs = [d for d in base.glob("*") if d.is_dir() and d.name.startswith(prefix)] if base.exists() else []
    sessions = []
    for d in dirs:
        for f in d.glob("*.jsonl"):
            if f.stat().st_mtime < since:
                continue
            s = read_session(f)
            if s["item"] and (not slc or s["item"].startswith(f"{slc}/")):
                sessions.append(s)
    scope = f"（{slc}）" if slc else ""
    if not sessions:
        print(f"USAGE: 直近{days}日に仕事のセッションはない{scope}（{base} の {prefix}* を見た）")
        return

    # 通過: セッションのあいだに「Item: <仕事>」のコミットができたか（取り込みの遅れを見て5分の余裕）。
    # 取り込み（cherry-pick や rebase）でコミットの日時は付け直されるので、作者の日時（%at）で見る
    commits = defaultdict(list)
    log = git("log", f"--since={days + 1} days ago", "--format=%at%x09%B%x1e")
    for rec in log.split("\x1e"):
        if "\t" not in rec:
            continue
        ct, body = rec.strip().split("\t", 1)
        for m in re.finditer(r"^Item: (\S+)", body, re.M):
            commits[m.group(1)].append(int(ct))
    for s in sessions:
        s["passed"] = any(s["start"] - 60 <= t <= s["end"] + 300 for t in commits.get(s["item"], []))
        s["model"] = short_model(s["models"].most_common(1)[0][0] if s["models"] else "")

    groups = defaultdict(list)
    for s in sessions:
        groups[(kind_of(s["item"]), s["model"])].append(s)
    k = lambda n: f"{n / 1000:.0f}k" if n >= 1000 else str(n)
    print(f"USAGE: 直近{days}日{scope}、仕事のセッション {len(sessions)} 件")
    print("種類 × モデル: 件数、通過、トークンの平均（入力 / キャッシュ読み / キャッシュ書き / 出力）、Read の平均")
    for (kind, model), ss in sorted(groups.items()):
        n = len(ss)
        avg = lambda f: sum(x[f] for x in ss) / n
        reads = sum(sum(x["reads"].values()) for x in ss) / n
        cost = [x["cost"] for x in ss if x["cost"] is not None]
        print(f"  {kind:<8} {model:<7} {n:>3}件 通過 {sum(x['passed'] for x in ss)}/{n}  "
              f"{k(round(avg('in')))} / {k(avg('cache_read'))} / {k(avg('cache_write'))} / {k(avg('out'))}  Read {reads:.1f}"
              + (f"  ${sum(cost) / len(cost):.2f}" if cost else ""))
    top = Counter()
    for s in sessions:
        top.update(s["reads"])
    if top:
        print("よく読まれたファイル（回数）: " + "、".join(f"{f} {c}" for f, c in top.most_common(8)))
    if "--sessions" in args:
        print("セッション:")
        for s in sorted(sessions, key=lambda x: x["start"] or 0):
            when = datetime.fromtimestamp(s["start"]).strftime("%m-%d %H:%M") if s["start"] else "?"
            print(f"  {when} {s['item']} {s['model']} {'通過' if s['passed'] else '未通過'} "
                  f"出力 {k(s['out'])} キャッシュ読み {k(s['cache_read'])} Read {sum(s['reads'].values())}")


if __name__ == "__main__":
    main()
