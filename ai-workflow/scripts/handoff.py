#!/usr/bin/env python3
"""申し送り（docs/handoff/ の問い）を読み書きする。推論は使わない。

  handoff.py decide <file> <text> [--slices <s,...>|none] [--from scenario|impl]
                                     判断欄に日時と text を書く（scripts/decide.sh）。--slices（省くと「影響範囲」から）の
                                     スライスごとに slice.json の answer_impact に印を付け、そのスライスの工程を差し戻す。
                                     none は差し戻さず _shared で1回だけ反映する（ガイドライン、スクリプト、提案）。
                                     変えた slice.json のパスを1行ずつ出す（decide.sh が一緒にコミットする）
  handoff.py lint [<file>...]        「決められなかった理由」と「ガイドラインに足す案」があるかを見る（finish と z-drive が呼ぶ）。
                                     ファイルを省くと docs/handoff/ の全部。足りなければ終了コード1

docs/handoff/ には AI が書いた問いだけを置く（形は docs/handoff/TEMPLATE.md）。答えると AI の仕事として導かれ（migrate.py の work_items）、
反映先がスライスなら、最後のスライスの finish が問いを消す。_shared で反映するものは反映した AI が消す。
"""

from datetime import datetime
from pathlib import Path
import re
import sys

from ea import HANDOFF_REL, ROOT, SLICES_DIR, all_slices, handoff_files, load_json, write_json

HUMAN_END = "\n---\n"  # これより上が人間向けの欄

# 答えで差し戻す工程。scenario は 1 シナリオから（シナリオと採取だけ直し、変異の確かめのあと実装の仕事が出る）、
# impl は 5 実装から（target と契約を直す）
STARTS = {"scenario": "1 シナリオ", "impl": "5 実装"}
TARGETS_RE = r"^- 反映先:\s*(.*)$"

# AI が自分で決められなかった理由。前の3つは規則（ガイドライン）を直せば次から AI が決められるので、
# 「ガイドラインに足す案」を必ず書く。あとの2つは規則では解けない（権限、環境）。
REASONS = ("規則がない", "規則があいまい", "規則が矛盾", "権限の外", "確かめられない")
RULE_GAPS = REASONS[:3]


def field(text: str, name: str) -> str:
    m = re.search(rf"^- {name}:\s*(.*)$", text, re.M)
    return m.group(1).strip() if m else ""


def reason_of(text: str) -> str:
    """「決められなかった理由」の分類（REASONS のどれか）。なければ空。"""
    r = field(text, "決められなかった理由")
    return next((x for x in REASONS if r.startswith(x)), "")


def scope_slices(text: str):
    """「影響範囲」の S番号をスライス名にする。戻り値: (スライス名の一覧, 複数に当たって決められない S番号)。全体なら ([], [])。"""
    sids = re.findall(r"S\d\d", field(text, "影響範囲"))
    names, ambiguous = [], []
    for sid in dict.fromkeys(sids):
        hit = [x for x in all_slices() if x.startswith(sid + "-")]
        if len(hit) == 1:
            names.append(hit[0])
        elif len(hit) > 1:
            ambiguous.append(f"{sid}（{', '.join(hit)}）")
    return names, ambiguous


def targets_of(text: str):
    """判断欄の「反映先」。戻り値: (スライス名の一覧, 差し戻す工程)。記録がなければ (None, None)（この仕組みより前の答え）、
    「なし」なら ([], None)。"""
    m = re.search(TARGETS_RE, text, re.M)
    if not m:
        return None, None
    v = m.group(1)
    if v.startswith("なし"):
        return [], None
    start = next((k for k, label in STARTS.items() if label in v), "impl")
    return re.findall(r"S\d\d[\w.-]*", v.split("（")[0]), start


def impacts(slice_id: str) -> list:
    return list((load_json(SLICES_DIR / slice_id / "slice.json", {}) or {}).get("answer_impact") or [])


def impact_of(slice_id: str, name: str):
    return next((x for x in impacts(slice_id) if x.get("handoff") == name), None)


