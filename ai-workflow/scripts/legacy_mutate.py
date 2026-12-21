#!/usr/bin/env python3
"""3 変異: 現行（legacy）のコードを壊して全シナリオを再生し、golden と違う応答になるかを見る。推論は使わない。
golden のシナリオが現行の機能を網羅しているかを、実装の前に確かめる（docs/design/REDESIGN.md の「工程」）。

  legacy_mutate.py full <slice>       変異体を全部流す（長い。z-golden-mutate が流す）
  legacy_mutate.py recheck <slice>    前回の生き残りだけを、いまのシナリオで流し直す（シナリオを足したあと。z-golden-mutate が流す）。
                                      golden が古ければ先に採取する
  legacy_mutate.py probe <slice>      説明のない生き残りを殺す境界の入力を探してシナリオに足し、足したら生き残りを流し直す
                                      （full と recheck のあとにも自動で流れる。scripts/boundary_probe.py）
  legacy_mutate.py report <slice>     保存済みの変異の結果から、殺した割合と説明のない生き残り一覧を表示する（流し直さない）
  legacy_mutate.py history [<slice>...]  full と recheck のたびの殺した割合の推移を表示する（./z-status --history が呼ぶ）
  legacy_mutate.py down               変異用の legacy（全部のスロット）を止める

仕組み:
- 変異用の legacy は、本物の legacy（採取用、ポート 18080）とは別の compose プロジェクトで、主ツリーの var/ に写した
  legacy のソースを見る。全体用（full）と流し直し用（recheck）を分け、z-golden-mutate が全体を流しているあいだも
  z-drive の流し直しが待たない。採取のロックとも関係なく動く。
- どちらもスロット 1..8 を持ち、空いているスロットを取って流す（同時に何本でも流せる。DB もスロットごとに別）。
  スロット N: 全体用は ai-workflow-lm<N>、18085+10(N-1)、var/legacy-mutant-<N>。流し直し用は ai-workflow-lr<N>、
  18086+10(N-1)、var/legacy-recheck-<N>（N=1 だけ番号を付けない）。EA_MUTANT_LANE=N でスロットを決められる
  （z-golden-mutate は自分の worker の番号を渡す）。
- 変異体は scripts/legacy_mutants.php が、スライスの範囲（scan_legacy.slice_ranges。共通の関数とビューは除く）から作る。
- 1件ごとに: 元のソースで DB を初期化（console install）→ 1ファイルだけ変異体に差し替え → シナリオを先頭から再生 →
  golden と違う応答が1つでも出たら殺した（そこで打ち切る）。全部同じなら生き残り。最後に元に戻す。
- 先に元のソースのまま1回再生し、pcov で通った行を集める。どのシナリオも通らない行の変異体は流さず「通らない」生き残り
  にする（シナリオを足すか、契約の外なら理由を書く）。複数行の文（return [...] や複数行の呼び出し）は pcov が開始行でなく
  続きの行に印を付けるので、置き換える区間のどれかの行を通っていれば通ったと扱う（is_covered）。元のソースでも golden と違うシナリオ（不安定）は比べない。
- 応答の本文に出る変異用の legacy の URL（http://localhost:<変異用のポート>。abort のエラーページの favicon など）は、
  比べる前に採取用のポート（18080）にそろえる（same_origin）。そろえないと、そのシナリオが元のソースでも不安定になる。
- libfaketime の時計は時刻を読むたびに進み、長く動く変異用の legacy では進みがたまって clock.env から秒単位でずれる
  （シナリオで書き込んだ作成・更新日時が golden と違い、元のソースでも不安定になる）。再生の前に Apache の Date ヘッダーを
  clock.env と比べ、ずれていたら legacy-app を再起動して数え直させる（keep_clock）。再生のあいだにずれて golden と
  違った回は、再起動して1回だけやり直す。
- 結果は $GIT_COMMON_DIR/ai-workflow/stages/<slice>/legacy-mutation.json（scripts/stages.py が読む）。
  鍵は legacy のファイルと変異の作り方のハッシュ（legacy_hash）。シナリオが変わったら recheck で生き残りを流し直す。
- 結果を保存するたびに（full、recheck、probe のあとの recheck）、同じ置き場の mutation-history.jsonl に日時・種類・数・
  殺した割合を1行足す（mutation_gate.append_history）。probe だけで何も足さなかったときは数が変わらないので書かない。
"""

import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

