#!/usr/bin/env python3
"""人間の規則（ガイドラインと方針）の版。推論は使わない。

  rules.py version            いまの規則の版（docs/GUIDELINES.md のハッシュ 12桁。「個別の方針」の POL-* は ID と文で数える）
  rules.py base <版>          その版だったころのコミット（git の履歴から探す）。見つからなければ何も出さない
  rules.py diff [<版>]        その版からいままでの規則の差分。省くと、スライスの中で最も古い「確かめた版」から
  rules.py stale              規則が変わったあと、まだ確かめていないスライスと、影響の洗い出しの結果
  rules.py stamp [<slice>...] slice.json の rules_version をいまの版にする（導入時の初期化と、新しいスライスの finish）
  rules.py ledger [--topics] [--json]
                              人間の判断を1か所に並べる（ガイドラインとその個別の方針、差分の判断、申し送りの答え、AGENTS.md の
                              バグと権限の規則）。--topics は話題ごとにまとめ、2つ以上の出どころがある話題を先に出す。
                              矛盾かどうかの判断は AI がする（スキル /audit-rules）。ここは集めて並べるだけ

規則が変わったときの運用（docs/design/REDESIGN.md の「ガイドラインが変わったとき」）:
  1. 版が変わると、next が `_shared/rules-<版>` を導く（影響の洗い出し。1セッションで全スライスを見る）。
     AI は差分を読み、スライスごとに「影響なし」なら rules_version を新しい版に、「影響あり」なら rules_impact を書く。
  2. rules_impact のあるスライスは `<slice>/rules-<版>` として導かれ、worker が直して rules_version を上げる。
  slice.json の rules_version と rules_impact は変異のキャッシュの鍵（ea.input_hash）に入れない。
  差分の起点は、スライスを最後に確かめた版（checked_version）。影響ありで直す前のスライスは rules_impact の版まで
  確かめ済みなので、次に規則が変わったときはそこからの差分だけを読む（前の変更を読み直さない）。
  答え（answer の仕事）がまだ残っているあいだは洗い出しを待つ（migrate.py の rules_deferred）。答えでガイドラインが
  続けて変わるとき、変わるたびに全スライスを洗い出さず、最後に1回にまとめるため。
"""

from datetime import datetime
import hashlib
import json
import re
import subprocess
import sys

from ea import ROOT, SLICES_DIR, all_slices, load_json, write_json

GUIDELINE = "docs/GUIDELINES.md"
POLICY_HEADING = "## 個別の方針"
POLICY_RE = re.compile(r"^[*-] (POL-\d+)(?:（(\d{4}-\d{2}-\d{2})）)?[:：] ?(.+)$")
# 方針（POL-*）は 2026-12-20 まで contracts/policies.json（のちの data/contracts/workflow.json）にあった。
# どこにあっても同じ版になるよう、両方の POL-* も読む（古いコミットの版を出すときと、移す提案が通るまで）
OLD_POLICIES = ["contracts/policies.json", "data/contracts/workflow.json"]
RULE_FILES = [GUIDELINE, *OLD_POLICIES]


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def split_guideline(text: str):
    """ガイドラインを (「個別の方針」の節を除いた本文, {POL-ID: (日付, 文)}) に分ける。"""
    body, pols, in_sec = [], {}, False
    for l in text.splitlines():
        if l.startswith("## "):
            in_sec = l.strip() == POLICY_HEADING
        if not in_sec:
            body.append(l)
            continue
        m = POLICY_RE.match(l.strip())
        if m:
            pols[m.group(1)] = (m.group(2) or "", m.group(3).strip())
    return "\n".join(body), pols


def _old_policies(text: str) -> dict:
    """移す前の policies.json の方針（POL-*）。"""
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return {}
    return {k: (v.get("decided_at", ""), v.get("text", "")) for k, v in data.items() if k.startswith("POL-")}


def _all_policies(guideline: str, old_policies) -> dict:
    pols = {}
    for t in old_policies:
        pols.update(_old_policies(t))
    pols.update(split_guideline(guideline)[1])
    return pols


