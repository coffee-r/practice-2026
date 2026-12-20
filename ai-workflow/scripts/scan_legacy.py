#!/usr/bin/env python3
"""現行（Easy!Appointments, CodeIgniter 3）のコードの地図。

2段になっている:
- ファイル単位（はじめからあるもの）: コントローラーが読み込むモデル、ライブラリ、ヘルパーと被参照数。正規表現。
- 関数単位: クラスのメソッドとヘルパーの関数ごとに、ファイル、開始行、終了行、呼び出し先。構文解析は
  scripts/legacy_index.php（nikic/php-parser）で、ここでは呼び出し先がどの関数に当たるかを解決する。

結果は var/inventory/legacy-map.json。スライスの移植に要る範囲は slice_ranges() で、
`scripts/migrate.sh where <slice>|<名前>` と `next` の「現行」の行がこれを使う。
legacy は変わらないので、地図は一度作れば使い回す（legacy-map.json がなければ作る）。
"""

from collections import Counter, defaultdict, deque
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

ROOT = Path(__file__).resolve().parent.parent
APP = ROOT / "legacy" / "application"
VERSION = 2


def main_dir() -> Path:
    """主ツリーのプロジェクトのディレクトリ。地図は主ツリーの var/ に1つだけ置き、worker の作業ツリーと共有する
    （worker の legacy/ は主ツリーへのリンクなので、中身は同じ）。"""
    try:
        common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=ROOT, capture_output=True, text=True,
                                check=True).stdout.strip()
        prefix = subprocess.run(["git", "rev-parse", "--show-prefix"], cwd=ROOT, capture_output=True, text=True,
                                check=True).stdout.strip()
        return ((ROOT / common).resolve().parent / prefix).resolve()
    except (OSError, subprocess.CalledProcessError):
        return ROOT


OUT = main_dir() / "var" / "inventory" / "legacy-map.json"

# CI のオブジェクト（$this->db など）と、EA がそれを上書きしたクラス。上書きにないメソッドは CodeIgniter 本体。
FRAMEWORK_PROPS = {
    "db": "EA_DB_query_builder", "load": "EA_Loader", "input": "EA_Input", "output": "EA_Output",
    "session": "EA_Session", "config": "EA_Config", "lang": "EA_Lang", "security": "EA_Security",
    "uri": "EA_URI", "router": "EA_Router", "email": "EA_Email", "encryption": "EA_Encryption",
    "encrypt": "EA_Encrypt", "upload": "EA_Upload", "benchmark": "EA_Benchmark", "calendar": "EA_Calendar",
    "cache": "EA_Cache", "hooks": "EA_Hooks", "log": "EA_Log", "profiler": "EA_Profiler",
    "dbforge": "EA_DB_forge", "dbutil": "EA_DB_utility", "migration": "EA_Migration",
}
SHARED_DIRS = ("core/", "hooks/")  # 全部のリクエストに効く共通の部分
# CodeIgniter 本体がリクエストのたびにコントローラーより先に呼ぶ、EA の上書き（CSRF の検査など）
FRAMEWORK_IMPLICIT = ["EA_Security::csrf_verify", "EA_Security::csrf_set_cookie"]
# CodeIgniter 本体の関数のうち、application/ のビューを描くもの（本体はたどらないので、ここで足す）
FRAMEWORK_VIEWS = {
    "show_error": "errors/html/error_general",   # abort() もこれ。HTML のエラーページ
    "show_404": "errors/html/error_404",
}


# ---- ファイル単位（はじめからあるもの） -------------------------------------------------------

