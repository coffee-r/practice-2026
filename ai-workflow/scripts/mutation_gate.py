"""変異の合格の決め方（verify_slice.py と migrate.py が使う）。

2つの決め方がある。どちらを使うかは contracts/policies.json の "mutation_gate"（保護ファイル。人間が決める）。
環境変数 EA_MUTATION_GATE=msi|allowlist で一時的に上書きできる（試すとき用。ループには渡さない）。

- msi（"mutation_gate" がないときの既定。これまでの決め方）
    full: MSI と CoveredMSI がどちらも EA_MIN_MSI（既定85）% 以上。
    diff: 変えた行の変異体の MSI と CoveredMSI がどちらも同じ値以上。
- allowlist（殺すか、理由を書く）
    生き残りを1件ずつ見る。どの生き残りも、殺すか、contracts/slices/<slice>/allowed-mutants.json に
    理由付きで載っていれば合格。割合は表示だけにする。
    full: 説明のない生き残りが0件。diff: 変えた行の生き残りのうち説明のないものが0件。
    覆われていない（uncovered）変異体は許可できない。テストで通すか、コードを消す。
    許可が変異体の総数の max_allowed_ratio（既定0.15）を超えたら、合否は変えずに status で人間に知らせる。

許可リストの形（AI が `scripts/migrate.sh allow` で書く。手で書いてもよい）:
    { "<key>": {"file", "method", "mutator", "minus", "plus", "reason", "why", "at"} }
    key は「ファイル、メソッド、変異の種類、元の行、変えた行」のハッシュ。行番号や Infection の ID（行の位置で
    変わる）は使わない。コードを書き換えると key が変わり、許可は外れる（書き換えたら判断し直す）。
    reason は REASONS のどれか。why は空にしない。
"""

import hashlib
import json
import os
import re
from pathlib import Path

from ea import ROOT, SLICES_DIR, load_json

POLICIES = ROOT / "contracts" / "policies.json"
ALLOW_FILE = "allowed-mutants.json"
REASONS = {
    "equivalent": "等価: どの入力でもプログラムの振る舞いが変わらない（例: すでに int の値への (int)）",
    "unobservable": "外から見えない: 振る舞いは変わるが、HTTP の応答、DB、外部への呼び出しに出ない（例: 性能だけの差）",
}
DEFAULT_MAX_ALLOWED_RATIO = 0.15


def gate_config():
    """{"mode": "msi"|"allowlist", "min_msi": float, "max_allowed_ratio": float, "source": str}"""
    pol = (load_json(POLICIES, {}) or {}).get("mutation_gate") or {}
    mode = pol.get("mode", "msi")
    source = "contracts/policies.json" if pol else "既定"
    env = os.environ.get("EA_MUTATION_GATE")
    if env:
        mode, source = env, "EA_MUTATION_GATE"
    if mode not in ("msi", "allowlist"):
        raise SystemExit(f"ERROR: 変異の合格の決め方が不明: {mode!r}（msi か allowlist）")
    return {"mode": mode, "min_msi": float(os.environ.get("EA_MIN_MSI", "85")),
            "max_allowed_ratio": float(pol.get("max_allowed_ratio", DEFAULT_MAX_ALLOWED_RATIO)), "source": source}


_FUNC = re.compile(r"\bfunction\s+&?\s*([A-Za-z_]\w*)\s*\(")


def enclosing_method(path: Path, line: int) -> str:
    """line（1始まり）を含むメソッドの名前。line より前で最後に宣言された名前付きの function を返す。見つからなければ ""。"""
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return ""
    for i in range(min(line, len(lines)) - 1, -1, -1):
        m = _FUNC.search(lines[i])
        if m:
            return m.group(1)
    return ""


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def mutant_key(file: str, method: str, mutator: str, minus: str, plus: str) -> str:
    raw = "\0".join([file, method, mutator, _norm(minus), _norm(plus)])
    return hashlib.sha1(raw.encode()).hexdigest()[:12]


def load_allowed(slice_id: str):
    """許可リスト {key: entry}。形の合わない項目（reason が REASONS にない、why が空）は数えない。"""
    data = load_json(SLICES_DIR / slice_id / ALLOW_FILE, {}) or {}
    good, bad = {}, []
    for k, e in data.items():
        if isinstance(e, dict) and e.get("reason") in REASONS and str(e.get("why", "")).strip():
            good[k] = e
        else:
            bad.append(k)
    return good, bad


def judge(slice_id: str, mu: dict, cfg: dict) -> dict:
    """変異の結果 mu（verify_slice.mutation の戻り値）に合否を付け直す。msi のときは mu["ok"] をそのまま使う。
    allowlist のときは生き残りを許可リストと突き合わせ、ok と内訳を足す。"""
    mu["gate"] = cfg["mode"]
    if cfg["mode"] != "allowlist" or "skipped" in mu and not mu.get("survivors") and "msi" not in mu:
        return mu
    allowed, bad = load_allowed(slice_id)
    surv = mu.get("survivors", [])
    for s in surv + mu.get("diff_survivors", []):
        if not s.get("key"):  # この仕組みより前のキャッシュから来た生き残り
            s["method"] = enclosing_method(ROOT / "target" / s["file"], s["line"])
            s["key"] = mutant_key(s["file"], s["method"], s["mutator"], s["minus"], s["plus"])

    def explained(s):
        return s["kind"] == "escaped" and s.get("key") in allowed

    base = [s for s in surv if not s.get("from_diff")]
    unexplained = [s for s in surv if not explained(s)]
    live = {s.get("key") for s in surv}
    mu["allowed"] = sum(1 for s in base if explained(s))
    mu["unexplained"] = len(unexplained)
    mu["unexplained_survivors"] = unexplained
    mu["allow_stale"] = sorted(k for k in allowed if k not in live) if mu.get("mode") == "full" else []
    mu["allow_invalid"] = bad
    total = mu.get("total") or 0
    mu["allowed_ratio"] = round(mu["allowed"] / total, 3) if total else 0.0
    mu["allowed_too_many"] = bool(total) and mu["allowed_ratio"] > cfg["max_allowed_ratio"]
    if "initial_tests_failed" in mu or ("msi" not in mu and "diff_total" not in mu and "rechecked" not in mu):
        return mu  # Infection が結果を出さなかった。合否はそのまま（失敗）
    if mu.get("mode") == "full":
        mu["ok"] = bool(total) and not unexplained
    else:
        # diff: 変えた行から出た生き残りだけを見る（スライス全体の生き残りは夜間の full と next が拾う）
        mu["ok"] = not [s for s in mu.get("diff_survivors", []) if not explained(s)]
        mu["diff_unexplained"] = sum(1 for s in mu.get("diff_survivors", []) if not explained(s))
    return mu


def add_allowed(slice_id: str, survivor: dict, reason: str, why: str, today: str):
    if reason not in REASONS:
        raise SystemExit(f"ERROR: reason は {', '.join(REASONS)} のどれか")
    if not why.strip():
        raise SystemExit("ERROR: why（理由）を書く")
    if survivor["kind"] != "escaped":
        raise SystemExit("ERROR: 覆われていない（uncovered）変異体は許可できない。テストで通すか、コードを消す")
    path = SLICES_DIR / slice_id / ALLOW_FILE
    data = load_json(path, {}) or {}
    data[survivor["key"]] = {k: survivor.get(k, "") for k in ("file", "method", "mutator", "minus", "plus")}
    data[survivor["key"]].update({"reason": reason, "why": why.strip(), "at": today})
    path.write_text(json.dumps(dict(sorted(data.items())), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path
