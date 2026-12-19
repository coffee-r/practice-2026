#!/usr/bin/env python3
"""人間の規則（ガイドラインと方針）の版。推論は使わない。

  rules.py version            いまの規則の版（docs/DEV_GUIDELINE.md と policies.json の方針 POL-* のハッシュ 12桁）
  rules.py base <版>          その版だったころのコミット（git の履歴から探す）。見つからなければ何も出さない
  rules.py diff [<版>]        その版からいままでの規則の差分。省くと、スライスの中で最も古い版から
  rules.py stale              規則が変わったあと、まだ確かめていないスライスと、影響の洗い出しの結果
  rules.py stamp [<slice>...] slice.json の rules_version をいまの版にする（導入時の初期化と、新しいスライスの finish）
  rules.py ledger [--topics] [--json]
                              人間の判断を1か所に並べる（ガイドライン、方針、差分の判断、申し送りの答え、AGENTS.md の
                              バグと権限の規則）。--topics は話題ごとにまとめ、2つ以上の出どころがある話題を先に出す。
                              矛盾かどうかの判断は AI がする（スキル /audit-rules）。ここは集めて並べるだけ

規則が変わったときの運用（docs/design/REDESIGN.md の「ガイドラインが変わったとき」）:
  1. 版が変わると、next が `_shared/rules-<版>` を導く（影響の洗い出し。1セッションで全スライスを見る）。
     AI は差分を読み、スライスごとに「影響なし」なら rules_version を新しい版に、「影響あり」なら rules_impact を書く。
  2. rules_impact のあるスライスは `<slice>/rules-<版>` として導かれ、worker が直して rules_version を上げる。
  slice.json の rules_version と rules_impact は変異のキャッシュの鍵（ea.input_hash）に入れない。
"""

from datetime import datetime
import hashlib
import json
import re
import subprocess
import sys

from ea import ROOT, SLICES_DIR, all_slices, load_json, write_json

GUIDELINE = "docs/DEV_GUIDELINE.md"
POLICIES = "contracts/policies.json"
RULE_FILES = [GUIDELINE, POLICIES]


def git(*args):
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True)


def _policy_rules(text: str) -> str:
    """policies.json のうち方針（POL-*）だけ。保護ファイルの一覧（protected）は規則の版に入れない。"""
    try:
        data = json.loads(text) if text else {}
    except ValueError:
        return text
    pols = {k: v.get("text", "") for k, v in data.items() if k.startswith("POL-")}
    return json.dumps(pols, ensure_ascii=False, sort_keys=True)


def _version_of(guideline: str, policies: str) -> str:
    h = hashlib.sha256()
    h.update(guideline.strip().encode() + b"\0" + _policy_rules(policies).encode())
    return h.hexdigest()[:12]


def version(rev: str = None) -> str:
    if rev is None:
        g = (ROOT / GUIDELINE).read_text(encoding="utf-8") if (ROOT / GUIDELINE).exists() else ""
        p = (ROOT / POLICIES).read_text(encoding="utf-8") if (ROOT / POLICIES).exists() else ""
    else:
        g = git("show", f"{rev}:./{GUIDELINE}").stdout
        p = git("show", f"{rev}:./{POLICIES}").stdout
    return _version_of(g, p)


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
    vers = {slice_meta(s).get("rules_version") for s in slices}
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


def _policy_entries():
    data = load_json(ROOT / POLICIES, {}) or {}
    return [{"source": "policies.json", "id": k, "date": v.get("decided_at", ""), "human": True, "text": v.get("text", "")}
            for k, v in data.items() if k.startswith("POL-")]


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
    return (_guideline_entries(GUIDELINE, "DEV_GUIDELINE")
            + _policy_entries()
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
            sys.exit("規則の変わる前のコミットが見つからない（全文を読む: docs/DEV_GUIDELINE.md と contracts/policies.json の POL-*）")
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