def _version_of(guideline: str, old_policies=()) -> str:
    """本文と方針の文から出す。方針を policies.json からガイドラインの節へ移しても、文が同じなら版は変わらない。"""
    body = split_guideline(guideline)[0]
    pols = _all_policies(guideline, old_policies)
    h = hashlib.sha256()
    h.update(body.strip().encode() + b"\0" + json.dumps({k: v[1] for k, v in pols.items()}, ensure_ascii=False, sort_keys=True).encode())
    return h.hexdigest()[:12]


def _read(rel: str, rev: str = None) -> str:
    if rev is None:
        return (ROOT / rel).read_text(encoding="utf-8") if (ROOT / rel).exists() else ""
    return git("show", f"{rev}:./{rel}").stdout


def version(rev: str = None) -> str:
    return _version_of(_read(GUIDELINE, rev), [_read(f, rev) for f in OLD_POLICIES])


def add_policy(text: str, date: str) -> str:
    """ガイドラインの「個別の方針」の節の末尾に方針を足し、ID（POL-xxx）を返す。節がなければ末尾に作る。"""
    p = ROOT / GUIDELINE
    lines = p.read_text(encoding="utf-8").rstrip("\n").splitlines()
    nums = [int(k[4:]) for k in _all_policies("\n".join(lines), [_read(f) for f in OLD_POLICIES])]
    pid = f"POL-{max(nums, default=0) + 1:03d}"
    entry = f"* {pid}（{date}）: {text}"
    start = next((n for n, l in enumerate(lines) if l.strip() == POLICY_HEADING), None)
    if start is None:
        lines += ["", POLICY_HEADING, "", entry]
    else:
        end = next((n for n in range(start + 1, len(lines)) if lines[n].startswith("## ")), len(lines))
        while end > start + 1 and not lines[end - 1].strip():
            end -= 1
        lines.insert(end, entry)
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return pid


def base(ver: str):
    """その版だったコミット（新しいほうから探す）。規則のファイルが動いたあとは、ファイルの場所が違っても見つからないことがある。"""
    if not ver:
        return None
    for sha in git("log", "--format=%H", "-n", "200", "--", *RULE_FILES).stdout.split():
        if version(sha) == ver:
            return sha
    return None


def slice_meta(s: str) -> dict:
    return load_json(SLICES_DIR / s / "slice.json", {}) or {}


def checked_version(m: dict):
    """スライスを最後に確かめた版。影響ありで直す前なら rules_impact の版（その版までの変更は洗い出し済み）、
    そうでなければ rules_version。次の洗い出しはこの版からの差分だけを読む。"""
    return (m.get("rules_impact") or {}).get("version") or m.get("rules_version")


def stale(cur: str = None):
    """戻り値: (いまの版, 洗い出しがまだのスライス, 影響ありで直していないスライス)。
    rules_version のないスライス（まだ一度も finish していない新しいスライス）は数えない。"""
    cur = cur or version()
    unchecked, impacted = [], []
    for s in all_slices():
        m = slice_meta(s)
        v = m.get("rules_version")
        if not v or v == cur:
            continue
        if (m.get("rules_impact") or {}).get("version") == cur:
            impacted.append(s)
        else:
            unchecked.append(s)
    return cur, unchecked, impacted


def oldest_base(slices) -> str:
    vers = {checked_version(slice_meta(s)) for s in slices}
    shas = [b for b in (base(v) for v in vers) if b]
    if not shas:
        return None
    # 最も古いもの（ほかの全部の祖先になっているもの）
    for sha in shas:
        if all(git("merge-base", "--is-ancestor", sha, o).returncode == 0 for o in shas):
            return sha
    return shas[0]