def scan_files():
    controllers = []
    models_fan_in = Counter()
    libs_fan_in = Counter()
    helpers_fan_in = Counter()
    base_classes = Counter()
    model_tables = defaultdict(list)

    for path in sorted((APP / "controllers").rglob("*.php")):
        rel = str(path.relative_to(APP))
        text = path.read_text(encoding="utf-8", errors="ignore")
        class_match = re.search(r"class\s+(\w+)\s+extends\s+(\w+)", text)
        cls = class_match.group(1) if class_match else path.stem
        parent = class_match.group(2) if class_match else "unknown"
        base_classes[parent] += 1
        models = sorted(set(re.findall(r"\$this->load->model\(['\"]([^'\"]+)['\"]", text) +
                            re.findall(r"\$this->api->model\(['\"]([^'\"]+)['\"]", text)))
        libs = sorted(set(re.findall(r"\$this->load->library\(['\"]([^'\"]+)['\"]", text)))
        helpers = sorted(set(re.findall(r"\$this->load->helper\(['\"]([^'\"]+)['\"]", text)))
        for m in models:
            models_fan_in[m.split("/")[-1]] += 1
        for lib in libs:
            libs_fan_in[lib.split("/")[-1]] += 1
        for h in helpers:
            helpers_fan_in[h.split("/")[-1]] += 1
        controllers.append({"file": rel, "class": cls, "extends": parent,
                            "is_api_v1": rel.startswith("controllers/api/v1/"),
                            "models": models, "libraries": libs, "helpers": helpers})

    model_dir = APP / "models"
    for path in sorted(model_dir.glob("*.php")):
        text = path.read_text(encoding="utf-8", errors="ignore")
        model_tables[path.stem.lower()] = sorted(set(re.findall(
            r"->(?:from|get_where|insert|update|delete)\(['\"]([a-z_]+)['\"]", text)))

    def tier(count: int) -> str:
        if count >= 5:
            return "Tier-1: Day-0 Shared Kernel"
        if count >= 2:
            return "Tier-2: Rule-of-2 Promote Later"
        return "Tier-3: Slice-Local"

    combined = [{"kind": kind, "name": name, "fan_in": count, "tier": tier(count)}
                for kind, counter in [("library", libs_fan_in), ("model", models_fan_in), ("helper", helpers_fan_in)]
                for name, count in counter.items()]
    combined.sort(key=lambda x: (-x["fan_in"], x["kind"], x["name"]))
    return {
        "summary": {
            "controllers_total": len(controllers),
            "api_v1_controllers": sum(1 for c in controllers if c["is_api_v1"]),
            "models_total": len(list(model_dir.glob("*.php"))),
            "libraries_total": len(list((APP / "libraries").glob("*.php"))),
            "base_classes": dict(base_classes),
        },
        "dependencies_by_fan_in": combined,
        "model_tables": dict(model_tables),
        "controllers": controllers,
    }


# ---- 関数単位 ------------------------------------------------------------------------------

def php_index() -> dict:
    """scripts/legacy_index.php を流して、関数とメソッドの一覧（呼び出しは未解決）を得る。
    ホストの PHP で target の vendor を読み込めればホストで、なければ target-app のコンテナで流す。"""
    vendor = Path(os.environ.get("EA_VENDOR_DIR") or ROOT / "target" / "vendor")
    php = os.environ.get("EA_PHP") or shutil.which("php")
    # 版の数字ではなく、target の vendor を実際に読み込めるか（composer の platform_check を通るか）で決める
    host_ok = php and (vendor / "autoload.php").exists() and subprocess.run(
        [php, "-r", "require $argv[1];", str(vendor / "autoload.php")], capture_output=True).returncode == 0
    if host_ok:
        cmd = [php, str(ROOT / "scripts" / "legacy_index.php"), str(vendor / "autoload.php"), str(APP)]
        cwd = ROOT
    else:
        cmd = ["docker", "compose", "run", "--rm", "--no-deps", "-T",
               "-v", f"{APP.parent.resolve()}:/ea-legacy:ro", "-v", f"{ROOT / 'scripts'}:/ea-scripts:ro",
               "target-app", "php", "/ea-scripts/legacy_index.php", "/var/www/html/vendor/autoload.php",
               "/ea-legacy/application"]
        cwd = ROOT
    r = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"legacy_index.php が失敗した（{' '.join(cmd[:3])}…）: {r.stderr.strip()[-500:]}")
    return json.loads(r.stdout)


