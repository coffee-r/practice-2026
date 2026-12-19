#!/usr/bin/env python3
"""申し送り（docs/handoff/ の問い）を読み書きする。推論は使わない。

  handoff.py inbox                   人間向けに申し送りの問いを短く一覧する（scripts/inbox.sh）
  handoff.py decide <file> <text>    判断欄に日時と text を書く（scripts/decide.sh）
  handoff.py lint [<file>...]        「決められなかった理由」と「ガイドラインに足す案」があるかを見る（finish と z-drive が呼ぶ）。
                                     ファイルを省くと docs/handoff/ の全部。足りなければ終了コード1

docs/handoff/ には AI が書いた問いだけを置く（形は docs/handoff/TEMPLATE.md）。答えると AI の仕事として導かれ（migrate.py の work_items）、
反映した AI が問いを消す。
"""

from datetime import datetime
from pathlib import Path
import re
import sys

from ea import HANDOFF_REL, handoff_files

HUMAN_END = "\n---\n"  # これより上が人間向けの欄

# AI が自分で決められなかった理由。前の3つは規則（ガイドライン）を直せば次から AI が決められるので、
# 「ガイドラインに足す案」を必ず書く。あとの2つは規則では解けない（権限、環境）。
REASONS = ("規則がない", "規則があいまい", "規則が矛盾", "権限の外", "確かめられない")
RULE_GAPS = REASONS[:3]


def field(text: str, name: str) -> str:
    m = re.search(rf"^- {name}:\s*(.*)$", text, re.M)
    return m.group(1).strip() if m else ""


def title(text: str) -> str:
    m = re.search(r"^# (.+)$", text, re.M)
    return m.group(1).strip() if m else "?"


def section(text: str, name: str) -> str:
    m = re.search(rf"^## {name}[^\n]*\n(.*?)(?=^## |^---$|\Z)", text, re.M | re.S)
    if not m:
        return ""
    body = re.sub(r"<!--.*?-->", "", m.group(1), flags=re.S)
    return body.strip()


def reason_of(text: str) -> str:
    """「決められなかった理由」の分類（REASONS のどれか）。なければ空。"""
    r = field(text, "決められなかった理由")
    return next((x for x in REASONS if r.startswith(x)), "")


def lint_text(text: str) -> list:
    problems = []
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


def inbox():
    files = handoff_files()
    if not files:
        print("申し送りは空")
        return
    for p in files:
        text = p.read_text(encoding="utf-8")
        kind = field(text, "種類")
        q = field(text, "決めてほしいこと")
        if not q:
            asks = section(text, "問い返し").splitlines()
            q = asks[0] if asks else ""
        print(f"[{kind or '?'}] {HANDOFF_REL}/{p.name}")
        print(f"  {title(text)}")
        if q:
            print(f"  問い: {q}")
        opts = [line for line in section(text, "選択肢").splitlines() if line.startswith("- ")]
        for o in opts[:4]:
            print(f"  {o}")
        rec = field(text, "推奨")
        if rec:
            print(f"  推奨: {rec}")
        why = field(text, "決められなかった理由")
        if why:
            print(f"  AI が決められなかった理由: {why}")
        plan = field(text, "ガイドラインに足す案")
        if plan and not plan.startswith("なし"):
            print(f"  ガイドラインに足す案: {plan}")
    print()
    print("答え方: scripts/decide.sh <ファイル> <A|B|指示> （判断欄に書いてコミットする。AI が答えに従って進め、終えたら問いを消す）")
    print("  「ガイドラインに足す」を添えると、同じ種類の問いが次から来ないように、AI が案を DEV_GUIDELINE への提案にする")


def decide(path: str, answer: str):
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    line = f"{stamp} {answer}"
    m = re.search(r"^## 判断（人間）[^\n]*\n", text, re.M)
    if m:
        text = text[: m.end()] + line + "\n" + text[m.end():]
    else:
        text = text.rstrip() + f"\n\n## 判断（人間）\n{line}\n"
    p.write_text(text, encoding="utf-8")


def main():
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "inbox":
        inbox()
    elif cmd == "decide":
        decide(args[0], " ".join(args[1:]))
    elif cmd == "lint":
        sys.exit(lint(args))
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