def stamp(slices):
    cur = version()
    for s in slices or all_slices():
        p = SLICES_DIR / s / "slice.json"
        m = load_json(p)
        if m is None:
            continue
        text = p.read_text(encoding="utf-8")
        if "rules_version" not in text and "rules_impact" not in text and text.rstrip().endswith("}"):
            # 書式を崩さずに末尾へ足す（差分を1行にする）
            body = text.rstrip()[:-1].rstrip()
            p.write_text(f'{body},\n  "rules_version": "{cur}"\n}}\n', encoding="utf-8")
        else:
            m["rules_version"] = cur
            m.pop("rules_impact", None)
            write_json(p, m)
        print(f"STAMP: {s} {cur}")


# ---- 人間の判断の一覧（矛盾を探す材料） ----

TOPICS = {
    "エラーの本文の形式": r"RFC ?9457|problem|\{success|success: false|エラーレスポンス|エラー本文|エラーの形式|HTML のエラー|JSON",
    "Laravel の標準に寄せる": r"Laravel ?の?標準|Laravel ?の機能|Laravelの例外|Laravel routing|Laravel's",
    "ステータスコード": r"\b(40\d|41\d|5\d\d)\b|メソッド違い|ステータス",
    "既存のバグの扱い": r"バグ|セキュリティ|致命|事後報告|承認|500",
    "時刻": r"時刻|時計|clock|faketime|freezeClock|日時|日付",
    "CSRF と認証": r"CSRF|認証|ログイン|Basic|IDOR",
}


def _blame_dates(rel: str) -> dict:
    """行番号 → その行を最後に変えた日（YYYY-MM-DD）。"""
    out, line, dates = git("blame", "--line-porcelain", "--", rel).stdout, 0, {}
    t = None
    for l in out.splitlines():
        m = re.match(r"^[0-9a-f]{40} \d+ (\d+)", l)
        if m:
            line = int(m.group(1))
        elif l.startswith("author-time "):
            t = int(l.split()[1])
            dates[line] = datetime.fromtimestamp(t).strftime("%Y-%m-%d")
    return dates


def _guideline_entries(path: str, src: str, sections=None):
    p = ROOT / path
    if not p.exists():
        return []
    dates = _blame_dates(path)
    out, sec, stack = [], "", []
    for n, l in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
        if l.startswith("## "):
            sec, stack = l[3:].strip(), []
            continue
        m = re.match(r"^(\s*)[*-] (.+)$", l)
        if not m or (sections and sec not in sections):
            continue
        depth = len(m.group(1)) // 2
        stack = stack[:depth] + [m.group(2).strip()]
        out.append({"source": src, "id": f"{path}:{n}", "date": dates.get(n, ""), "human": True,
                    "text": f"{sec} > " + " > ".join(stack)})
    return out


def _decision_commits():
    """「ai-workflow: 判断 <名前>」のコミット（/z-decide と decide.sh の記録）。消えた記録も履歴から拾う。"""
    log = git("log", "--format=%H%x09%ad%x09%s", "--date=short", "--", ".").stdout
    for l in log.splitlines():
        sha, date, subj = l.split("\t", 2)
        m = re.match(r"ai-workflow: 判断 (\S+)(?: (採用|却下))?$", subj)
        if m:
            yield sha, date, m.group(1), m.group(2)


def _divergence_entries():
    out, seen = [], set()
    for sha, date, name, label in _decision_commits():
        if not name.startswith("DIV-") or name in seen:
            continue
        seen.add(name)
        files = git("show", "--name-only", "--format=", sha).stdout.split()
        d = {}
        for f in files:  # git show の名前はリポジトリの根からの道筋
            if f.endswith("divergences.json"):
                d = (json.loads(git("show", f"{sha}:{f}").stdout or "{}")).get(name, d)
        note = d.get("decision_note", "")
        what = d.get("target_behavior", "") if label == "採用" else d.get("legacy_behavior", "")
        out.append({"source": "差分の判断", "id": name, "date": date, "human": True,
                    "text": f"{label}: {note or what[:120]}" + (f"（案: {d.get('target_behavior', '')[:100]}）" if note else "")})
    # 判断のコミットがない採用（記録だけがある。人間が決めたかどうかが残っていない）
    for p in sorted(SLICES_DIR.glob("*/divergences.json")):
        for did, d in (load_json(p, {}) or {}).items():
            if did in seen or d.get("decision") not in ("approved", "rejected"):
                continue
            out.append({"source": "差分の判断", "id": did, "date": d.get("decided_at", ""), "human": False,
                        "text": f"{d['decision']}（判断のコミットなし。人間が決めたか履歴で確かめられない）: {d.get('target_behavior', '')[:110]} 理由: {d.get('reason', '')[:100]}"})
    return out