import boundary_probe
import mutation_gate
import scan_legacy
import seeds
from ea import (ROOT, http_call, load_json, load_slice, main_dir, normalize_volatile, reset_legacy_cache,
                scenarios_hash, shared_state_dir, write_json)

MAIN = main_dir()
LEGACY = MAIN / "legacy"
# ポートは採取用の legacy（18080）とも target のスロット（18081+10N）とも重ならないもの（末尾 5 と 6）
CAPTURE_PORT = "18080"  # 採取用の legacy のポート（docker-compose.yml の LEGACY_PORT の既定、legacy/config.php の BASE_URL）
LANES = {"full": ("legacy-mutant", 18085, "ai-workflow-lm"), "recheck": ("legacy-recheck", 18086, "ai-workflow-lr")}
MAX_SLOTS = 8
MUT_DIR = COV_DIR = BASE = PORT = PROJECT = LANE = None


def use_lane(lane, n=1):
    """全体用か流し直し用の、スロット n の変異用の legacy を選ぶ。"""
    global MUT_DIR, COV_DIR, BASE, PORT, PROJECT, LANE
    d, port, proj = LANES[lane]
    sfx = "" if n == 1 else str(n)
    LANE, MUT_DIR = f"{lane}-{n}", MAIN / "var" / (d + ("" if n == 1 else f"-{n}"))
    PORT, PROJECT = str(port + 10 * (n - 1)), proj + sfx
    COV_DIR = MUT_DIR / ".ea-coverage"
    BASE = f"http://localhost:{PORT}/index.php"


def same_origin(body):
    """本文の中の変異用の legacy の URL（localhost:<PORT>）を採取用のポートにそろえる（golden と比べる前に通す）。"""
    if isinstance(body, str):
        return body.replace(f"localhost:{PORT}", f"localhost:{CAPTURE_PORT}").replace(f"localhost%3A{PORT}", f"localhost%3A{CAPTURE_PORT}")
    if isinstance(body, list):
        return [same_origin(x) for x in body]
    if isinstance(body, dict):
        return {k: same_origin(v) for k, v in body.items()}
    return body


TIMEOUT = float(os.environ.get("EA_LEGACY_MUTANT_TIMEOUT", "10"))  # 1リクエストの上限。超えたら殺したと数える（無限ループなど）
VERSION = 1  # 変異の作り方を変えたら上げる（結果を作り直す）
MAX_LINES = 30

PREPEND = r"""<?php
// 変異用の legacy だけが読む（scripts/legacy_mutate.py）。ON があるときだけ、通った行を out/ に書く。
if (function_exists('pcov\start') && is_file(__DIR__ . '/ON')) {
    \pcov\start();
    register_shutdown_function(function () {
        \pcov\stop();
        $out = [];
        foreach (\pcov\collect(\pcov\all) as $f => $lines) {
            $hit = [];
            foreach ($lines as $l => $c) {
                if ($c > 0) {
                    $hit[] = $l;
                }
            }
            if ($hit) {
                $out[$f] = $hit;
            }
        }
        @file_put_contents(__DIR__ . '/out/' . getmypid() . '-' . bin2hex(random_bytes(6)) . '.json', json_encode($out));
    });
}
"""
# OPcache は切る: ファイルの見直しは時刻で決まり（revalidate_freq）、偽の時計はほとんど進まないので、差し替えた変異体が読まれない
INI = """opcache.enable=0
pcov.enabled=1
pcov.directory=/var/www/html/application
auto_prepend_file=/var/www/html/.ea-coverage/prepend.php
"""


def note(msg):
    print(msg, flush=True)


def record_path(slice_id):
    return shared_state_dir() / "stages" / slice_id / "legacy-mutation.json"


def record(slice_id):
    return load_json(record_path(slice_id))


# ---- 変異体 ------------------------------------------------------------------------------------

def targets(slice_id):
    """変異させるファイルと行の範囲（共通の関数とビューは除く）。"""
    data = scan_legacy.load_map()
    if data is None:
        sys.exit("LEGACY_MUTATE: 現行の地図を作れない（scripts/migrate.sh scan-legacy）")
    meta = dict(load_slice(slice_id)[0], slice=slice_id)
    r = scan_legacy.slice_ranges(data, meta, scan_legacy.shared_ids(data, scan_legacy.all_metas()))
    return [{"file": f["file"], "ranges": [[x["start"], x["end"]] for x in f["ranges"]]}
            for f in r["files"] if not f["shared"] and not f["file"].startswith("views/")]


