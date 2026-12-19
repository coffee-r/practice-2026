#!/usr/bin/env python3
"""機械のレビュー（6 レビューの前段）。推論は使わない。数秒。

使い方: scripts/migrate.sh lint <slice>|_shared|--all
  対象はスライスの slice.json の mutate のファイル。_shared は、どのスライスの mutate にもない app/ のファイル
  （User などのモデル）も見る。結果は $GIT_COMMON_DIR/ai-workflow/stages/<slice>/lint.json
  （実装のハッシュに結び付く。scripts/stages.py）。AI のレビューはこれを読み、残りを DEV_GUIDELINE に照らして読む。
  見つけても失敗にはしない（終了コードは 0。直すかどうかはレビューが決める）。

拾うもの:
  phpstan   PHPStan + Larastan の level 6（target/phpstan.neon）。型注釈の抜け、未定義のメソッドなど
  mass-assign   request->all()（DEV_GUIDELINE「一括代入 request->all() は禁止」）
  raw-sql       変数を埋め込んだ生 SQL（DB::raw、whereRaw など。DEV_GUIDELINE「バインドなし生SQL禁止」）
  hidden        パスワード系のカラムを持つのに hidden がないモデル（DEV_GUIDELINE「パスワード系カラムは hidden」）
  location      Laravel の標準の置き場所でも例外の置き場所（UseCases、Enums、ApiClients）でもないファイル
  swallow       空の catch（DEV_GUIDELINE「Exception を握りつぶさないこと」）
拾わないもの（AI のレビューが読む）: IDOR、N+1、型の使い方の良し悪し、例外の扱いの良し悪し。
"""

import json
import re
import subprocess
import sys
import time

from ea import ROOT, SHARED, all_slices, load_slice
from stages import impl_hash, stage_dir
from ea import write_json

RULES = {
    "mass-assign": "DEV_GUIDELINE セキュリティ: 一括代入 request->all() は禁止",
    "raw-sql": "DEV_GUIDELINE セキュリティ: バインドなし生SQL禁止",
    "hidden": "DEV_GUIDELINE セキュリティ: パスワード系カラムは hidden を付与する",
    "location": "DEV_GUIDELINE ディレクトリ構成: Laravel の標準構成、例外は UseCases、UseCases/Shared、Enums、ApiClients",
    "swallow": "DEV_GUIDELINE コーディング: Exception を握りつぶさないこと",
    "phpstan": "PHPStan + Larastan level 6（型注釈など）",
}

MASS = re.compile(r"(\$request->all\(\)|request\(\)->all\(\)|Request::all\(\))")
RAW = re.compile(r"(DB::(?:raw|select|selectOne|statement|unprepared|insert|update|delete)|->(?:whereRaw|orWhereRaw|selectRaw|orderByRaw|havingRaw|groupByRaw|fromRaw))\s*\(\s*([^,;]*)")
SECRET = re.compile(r"['\"]((?:[a-z0-9]+_)*(?:password|passwd|secret|token|salt|api_key)(?:_[a-z0-9]+)*)['\"]")
HIDDEN = re.compile(r"(?:\$hidden\s*=\s*\[|#\[Hidden\(\[)([^\]]*)\]", re.S)
SWALLOW = re.compile(r"catch\s*\([^)]*\)\s*\{\s*\}")
# Laravel の標準の置き場所と、DEV_GUIDELINE の例外
PLACES = ("app/Http/", "app/Models/", "app/Providers/", "app/Exceptions/", "app/Console/", "app/Rules/", "app/Policies/",
          "app/Observers/", "app/Events/", "app/Listeners/", "app/Jobs/", "app/Mail/", "app/Notifications/", "app/Casts/",
          "app/View/", "app/UseCases/", "app/Enums/", "app/ApiClients/")


def line_of(text: str, pos: int) -> int:
    return text.count("\n", 0, pos) + 1


