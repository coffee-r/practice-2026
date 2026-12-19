"""スライスの6工程の状態（board、status、next、refresh が読む）。推論は使わない。保存せず毎回導く。

  1 シナリオ    AI   slice.json の scenarios。規則の変更で影響あり（rules_impact）なら再
  2 採取        sh   golden.json。シナリオが変わった（scenarios_hash がずれた）なら再
  3 実装        AI   照合と PHPUnit（var/reports/<slice>/summary.json）。落ちた、判断や答えが出た、
                     レビューに直す指摘が残っているなら再
  4 変異        sh   ミューテーションの全体（夜に scripts/migrate/z-golden-mutate.sh）。
                     実装（slice.json の mutate のファイル）が変わったなら再
  5 finalize    AI   4 の生き残りを殺すか、許可リストに理由を書く。説明のない生き残りがあれば再
  6 レビュー    AI   contracts/slices/<slice>/review.json。実装が変わったなら再

状態は ✓（済）、再（再実行が必要）、空（未着手）の3つ。

結果の置き場:
  4 と 5  $GIT_COMMON_DIR/ai-workflow/stages/<slice>/mutation.json（作業ツリーをまたいで共有。impl_hash に結び付く）
  lint    $GIT_COMMON_DIR/ai-workflow/stages/<slice>/lint.json（機械のレビュー。scripts/lint.py）
  6       contracts/slices/<slice>/review.json（AI が書いてコミットする）
"""

import hashlib
import os

import mutation_gate
from ea import REPORTS_DIR, ROOT, SHARED, SLICES_DIR, input_hash, load_json, load_slice, scenarios_hash, shared_state_dir, write_json

STAGES = ["1 シナリオ", "2 採取", "3 実装", "4 変異", "5 finalize", "6 レビュー"]
DONE, REDO, TODO, NA = "✓", "再", "", "-"
MIN_MSI = float(os.environ.get("EA_MIN_MSI", "85"))


def impl_hash(slice_id: str, meta=None) -> str:
    """実装のハッシュ: slice.json の mutate のファイル。変異とレビューの結果はこれに結び付ける。"""
    meta = meta or load_slice(slice_id)[0]
    h = hashlib.sha256()
    for f in sorted(meta.get("mutate", [])):
        p = ROOT / "target" / f
        h.update(f.encode() + b"\0" + (p.read_bytes() if p.exists() else b"<missing>") + b"\0")
    return h.hexdigest()[:16]


def stage_dir(slice_id: str):
    return shared_state_dir() / "stages" / slice_id


def mutation_record(slice_id: str):
    """最後の変異の全体の結果 {impl_hash, input_hash, at, seconds, files, total, uncovered, survivors}。なければ None。
    この仕組みより前の結果（var/reports/<slice>/mutants.json）は、実装が同じか分からないので impl_hash を空にして読む（4 は再）。"""
    rec = load_json(stage_dir(slice_id) / "mutation.json")
    if rec is None:
        old = load_json(REPORTS_DIR / slice_id / "mutants.json")
        if old and old.get("total"):
            rec = {**old, "impl_hash": None}
    return rec


def write_mutation_record(slice_id: str, rec: dict):
    write_json(stage_dir(slice_id) / "mutation.json", rec)


def lint_record(slice_id: str):
    return load_json(stage_dir(slice_id) / "lint.json")


def review_path(slice_id: str):
    return SLICES_DIR / slice_id / "review.json"


def review(slice_id: str):
    return load_json(review_path(slice_id))


def open_fixes(rv) -> list:
    """レビューの指摘のうち、直すことになっていて、まだ直していないもの。"""
    return [f for f in (rv or {}).get("findings", []) if f.get("action") == "fix" and f.get("status", "open") == "open"]


def gate_result(slice_id: str, rec: dict) -> dict:
    """変異の結果に合格の決め方（mutation_gate）を当てる。戻り値に ok、unexplained（allowlist のとき）。"""
    surv = [dict(s) for s in rec.get("survivors", [])]
    total, unc = rec.get("total") or 0, rec.get("uncovered") or 0
    msi = round(100 * (total - len(surv)) / total, 2) if total else 0.0
    covered = total - unc
    cov = round(100 * (covered - (len(surv) - unc)) / covered, 2) if covered else 0.0
    mu = {"mode": "full", "msi": msi, "covered_msi": cov, "total": total, "survivors": surv,
          "ok": bool(total) and msi >= MIN_MSI and cov >= MIN_MSI}
    return mutation_gate.judge(slice_id, mu, mutation_gate.gate_config())


