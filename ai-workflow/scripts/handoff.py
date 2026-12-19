#!/usr/bin/env python3
"""申し送り（docs/handoff/ の問い）を読み書きする。推論は使わない。

  handoff.py inbox                   人間向けに申し送りの問いを短く一覧する（scripts/inbox.sh）
  handoff.py decide <file> <text>    判断欄に日時と text を書く（scripts/decide.sh）

docs/handoff/ には AI が書いた問いだけを置く（形は docs/handoff/TEMPLATE.md）。答えると AI の仕事として導かれ（migrate.py の work_items）、
反映した AI が問いを消す。
"""

from datetime import datetime
from pathlib import Path
import re
import sys

from ea import HANDOFF_REL, handoff_files

HUMAN_END = "\n---\n"  # これより上が人間向けの欄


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
    print()
    print("答え方: scripts/decide.sh <ファイル> <A|B|指示> （判断欄に書いてコミットする。AI が答えに従って進め、終えたら問いを消す）")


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
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
