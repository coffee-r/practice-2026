"""capture_golden.py / verify_slice.py / verify_all.py の共通部品。"""

import base64
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import http.cookiejar
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
CONTRACTS_DIR = ROOT / "data" / "contracts"
SLICES_DIR = CONTRACTS_DIR / "slices"
# ゴールデンと一致しないときに対象外にする違い（人間が決める）。中身の形は golden_exemption の説明
EXEMPTIONS_FILE = CONTRACTS_DIR / "golden-exemptions.json"
REPORTS_DIR = ROOT / "var" / "reports"
AUTH_HDR = "Basic " + base64.b64encode(b"administrator:administrator").decode()
# シナリオの "auth": "session" で使うログイン（legacy の console install と target の seeder が作る管理者）
SESSION_LOGIN = {"username": "administrator", "password": "administrator"}
LEGACY_BASE = f"http://localhost:{os.environ.get('LEGACY_PORT', '18080')}/index.php"
TARGET_BASE = f"http://localhost:{os.environ.get('TARGET_PORT', '18081')}"


# 共通のコードの持ち主。シナリオもゴールデンも持たない（data/contracts/slices/_shared/slice.json）。
# 名前が _ で始まるものはスライスでなく、all_slices() には入らない
SHARED = "_shared"


# 申し送り（AI から人間への問い）の置き場。1件1ファイルで YYYY-MM-DD-題名.md。TEMPLATE.md は問いでない
HANDOFF_REL = "docs/handoff"
HANDOFF_DIR = ROOT / HANDOFF_REL


@contextmanager
def legacy_lock():
    """legacy は1つを共有する。初期化と呼び出しは、scripts/lib.sh の with_lock legacy と同じロックの中でする。"""
    d = shared_state_dir() / "locks" / "legacy"
    d.parent.mkdir(parents=True, exist_ok=True)
    waited = 0
    while True:
        try:
            d.mkdir()
            break
        except FileExistsError:
            if waited >= 1800:
                raise SystemExit(f"ロック待ちが30分を超えた: {d}")
            time.sleep(2)
            waited += 2
    try:
        yield
    finally:
        d.rmdir()


def handoff_files():
    return sorted(p for p in HANDOFF_DIR.glob("*.md") if re.match(r"\d{4}-\d{2}-\d{2}-", p.name))


def all_slices():
    return sorted(p.name for p in SLICES_DIR.iterdir() if (p / "slice.json").exists() and not p.name.startswith("_"))