def hooks() -> list:
    """config/hooks.php の関数のフック（全部のリクエストで動く）。"""
    f = APP / "config" / "hooks.php"
    if not f.exists():
        return []
    text = f.read_text(encoding="utf-8", errors="ignore")
    return [{"point": point, "function": fn}
            for point, body in re.findall(r"\$hook\['(\w+)'\]\[\]\s*=\s*\[(.*?)\];", text, re.S)
            for fn in re.findall(r"'function'\s*=>\s*'(\w+)'", body)]


def resolve(idx: dict) -> dict:
    """呼び出しを関数の ID（Class::method、関数名、view:<名前>）に解決する。"""
    syms = {s["id"]: s for s in idx["symbols"]}
    classes = {c["name"]: c for c in idx["classes"]}
    by_lower = {name.lower(): name for name in classes}
    funcs = {s["name"].lower(): s["id"] for s in idx["symbols"] if s["kind"] == "function"}
    methods_by_name = defaultdict(list)
    for s in idx["symbols"]:
        if s["kind"] == "method":
            methods_by_name[s["name"].lower()].append(s["id"])

    def find_method(cls, m):
        """cls から親へたどって m を探す。(ID, None) か、本体にしかなければ (None, "CI_Model::m")。"""
        seen = set()
        while cls and cls not in seen:
            seen.add(cls)
            sid = f"{cls}::{m}"
            # PHP のメソッド名は大文字小文字を区別しない
            hit = sid if sid in syms else next((k for k in syms if k.lower() == sid.lower()), None)
            if hit:
                return hit, None
            if cls not in classes:
                return None, f"{cls}::{m}"
            cls = classes[cls].get("extends")
        return None, f"?::{m}"

    for s in idx["symbols"]:
        edges, framework, unresolved, tables, views, loads = [], Counter(), [], set(), [], []
        cls = s.get("class")

        def edge(target, line, how):
            edges.append({"to": target, "line": line, "how": how})

        def guess(m, line, what, builtin=False):
            """受け手が分からない呼び出し。その名前のメソッドがアプリに1つだけで、PHP の組み込みのクラスに
            同じ名前がなければ推定で辿り、印を残す。アプリにその名前がなければ外のライブラリとみなす。"""
            cands = methods_by_name.get(m.lower(), [])
            if not cands:
                framework.update([what.split("（")[0]])
                return
            if len(cands) == 1 and not builtin:
                edge(cands[0], line, "guess")
                unresolved.append({"line": line, "what": f"{what}。{cands[0]} と推定して範囲に入れた）", "guessed": True})
            elif builtin:
                # DateTime::add のように組み込みのクラスにも同じ名前がある。たいていは組み込みなので数えずに残す
                unresolved.append({"line": line, "what": f"{what}。PHP の組み込みにも同じ名前がある。アプリの候補 {len(cands)} 件）",
                                   "builtin": True})
            else:
                unresolved.append({"line": line, "what": f"{what}。候補 {len(cands)} 件"
                                                        f"{': ' + ', '.join(cands[:3]) if 0 < len(cands) <= 3 else ''}）"})

        for c in s["calls"]:
            t, line = c["t"], c["line"]
            if t == "this":
                hit, ext = find_method(cls, c["m"]) if cls else (None, f"?::{c['m']}")
                edge(hit, line, "this") if hit else framework.update([ext])
            elif t == "parent":
                parent = classes.get(cls, {}).get("extends") if cls else None
                hit, ext = find_method(parent, c["m"]) if parent else (None, f"?::{c['m']}")
                edge(hit, line, "parent") if hit else framework.update([ext])
            elif t == "static" or t == "new":
                name = by_lower.get(c["c"].lower())
                m = c.get("m", "__construct")
                if name:
                    hit, ext = find_method(name, m)
                    if hit:
                        edge(hit, line, t)
                    elif t == "static":
                        framework.update([ext])
                else:
                    framework.update([f"{c['c']}::{m}"])
            elif t == "prop":
                p = c["p"].lower()
                if "table" in c:
                    tables.add(c["table"])
                if p in FRAMEWORK_PROPS:
                    hit, ext = find_method(FRAMEWORK_PROPS[p], c["m"]) if FRAMEWORK_PROPS[p] in classes else (None, None)
                    edge(hit, line, "framework") if hit else framework.update([f"${p}->{c['m']}"])
                elif p in by_lower:
                    hit, ext = find_method(by_lower[p], c["m"])
                    edge(hit, line, "prop") if hit else framework.update([ext])
                else:
                    guess(c["m"], line, f"$this->{c['p']}->{c['m']}()（{c['p']} が何か分からない", c.get("builtin"))
            elif t == "load":
                arg = c.get("arg")
                if arg is None:
                    unresolved.append({"line": line, "what": f"load->{c['what']}() の名前が変数"})
                    continue
                loads.append(f"{c['what']}:{arg}")
                base = arg.split("/")[-1]
                if c["what"] in ("model", "library"):
                    name = by_lower.get(base.lower())
                    if name:
                        hit, _ = find_method(name, "__construct")
                        if hit:
                            edge(hit, line, "load")  # 読み込むとコンストラクターが動く
                elif c["what"] == "view":
                    views.append(arg)
                    edge(f"view:{arg}", line, "view")
                    if "EA_Loader::view" in syms:
                        edge("EA_Loader::view", line, "framework")
            elif t == "func":
                fid = funcs.get(c["f"].lower())
                edge(fid, line, "func") if fid else framework.update([f"{c['f']}()"])
                if not fid and c["f"].lower() in FRAMEWORK_VIEWS:
                    edge(f"view:{FRAMEWORK_VIEWS[c['f'].lower()]}", line, "view")
            elif t == "unknown":
                # 受け手の型が分からない。アプリにその名前のメソッドがあるときだけ、取りこぼしの候補として残す
                if methods_by_name.get(c["m"].lower()):
                    guess(c["m"], line, f"->{c['m']}()（受け手が変数", c.get("builtin"))
            elif t == "dynamic":
                unresolved.append({"line": line, "what": c["what"]})
        # 同じ呼び先は1つにまとめる（最初の行を残す）
        uniq = {}
        for e in edges:
            uniq.setdefault(e["to"], e)
        s["edges"] = list(uniq.values())
        s["framework"] = sorted(framework)
        s["unresolved"] = unresolved
        s["tables"] = sorted(tables)
        s["loads"] = sorted(set(loads))
        del s["calls"]
    return {"version": VERSION, "files": idx["files"], "classes": idx["classes"], "symbols": idx["symbols"],
            "hooks": hooks(), "errors": idx.get("errors", [])}


