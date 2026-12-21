"""変異の合格の決め方: 殺すか、理由を書く（legacy_mutate.py、stages.py、items.py、finish.py が使う）。

3 変異（legacy の変異）の生き残りを1件ずつ見る。どの生き残りも、シナリオを足して殺すか、
data/contracts/slices/<slice>/allowed-mutants.json に理由付きで載っていれば合格。割合は表示だけにする。
どのシナリオも通らない行の変異体（uncovered）も同じ扱い（legacy のコードは消せないので、契約の外なら理由を書く）。
許可が変異体の総数の max_allowed_ratio（data/contracts/workflow.json の mutation_gate、既定0.15）を超えたら、
合否は変えずに人間に知らせる。

許可リストの形（AI が `scripts/migrate.sh allow` で書く）:
    { "<key>": {"file", "method", "mutator", "minus", "plus", "reason", "why", "tried", "probe_tried", "at"} }
    key は「ファイル、メソッド、変異の種類、元の行、変えた行」のハッシュ。行番号は使わない。
    reason は REASONS のどれか。why と tried（殺すために試したシナリオか、試せなかったわけ）は空にしない。
    probe_tried は boundary_probe.py が境界の入力を試して殺せなかった変異体か。
    tried のない許可は finish が通さない（前からある許可はそのまま）。

割合と履歴（z-status、legacy_mutate.py report と history が出す）:
    殺した割合 = 殺した ÷ 変異体（主）。説明済み = （殺した＋許可）÷ 変異体。
    recheck は許可済みの生き残りを流さないので、新しいシナリオで殺せるようになっていても許可のまま数える。
    前に殺した変異体は殺したままと見なす（全体を流し直すのは legacy の範囲か変異の作り方が変わったときだけ）。
    legacy_mutate.py が full と recheck（probe のあとの recheck も）の結果を保存するたびに、
    $GIT_COMMON_DIR/ai-workflow/stages/<slice>/mutation-history.jsonl に1行足す（append_history）。
"""

import hashlib
import json
import re
from datetime import datetime

from ea import ROOT, SLICES_DIR, load_json, shared_state_dir

WORKFLOW = ROOT / "data" / "contracts" / "workflow.json"
ALLOW_FILE = "allowed-mutants.json"
REASONS = {
    "equivalent": "等価: どの入力でも応答と DB が変わらない（死んだコードを含む）",
    "unobservable": "外から見えない: 振る舞いは変わるが、HTTP の応答と DB に出ない（ログ、外部 API、メール、画面だけの処理）。DB にだけ出て契約のどの入口からも読めない変更も含み、そのときは理由を「DB にだけ出る: <表と列>」で始め、target の PHPUnit で DB の値を確かめる。一覧の limit のデフォルトの件数（POL-005）も含み、そのときは理由を「件数の既定:」で始め、target の PHPUnit で件数を確かめる",
    "time": "時刻でしか分けられない: 採取の時刻は1点なのでシナリオでは殺せない。slice.json の time_logic に書き、target の PHPUnit で境界を確かめる",
}
DEFAULT_MAX_ALLOWED_RATIO = 0.15


def max_allowed_ratio() -> float:
    pol = (load_json(WORKFLOW, {}) or {}).get("mutation_gate") or {}
    return float(pol.get("max_allowed_ratio", DEFAULT_MAX_ALLOWED_RATIO))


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


def judge(slice_id: str, rec: dict) -> dict:
    """legacy の変異の結果 rec に合否を付ける。"""
    allowed, bad = load_allowed(slice_id)
    surv = rec.get("survivors", [])
    unexplained = [s for s in surv if s.get("key") not in allowed]
    total = rec.get("total") or 0
    n_allowed = len(surv) - len(unexplained)
    ratio = round(n_allowed / total, 3) if total else 0.0
    cap = max_allowed_ratio()
    live = {s.get("key") for s in surv}
    return {"ok": not unexplained, "allowed": n_allowed, "unexplained": len(unexplained),
            "unexplained_survivors": unexplained, "allowed_ratio": ratio, "max_allowed_ratio": cap,
            "allowed_too_many": bool(total) and ratio > cap,
            "allow_stale": sorted(k for k in allowed if k not in live), "allow_invalid": bad}