def _handoff_entries():
    out = []
    for sha, date, name, label in _decision_commits():
        if name.startswith(("DIV-", "PROP-")):
            continue
        diff = git("show", "--format=", sha).stdout
        added = [l[1:].strip() for l in diff.splitlines() if l.startswith("+") and not l.startswith("+++")]
        answer = next((a for a in added if re.match(r"\d{4}-\d{2}-\d{2} ", a)), " ".join(added)[:120])
        f = next((f for f in git("show", "--name-only", "--format=", "-z", sha).stdout.split("\0") if f), "")
        body = git("show", f"{sha}:{f}").stdout if f else ""
        title = re.search(r"^# (.+)$", body, re.M)
        out.append({"source": "申し送りの答え", "id": name, "date": date, "human": True,
                    "text": f"{title.group(1).strip() if title else name} → {answer}"})
    return out


def ledger():
    return (_guideline_entries(GUIDELINE, "GUIDELINES")  # 「個別の方針」の POL-* もここに入る
            + _handoff_entries()
            + _divergence_entries()
            + _guideline_entries("AGENTS.md", "AGENTS.md", {"現行のバグ", "AI が決めてよい範囲"}))


def by_topic(entries):
    topics = {}
    for e in entries:
        for t, pat in TOPICS.items():
            if re.search(pat, e["text"]):
                topics.setdefault(t, []).append(e)
    return topics


def main():
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "version":
        print(version())
    elif cmd == "base":
        b = base(args[0]) if args else None
        if b:
            print(b)
    elif cmd == "diff":
        cur, unchecked, impacted = stale()
        b = base(args[0]) if args else oldest_base(unchecked + impacted)
        if not b:
            sys.exit("規則の変わる前のコミットが見つからない（全文を読む: docs/GUIDELINES.md）")
        print(f"# {b[:7]}（版 {version(b)}）→ いま（版 {cur}）")
        sys.stdout.flush()
        subprocess.run(["git", "diff", b, "--", *RULE_FILES], cwd=ROOT)
    elif cmd == "stale":
        cur, unchecked, impacted = stale()
        print(f"規則の版: {cur}")
        print(f"洗い出しがまだ: {', '.join(unchecked) or 'なし'}")
        for s in impacted:
            print(f"影響あり（直す仕事が残っている）: {s}: {(slice_meta(s).get('rules_impact') or {}).get('todo', '')[:100]}")
    elif cmd == "stamp":
        stamp(args)
    elif cmd == "ledger":
        entries = ledger()
        if "--json" in args:
            print(json.dumps(by_topic(entries) if "--topics" in args else entries, ensure_ascii=False, indent=1))
        elif "--topics" in args:
            topics = by_topic(entries)
            order = sorted(topics, key=lambda t: -len({e["source"] for e in topics[t]}))
            for t in order:
                es = topics[t]
                print(f"## {t}（{len(es)}件、出どころ {len({e['source'] for e in es})}）")
                for e in sorted(es, key=lambda e: e["date"]):
                    print(f"- [{e['source']} {e['id']} {e['date'] or '日付なし'}] {e['text'][:200]}")
                print()
            print("矛盾かどうかは AI が判断する（スキル /audit-rules）。同じ範囲に両立しない指示があるか、範囲が書かれていないかを見る")
        else:
            for e in entries:
                print(f"[{e['source']} {e['id']} {e['date'] or '日付なし'}] {e['text'][:200]}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
