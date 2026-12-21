"""scripts/*.py の共通部品（パス、git、状態の置き場、ロック、JSON、legacy と target への HTTP 呼び出し）。

ほかのモジュールに同じ働きの関数を作らず、ここに置く。"""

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
# 仮想データ（slice.json の seeds で選ぶ。scripts/seeds.py）
SEEDS_DIR = CONTRACTS_DIR / "seeds"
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


def git(*args, cwd=ROOT, check=False):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def shared_state_dir() -> Path:
    """作業ツリーをまたいで共有する状態（$GIT_COMMON_DIR/ai-workflow）。印、ロック、変異のキャッシュ。"""
    common = git("rev-parse", "--git-common-dir", check=True).stdout.strip()
    d = (ROOT / common).resolve() / "ai-workflow"
    d.mkdir(parents=True, exist_ok=True)
    return d


def main_dir() -> Path:
    """主ツリーのプロジェクトのディレクトリ（worker の作業ツリーから見ても同じ）。git が使えなければ ROOT。"""
    try:
        common = git("rev-parse", "--git-common-dir", check=True).stdout.strip()
        prefix = git("rev-parse", "--show-prefix", check=True).stdout.strip()
        return ((ROOT / common).resolve().parent / prefix).resolve()
    except (OSError, subprocess.CalledProcessError):
        return ROOT


def pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


KEEP_IN_CACHE = {"index.html", ".htaccess"}


def clear_legacy_cache(cache_dir: Path) -> bool:
    """legacy の回数制限の記録を消す（GUIDELINES: シナリオごとに消す。制限そのものは切らない）。rate_limit_* だけでなく
    login_attempts_* などコントローラーが独自に数える記録も消すため、index.html と .htaccess を除くキャッシュを全部消す。
    ホスト側から直接消せたら True。消せなければ False（呼び手がコンテナの中で消す）。"""
    if not cache_dir.is_dir():
        return False
    try:
        for f in cache_dir.iterdir():
            if f.is_file() and f.name not in KEEP_IN_CACHE:
                f.unlink(missing_ok=True)
        return True
    except OSError:
        return False


CLEAR_CACHE_SH = "find storage/cache -type f ! -name index.html ! -name .htaccess -delete"

# シナリオの "cache": {"<キー>": <値>}（キャッシュの値でしか届かない経路。GUIDELINES「ゴールデンマスターテスト」）。
# 採取・変異の再生ではシナリオごとにキャッシュを消した直後に legacy のファイルキャッシュ（CI3 の Cache_file。
# storage/cache/<キー> に serialize した {time, ttl, data}）へ入れ、照合（tests/Golden）では target のキャッシュに入れる。
# キーはファイル名になるので英数字と _ . - だけ
CACHE_KEY = re.compile(r"[A-Za-z0-9_.-]+")


def scenario_cache(sc) -> dict:
    """シナリオの cache（なければ {}）。キーの形が合わなければ ValueError。"""
    cache = sc.get("cache") or {}
    if not isinstance(cache, dict):
        raise ValueError(f"シナリオ {sc.get('name')} の cache はオブジェクト（{{\"<キー>\": <値>}}）で書く")
    for k in cache:
        if not CACHE_KEY.fullmatch(k) or k in KEEP_IN_CACHE:
            raise ValueError(f"シナリオ {sc.get('name')} の cache のキー {k!r} は英数字と _ . - だけで書く")
    return cache


def php_serialize(v) -> str:
    """PHP の serialize() と同じ形（CI3 のファイルキャッシュが unserialize で読む）。"""
    if v is None:
        return "N;"
    if isinstance(v, bool):
        return f"b:{int(v)};"
    if isinstance(v, int):
        return f"i:{v};"
    if isinstance(v, float):
        return f"d:{v!r};"
    if isinstance(v, str):
        return f's:{len(v.encode("utf-8"))}:"{v}";'
    if isinstance(v, (list, dict)):
        items = v.items() if isinstance(v, dict) else enumerate(v)
        return f"a:{len(v)}:{{" + "".join(php_serialize(k) + php_serialize(x) for k, x in items) + "}"
    raise ValueError(f"cache の値に使えない型: {type(v).__name__}")


def legacy_cache_files(cache: dict) -> dict:
    """{ファイル名: 中身}。ttl 0 は期限なし（legacy の時計を固定していても切れない）。"""
    return {k: php_serialize({"time": 0, "ttl": 0, "data": v}) for k, v in cache.items()}


def write_legacy_cache(cache_dir: Path, cache: dict) -> bool:
    """ホスト側から legacy のファイルキャッシュに書く。書けたら True（書けなければ呼び手がコンテナの中で書く）。"""
    try:
        for name, body in legacy_cache_files(cache).items():
            f = cache_dir / name
            f.write_text(body, encoding="utf-8")
            os.chmod(f, 0o644)  # コンテナの Apache（www-data）が読める
        return True
    except OSError:
        return False


def legacy_cache_sh(cache: dict) -> str:
    """コンテナの中（作業ディレクトリは legacy のルート）でファイルキャッシュに書くシェルの文。"""
    return " && ".join(
        f"printf %s {base64.b64encode(body.encode('utf-8')).decode()} | base64 -d > storage/cache/{name}"
        f" && chmod 644 storage/cache/{name}" for name, body in legacy_cache_files(cache).items())