def grep_file(rel: str) -> list:
    p = ROOT / "target" / rel
    if not p.exists():
        return []
    text = p.read_text(encoding="utf-8", errors="replace")
    out = []

    def add(rule, pos, msg):
        out.append({"tool": "grep", "rule": rule, "file": rel, "line": line_of(text, pos), "message": msg})

    for m in MASS.finditer(text):
        add("mass-assign", m.start(), f"{m.group(1)} を使っている。validated() か only() で項目を絞る")
    for m in RAW.finditer(text):
        arg = m.group(2).strip()
        literal = re.fullmatch(r"'[^']*'\)?", arg) or (re.fullmatch(r'"[^"$]*"\)?', arg))
        if "$" in arg and not literal:
            add("raw-sql", m.start(), f"{m.group(1)} の SQL に変数が入っている（{arg[:60]}）。バインド（? と配列）にする")
    if rel.startswith("app/Models/"):
        cols = sorted(set(SECRET.findall(text)))
        hm = HIDDEN.search(text)
        hidden = set(re.findall(r"['\"]([^'\"]+)['\"]", hm.group(1))) if hm else set()
        miss = [c for c in cols if c not in hidden]
        if miss:
            add("hidden", hm.start() if hm else 0, f"パスワード系のカラム {', '.join(miss)} が hidden にない")
    if rel.startswith("app/") and not rel.startswith(PLACES):
        add("location", 0, f"{rel.rsplit('/', 1)[0]}/ は標準の置き場所でも例外の置き場所でもない（業務ロジックは app/UseCases、共用は app/UseCases/Shared）")
    for m in SWALLOW.finditer(text):
        add("swallow", m.start(), "空の catch で例外を握りつぶしている")
    return out


def phpstan(files: list) -> tuple:
    """PHPStan を target のコンテナで流す。戻り値 (findings, エラーの文 or None)。"""
    if not files:
        return [], None
    cmd = ["docker", "compose", "exec", "-T", "target-app", "sh", "-c",
           "vendor/bin/phpstan analyse --no-progress --error-format=json --memory-limit=1G " + " ".join(files) + " 2>/dev/null"]
    r = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
    try:
        data = json.loads(r.stdout[r.stdout.index("{"):])
    except ValueError:
        return [], f"PHPStan が結果を出さなかった（rc={r.returncode}）: {(r.stderr or r.stdout).strip()[-200:]}"
    out = []
    for path, v in data.get("files", {}).items():
        rel = path.replace("/var/www/html/", "")
        for m in v.get("messages", []):
            out.append({"tool": "phpstan", "rule": m.get("identifier") or "phpstan", "file": rel, "line": m.get("line"),
                        "message": m.get("message", "")})
    for e in data.get("errors", []):
        out.append({"tool": "phpstan", "rule": "phpstan.error", "file": "", "line": None, "message": str(e)[:300]})
    return out, None


def orphans() -> list:
    """どのスライスの mutate にもない app/ のファイル（持ち主がいないので _shared の lint で見る）。"""
    owned = set()
    for s in all_slices() + [SHARED]:
        owned |= set(load_slice(s)[0].get("mutate", []))
    base = ROOT / "target"
    return sorted(str(p.relative_to(base)) for p in (base / "app").rglob("*.php") if str(p.relative_to(base)) not in owned)


def lint(slice_id: str, quiet=False) -> dict:
    meta = load_slice(slice_id)[0]
    files = [f for f in meta.get("mutate", []) if (ROOT / "target" / f).exists()]
    if slice_id == SHARED:
        files += orphans()
    imp = impl_hash(slice_id, meta)
    found, err = phpstan(files)
    for f in files:
        found += grep_file(f)
    rec = {"impl_hash": imp, "at": time.time(), "files": files, "rules": RULES, "findings": found}
    if err:
        rec["error"] = err
    else:
        write_json(stage_dir(slice_id) / "lint.json", rec)  # 失敗した結果は残さない（次にまた流す）
    if not quiet:
        by = {}
        for x in found:
            by[x["rule"] if x["tool"] == "grep" else "phpstan"] = by.get(x["rule"] if x["tool"] == "grep" else "phpstan", 0) + 1
        print(f"LINT: {slice_id} 指摘 {len(found)} 件" + (f"（{', '.join(f'{k} {v}' for k, v in sorted(by.items()))}）" if by else "")
              + (f" ERROR: {err}" if err else ""))
        for x in found[:15]:
            print(f"  {x['rule']}: {x['file']}:{x['line']} {x['message'][:140]}")
        if len(found) > 15:
            print(f"  …ほか {len(found) - 15} 件（{(stage_dir(slice_id) / 'lint.json')}）")
    return rec


def main():
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    targets = all_slices() + [SHARED] if args[0] == "--all" else args
    err = False
    for s in targets:
        err |= "error" in lint(s)
    sys.exit(1 if err else 0)


if __name__ == "__main__":
    main()