def legacy_hash(tg):
    """結果の鍵: 変異させるファイルの中身、範囲、変異の作り方。"""
    h = hashlib.sha256(f"v{VERSION}".encode())
    h.update((ROOT / "scripts" / "legacy_mutants.php").read_bytes())
    for t in tg:
        h.update(json.dumps(t, sort_keys=True).encode())
        p = LEGACY / "application" / t["file"]
        h.update(p.read_bytes() if p.exists() else b"<missing>")
    return h.hexdigest()[:16]


def mutants(tg):
    vendor = Path(os.environ.get("EA_VENDOR_DIR") or MAIN / "target" / "vendor")
    php = os.environ.get("EA_PHP") or shutil.which("php")
    # ホストの PHP が target の vendor を読み込めるとき（composer の platform_check を通るとき）だけホストで流す
    host_ok = php and (vendor / "autoload.php").exists() and subprocess.run(
        [php, "-r", "require $argv[1];", str(vendor / "autoload.php")], capture_output=True).returncode == 0
    if host_ok:
        cmd = [php, str(ROOT / "scripts" / "legacy_mutants.php"), str(vendor / "autoload.php"), str(LEGACY / "application")]
    else:
        cmd = ["docker", "compose", "run", "--rm", "--no-deps", "-T",
               "-v", f"{LEGACY.resolve()}:/ea-legacy:ro", "-v", f"{ROOT / 'scripts'}:/ea-scripts:ro",
               "target-app", "php", "/ea-scripts/legacy_mutants.php", "/var/www/html/vendor/autoload.php", "/ea-legacy/application"]
    r = subprocess.run(cmd, cwd=MAIN, input=json.dumps(tg), capture_output=True, text=True)
    if r.returncode != 0:
        sys.exit(f"LEGACY_MUTATE: 変異体を作れない: {r.stderr.strip()[-500:]}")
    out = []
    for m in json.loads(r.stdout):
        m["file"] = "application/" + m["file"]
        m["key"] = mutation_gate.mutant_key(m["file"], m["method"], m["mutator"], m["minus"], m["plus"])
        out.append(m)
    return out


# ---- 変異用の legacy ------------------------------------------------------------------------------

def want_clock():
    """data/contracts/clock.env の「今」（UTC、'YYYY-MM-DD HH:MM:SS'）。"""
    return (ROOT / "data" / "contracts" / "clock.env").read_text().split("FAKETIME=", 1)[1].splitlines()[0]


def dc(*args, check=True, input=None):
    env = dict(os.environ, COMPOSE_PROJECT_NAME=PROJECT, LEGACY_PORT=PORT, EA_LEGACY_DIR=str(MUT_DIR),
               EA_LEGACY_INI_SCAN="/usr/local/etc/php/conf.d:/var/www/html/.ea-coverage",
               EA_FAKETIME=want_clock())
    return subprocess.run(["docker", "compose", *args], cwd=MAIN, env=env, capture_output=True, text=True, check=check, input=input)


def sync():
    """legacy のソースを写し直す（前の回が途中で落ちて変異体が残っていても、ここで元に戻る）。"""
    if not shutil.which("rsync"):
        sys.exit("rsync がない。ホストに入れてから流し直す（docs/SCRIPTS.md の「初回の準備」）")
    MUT_DIR.mkdir(parents=True, exist_ok=True)
    # legacy のセッションのファイル（storage/sessions/ea_session*）は写さず、写し先にたまったものも消す（数千件になる）。
    # macOS の openrsync は --delete-excluded と保護の規則の扱いが違うので、写し先の分はここで消す
    for f in (MUT_DIR / "storage" / "sessions").glob("ea_session*"):
        f.unlink(missing_ok=True)
    subprocess.run(["rsync", "-a", "--delete", "--exclude", ".ea-coverage", "--exclude", "/storage/sessions/ea_session*",
                    f"{LEGACY}/", f"{MUT_DIR}/"], check=True)
    (COV_DIR / "out").mkdir(parents=True, exist_ok=True)
    (COV_DIR / "prepend.php").write_text(PREPEND)
    (COV_DIR / "coverage.ini").write_text(INI)
    os.chmod(COV_DIR / "out", 0o777)