def add_allowed(slice_id: str, survivors: list, reason: str, why: str, today: str, tried: str = "", probed=()):
    """許可リストに載せる。tried（殺すために試したこと）は必須。probed はスクリプト（boundary_probe）が
    境界の入力を試して殺せなかった変異体の key（記録に残す）。"""
    if reason not in REASONS:
        raise SystemExit(f"ERROR: reason は {', '.join(REASONS)} のどれか")
    if not why.strip():
        raise SystemExit("ERROR: why（理由）を書く")
    if not tried.strip():
        raise SystemExit("ERROR: tried（殺すために試したシナリオか、試せなかったわけ）を書く")
    path = SLICES_DIR / slice_id / ALLOW_FILE
    data = load_json(path, {}) or {}
    for s in survivors:
        data[s["key"]] = {k: s.get(k, "") for k in ("file", "method", "mutator", "minus", "plus")}
        data[s["key"]].update({"reason": reason, "why": why.strip(), "tried": tried.strip(),
                               "probe_tried": s["key"] in set(probed), "at": today})
    path.write_text(json.dumps(dict(sorted(data.items())), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return path


def missing_tried(slice_id: str, before: dict) -> list:
    """before（前のコミットの許可リスト）になかった許可のうち、tried（試したこと）が空のものの key。"""
    data = load_json(SLICES_DIR / slice_id / ALLOW_FILE, {}) or {}
    return sorted(k for k, e in data.items()
                  if k not in before and not (isinstance(e, dict) and str(e.get("tried", "")).strip()))


# ---- 割合と履歴 ----------------------------------------------------------------------------------

HISTORY_FILE = "mutation-history.jsonl"
KINDS = {"full": "全体", "recheck": "recheck", "recheck-probe": "probe後のrecheck", "record": "既存の記録"}


def pct(x: float) -> str:
    """0.823 → "82.3%"（100% と 0% は小数を付けない）。"""
    v = round(x * 100, 1)
    return f"{v:.0f}%" if v in (0, 100) else f"{v:.1f}%"


def rates(slice_id: str, rec: dict, gate=None) -> dict:
    """変異の結果 rec の数と割合。killed_ratio（殺した ÷ 変異体）が主、explained_ratio（殺した＋許可）が副。"""
    g = gate or judge(slice_id, rec)
    total, killed = rec.get("total") or 0, rec.get("killed") or 0
    surv = rec.get("survivors") or []
    return {"total": total, "killed": killed, "survivors": len(surv), "allowed": g["allowed"], "unexplained": g["unexplained"],
            "uncovered": sum(1 for s in surv if s.get("kind") == "uncovered"),
            "killed_ratio": round(killed / total, 4) if total else 0.0,
            "explained_ratio": round((killed + g["allowed"]) / total, 4) if total else 0.0}


def history_path(slice_id: str):
    return shared_state_dir() / "stages" / slice_id / HISTORY_FILE


def append_history(slice_id: str, rec: dict, kind: str, ts=None, **extra):
    """履歴に1行足す（日時、種類、数、割合）。kind は KINDS のどれか。"""
    r = rates(slice_id, rec)
    row = {"at": datetime.fromtimestamp(ts or datetime.now().timestamp()).astimezone().isoformat(timespec="seconds"),
           "kind": kind, **r, "scenarios_hash": rec.get("scenarios_hash"), "legacy_hash": rec.get("legacy_hash"), **extra}
    path = history_path(slice_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def seed_history(slice_id: str, rec: dict):
    """履歴がまだなく、前からの記録があるとき、その記録を「既存の記録」として1行目に入れる（recheck の前に呼ぶ）。
    許可の数はいまの許可リストで数えるので、記録したときと違うことがある。"""
    if rec and not history_path(slice_id).exists():
        append_history(slice_id, rec, "record", ts=max(rec.get("at") or 0, rec.get("rechecked_at") or 0) or None)


def load_history(slice_id: str, rec=None) -> list:
    """履歴の行（古い順）。履歴がなく記録だけあれば、記録から作った1行（保存はしない）。"""
    path = history_path(slice_id)
    if path.exists():
        return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    if rec:
        ts = max(rec.get("at") or 0, rec.get("rechecked_at") or 0) or None
        at = datetime.fromtimestamp(ts).astimezone().isoformat(timespec="seconds") if ts else "?"
        return [{"at": at, "kind": "record", **rates(slice_id, rec)}]
    return []