def shared_state_dir() -> Path:
    """作業ツリーをまたいで共有する状態（$GIT_COMMON_DIR/ai-workflow）。印、ロック、変異のキャッシュ。"""
    common = subprocess.run(["git", "rev-parse", "--git-common-dir"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    d = (ROOT / common).resolve() / "ai-workflow"
    d.mkdir(parents=True, exist_ok=True)
    return d


@contextmanager
def integrate_lock():
    """取り込み（loop.py integrate）と同じロック。主ツリーのブランチに書くものはこれを取る。"""
    with open(shared_state_dir() / "integrate.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        yield


def all_tests():
    """target/tests の下の手書きのテスト（Golden を除く）。target/ からの相対パス。"""
    base = ROOT / "target"
    return sorted(str(p.relative_to(base)) for p in (base / "tests").rglob("*Test.php") if "Golden" not in p.parts)


def input_hash(slice_id: str, meta) -> str:
    """変異の結果を決める入力のハッシュ（キャッシュの鍵）: mutate のファイル、テスト、slice.json、golden.json、
    divergences.json、それにゴールデン照合のテストと Infection・PHPUnit の設定。_shared は全スライスの契約と全テスト。"""
    target = ROOT / "target"
    files = [target / f for f in meta["mutate"]]
    if slice_id == SHARED:
        files += [target / t for t in all_tests()]
        dirs = [SLICES_DIR / s for s in all_slices()] + [SLICES_DIR / SHARED]
    else:
        files += [target / t for t in meta["tests"]]
        dirs = [SLICES_DIR / slice_id]
    for d in dirs:
        files += [d / n for n in ("slice.json", "golden.json", "divergences.json")]
    files += [target / "tests/Golden/GoldenScenarioTest.php", target / "infection.json5", target / "phpunit.xml"]
    files += [EXEMPTIONS_FILE]
    h = hashlib.sha256()
    for f in files:
        h.update(str(f.relative_to(ROOT)).encode() + b"\0")
        data = f.read_bytes() if f.exists() else b"<missing>"
        if f.name == "slice.json" and b'"rules_' in data:
            # 規則の版の印（scripts/rules.py）は変異の結果を変えないので、鍵に入れない
            m = json.loads(data)
            for k in ("rules_version", "rules_impact"):
                m.pop(k, None)
            data = (json.dumps(m, indent=2, ensure_ascii=False) + "\n").encode()
        h.update(data)
        h.update(b"\0")
    return h.hexdigest()[:16]


def load_json(path: Path, default=None):
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def write_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


LEGACY_CONTROLLERS = ROOT / "legacy" / "application" / "controllers"


def resolve_slices(tokens):
    """z-drive と z-golden-mutate の --slices を読む。1つの指定は次のどれか:
      legacy のコントローラーのファイル名（Customers_api_v1.php、.php は省いてよい）→ legacy_files にそれを持つスライス全部
      スライスの名前（S06-customers）、番号（S06、6）、_shared
    戻り値 (並び, 当たらなかった指定)。並びの要素はスライスの名前か、どのスライスにもないコントローラーの Path
    （z-drive が登録する）。順番は指定の順。"""
    slices = all_slices()
    out, unknown = [], []
    for t in (x.strip() for x in tokens):
        if not t:
            continue
        if t == SHARED or t in slices:
            out.append(t)
            continue
        num = f"S{int(t):02d}" if t.isdigit() else t if re.fullmatch(r"S\d+", t) else None
        if num:
            hit = [s for s in slices if s.split("-")[0] == num]
            out += hit or []
            if not hit:
                unknown.append(t)
            continue
        name = t if t.endswith(".php") else t + ".php"
        files = sorted(LEGACY_CONTROLLERS.rglob(name)) if LEGACY_CONTROLLERS.is_dir() else []
        if not files:
            files = [p for p in LEGACY_CONTROLLERS.rglob("*.php") if p.name.lower() == name.lower()] if LEGACY_CONTROLLERS.is_dir() else []
        if not files:
            unknown.append(t)
            continue
        fname = files[0].name
        hit = [s for s in slices if fname in (load_json(SLICES_DIR / s / "slice.json", {}) or {}).get("legacy_files", [])]
        out += hit or [files[0]]
    return out, unknown


def load_slice(slice_id: str):
    d = SLICES_DIR / slice_id
    meta = load_json(d / "slice.json")
    if meta is not None and slice_id == SHARED:
        meta.setdefault("scenarios", [])
        meta["tests"] = all_tests()
    if meta is None:
        raise SystemExit(f"ERROR: unknown slice {slice_id} (data/contracts/slices/{slice_id}/slice.json)")
    golden = load_json(d / "golden.json", {"scenarios_hash": None, "snapshots": {}})
    divergences = load_json(d / "divergences.json", {})
    return meta, golden, divergences


def scenarios_hash(scenarios) -> str:
    """採取に効く項目だけのハッシュ。mode や divergence_id を変えても取り直しは要らない。"""
    keys = ("name", "method", "path", "auth", "body")
    canon = [{k: s.get(k) for k in keys} for s in scenarios]
    return hashlib.sha256(json.dumps(canon, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _cookie(jar, name):
    for c in jar:
        if c.name == name:
            return urllib.parse.unquote(c.value)
    return None


EXEMPTION_KEYS = {"legacy_status", "target_status", "legacy_body_contains", "target_body"}


def load_exemptions() -> list:
    """対象外のルール（ファイルがなければ空）。知らない条件を持つルールは当てない（緩く当たらないように）。"""
    data = load_json(EXEMPTIONS_FILE, {}) or {}
    return [dict(r, id=k) for k, r in data.items()
            if isinstance(r, dict) and isinstance(r.get("when"), dict) and not set(r["when"]) - EXEMPTION_KEYS]


def _status_is(want, actual, legacy=None) -> bool:
    if want == "same":
        return actual == legacy
    if isinstance(want, str) and re.fullmatch(r"[1-5]xx", want):
        return isinstance(actual, int) and actual // 100 == int(want[0])
    return actual == want


def is_error_body(body, path: str) -> bool:
    """エラー本文の形か: Laravel の既定（{message} か {message, errors}。APP_DEBUG のときの exception、file、line、trace も
    既定の形に数える）。/api/ 以外は POL-002 の {success: false, message} も。"""
    if not isinstance(body, dict) or not isinstance(body.get("message"), str):
        return False
    keys = set(body)
    if keys <= {"message", "errors", "exception", "file", "line", "trace"}:
        return True
    return not path.startswith("/api/") and keys == {"success", "message"} and body["success"] is False


def golden_exemption(path: str, expected: dict, actual: dict, rules: list, route_exists=None):
    """strict のシナリオがゴールデンと一致しないとき、当たる対象外のルールの ID（なければ None）。
    target/tests/Golden/GoldenScenarioTest.php の exemption() と同じ決め方。target にその URL のルートがなければ（未実装）
    当てない。route_exists が None（HTTP の照合でルートを見られない）なら、target の 404 は当てない。
    条件（when）は全部満たしたときだけ当たる:
      legacy_status   現行の status（数か "4xx" "5xx"）
      target_status   移行後の status（数か "4xx" か "same"＝現行と同じ）
      legacy_body_contains  現行の本文（文字列のときだけ）にこの文字列を含む
      target_body     "error": 移行後の本文がエラー本文の形（is_error_body）"""
    if route_exists is False or (route_exists is None and actual.get("status") == 404):
        return None
    for r in rules:
        w = r["when"]
        if "legacy_status" in w and not _status_is(w["legacy_status"], expected.get("status")):
            continue
        if "target_status" in w and not _status_is(w["target_status"], actual.get("status"), expected.get("status")):
            continue
        if "legacy_body_contains" in w:
            lb = expected.get("body")
            if not isinstance(lb, str) or w["legacy_body_contains"] not in lb:
                continue
        if w.get("target_body") == "error" and not is_error_body(actual.get("body"), path):
            continue
        return r["id"]
    return None


def normalize_volatile(obj, fields):
    """照合で値を比べない項目（slice.json の volatile_fields）を伏せる。"""
    if not fields:
        return obj
    if isinstance(obj, list):
        return [normalize_volatile(x, fields) for x in obj]
    if isinstance(obj, dict):
        return {
            k: ("<VOLATILE>" if isinstance(v, str) and v != "" else v) if k in fields else normalize_volatile(v, fields)
            for k, v in obj.items()
        }
    return obj


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """リダイレクト（3xx）をたどらない。3xx は HTTPError として _send に戻る（GUIDELINES: ステータスと Location を照合する）。"""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def build_opener(*handlers):
    """リダイレクトをたどらない opener（採取、変異の再生、--http の照合で同じものを使う）。"""
    return urllib.request.build_opener(_NoRedirect(), *handlers)


def location_path(location):
    """Location をサーバーによらない形にする: スキームとホストを外し、legacy の base_url の /index.php も外したパス（と ?クエリ）。
    target/tests/Golden/GoldenScenarioTest.php の locationPath() と同じ決め方。"""
    if location is None:
        return None
    u = urllib.parse.urlsplit(location)
    path = u.path or "/"
    if path == "/index.php" or path.startswith("/index.php/"):
        path = path[len("/index.php"):] or "/"
    return path + (f"?{u.query}" if u.query else "")


def is_redirect(status) -> bool:
    return isinstance(status, int) and 300 <= status < 400


def same_response(actual: dict, expected: dict, fields) -> bool:
    """strict の照合: ステータス、3xx なら Location（本文は見ない）、それ以外は本文（volatile_fields を伏せて）。"""
    if actual.get("status") != expected.get("status"):
        return False
    if is_redirect(expected.get("status")):
        return actual.get("location") == expected.get("location")
    return normalize_volatile(actual.get("body"), fields) == normalize_volatile(expected.get("body"), fields)


def _send(opener, url, method, headers, body, timeout=30):
    """1件送る。戻り値 {"status", "body"}。3xx はたどらず {"status", "location", "body": None}（location は location_path）。"""
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json", **headers}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
            resp_headers = resp.headers
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        status = exc.code
        resp_headers = exc.headers
    if is_redirect(status):
        return {"status": status, "location": location_path(resp_headers.get("Location") if resp_headers else None), "body": None}
    try:
        parsed = json.loads(raw) if raw != "" else None
    except json.JSONDecodeError:
        parsed = raw
    return {"status": status, "body": parsed}


def _csrf_headers(jar):
    """CSRF のトークンを cookie から写してヘッダーに付ける。legacy（CI3）は csrf_cookie と X-CSRF、
    target（Laravel）は XSRF-TOKEN と X-XSRF-TOKEN。持っている cookie の分だけ付ける。"""
    headers = {}
    legacy = _cookie(jar, "csrf_cookie")
    if legacy is not None:
        headers["X-CSRF"] = legacy
    laravel = _cookie(jar, "XSRF-TOKEN")
    if laravel is not None:
        headers["X-XSRF-TOKEN"] = laravel
    return headers


def session_opener(base: str, timeout=30):
    """管理画面にログインしたセッション（cookie を持ち回る opener と cookie の入れ物）を返す。
    GET /login で CSRF の cookie を受け、POST /login/validate に資格情報を送る。legacy と target で同じパス。"""
    jar = http.cookiejar.CookieJar()
    opener = build_opener(urllib.request.HTTPCookieProcessor(jar))
    first = _send(opener, base + "/login", "GET", {}, None, timeout)
    res = _send(opener, base + "/login/validate", "POST", _csrf_headers(jar), SESSION_LOGIN, timeout)
    if res["status"] != 200 or not isinstance(res["body"], dict) or res["body"].get("success") is not True:
        raise RuntimeError(f"session login failed at {base}: GET /login -> {first['status']}, "
                           f"POST /login/validate -> {res['status']} {str(res['body'])[:200]}")
    return opener, jar


def http_call(base: str, method: str, path: str, auth, body, timeout=30):
    """シナリオを1件送る。auth: false（なし）、true（API の Basic 認証）、"session"（管理画面にログインしたセッション。
    CSRF のトークンも付ける）。セッションはシナリオごとにログインし直し、前のシナリオの状態を持ち越さない。"""
    if auth == "session":
        opener, jar = session_opener(base, timeout)
        return _send(opener, base + path, method, _csrf_headers(jar), body, timeout)
    if auth not in (True, False):
        raise ValueError(f"unknown auth {auth!r} (false, true, \"session\")")
    headers = {"Authorization": AUTH_HDR} if auth else {}
    return _send(build_opener(), base + path, method, headers, body, timeout)


def sh(*args, **kw):
    return subprocess.run(list(args), cwd=ROOT, **kw)