def up():
    dc("up", "-d", "legacy-app")
    want = want_clock()
    for _ in range(60):
        r = dc("exec", "-T", "legacy-app", "date", "-u", "+%Y-%m-%d %H:%M:%S", check=False)
        if r.returncode == 0:
            if r.stdout.strip() != want:
                sys.exit(f"LEGACY_MUTATE: 変異用の legacy の時刻が clock.env と違う（{r.stdout.strip()}）。"
                         f"scripts/legacy_mutate.py down のあとでもう一度流す")
            keep_clock()  # 前から動いていた legacy-app なら、Apache の時計が進んでいることがある
            return
        time.sleep(1)
    sys.exit("LEGACY_MUTATE: 変異用の legacy が起きない")


def legacy_clock():
    """変異用の legacy の Apache が返す Date ヘッダーの日時（UTC、clock.env と同じ形）。応答がなければ None。
    コンテナで date を流すと新しいプロセスの時計（clock.env のまま）を読むので、Apache の時計は HTTP で見る。"""
    req = urllib.request.Request(f"http://localhost:{PORT}/assets/index.html", method="HEAD")
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            date = resp.headers.get("Date")
    except urllib.error.HTTPError as exc:
        date = exc.headers.get("Date")
    except Exception:
        return None
    try:
        return parsedate_to_datetime(date).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return None


def keep_clock():
    """Apache の時計が clock.env からずれていたら legacy-app を再起動して、libfaketime に数え直させる。
    FAKETIME の i0.0000001 は時刻を読むたびに進むので、何時間も動くと秒の単位でずれる（docker-compose.yml）。
    戻り値は再起動したか。"""
    want = want_clock()
    got = None
    for _ in range(10):  # 起きた直後で Apache がまだ応答しないことがある
        got = legacy_clock()
        if got is not None:
            break
        time.sleep(1)
    if got == want:
        return False
    note(f"  変異用の legacy の時刻が {got}（clock.env は {want}）。legacy-app を再起動して合わせる")
    dc("restart", "legacy-app")
    for _ in range(60):
        got = legacy_clock()
        if got == want:
            return True
        time.sleep(1)
    sys.exit(f"LEGACY_MUTATE: legacy-app を再起動しても時刻が clock.env に戻らない（{got}）。"
             f"scripts/legacy_mutate.py down のあとでもう一度流す")


def install(meta=None):
    r = dc("exec", "-T", "legacy-app", "sh", "-c",
           "php index.php console install >/dev/null && find storage/cache -type f ! -name index.html ! -name .htaccess -delete", check=False)
    if r.returncode != 0:
        raise RuntimeError(f"console install が失敗した: {(r.stdout + r.stderr)[-300:]}")
    # slice.json の seeds（仮想データ）を採取と同じく足す（scripts/seeds.py）
    sql = seeds.sql((meta or {}).get("seeds") or [])
    if sql:
        r = dc("exec", "-T", "legacy-db", "sh", "-c", "mariadb -uroot -psecret easyappointments", input=sql, check=False)
        if r.returncode != 0:
            raise RuntimeError(f"仮想データを入れられなかった: {(r.stdout + r.stderr)[-300:]}")


def reset_cache(sc):
    """キャッシュ（回数制限の記録など）を消し、シナリオの cache を入れる（ea.reset_legacy_cache）。ホストからできなければ
    コンテナの中で行う。cache を入れられなければ RuntimeError（消すだけの失敗は以前と同じく続ける）。"""
    err = reset_legacy_cache(MUT_DIR / "storage" / "cache", sc,
                             lambda cmd: dc("exec", "-T", "legacy-app", "sh", "-c", cmd, check=False).returncode)
    if err:
        raise RuntimeError(err)


def play(meta, golden, skip, cover=False, stop_on_diff=True):
    """DB を初期化してシナリオを先頭から再生する。戻り値 (golden と違ったシナリオの一覧, 通った行 {file: set})。
    前に Apache の時計を clock.env に合わせ、再生のあいだにずれて golden と違ったら、合わせ直して1回だけやり直す。"""
    keep_clock()
    diffs, lines = _play(meta, golden, skip, cover, stop_on_diff)
    if diffs and keep_clock():
        diffs, lines = _play(meta, golden, skip, cover, stop_on_diff)
    return diffs, lines


