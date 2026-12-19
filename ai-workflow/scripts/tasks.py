#!/usr/bin/env python3
"""tasks/ のチケットを読み書きする。推論は使わない。

  tasks.py scope <file>              影響範囲を表示する: ALL / スライスID（空白区切り）/ 空
  tasks.py inbox                     人間向けに inbox/ を短く一覧する（scripts/inbox.sh）
  tasks.py decide <file> <text>      判断欄に日時と text を書く（scripts/decide.sh）
  tasks.py followups <date>          var/reports の検証失敗から ready/ に作業チケットを起票する
  tasks.py report <date> <start> <processed> <anomalies-file>   日報を inbox/ に書く
"""

from datetime import datetime
from pathlib import Path
import re
import sys

from ea import ROOT, REPORTS_DIR, load_json

TASKS = ROOT / "tasks"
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


def scope(path: str) -> str:
    text = Path(path).read_text(encoding="utf-8")
    s = field(text, "影響範囲")
    if "全体" in s or not s:
        # 書いていないチケットは、安全側に倒して全体として扱う
        return "ALL"
    ids = sorted(set(re.findall(r"S\d\d", s)))
    return " ".join(ids) if ids else "ALL"


def inbox():
    files = sorted(p for p in (TASKS / "inbox").glob("*.md"))
    if not files:
        print("inbox は空")
        return
    for p in files:
        text = p.read_text(encoding="utf-8")
        kind = field(text, "種類")
        if "日報" in p.name:
            print(f"[日報] tasks/inbox/{p.name}")
            continue
        q = field(text, "決めてほしいこと")
        if not q:
            asks = section(text, "問い返し").splitlines()
            q = asks[0] if asks else ""
        print(f"[{kind or '?'}] tasks/inbox/{p.name}")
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
    print("答え方: scripts/decide.sh <ファイル> <A|B|指示> （判断欄に書き、ready/ へ移してコミットする）")


def decide(path: str, answer: str):
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    line = f"{stamp} {answer}"
    m = re.search(r"^## 判断[^\n]*\n", text, re.M)
    if m:
        text = text[: m.end()] + line + "\n" + text[m.end():]
    else:
        text = text.rstrip() + f"\n\n## 判断（人間）\n{line}\n"
    p.write_text(text, encoding="utf-8")


FOLLOWUP_TMPL = """# {slice} の検証失敗を直す

- 種類: 作業
- 影響範囲: {sid}
- 起票: scripts/nightly.sh（{date} の verify-all）

---
ここから下は AI 用。人間は読まなくてよい。

## 背景

夜間の `scripts/verify-all.sh --mutation full` で {slice} が FAIL になった。

{details}

詳細: `var/reports/{slice}/summary.json`、`var/reports/{slice}/infection.log`（生き残った変異体）、`var/reports/{slice}/phpunit.log`

やること:
- 一致確認の失敗は、実装を golden に合わせる。golden が誤っていそうなら直さずに inbox に起票する。
- MSI 不足は、生き残った変異体を殺すテストを足す。外から見える出力を変えない範囲で、テストしにくい実装を整理してよい。
- `scripts/verify-slice.sh {slice} --mutation full` が PASS になれば完了。

## 作業メモ

## 結果
"""