def scan(quiet=False):
    if not APP.is_dir():
        sys.exit(f"legacy がない（{APP}）。legacy のソースを legacy/ に置く")
    payload = scan_files()
    payload.update(resolve(php_index()))
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")
    if quiet:
        return payload
    s = payload["summary"]
    nf = sum(1 for x in payload["symbols"] if x["kind"] == "function")
    print(f"SCAN_OK: controllers={s['controllers_total']} (api_v1={s['api_v1_controllers']}) models={s['models_total']} "
          f"libraries={s['libraries_total']} 関数={len(payload['symbols'])}（メソッド {len(payload['symbols']) - nf}、ヘルパー {nf}）")
    if payload["errors"]:
        print(f"構文解析できなかったファイル: {len(payload['errors'])}（{payload['errors'][0]}）")
    print("TOP_SHARED_CANDIDATES (fan_in >= 5 => Day-0 Kernel, 2..4 => Rule-of-2):")
    for item in payload["dependencies_by_fan_in"][:16]:
        print(f"  [{item['fan_in']:2d}] {item['kind']:7s} {item['name']:28s} -> {item['tier']}")
    print(f"INVENTORY: {OUT}（スライスの範囲は scripts/migrate.sh where <slice>）")
    return payload


def load_map(build=True):
    """関数単位の地図を読む。なければ作る（legacy は変わらないので一度でよい）。作れなければ None。"""
    try:
        data = json.loads(OUT.read_text(encoding="utf-8"))
        if data.get("version") == VERSION:
            return data
    except (OSError, ValueError):
        pass
    if not build or not APP.is_dir():
        return None
    try:
        return scan(quiet=True)
    except SystemExit as e:
        print(f"注意: 関数単位の地図を作れなかった: {e}", file=sys.stderr)
        return None