def _play(meta, golden, skip, cover, stop_on_diff):
    install(meta)
    on = COV_DIR / "ON"
    if cover:
        for f in (COV_DIR / "out").glob("*.json"):
            f.unlink()
        on.write_text("1")
    fields = set(meta.get("volatile_fields", []))
    snaps = golden.get("snapshots", {})
    diffs = []
    try:
        for sc in meta["scenarios"]:
            reset_cache(sc)
            try:
                got = http_call(BASE, sc["method"], sc["path"], sc["auth"], sc.get("body"), timeout=TIMEOUT)
            except Exception as e:  # 時間切れ、接続の失敗（変異体が壊した）
                diffs.append(f"{sc['name']}（{type(e).__name__}）")
                if stop_on_diff:
                    break
                continue
            exp = snaps.get(sc["name"])
            if exp is None or sc["name"] in skip:
                continue
            if got["status"] != exp["status"] or normalize_volatile(same_origin(got["body"]), fields) != normalize_volatile(exp["body"], fields):
                diffs.append(sc["name"])
                if stop_on_diff:
                    break
    finally:
        on.unlink(missing_ok=True)
    lines = {}
    if cover:
        for f in (COV_DIR / "out").glob("*.json"):
            for path, hit in (json.loads(f.read_text() or "{}") or {}).items():
                rel = path.removeprefix("/var/www/html/")
                lines.setdefault(rel, set()).update(hit)
    return diffs, lines


def play_extra(meta, extras):
    """DB を初期化してシナリオを先頭から再生し、extras（method、path、auth、body、from）をそれぞれ from の
    シナリオの直後に流す（元のシナリオと同じ DB の状態で試す。from がなければ最後に流す）。
    戻り値は extras の応答（volatile を伏せた (status, body) の JSON 文字列。落ちたら "ERR:<種類>"）。"""
    keep_clock()
    install(meta)
    fields = set(meta.get("volatile_fields", []))
    after = {}
    for i, x in enumerate(extras):
        after.setdefault(x.get("from"), []).append(i)
    out = [None] * len(extras)

    def call(x):
        reset_cache(x)
        return http_call(BASE, x["method"], x["path"], x["auth"], x.get("body"), timeout=TIMEOUT)

    def extra_at(name):
        for i in after.get(name, []):
            try:
                got = call(extras[i])
                out[i] = json.dumps([got["status"], normalize_volatile(same_origin(got["body"]), fields)], sort_keys=True, ensure_ascii=False)
            except Exception as e:
                out[i] = f"ERR:{type(e).__name__}"

    for sc in meta["scenarios"]:
        try:
            call(sc)
        except Exception:
            pass
        extra_at(sc["name"])
    extra_at(None)
    return [o if o is not None else "ERR:NotPlayed" for o in out]


@contextmanager
def applied(m):
    """1つの変異体を差し替える（バイトの位置で置き換える）。出るときに元に戻す。"""
    src = (LEGACY / m["file"]).read_bytes()
    dst = MUT_DIR / m["file"]
    mutated = src[:m["start"]] + m["replacement"].encode() + src[m["end"] + 1:]
    dst.write_bytes(mutated)
    try:
        yield
    finally:
        dst.write_bytes(src)


@contextmanager
def lane(kind):
    """空いているスロットを取って use_lane する（EA_MUTANT_LANE があればそのスロットを待つ）。全部ふさがっていれば待つ。"""
    want = os.environ.get("EA_MUTANT_LANE")
    order = [int(want)] if want else list(range(1, MAX_SLOTS + 1))
    while True:
        for n in order:
            f = open(shared_state_dir() / f"legacy-mutant-{kind}-{n}.lock", "w")
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                f.close()
                continue
            try:
                use_lane(kind, n)
                yield n
            finally:
                f.close()
            return
        time.sleep(2)


# ---- 流す ------------------------------------------------------------------------------------------

def baseline(slice_id, meta, golden):
    """元のソースで再生し、不安定なシナリオと通った行を出す。"""
    diffs, lines = play(meta, golden, set(), cover=True, stop_on_diff=False)
    unstable = set(diffs)
    if meta["scenarios"] and len(unstable) == len(meta["scenarios"]):
        sys.exit(f"LEGACY_MUTATE: {slice_id}: 元のソースでも全シナリオが golden と違う（変異用の legacy が壊れている）。"
                 f"例: {', '.join(sorted(unstable)[:3])}")
    return unstable, lines


def span_lines(m):
    """変異体が書き換える区間の行（文の開始行から、置き換える区間の最後の行まで）。"""
    src = (LEGACY / m["file"]).read_bytes()
    last = src[:m["end"] + 1].count(b"\n") + 1
    return range(m["line"], max(m["line"], last) + 1)


