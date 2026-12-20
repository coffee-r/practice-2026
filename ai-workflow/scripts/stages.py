"""スライスの7工程の状態（board、status、next、refresh が読む）。推論は使わない。保存せず毎回導く。

  1 シナリオ    AI   slice.json の scenarios。規則の変更で影響あり（rules_impact）、問いの答えで 1 シナリオへ
                     差し戻した（answer_impact の from が scenario）なら再
  2 採取        sh   golden.json。シナリオが変わった（scenarios_hash がずれた）なら再
  3 変異        sh   legacy の変異（scripts/legacy_mutate.py + boundary_probe.py）。golden のシナリオが現行を網羅しているか。
                     結果がない、legacy の範囲が変わった（full）、シナリオが変わった（recheck）なら再
  4 網羅        AI   3 変異で説明のない生き残りがあれば再（<slice>/cover でシナリオ追加か allow 登録）。0 件なら ✓
  5 実装        AI   照合と PHPUnit（var/reports/<slice>/summary.json）。落ちた、判断や答え（answer_impact）が出た、
                     レビューに直す指摘が残っているなら再。2 採取・3 変異・4 網羅が ✓ になるまで
                     実装の仕事は出さない（upstream_ready）
  6 レビュー    AI   data/contracts/slices/<slice>/review.json。実装が変わったなら再
  7 最適化      AI   data/contracts/slices/<slice>/optimize.json。6 レビューが ✓ のあとで、そのスライスに再試行が
                     あったときだけセッション群のトークン効率を振り返り、改善提案を docs/handoff/ に出す（読むだけ）。
                     再試行がなければ「スキップ」

状態は ✓（済）、再（再実行が必要）、スキップ（条件外）、空（未着手）、-（持たない）。

結果の置き場:
  3     $GIT_COMMON_DIR/ai-workflow/stages/<slice>/legacy-mutation.json（作業ツリーをまたいで共有）
  lint  $GIT_COMMON_DIR/ai-workflow/stages/<slice>/lint.json（機械のレビュー。scripts/lint.py）
  retry $GIT_COMMON_DIR/ai-workflow/stages/<slice>/retries.json（再試行の記録。migrate.py next が書く）
  6     data/contracts/slices/<slice>/review.json（AI が書いてコミットする）
  7     data/contracts/slices/<slice>/optimize.json（AI が書いてコミットする）
"""

import hashlib
import time

import mutation_gate
from ea import REPORTS_DIR, ROOT, SHARED, SLICES_DIR, input_hash, load_json, load_slice, scenarios_hash, shared_state_dir, write_json

STAGES = ["1 シナリオ", "2 採取", "3 変異", "4 網羅", "5 実装", "6 レビュー", "7 最適化"]
SCENARIO, CAPTURE, MUTATE, COVER, IMPL, REVIEW, OPTIMIZE = range(7)
DONE, REDO, SKIP, TODO, NA = "✓", "再", "スキップ", "", "-"


# 前工程（2 採取、3 変異、4 網羅）が終わるまで出さない仕事の種類（items.py の work_items）。
# 1 シナリオ（scenario）、4 網羅（cover）、規則、問いの答え、付け直し、_shared の仕事は止めない。
IMPL_KINDS = {"fail", "decide-approved", "decide-rejected", "review", "review-fix", "meta", "optimize"}


def upstream_ready(st: dict) -> bool:
    """実装に入ってよいか: 2 採取、3 変異、4 網羅が ✓。_shared は常に真。"""
    if st["slice"] == SHARED:
        return True
    s = st["stages"]
    return s[CAPTURE] == DONE and s[MUTATE] == DONE and s[COVER] == DONE


def impl_hash(slice_id: str, meta=None) -> str:
    """実装のハッシュ: slice.json の mutate のファイル。レビューの結果はこれに結び付ける。"""
    meta = meta or load_slice(slice_id)[0]
    h = hashlib.sha256()
    for f in sorted(meta.get("mutate", [])):
        p = ROOT / "target" / f
        h.update(f.encode() + b"\0" + (p.read_bytes() if p.exists() else b"<missing>") + b"\0")
    return h.hexdigest()[:16]


def stage_dir(slice_id: str):
    return shared_state_dir() / "stages" / slice_id


def legacy_mutation(slice_id: str):
    """3 変異の結果（scripts/legacy_mutate.py）。なければ None。"""
    return load_json(stage_dir(slice_id) / "legacy-mutation.json")


def lint_record(slice_id: str):
    return load_json(stage_dir(slice_id) / "lint.json")


def review_path(slice_id: str):
    return SLICES_DIR / slice_id / "review.json"


def review(slice_id: str):
    return load_json(review_path(slice_id))


def optimize_path(slice_id: str):
    return SLICES_DIR / slice_id / "optimize.json"


def optimize(slice_id: str):
    return load_json(optimize_path(slice_id))


def retries_path(slice_id: str):
    return stage_dir(slice_id) / "retries.json"


def retries(slice_id: str) -> list:
    """このスライスで起きた再試行（attempt >= 2）の記録。"""
    data = load_json(retries_path(slice_id), {}) or {}
    return list(data.get("items") or [])


def record_retry(slice_id: str, item_key: str, attempt: int):
    """再試行（attempt >= 2）を共有状態に記録する（7 最適化の要否判定に使う）。"""
    p = retries_path(slice_id)
    items = retries(slice_id)
    items.append({"item": item_key, "attempt": attempt, "at": time.time()})
    write_json(p, {"items": items[-50:]})