# ---- スライスの範囲 ------------------------------------------------------------------------

def entries_for(data, slice_meta) -> list:
    """スライスの入口（コントローラーのアクション）。slice.json の legacy_entries があればそれ、
    なければ legacy_files のコントローラーのうち、endpoints の2つ目の部分と同じ名前の public メソッド
    （/booking/get_available_hours → Booking::get_available_hours）、合うものがなければ public メソッド全部。"""
    syms = {s["id"]: s for s in data["symbols"]}
    if slice_meta.get("legacy_entries"):
        return [e for e in slice_meta["legacy_entries"] if e in syms]
    files = set(slice_meta.get("legacy_files") or [])
    segs = set()
    for ep in slice_meta.get("endpoints") or []:
        parts = [p for p in ep.split("?")[0].split("/") if p]
        if parts and parts[0] != "api" and len(parts) >= 2:
            segs.add(parts[1].lower())
    out = []
    for c in data["classes"]:
        if not c["file"].startswith("controllers/") or Path(c["file"]).name not in files:
            continue
        pub = [s for s in data["symbols"] if s.get("class") == c["name"] and s.get("public")
               and not s["name"].startswith("__")]
        hit = [s for s in pub if s["name"].lower() in segs]
        out += [s["id"] for s in (hit or pub)]
    return out


def closure(data, entries):
    """入口からたどれる関数。{ID: (深さ, 呼び元)}。コントローラーのコンストラクターと、全リクエストのフックも入れる。"""
    syms = {s["id"]: s for s in data["symbols"]}
    classes = {c["name"]: c for c in data["classes"]}
    seen = {}
    q = deque()

    def ctor(cls):
        seen_c = set()
        while cls in classes and cls not in seen_c:
            seen_c.add(cls)
            if f"{cls}::__construct" in syms:
                return f"{cls}::__construct"
            cls = classes[cls].get("extends")
        return None

    for e in entries:
        seen[e] = (0, "入口")
        q.append(e)
        c = ctor(syms[e].get("class")) if e in syms else None
        if c and c not in seen:
            seen[c] = (1, f"{e} のクラスの生成")
            q.append(c)
    if entries:
        for h in data.get("hooks", []):
            if h["function"] in syms and h["function"] not in seen:
                seen[h["function"]] = (1, f"フック {h['point']}")
                q.append(h["function"])
        for f in FRAMEWORK_IMPLICIT:
            if f in syms and f not in seen:
                seen[f] = (1, "CodeIgniter 本体が毎回呼ぶ")
                q.append(f)
    while q:
        cur = q.popleft()
        d = seen[cur][0]
        for e in syms.get(cur, {}).get("edges", []):
            if e["to"] not in seen:
                seen[e["to"]] = (d + 1, cur)
                q.append(e["to"])
    return seen


def merge(ranges, gap=2):
    """[(開始, 終了, 名前)] を、重なりと gap 行以下の隙間でつなぐ。"""
    out = []
    for a, b, name in sorted(ranges):
        if out and a <= out[-1][1] + gap:
            out[-1][1] = max(out[-1][1], b)
            out[-1][2].append(name)
        else:
            out.append([a, b, [name]])
    return out


SHARED_MIN_SLICES = 5  # これ以上のスライスが通る関数は「共通」（target では共通コードの持ち主 _shared にあるはず）


def shared_ids(data, metas) -> set:
    """共通の関数: core/ と hooks/ のもの、または SHARED_MIN_SLICES 以上のスライスからたどれるもの。"""
    count = Counter()
    for meta in metas:
        count.update(closure(data, entries_for(data, meta)).keys())
    syms = {s["id"]: s for s in data["symbols"]}
    return {k for k, n in count.items() if n >= SHARED_MIN_SLICES} | \
           {k for k, s in syms.items() if s["file"].startswith(SHARED_DIRS)}


def all_metas():
    sys.path.insert(0, str(ROOT / "scripts"))
    from ea import all_slices, load_slice  # noqa: E402
    out = []
    for s in all_slices():
        m = load_slice(s)[0]
        m.setdefault("slice", s)
        out.append(m)
    return out