def is_covered(m, covered):
    """変異の行か、同じ文の続きの行（置き換える区間の中）のどれかを通っていれば通ったと扱う。
    pcov は複数行の return や呼び出しで開始行ではなく続きの行（配列の要素や引数）に印を付けるため。"""
    hit = covered.get(m["file"], set())
    return any(n in hit for n in span_lines(m))


def run_one(m, meta, golden, unstable, covered):
    if not is_covered(m, covered):
        return "uncovered"
    with applied(m):
        try:
            diffs, _ = play(meta, golden, unstable)
        except RuntimeError:
            return "killed"  # 変異体のせいで初期化が落ちた（元のソースで初期化するので、ふつうは起きない）
    return "killed" if diffs else "escaped"


def survivor(m, kind):
    return {k: m[k] for k in ("key", "file", "line", "method", "mutator", "minus", "plus")} | {"kind": kind}


def full(slice_id, quiet=False):
    meta, golden, _ = load_slice(slice_id)
    if not golden.get("snapshots") or golden.get("scenarios_hash") != scenarios_hash(meta["scenarios"], meta.get("seeds")):
        sys.exit(f"LEGACY_MUTATE: {slice_id} の golden がない、または古い（先に採取する: scripts/migrate.sh golden {slice_id}）")
    tg = targets(slice_id)
    ms = mutants(tg)
    t0 = time.time()
    with lane("full"):
        sync()
        up()
        unstable, covered = baseline(slice_id, meta, golden)
        surv, killed = [], 0
        for n, m in enumerate(ms, 1):
            res = run_one(m, meta, golden, unstable, covered)
            if res == "killed":
                killed += 1
            else:
                surv.append(survivor(m, res))
            if not quiet and (n % 10 == 0 or n == len(ms)):
                elapsed = time.time() - t0
                rem = (elapsed / n) * (len(ms) - n) if n < len(ms) else 0
                eta = f"、残り約{int(rem)}秒・終了予測 {datetime.fromtimestamp(time.time() + rem):%H:%M}" if rem >= 1 else ""
                note(f"  {n}/{len(ms)}（殺した {killed}、生き残り {len(surv)}、{int(elapsed)}秒経過{eta}）")
        rec = {"version": VERSION, "legacy_hash": legacy_hash(tg), "scenarios_hash": scenarios_hash(meta["scenarios"], meta.get("seeds")),
               "at": time.time(), "seconds": round(time.time() - t0), "total": len(ms), "killed": killed,
               "unstable": sorted(unstable), "survivors": surv}
        added = boundary_probe.run(slice_id, rec, sys.modules[__name__])
    write_json(record_path(slice_id), rec)
    mutation_gate.append_history(slice_id, rec, "full", seconds=rec["seconds"])
    if added:
        rec = recheck(slice_id, probe=False)
    return rec