def pending_retries(slice_id: str, opt=None) -> list:
    """前回の最適化（opt.analyzed_ts）よりあとに起きた再試行の一覧。"""
    since = float((opt or {}).get("analyzed_ts") or 0)
    return [r for r in retries(slice_id) if float(r.get("at") or 0) > since]


def open_fixes(rv) -> list:
    """レビューの指摘のうち、直すことになっていて、まだ直していないもの。"""
    return [f for f in (rv or {}).get("findings", []) if f.get("action") == "fix" and f.get("status", "open") == "open"]


def summary(slice_id: str):
    return load_json(REPORTS_DIR / slice_id / "summary.json")


def fast_failed(summ) -> bool:
    """照合か PHPUnit が落ちているか。"""
    return bool((summ.get("parity") or {}).get("failures")) or not (summ.get("phpunit") or {}).get("ok")


def slice_state(slice_id: str, redo_impl_reasons=()) -> dict:
    """1スライスの工程の状態。redo_impl_reasons は呼び手（items.py の collect）が知っている「5 実装」を再にする理由
    （反映していない判断、答えの出た問い）。戻り値:
      stages: 7つの状態、why: 工程ごとの理由（next と board が使う）、
      sh: いま流せる sh の工程（"golden"、"recheck"、"verify"、"lint"、"mutate"）、ほか結果の要約"""
    meta, golden, _ = load_slice(slice_id)
    shared = slice_id == SHARED
    ih, imp = input_hash(slice_id, meta), impl_hash(slice_id, meta)
    st, why, sh = [TODO] * 7, [""] * 7, []
    rec, gate = None, None

    if shared:
        st[SCENARIO] = st[CAPTURE] = st[MUTATE] = st[COVER] = NA
    else:
        # 2 採取
        cur = scenarios_hash(meta["scenarios"], meta.get("seeds")) if meta["scenarios"] else None
        if meta["scenarios"] and golden.get("scenarios_hash"):
            st[CAPTURE] = DONE if golden["scenarios_hash"] == cur else REDO
        if meta["scenarios"] and st[CAPTURE] != DONE:
            sh.append("golden")
        # 3 変異（legacy）。legacy の範囲が変わったかは z-golden-mutate が流すときに見る（ここで地図を読むと遅い）
        rec = legacy_mutation(slice_id)
        if rec and meta["scenarios"]:
            if rec.get("scenarios_hash") != cur:
                st[MUTATE], why[MUTATE] = REDO, "シナリオが変わった（生き残りを流し直す）"
                if st[CAPTURE] == DONE:
                    sh.append("recheck")
            else:
                st[MUTATE] = DONE
                gate = mutation_gate.judge(slice_id, rec)
        elif meta["scenarios"] and st[CAPTURE] == DONE:
            sh.append("mutate")
        # 1 シナリオ
        if meta["scenarios"]:
            back = [x["handoff"] for x in meta.get("answer_impact") or [] if x.get("from") == "scenario"]
            if meta.get("rules_impact"):
                st[SCENARIO], why[SCENARIO] = REDO, "規則の変更で影響あり（rules_impact）"
            elif back:
                st[SCENARIO], why[SCENARIO] = REDO, f"問いの答えで差し戻し（{back[0]}）"
            else:
                st[SCENARIO] = DONE
        # 4 網羅（3 変異の説明のない生き残りを、シナリオ追加か allow で 0 件にする）
        if gate is not None:
            if gate["ok"]:
                st[COVER] = DONE
            else:
                st[COVER], why[COVER] = REDO, f"説明のない生き残り {gate['unexplained']} 件"

    # 5 実装
    summ = summary(slice_id)
    rv = review(slice_id)
    fixes = open_fixes(rv) if rv and rv.get("impl_hash") == imp else []
    reasons = list(redo_impl_reasons)
    if summ is not None:
        if fast_failed(summ):
            reasons.insert(0, "照合か PHPUnit が落ちている")
        if fixes:
            reasons.append(f"レビューの直す指摘 {len(fixes)} 件")
        st[IMPL] = REDO if reasons else DONE
        if summ.get("input_hash") != ih:
            sh.append("verify")
    else:
        if reasons:
            st[IMPL] = REDO
        if shared or st[CAPTURE] != TODO:
            sh.append("verify")
    why[IMPL] = "、".join(reasons)

    # lint（機械のレビュー。6 の材料）
    lint = lint_record(slice_id)
    if meta.get("mutate") and (not lint or lint.get("impl_hash") != imp):
        sh.append("lint")

    # 6 レビュー
    if rv:
        st[REVIEW] = DONE if rv.get("impl_hash") == imp else REDO
        if st[REVIEW] == REDO:
            why[REVIEW] = "実装が変わった"

    # 7 最適化（6 レビューまで済んだあと、未振り返りの再試行があるときだけ実行。なければスキップ）
    opt = optimize(slice_id)
    ret = pending_retries(slice_id, opt)
    if opt and opt.get("impl_hash") == imp and not ret:
        st[OPTIMIZE] = DONE
    elif meta.get("mutate") and st[IMPL] == DONE and st[REVIEW] == DONE and not fixes:
        if ret:
            if opt:
                st[OPTIMIZE] = REDO
            why[OPTIMIZE] = f"再試行 {len(ret)} 件あり"
        else:
            st[OPTIMIZE] = SKIP

    return {"slice": slice_id, "stages": st, "why": why, "sh": sh, "input_hash": ih, "impl_hash": imp,
            "summary": summ, "mutation": rec, "gate": gate, "review": rv, "optimize": opt,
            "retries": ret, "fixes": fixes, "lint": lint}
