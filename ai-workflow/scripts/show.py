#!/usr/bin/env python3
"""legacy と target の応答を並べた HTML を作る（scripts/migrate.sh show）。推論は使わない。

  show.py [<slice>...] [--diff] [--no-open]
    slice を省くと全スライス。--diff は違うもの（diverged と、落ちた strict）だけ。
    legacy はゴールデン（golden.json）、target は PHPUnit の中でシナリオを再生した応答（スロットの DB は初期化しない）。
    出力は var/show/index.html。Mac は open、ほかは xdg-open で開く（--no-open で開かない）。
"""

import html
import json
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from ea import ROOT, all_slices, load_slice
from verify_slice import run_phpunit

OUT = ROOT / "var" / "show"


def pretty(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v
    return json.dumps(v, ensure_ascii=False, indent=1)


def norm(v, fields):
    if isinstance(v, dict):
        return {k: ("…" if k in fields else norm(x, fields)) for k, x in v.items()}
    if isinstance(v, list):
        return [norm(x, fields) for x in v]
    return v


def main():
    args = sys.argv[1:]
    only_diff = "--diff" in args
    no_open = "--no-open" in args
    slices = [a for a in args if not a.startswith("--")] or all_slices()
    unknown = [s for s in slices if s not in all_slices()]
    if unknown:
        sys.exit(f"スライスがない: {', '.join(unknown)}")
    OUT.mkdir(parents=True, exist_ok=True)
    parity, _ = run_phpunit(slices, [], OUT, tag="show", extra_env={"EA_GOLDEN_ACTUALS": "1"})

    rows, counts = [], {"same": 0, "exempt": 0, "diff": 0, "pending": 0}
    for s in slices:
        meta, golden, divs = load_slice(s)
        snaps = golden.get("snapshots", {})
        actuals = (parity.get(s) or {}).get("actuals", {})
        failed = {f["scenario"] for f in (parity.get(s) or {}).get("failures", [])}
        exempt = {n: rule for rule, names in ((parity.get(s) or {}).get("exempt") or {}).items() for n in names}
        vol = meta.get("volatile_fields", [])
        sec = []
        for sc in meta["scenarios"]:
            name = sc["name"]
            leg, tgt = snaps.get(name), actuals.get(name)
            div = divs.get(sc.get("divergence_id")) if sc["mode"] == "diverged" else None
            if leg is None:
                state, label = "pending", "未採取"
            elif sc["mode"] == "diverged":
                state = "diff"
                label = f"意図的に変える（{sc.get('divergence_id')}、{(div or {}).get('decision', '?')}）" + ("、target_expected と合わない" if name in failed else "")
            elif name in exempt:
                state, label = "exempt", f"対象外（{exempt[name]}。違うが、人間の決めたルールで通す）"
            elif name in failed or tgt is None:
                state, label = "diff", "違う（strict なのに一致しない）"
            else:
                state, label = "same", "同じ"
            counts[state] += 1
            if only_diff and state not in ("diff", "exempt"):
                continue
            auth = {True: " 認証あり", "session": " ログインあり"}.get(sc.get("auth"), "")
            req = f"{sc['method']} {sc['path']}{auth}"
            body = f"<pre class=req>{html.escape(pretty(sc.get('body')))}</pre>" if sc.get("body") is not None else ""
            note = ""
            if div:
                note = (f"<p class=note>現行: {html.escape(div.get('legacy_behavior', ''))}<br>"
                        f"案: {html.escape(div.get('target_behavior', ''))}</p>")
            cells = []
            for side, r in (("legacy", leg), ("target", tgt)):
                if r is None:
                    cells.append(f"<td><div class=h>{side}</div><p class=muted>なし</p></td>")
                else:
                    shown = norm(r.get("body"), vol)
                    cells.append(f"<td><div class=h>{side} HTTP {r.get('status')}</div><pre>{html.escape(pretty(shown))}</pre></td>")
            sec.append(f"<tr class={state}><th colspan=2><span class=tag>{html.escape(label)}</span> {html.escape(name)}"
                       f"<div class=req>{html.escape(req)}</div>{body}{note}</th></tr><tr class={state}>{''.join(cells)}</tr>")
        if sec:
            rows.append(f"<h2>{html.escape(s)}</h2><table>{''.join(sec)}</table>")

    page = f"""<!DOCTYPE html><html lang=ja><meta charset=utf-8><title>legacy と target</title>
<style>
body{{font:14px/1.5 system-ui,sans-serif;margin:24px;color:#222}} h2{{margin-top:32px}}
table{{border-collapse:collapse;width:100%;table-layout:fixed}} td,th{{border:1px solid #ddd;padding:6px;vertical-align:top;text-align:left}}
th{{background:#fafafa;font-weight:normal}} pre{{margin:0;white-space:pre-wrap;word-break:break-all;font-size:12px;max-height:320px;overflow:auto}}
.h{{font-weight:bold;margin-bottom:4px}} .tag{{display:inline-block;padding:0 6px;border-radius:4px;background:#eee;margin-right:6px}}
tr.diff .tag{{background:#fde2c8}} tr.exempt .tag{{background:#f3ecc0}} tr.same .tag{{background:#d8f0d8}} tr.pending .tag{{background:#e8e8f8}}
.req{{color:#555;font-family:monospace}} .note{{margin:4px 0 0;color:#444}} .muted{{color:#999}}
</style>
<h1>legacy と target の応答</h1>
<p>{datetime.now():%Y-%m-%d %H:%M} 作成。同じ {counts['same']}、対象外 {counts['exempt']}、違う {counts['diff']}、未採取 {counts['pending']}。
legacy はゴールデン（採取したときの応答）、target はいまの作業ツリーのコードで再生した応答。揮発する項目は … にした。</p>
{''.join(rows) or '<p>表示するものはない</p>'}
</html>"""
    out = OUT / "index.html"
    out.write_text(page, encoding="utf-8")
    print(f"SHOW: {out.relative_to(ROOT)}（同じ {counts['same']}、対象外 {counts['exempt']}、違う {counts['diff']}、未採取 {counts['pending']}）")
    if not no_open:
        opener = shutil.which("open") if sys.platform == "darwin" else shutil.which("xdg-open")
        if opener:
            subprocess.run([opener, str(out)], check=False)


if __name__ == "__main__":
    main()