def set_impact(slice_id: str, name: str, start=None) -> bool:
    """slice.json の answer_impact から name の印を外し、start があれば付け直す。変えたら True。"""
    p = SLICES_DIR / slice_id / "slice.json"
    meta = load_json(p, {}) or {}
    before = list(meta.get("answer_impact") or [])
    after = [x for x in before if x.get("handoff") != name] + ([{"handoff": name, "from": start}] if start else [])
    if after == before:
        return False
    if after:
        meta["answer_impact"] = after
    else:
        meta.pop("answer_impact", None)
    write_json(p, meta)
    return True


def lint_text(text: str) -> list:
    problems = []
    if field(text, "種類").startswith("提案"):
        if not field(text, "変更先"):
            problems.append("「- 変更先:」がない（scripts/、.claude/skills/、docs/GUIDELINES.md など）")
        if not field(text, "期待効果"):
            problems.append("「- 期待効果:」がない（減らせるトークン、往復回数、試行回数など）")
        return problems
    r = field(text, "決められなかった理由")
    kind = reason_of(text)
    if not r:
        problems.append("「- 決められなかった理由:」がない")
    elif not kind:
        problems.append(f"「決められなかった理由」は {' / '.join(REASONS)} のどれかで始める: {r[:40]}")
    elif r == kind:
        problems.append("「決められなかった理由」に見た規則（ファイルと項目）を書く")
    plan = field(text, "ガイドラインに足す案")
    if not plan:
        problems.append("「- ガイドラインに足す案:」がない（規則では解けないときは「なし」）")
    elif kind in RULE_GAPS and plan.startswith("なし"):
        problems.append(f"理由が「{kind}」なので、次から AI が決められる規則の1文を書く")
    return problems


def lint(paths) -> int:
    files = [Path(p) for p in paths] if paths else handoff_files()
    bad = 0
    for p in files:
        if not p.exists() or not re.match(r"\d{4}-\d{2}-\d{2}-", p.name):
            continue  # 消した問い、TEMPLATE.md
        for msg in lint_text(p.read_text(encoding="utf-8")):
            print(f"HANDOFF_LINT: {HANDOFF_REL}/{p.name}: {msg}")
            bad += 1
    return 1 if bad else 0


def decide(path: str, answer: str, slices=None, start="impl") -> list:
    """答えを書き、反映先のスライスに印を付ける。slices が None なら「影響範囲」から、[] なら _shared で1回。
    戻り値: 変えた slice.json のパス（ROOT から）。"""
    if start not in STARTS:
        sys.exit(f"--from は {' / '.join(STARTS)} のどれか: {start}")
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    if slices is None:
        slices, ambiguous = scope_slices(text)
        if ambiguous:
            sys.exit(f"影響範囲の {', '.join(ambiguous)} は複数のスライスに当たる。--slices でスライス名を並べる")
    unknown = [x for x in slices if x not in all_slices()]
    if unknown:
        sys.exit(f"スライスがない: {', '.join(unknown)}（data/contracts/slices/）")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    where = (f"{', '.join(slices)}（{STARTS[start]}から）" if slices
             else "なし（_shared で1回だけ反映する。ガイドラインが変われば規則の洗い出しが各スライスに広げる）")
    text = re.sub(TARGETS_RE + r"\n?", "", text, flags=re.M)  # 判断し直したら、反映先も書き直す
    block = f"{stamp} {answer}\n- 反映先: {where}\n"
    m = re.search(r"^## 判断（人間）[^\n]*\n", text, re.M)
    if m:
        text = text[: m.end()] + block + text[m.end():]
    else:
        text = text.rstrip() + f"\n\n## 判断（人間）\n{block}"
    p.write_text(text, encoding="utf-8")
    changed = []
    for s in all_slices():
        if set_impact(s, p.name, start if s in slices else None):
            changed.append(str((SLICES_DIR / s / "slice.json").relative_to(ROOT)))
    return changed


def main():
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "decide":
        slices, start, rest = None, "impl", []
        it = iter(args[1:])
        for a in it:
            if a == "--slices":
                v = next(it, "")
                slices = [] if v in ("none", "なし", "_shared") else [x.strip() for x in v.split(",") if x.strip()]
            elif a == "--from":
                start = next(it, "")
            else:
                rest.append(a)
        for c in decide(args[0], " ".join(rest), slices, start):
            print(c)
    elif cmd == "lint":
        sys.exit(lint(args))
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