def summary(slice_id: str):
    return load_json(REPORTS_DIR / slice_id / "summary.json")


def fast_failed(summ) -> bool:
    """照合か PHPUnit が落ちているか（変異は見ない。変異は 4 と 5 の工程）。"""
    return bool((summ.get("parity") or {}).get("failures")) or not (summ.get("phpunit") or {}).get("ok")


def slice_state(slice_id: str, redo_impl_reasons=()) -> dict:
    """1スライスの工程の状態。redo_impl_reasons は呼び手（migrate.py）が知っている「3 実装」を再にする理由
    （反映していない判断、答えの出た問い）。戻り値:
      stages: 6つの状態、why: 工程ごとの理由（next と board が使う）、
      sh: いま流せる sh の工程（"golden"、"verify"、"lint"、"mutate"）、ほか結果の要約"""
    meta, golden, _ = load_slice(slice_id)
    shared = slice_id == SHARED
    ih, imp = input_hash(slice_id, meta), impl_hash(slice_id, meta)
    st, why, sh = [TODO] * 6, [""] * 6, []

    # 1 シナリオ、2 採取（_shared は持たない）
    if shared:
        st[0] = st[1] = NA
    else:
        if meta["scenarios"]:
            st[0] = REDO if meta.get("rules_impact") else DONE
            if meta.get("rules_impact"):
                why[0] = "規則の変更で影響あり（rules_impact）"
        if meta["scenarios"] and golden.get("scenarios_hash"):
            stale = golden["scenarios_hash"] != scenarios_hash(meta["scenarios"])
            st[1] = REDO if stale else DONE
        if meta["scenarios"] and st[1] != DONE:
            sh.append("golden")

    # 3 実装
    summ = summary(slice_id)
    rv = review(slice_id)
    fixes = open_fixes(rv) if rv and rv.get("impl_hash") == imp else []
    reasons = list(redo_impl_reasons)
    if summ is not None:
        if fast_failed(summ):
            reasons.insert(0, "照合か PHPUnit が落ちている")
        if fixes:
            reasons.append(f"レビューの直す指摘 {len(fixes)} 件")
        st[2] = REDO if reasons else DONE
        if summ.get("input_hash") != ih:
            sh.append("verify")
    else:
        if reasons:
            st[2] = REDO
        if shared or st[1] != TODO:
            sh.append("verify")
    why[2] = "、".join(reasons)

    # 4 変異、5 finalize
    rec = mutation_record(slice_id)
    gate = None
    if rec:
        st[3] = DONE if rec.get("impl_hash") == imp else REDO
        if st[3] == REDO:
            why[3] = "実装が変わった"
            st[4], why[4] = REDO, "変異の結果が古い"
        else:
            gate = gate_result(slice_id, rec)
            if gate.get("ok"):
                st[4] = DONE
            else:
                st[4] = REDO
                n = gate.get("unexplained")
                why[4] = f"説明のない生き残り {n} 件" if n is not None else f"MSI {gate['msi']}% が {MIN_MSI:g}% 未満"
    if st[2] == DONE and st[3] != DONE and meta.get("mutate"):
        sh.append("mutate")

    # lint（機械のレビュー。6 の材料）
    lint = lint_record(slice_id)
    if meta.get("mutate") and (not lint or lint.get("impl_hash") != imp):
        sh.append("lint")

    # 6 レビュー
    if rv:
        st[5] = DONE if rv.get("impl_hash") == imp else REDO
        if st[5] == REDO:
            why[5] = "実装が変わった"

    return {"slice": slice_id, "stages": st, "why": why, "sh": sh, "input_hash": ih, "impl_hash": imp,
            "summary": summ, "mutation": rec, "gate": gate, "review": rv, "fixes": fixes, "lint": lint}