def reset_legacy_cache(cache_dir: Path, sc, run_sh):
    """シナリオの前に legacy のキャッシュを消し（clear_legacy_cache）、シナリオの cache を入れる。ホストからできない分は
    run_sh(シェルの文) → 戻り値の終了コード でコンテナの中で行う。戻り値はエラーの文（なければ None）。
    消すのに失敗しても cache がなければ None（以前と同じく続ける）。"""
    cache = scenario_cache(sc)
    cmds = [] if clear_legacy_cache(cache_dir) else [CLEAR_CACHE_SH]
    if cache and (cmds or not write_legacy_cache(cache_dir, cache)):
        cmds.append(legacy_cache_sh(cache))
    if not cmds:
        return None
    rc = run_sh(" && ".join(cmds))
    if rc != 0 and cache:
        return f"シナリオ {sc.get('name')} の cache を legacy に入れられなかった（終了コード {rc}）"
    return None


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
    # 以前は存在しない data/contracts/golden-exemptions.json も鍵に入れていた。保存済みの工程の結果を
    # 無効にしないよう、同じ「ない」ファイルとして鍵に入れ続ける（読む仕組みはもうない）
    files += [CONTRACTS_DIR / "golden-exemptions.json"]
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


def scenarios_hash(scenarios, seeds=None) -> str:
    """採取に効く項目だけのハッシュ。mode や divergence_id を変えても取り直しは要らない。
    seeds（slice.json の seeds）があれば、その仮想データの中身も含める（データを変えたら取り直しになる）。
    seeds がなければ以前と同じ値（仮想データを使わないスライスは取り直さない）。
    シナリオの cache（キャッシュに入れる値）も、書いたシナリオだけ含める（書いていないシナリオのハッシュは変わらない）。"""
    keys = ("name", "method", "path", "auth", "body")
    canon = [{k: s.get(k) for k in keys} | ({"cache": s["cache"]} if s.get("cache") else {}) for s in scenarios]
    if seeds:
        canon = {"scenarios": canon, "seeds": [[n, (SEEDS_DIR / f"{n}.json").read_text(encoding="utf-8")
                                                 if (SEEDS_DIR / f"{n}.json").is_file() else None] for n in seeds]}
    return hashlib.sha256(json.dumps(canon, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def _cookie(jar, name):
    for c in jar:
        if c.name == name:
            return urllib.parse.unquote(c.value)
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


def _send(opener, url, method, headers, body, timeout=30):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json", **headers}
    if body is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with opener.open(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            status = resp.status
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        status = exc.code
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


def seed_login(username: str) -> dict:
    """"auth": "session:<ログイン名>" の資格情報。仮想データ（data/contracts/seeds/*.json）の logins から探す。"""
    for f in sorted(SEEDS_DIR.glob("*.json")):
        logins = (load_json(f, {}) or {}).get("logins") or {}
        if username in logins:
            return {"username": username, "password": logins[username]}
    raise ValueError(f"auth \"session:{username}\" のログインが仮想データの logins にない（data/contracts/seeds/）")


def session_opener(base: str, timeout=30, login=None):
    """管理画面にログインしたセッション（cookie を持ち回る opener と cookie の入れ物）を返す。
    GET /login で CSRF の cookie を受け、POST /login/validate に資格情報を送る。legacy と target で同じパス。
    login がなければ管理者（SESSION_LOGIN）。"""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    first = _send(opener, base + "/login", "GET", {}, None, timeout)
    res = _send(opener, base + "/login/validate", "POST", _csrf_headers(jar), login or SESSION_LOGIN, timeout)
    if res["status"] != 200 or not isinstance(res["body"], dict) or res["body"].get("success") is not True:
        raise RuntimeError(f"session login failed at {base}: GET /login -> {first['status']}, "
                           f"POST /login/validate -> {res['status']} {str(res['body'])[:200]}")
    return opener, jar


def csrf_opener(base: str, timeout=30):
    """ログインせず CSRF の cookie だけ持つ opener と cookie の入れ物を返す。GET /login で cookie を受けるだけで、
    POST /login/validate は送らない（require_captcha が 1 だとログイン自体が CAPTCHA で落ちるため。
    問い 2026-12-20-S23のCAPTCHAとALTCHAの分岐をシナリオで確かめるか の答え A）。"""
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    first = _send(opener, base + "/login", "GET", {}, None, timeout)
    if not _csrf_headers(jar):
        raise RuntimeError(f"CSRF の cookie を受けられなかった at {base}: GET /login -> {first['status']}")
    return opener, jar


def http_call(base: str, method: str, path: str, auth, body, timeout=30):
    """シナリオを1件送る。auth: false（なし）、true（API の Basic 認証）、"session"（管理画面にログインしたセッション。
    CSRF のトークンも付ける）、"session:<ログイン名>"（仮想データの利用者でログインしたセッション。パスワードは
    仮想データの logins）、"csrf"（ログインせず、GET /login で受けた CSRF のトークンだけ付ける。パスワード再設定など
    ログイン前の画面の POST 用）。セッションと CSRF の cookie はシナリオごとに取り直し、前のシナリオの状態を持ち越さない。"""
    if auth == "session" or (isinstance(auth, str) and auth.startswith("session:")):
        login = seed_login(auth.split(":", 1)[1]) if auth != "session" else None
        opener, jar = session_opener(base, timeout, login)
        return _send(opener, base + path, method, _csrf_headers(jar), body, timeout)
    if auth == "csrf":
        opener, jar = csrf_opener(base, timeout)
        return _send(opener, base + path, method, _csrf_headers(jar), body, timeout)
    if auth not in (True, False):
        raise ValueError(f"unknown auth {auth!r} (false, true, \"session\", \"session:<ログイン名>\", \"csrf\")")
    headers = {"Authorization": AUTH_HDR} if auth else {}
    return _send(urllib.request.build_opener(), base + path, method, headers, body, timeout)


def sh(*args, **kw):
    return subprocess.run(list(args), cwd=ROOT, **kw)