def recheck(slice_id, probe=True):
    """probe=False は boundary_probe がシナリオを足したあとの流し直し（履歴の種類を分ける）。"""
    rec = record(slice_id)
    if not rec:
        sys.exit(f"LEGACY_MUTATE: {slice_id} の変異の結果がない（./z-golden-mutate --slices={slice_id}）")
    mutation_gate.seed_history(slice_id, rec)  # 履歴を始める前の記録を、推移の起点として1行目に入れる
    meta, golden, _ = load_slice(slice_id)
    if golden.get("scenarios_hash") != scenarios_hash(meta["scenarios"], meta.get("seeds")):
        r = subprocess.run([str(ROOT / "scripts" / "capture-golden.sh"), slice_id], cwd=ROOT, capture_output=True, text=True)
        note((r.stdout + r.stderr).strip().splitlines()[-1] if (r.stdout + r.stderr).strip() else "")
        if r.returncode != 0:
            sys.exit(f"LEGACY_MUTATE: 採取が落ちた（{(r.stdout + r.stderr)[-300:]}）")
        meta, golden, _ = load_slice(slice_id)
    tg = targets(slice_id)
    if legacy_hash(tg) != rec.get("legacy_hash"):
        sys.exit(f"LEGACY_MUTATE: legacy の範囲か変異の作り方が変わった。全体から流し直す（z-golden-mutate --slices={slice_id}）")
    by_key = {m["key"]: m for m in mutants(tg)}
    t0 = time.time()
    before = rec["survivors"]
    allowed, _ = mutation_gate.load_allowed(slice_id)
    to_check = [s for s in before if s.get("key") not in allowed]
    kept_allowed = [s for s in before if s.get("key") in allowed and s.get("key") in by_key]
    surv, newly, unstable = list(kept_allowed), 0, list(rec.get("unstable") or [])
    if to_check:
        with lane("recheck"):
            sync()
            up()
            unstable, covered = baseline(slice_id, meta, golden)
            for idx, s in enumerate(to_check, 1):
                m = by_key.get(s["key"])
                if m is None:
                    continue
                res = run_one(m, meta, golden, unstable, covered)
                if res == "killed":
                    newly += 1
                else:
                    surv.append(survivor(m, res))
                if idx % 10 == 0 or idx == len(to_check):
                    elapsed = time.time() - t0
                    rem = (elapsed / idx) * (len(to_check) - idx) if idx < len(to_check) else 0
                    eta = f"、残り約{int(rem)}秒・終了予測 {datetime.fromtimestamp(time.time() + rem):%H:%M}" if rem >= 1 else ""
                    note(f"  recheck {idx}/{len(to_check)}（新しく殺した {newly}、残り {len(surv) - len(kept_allowed)}、{int(elapsed)}秒経過{eta}）")
    rec.update({"scenarios_hash": scenarios_hash(meta["scenarios"], meta.get("seeds")), "unstable": sorted(unstable), "survivors": surv,
                "killed": rec["killed"] + newly, "rechecked_at": time.time()})
    skip_msg = f"（許可済み {len(kept_allowed)} 件はスキップ）" if kept_allowed else ""
    note(f"RECHECK: 生き残り {len(to_check)} 件を流し直して {newly} 件を殺した{skip_msg}（{int(time.time() - t0)}秒）")
    hist = {"kind": "recheck" if probe else "recheck-probe", "newly": newly, "rechecked": len(to_check),
            "seconds": round(time.time() - t0)}
    return probe_and_recheck(slice_id, rec, hist) if probe else _save(slice_id, rec, hist)


def _save(slice_id, rec, hist=None):
    """記録を保存する。hist（種類と、履歴に足す項目）があれば履歴に1行足す。"""
    write_json(record_path(slice_id), rec)
    if hist:
        hist = dict(hist)
        mutation_gate.append_history(slice_id, rec, hist.pop("kind"), **hist)
    return rec


def probe_and_recheck(slice_id, rec, hist=None):
    """境界の入力を探し（boundary_probe）、シナリオを足したら生き残りだけを流し直す（1回だけ）。
    hist は直前の recheck の履歴の項目（probe コマンドから呼んだときは None で、履歴に書かない）。"""
    if not mutation_gate.judge(slice_id, rec)["unexplained"] or not boundary_probe.enabled():
        return _save(slice_id, rec, hist)
    meta, _, _ = load_slice(slice_id)
    with lane("recheck"):
        sync()
        up()
        added = boundary_probe.run(slice_id, rec, sys.modules[__name__])
    _save(slice_id, rec, hist)
    return recheck(slice_id, probe=False) if added else rec


def report(slice_id, rec):
    """結果の要約と、説明のない生き残りを1件1行で出す。戻り値は合格か。"""
    g = mutation_gate.judge(slice_id, rec)
    r = mutation_gate.rates(slice_id, rec, g)
    unc = r["uncovered"]
    note(f"LEGACY_MUTATION: {slice_id} 変異体 {rec['total']}、殺した {rec['killed']}、生き残り {len(rec['survivors'])}"
         f"（通らない {unc}）、許可 {g['allowed']}、説明なし {g['unexplained']}（{rec.get('seconds', '?')}秒）")
    note(f"  殺した割合 {mutation_gate.pct(r['killed_ratio'])}（殺した ÷ 変異体）、説明済み {mutation_gate.pct(r['explained_ratio'])}"
         f"（殺した＋許可）。推移は ./z-status --history {slice_id}")
    if rec.get("unstable"):
        note(f"  不安定で比べていないシナリオ（元のソースでも golden と違う）: {', '.join(rec['unstable'][:5])}")
    if g["allowed_too_many"]:
        note(f"  注意: 許可が変異体の {g['allowed_ratio']:.0%}（目安 {g['max_allowed_ratio']:.0%}）。人間が見る")
    if g["allow_stale"]:
        note(f"  古い許可 {len(g['allow_stale'])} 件（もう生き残っていない。allowed-mutants.json から消す）")
    probe = rec.get("probe") or {}
    probed = set(probe.get("tried") or [])
    if probe:
        note(f"  境界の自動シナリオ（boundary_probe）: 試した {len(probed)} 件、殺す入力が見つかった {probe.get('found') or 0} 件")
    for s in g["unexplained_survivors"][:MAX_LINES]:
        tag = "UNCOVERED" if s["kind"] == "uncovered" else "ESCAPED"
        mark = " 境界は試した" if s["key"] in probed else ""
        note(f"  {tag}: {s['file'].removeprefix('application/')}:{s['line']} {s['mutator']}  - {s['minus'][:90]}  + {s['plus'][:90]}  [key={s['key']}]{mark}")
    if len(g["unexplained_survivors"]) > MAX_LINES:
        note(f"  …ほか {len(g['unexplained_survivors']) - MAX_LINES} 件（{record_path(slice_id)}）")
    if g["unexplained"]:
        note("  シナリオを足して殺す（UNCOVERED はその行を通る入力がない）。殺せないものだけ scripts/migrate.sh allow <slice> <key> <reason> --tried=<試したこと> <理由>")
    note(f"STATUS: {'PASS' if g['ok'] else 'FAIL'}")
    return g["ok"]


