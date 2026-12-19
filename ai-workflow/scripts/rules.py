#!/usr/bin/env python3
"""人間の規則（ガイドラインと方針）の版。推論は使わない。

  rules.py version            いまの規則の版（docs/DEV_GUIDELINE.md と policies.json の方針 POL-* のハッシュ 12桁）
  rules.py base <版>          その版だったころのコミット（git の履歴から探す）。見つからなければ何も出さない
  rules.py diff [<版>]        その版からいままでの規則の差分。省くと、スライスの中で最も古い版から
  rules.py stale              規則が変わったあと、まだ確かめていないスライスと、影響の洗い出しの結果
  rules.py stamp [<slice>...] slice.json の rules_version をいまの版にする（導入時の初期化と、新しいスライスの finish）

規則が変わったときの運用（docs/design/REDESIGN.md の「ガイドラインが変わったとき」）:
  1. 版が変わると、next が `_shared/rules-<版>` を導く（影響の洗い出し。1セッションで全スライスを見る）。
     AI は差分を読み、スライスごとに「影響なし」なら rules_version を新しい版に、「影響あり」なら rules_impact を書く。
  2. rules_impact のあるスライスは `<slice>/rules-<版>` として導かれ、worker が直して rules_version を上げる。
  slice.json の rules_version と rules_impact は変異のキャッシュの鍵（ea.input_hash）に入れない。
"""

import hashlib
import json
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
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