def slice_ranges(data, slice_meta, shared=None):
    """スライスの移植に要る現行の範囲。ファイルごとに、つないだ行の範囲と中の関数。
    shared（共通の関数の ID）を渡すと、共通の関数は shared: true のファイルの範囲に分けて出す。"""
    shared = shared or set()
    syms = {s["id"]: s for s in data["symbols"]}
    classes = {c["name"]: c for c in data["classes"]}
    entries = entries_for(data, slice_meta)
    reach = closure(data, entries)
    per_file = defaultdict(list)  # (ファイル, 共通か) → 範囲
    heads = {}
    unresolved, framework, tables = [], Counter(), set()
    for sid, (depth, via) in reach.items():
        is_shared = sid in shared
        if sid.startswith("view:"):
            v = f"views/{sid[5:]}.php"
            per_file[(v, is_shared)].append((1, data["files"].get(v, 1), sid))
            continue
        s = syms.get(sid)
        if not s:
            continue
        per_file[(s["file"], is_shared)].append((s["doc_start"], s["end"], s["name"]))
        if s.get("class") in classes:
            heads[s["class"]] = heads.get(s["class"], True) and is_shared
        unresolved += [dict(u, at=sid) for u in s["unresolved"]]
        framework.update(s["framework"])
        tables.update(s["tables"])
    for cls, is_shared in heads.items():
        c = classes[cls]
        if c["head_end"] > c["start"]:
            per_file[(c["file"], is_shared)].append((c["start"], c["head_end"], "（クラスの頭: プロパティと定数）"))
    files = []
    for (f, is_shared), rs in per_file.items():
        m = merge(rs)
        files.append({"file": f, "lines": sum(b - a + 1 for a, b, _ in m), "total": data["files"].get(f),
                      "shared": is_shared, "ranges": [{"start": a, "end": b, "names": n} for a, b, n in m]})
    files.sort(key=lambda x: (x["shared"], not x["file"].startswith("controllers/"), x["file"]))
    return {"entries": entries, "files": files, "unresolved": unresolved, "framework": framework,
            "tables": sorted(tables), "symbols": len([k for k in reach if not k.startswith("view:")])}


def brief_lines(data, slice_meta, max_names=4) -> list:
    """next の指示に入れる「現行」の行。ファイルごとに1行。"""
    r = slice_ranges(data, slice_meta, shared_ids(data, all_metas()))
    if not r["entries"]:
        return []
    own = [f for f in r["files"] if not f["shared"]]
    shared = [f for f in r["files"] if f["shared"]]
    n_lines = sum(f["lines"] for f in own)
    n_total = sum(f["total"] or 0 for f in own)
    out = [f"現行（legacy/application/。読むのはこの行の範囲。入口 {len(r['entries'])} から {r['symbols']} 関数、"
           f"このスライスの分は {n_lines} 行（ファイル全体なら {n_total} 行）。範囲の外は scripts/migrate.sh where <名前>）:",
           "  入口: " + ", ".join(r["entries"][:6]) + (f" ほか{len(r['entries']) - 6}" if len(r["entries"]) > 6 else "")
           + ("" if slice_meta.get("legacy_entries") else "（slice.json の legacy_entries で変えられる）")]
    for f in own:
        parts = []
        for rg in f["ranges"]:
            names = [n for n in rg["names"] if not n.startswith("（")] or ["プロパティ"]
            label = ", ".join(names[:max_names]) + (f" ほか{len(names) - max_names}" if len(names) > max_names else "")
            parts.append(f"{rg['start']}-{rg['end']}" + (f" {label}" if label else ""))
        out.append(f"  {f['file']}: " + "; ".join(parts))
    if shared:
        big = sorted(shared, key=lambda f: -f["lines"])[:3]
        out.append(f"  共通（{SHARED_MIN_SLICES} スライス以上が通る。target の共通コードにあればそれを使い、読まない）: "
                   f"{len({f['file'] for f in shared})} ファイル {sum(f['lines'] for f in shared)} 行"
                   f"（大きい順に {', '.join(Path(f['file']).name + ' ' + str(f['lines']) for f in big)}。"
                   f"範囲は where {slice_meta.get('slice', '<slice>')}）")
    miss = [u for u in r["unresolved"] if not u.get("guessed") and not u.get("builtin")]
    if miss:
        out.append(f"  たどれなかった呼び出し {len(miss)} 件（受け手や名前が変数のもの。"
                   f"scripts/migrate.sh where {slice_meta.get('slice', '<slice>')} の末尾）")
    return out