def followups(date: str):
    made = []
    for summary in sorted(REPORTS_DIR.glob("S*/summary.json")):
        d = load_json(summary)
        if not d or d.get("status") != "FAIL":
            continue
        sl = d["slice"]
        sid = sl.split("-")[0]
        if any(sl in p.name for box in ("ready", "doing", "inbox") for p in (TASKS / box).glob("*.md")):
            continue  # 同じスライスのチケットがすでにある
        lines = []
        p, pu, mu = d["parity"], d["phpunit"], d["mutation"]
        for f in p["failures"][:5]:
            lines.append(f"- 一致確認: {f['scenario']}（{f['mode']}）{f.get('reason', '')}")
        if not pu["ok"]:
            lines.append("- PHPUnit が失敗")
        if mu.get("initial_tests_failed"):
            lines.append("- Infection の初回のテスト実行が失敗した（このスライス以外のテストが落ちている可能性がある。`infection-stdout.log` の FAILURES を見る）")
        elif not mu.get("ok", True):
            lines.append(f"- MSI {mu.get('msi')}%（escaped={mu.get('escaped')}、uncovered={mu.get('not_covered')}、total={mu.get('total')}）。下限 85%")
        name = f"{date}-{sl}-検証失敗.md"
        n = 2
        while any((TASKS / box / name).exists() for box in ("done", "ready", "doing", "inbox")):
            name = f"{date}-{sl}-検証失敗-{n}.md"  # 同じ日に2回目の失敗。done/ のものと名前を重ねない
            n += 1
        (TASKS / "ready" / name).write_text(FOLLOWUP_TMPL.format(slice=sl, sid=sid, date=date, details="\n".join(lines)), encoding="utf-8")
        made.append(name)
    for n in made:
        print(f"tasks/ready/{n}")


def report(date: str, start: str, processed: str, anomalies_file: str):
    where = {}
    for box in ("done", "inbox", "ready", "doing"):
        for p in (TASKS / box).glob("*.md"):
            where[p.name] = box
    names = processed.split()
    done = [n for n in names if where.get(n) == "done"]
    returned = [n for n in names if where.get(n) == "inbox"]
    inbox = sorted(p for p in (TASKS / "inbox").glob("*.md") if "日報" not in p.name)
    ready = sorted((TASKS / "ready").glob("*.md"))
    anomalies = [line for line in Path(anomalies_file).read_text(encoding="utf-8").splitlines() if line.strip()] if Path(anomalies_file).exists() else []
    status_rows = []
    st = REPORTS_DIR / "status.tsv"
    if st.exists():
        status_rows = [r.split("\t") for r in st.read_text(encoding="utf-8").splitlines()[1:]]
    passed = sum(1 for r in status_rows if r[1] in ("PASS", "PENDING_CAPTURE"))

    out = [f"# 日報 {date}", ""]
    out.append(f"処理 {len(names)}件（完了 {len(done)}、問い返し {len(returned)}）、判断待ち {len(inbox)}件、AI の待ち {len(ready)}件、"
               f"検証 {passed}/{len(status_rows)} PASS、異常 {len(anomalies)}件")
    out += ["", "## 判断待ち（`scripts/inbox.sh` で一覧、`scripts/decide.sh` で回答）"]
    for p in inbox:
        text = p.read_text(encoding="utf-8")
        q = field(text, "決めてほしいこと")
        if not q:
            asks = section(text, "問い返し").splitlines()
            q = asks[0] if asks else ""
        rec = field(text, "推奨")
        out.append(f"- {p.name}" + (f": {q}" if q else "") + (f"（推奨 {rec.split('。')[0]}）" if rec else ""))
    if not inbox:
        out.append("- なし")
    out += ["", "## 異常"]
    out += [f"- {a}" for a in anomalies] or ["- なし"]
    fails = [r for r in status_rows if r[1] not in ("PASS", "PENDING_CAPTURE")]
    out += ["", "## 検証の失敗（ready/ に作業チケットを起票済み）"]
    out += [f"- {r[0]}: strict {r[2]}、diverged {r[3]}、MSI {r[6]}" for r in fails] or ["- なし"]
    out += ["", f"## 完了（読まなくてよい。差分は `git log --stat {start[:9]}..HEAD -- .`）"]
    out += [f"- {n}" for n in done] or ["- なし"]
    path = TASKS / "inbox" / f"{date}-日報.md"
    for old in (TASKS / "inbox").glob("*-日報.md"):
        if old.name != path.name:
            old.rename(TASKS / "done" / old.name)  # inbox には最新の日報だけを置く
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    print(out[2])


def main():
    if len(sys.argv) < 2:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "scope":
        print(scope(args[0]))
    elif cmd == "inbox":
        inbox()
    elif cmd == "decide":
        decide(args[0], " ".join(args[1:]))
    elif cmd == "followups":
        followups(args[0])
    elif cmd == "report":
        report(*args)
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