def history(slice_ids):
    """スライスごとの殺した割合の推移（古い順）。スライスを省くと、記録か履歴のあるスライスを全部。"""
    import unicodedata
    from ea import all_slices

    def width(t):
        return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in t)

    ids = slice_ids or [s for s in all_slices() if record_path(s).exists() or mutation_gate.history_path(s).exists()]
    if not ids:
        note("HISTORY: 変異の記録がまだない（./z-golden-mutate）")
        return
    for n, s in enumerate(ids):
        rows = mutation_gate.load_history(s, record(s))
        if n:
            note("")
        note(f"{s}（{len(rows)} 回）")
        if not rows:
            note("  記録なし")
            continue
        table = [["日時", "種類", "変異体", "殺した", "許可", "説明なし", "殺した割合", "増減", "説明済み", "流し直し"]]
        prev = None
        for x in rows:
            kr = x.get("killed_ratio", 0)
            d = round((kr - prev) * 100, 1) if prev is not None else 0
            prev = kr
            table.append([str(x.get("at", "?"))[:16].replace("T", " "), mutation_gate.KINDS.get(x.get("kind"), str(x.get("kind"))),
                          str(x.get("total", 0)), str(x.get("killed", 0)), str(x.get("allowed", 0)), str(x.get("unexplained", 0)),
                          mutation_gate.pct(kr), f"{d:+.1f}" if d else "", mutation_gate.pct(x.get("explained_ratio", 0)),
                          f"{x['newly']}/{x['rechecked']} 件を殺した" if x.get("rechecked") is not None else ""])
        ws = [max(width(r[i]) for r in table) for i in range(len(table[0]))]
        right = {2, 3, 4, 5, 6, 7, 8}
        for r in table:
            note("  " + "  ".join((" " * (ws[i] - width(c)) + c) if i in right else (c + " " * (ws[i] - width(c)))
                                  for i, c in enumerate(r)).rstrip())
        if rows[0].get("kind") == "record":
            note("  既存の記録: 履歴を始める前の記録。許可の数はいまの許可リストで数えている")


def main():
    args = sys.argv[1:]
    if args[:1] == ["history"]:
        history(args[1:])
        return
    if args[:1] == ["down"]:
        for kind in LANES:
            for n in range(1, MAX_SLOTS + 1):
                use_lane(kind, n)
                dc("down", "-v", "--remove-orphans", check=False)
        print("LEGACY_MUTATE: 変異用の legacy を止めた")
        return
    if len(args) < 2 or args[0] not in ("full", "recheck", "report", "probe"):
        sys.exit(__doc__)
    if args[0] == "report":
        rec = record(args[1])
        if not rec:
            sys.exit(f"LEGACY_MUTATE: {args[1]} の変異の結果がない（./z-golden-mutate --slices={args[1]}）")
        sys.exit(0 if report(args[1], rec) else 1)
    if args[0] == "probe":
        rec = record(args[1])
        if not rec:
            sys.exit(f"LEGACY_MUTATE: {args[1]} の変異の結果がない（./z-golden-mutate --slices={args[1]}）")
        rec = probe_and_recheck(args[1], rec)
        sys.exit(0 if report(args[1], rec) else 1)
    rec = full(args[1]) if args[0] == "full" else recheck(args[1])
    sys.exit(0 if report(args[1], rec) else 1)


if __name__ == "__main__":
    main()