# ---- where ---------------------------------------------------------------------------------

def where(args):
    sys.path.insert(0, str(ROOT / "scripts"))
    from ea import all_slices, load_slice  # noqa: E402
    if not args or args[0] in ("-h", "--help"):
        print("使い方: scripts/migrate.sh where <slice>|<名前>  （例: S06、Customers_model::save、save、json_response）")
        return 0
    data = load_map()
    if data is None:
        print("関数単位の地図がない。scripts/migrate.sh scan-legacy で作る", file=sys.stderr)
        return 1
    q = args[0]
    slices = [s for s in all_slices() if s == q or s.split("-")[0] == q]
    if slices:
        meta = load_slice(slices[0])[0]
        meta.setdefault("slice", slices[0])
        r = slice_ranges(data, meta, shared_ids(data, all_metas()))
        print(f"{slices[0]}: 入口 {', '.join(r['entries']) or 'なし（legacy_files にコントローラーがない）'}")
        shown_shared = False
        for f in r["files"]:
            if f["shared"] and not shown_shared:
                print(f"--- 共通（{SHARED_MIN_SLICES} スライス以上が通るか core/、hooks/。target の共通コードにあるはず）")
                shown_shared = True
            print(f"{f['file']}  {f['lines']}行／{f['total']}行")
            for rg in f["ranges"]:
                print(f"  {rg['start']}-{rg['end']}  {', '.join(rg['names'])}")
        if r["tables"]:
            print(f"テーブル: {', '.join(r['tables'])}")
        files_of = {x["id"]: x["file"] for x in data["symbols"]}
        groups = defaultdict(list)
        for u in r["unresolved"]:
            groups[(u["at"], u["what"], bool(u.get("guessed")))].append(u["line"])
        for guessed, title in ((True, "推定で範囲に入れた呼び出し"), (False, "たどれなかった呼び出し（範囲に入っていないかもしれない）")):
            g = [(k, v) for k, v in groups.items() if k[2] == guessed]
            if g:
                print(f"{title}:")
                for (at, what, _), lines in g:
                    print(f"  {files_of[at]}:{','.join(map(str, lines))}  {at}: {what}")
        print("たどっていないもの: CodeIgniter 本体（system/。ただし CSRF の検査と show_error のエラーページは入れた）、"
              "ビューの中の PHP、config/ の設定と定数（ANY_PROVIDER など）、言語ファイル、JS、ルーティング（config/routes.php）")
        return 0
    ql = q.lower()
    hits = [s for s in data["symbols"] if s["id"].lower() == ql or s["name"].lower() == ql
            or s["id"].lower().endswith("::" + ql)]
    if not hits:
        print(f"見つからない: {q}（クラス::メソッド、メソッド名、関数名、スライス名）")
        return 1
    callers = defaultdict(list)
    for s in data["symbols"]:
        for e in s["edges"]:
            callers[e["to"]].append(s["id"])
    for s in hits[:20]:
        print(f"{s['id']}  {s['file']}:{s['doc_start']}-{s['end']}（本体 {s['start']}-）")
        if s["edges"]:
            print("  呼ぶ: " + ", ".join(e["to"] for e in s["edges"]))
        if callers.get(s["id"]):
            print("  呼ばれる: " + ", ".join(sorted(set(callers[s["id"]]))[:12]))
        if s["tables"]:
            print("  テーブル: " + ", ".join(s["tables"]))
        if s["unresolved"]:
            print("  たどれない: " + "; ".join(f"{u['line']}行 {u['what']}" for u in s["unresolved"][:5]))
    if len(hits) > 20:
        print(f"ほか {len(hits) - 20} 件")
    return 0


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "where":
        sys.exit(where(sys.argv[2:]))
    scan()
