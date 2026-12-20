#!/usr/bin/env python3
"""AI のセッションを流す部品（./z-drive と migrate.sh integrate の中身）。推論は使わない。

  loop.py drive --slices=<a,b,...> --timeout=<3h|90m|秒> [--provider=claude|gemini] [--prompt=<文>] [--prompt-file=<ファイル>]  指定したスライスを、その順に直列で進める
  loop.py drive --stop                                       動いている drive を止める（作業は WIP に残す）
  loop.py integrate             worker のブランチ（loop/w1）のコミットを主ツリーのブランチへ取り込む。衝突したら捨てる
  loop.py commit <msg> <path>…  主ツリーのブランチに、取り込みと同じロックの下でコミットする（refresh の採取が使う）

drive の仕組み（docs/design/REDESIGN.md の「人間の入口を3つにする」）:
- スライスは legacy のコントローラーのファイル名（Customers_api_v1.php）で指定する。スライスの名前（S06-customers）、
  番号（S06、6）でもよい。どのスライスの legacy_files にもないコントローラーは、その場で slice.json を作って登録する
  （次の仕事が「シナリオを書く」になる）。一部のアクションだけがスライスになっているコントローラーは、
  残りのアクションを legacy_entries にした slice.json を作って登録する。
- 共通の仕事（_shared: 規則の変更の洗い出し、全体への答えの反映、共通コードの失敗）は、開始時だけでなく
  仕事の切れ目ごとに見て、あればスライスの仕事より先に片付ける（drive の途中で人間が規則を変えたり、全体への
  問いに答えたりしたときも、次の1件の前に拾う）。ほかの z-drive が規則・答え・失敗の共通の仕事をしているあいだは、
  それが終わるまで待つ（その結果を前提にしないと、スライスの仕事が finish を通らないか、古い規則のまま進むため）。
  そのうえで、指定したスライスを順に1つずつ進める。1スライスの中では、AI の仕事がなくなるまで1件1セッションで続ける。
- AI の仕事がなくなったら次のスライスへ。次が 3 変異（sh）の待ちのスライス、判断かバグの問いの答え（とその反映）待ちで中断したスライス
  （GUIDELINES「既存バグの扱い」）、AI が上の段まで試して通せなかったスライスも、ここで飛ばす。
- sh の工程（採取、変異の生き残りの流し直し、照合、lint）は、仕事を取る前に毎回流す（migrate.sh refresh）。
- --timeout を過ぎたら次の claude -p を起こさない（動いているセッションは最後まで待つ）。
- usage limit を見つけたら、そのセッションの作業を WIP に残して終わる（待たない）。
- worker は1つ。固定の worktree（var/worktrees/w1、ブランチ loop/w1）とスロット1を使い回し、1件終わるたびに主ツリーの
  ブランチへ取り込む。主ツリーに未コミットの変更（未追跡のファイルは除く）があれば始めない。
- 落ちたセッションの作業（未コミットの変更）は wip/<仕事> のブランチに残し、次に同じ仕事を取ったセッションに
  「前回の続き」として渡す。1日を超えた WIP は捨てる。
- 状態の置き場: $GIT_COMMON_DIR/ai-workflow/（drive.json、drive.lock、loop/、attempts/、claims/）。
  ログは主ツリーの var/drive/（セッションごとのログは var/drive/sessions/）。各行の頭に [w1] [impl] のように
  worker と工程が付く（drive / refresh / shared / rules / scenario / cover / impl / review / optimize / wait。phase_of）。

環境変数:
  EA_ITEM_TIMEOUT   1件の上限（秒、既定 1800）。超えたらセッションを止め、WIP にする
  CLAUDE_BIN        claude の代わりに使うコマンド（テスト用）
  CLAUDE_SETTINGS   claude -p に --settings で足す設定（任意）。権限は .claude/settings.json
  CLAUDE_ARGS       claude -p に渡す追加の引数（空白で区切る）
  AGY_BIN           --provider=gemini のときに agy の代わりに使うコマンド（既定 agy）
  AGY_SETTINGS      agy -p に --settings で足す設定（任意）
  AGY_ARGS          agy -p に渡す追加の引数（空白で区切る）
"""

import fcntl
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

from ea import HANDOFF_REL, ROOT, SHARED, SLICES_DIR, load_json, resolve_slices

STATE = None  # shared_state_dir() の結果（main で決める）
LOG_DIR = ROOT / "var" / "drive"
MAX_WORKERS = 8  # worktree w1..w8、スロット1..8（9は手動検証用）
WIP_MAX_AGE = 24 * 3600
MAX_TAKES = 4  # 1回の drive で同じ仕事を取る上限（通ったのに状態に残り続ける仕事で回り続けないため）
LIMIT_RE = re.compile(
    r"usage limit|hit your limit|limit reached|rate limit reached|out of extra usage|quota exceeded|resource_exhausted|out of quota",
    re.I,
)
PROVIDERS = {"claude": "claude", "gemini": "gemini", "agy": "gemini"}
GEMINI_MODELS = {
    "sonnet": "gemini-4-neon-medium",
    "opus": "gemini-4-neon-high",
    "fable": "gemini-4-neon-xhigh",
}
_LOG_PREFIX = ""
_PHASE = "drive"  # ログの行頭に出す工程（phase_of）
# ほかの z-drive がしていたら、終わるまでスライスの仕事を待つ共通の仕事の種類（item_kind）。
# 規則の洗い出し、全体への答え、共通コードの失敗と、その付け直し。レビューなどは待たない
SHARED_BLOCKING = {"rules", "answer", "fail", "rescue"}
WAIT_POLL = 30  # 待つときに見に行く間隔（秒）


def item_kind(key: str) -> str:
    part = key.split("/", 1)[1] if "/" in key else key
    for p in ("decide-", "answer-", "rules-", "rescue-"):
        if part.startswith(p):
            return p.rstrip("-")
    return part


def phase_of(key: str) -> str:
    """仕事がどの工程のものか（drive のログの行頭に出す）。工程は docs/SCRIPTS.md の「スライスの7工程」。
    判断と答えの反映、レビューの指摘の直し、付け直し、規則に合わせる仕事は 5 実装に数える。"""
    slc, kind = key.split("/", 1)[0], item_kind(key)
    if slc == SHARED:
        return "rules" if kind == "rules" else "shared"
    if kind == "scenario":
        return "scenario"
    if kind == "cover":
        return "cover"
    if kind == "review":
        return "review"
    if kind == "optimize":
        return "optimize"
    return "impl"


def set_phase(phase: str):
    global _PHASE
    _PHASE = phase


def fmt_dur(sec: float) -> str:
    sec = max(0, int(round(sec)))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}時間{m:02d}分"
    return f"{m}分{s:02d}秒" if m else f"{s}秒"


def estimate_duration(kind: str):
    """過去の所要時間（durations.json）から中央値（秒）を返す。実績がなければ None。"""
    data = read_json(STATE / "durations.json", {}) or {}
    vals = data.get(kind) or data.get("_all") or []
    if not vals:
        return None
    s = sorted(float(x) for x in vals)
    return s[len(s) // 2]


def record_duration(kind: str, seconds: float):
    if seconds < 1:
        return
    p = STATE / "durations.json"
    with open(STATE / "durations.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        data = read_json(p, {}) or {}
        for k in (kind, "_all"):
            arr = list(data.get(k) or [])
            arr.append(round(seconds, 1))
            data[k] = arr[-20:]
        write_json(p, data)


def active_drives() -> list:
    """生存中の全 z-drive の状態（drive-w*.json と旧 drive.json）。"""
    out, seen = [], set()
    files = sorted(STATE.glob("drive-w*.json")) + ([STATE / "drive.json"] if (STATE / "drive.json").exists() else [])
    for f in files:
        d = read_json(f)
        if not isinstance(d, dict) or not pid_alive(d.get("pid")) or d["pid"] in seen:
            continue
        seen.add(d["pid"])
        d = dict(d)
        d.setdefault("worker", 1)
        d["_file"] = f
        out.append(d)
    return out


def shared_claimed_elsewhere(own_pid: int):
    """ほかの z-drive（か手で流したセッション）がいま取っている共通の仕事（_shared）のキー。なければ None。
    印（claims/）で見る。drive-w*.json の item は仕事を取ってから少し遅れて書かれるので。"""
    d = STATE / "claims"
    if not d.exists():
        return None
    for c in sorted(d.glob(f"{SHARED}__*")):
        try:
            info = json.loads((c / "owner").read_text())
            at = float(info.get("at", 0))
        except (OSError, ValueError, TypeError):
            info, at = {}, c.stat().st_mtime if c.exists() else 0
        owner = info.get("owner_pid")
        if owner and str(owner) == str(own_pid):
            continue
        if owner and not pid_alive(owner):
            continue
        if time.time() - at < 2 * 3600:  # migrate.py の LEASE_SECONDS と同じ
            return c.name.replace("__", "/", 1)
    return None


def busy_slices(exclude_pid: int) -> set:
    """ほかの動作中 z-drive がいま処理しているスライス。"""
    out = set()
    for d in active_drives():
        if d.get("pid") != exclude_pid and d.get("item"):
            out.add(str(d["item"]).split("/")[0])
    return out


def acquire_worker():
    """空いている worker 番号（1..MAX_WORKERS）のロックを取る。戻り値 (worker_id, [lock_files])。"""
    for n in range(1, MAX_WORKERS + 1):
        locks = []
        try:
            if n == 1:
                old = open(STATE / "drive.lock", "w")
                fcntl.flock(old, fcntl.LOCK_EX | fcntl.LOCK_NB)
                locks.append(old)
            lk = open(STATE / f"drive-w{n}.lock", "w")
            fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
            locks.append(lk)
            return n, locks
        except OSError:
            for f in locks:
                f.close()
    return None, []


def git(*args, cwd=ROOT, check=False):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check)


def shared_state_dir() -> Path:
    common = git("rev-parse", "--git-common-dir", check=True).stdout.strip()
    d = (ROOT / common).resolve() / "ai-workflow"
    (d / "loop").mkdir(parents=True, exist_ok=True)
    return d


def main_dir() -> Path:
    prefix = git("rev-parse", "--show-prefix", check=True).stdout.strip().rstrip("/")
    return STATE.parent.parent / prefix  # $GIT_COMMON_DIR/.. がメインの作業ツリー


def log(msg):
    print(f"{datetime.now():%F %T} {_LOG_PREFIX}[{_PHASE}] {msg}", flush=True)


def pid_alive(pid) -> bool:
    try:
        os.kill(int(pid), 0)
        return True
    except (OSError, ValueError, TypeError):
        return False


def read_json(path: Path, default=None):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


def write_json(path: Path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False))
    tmp.replace(path)


def key_ref(key: str) -> str:
    return "wip/" + re.sub(r"[^A-Za-z0-9._-]+", "_", key)


def main_branch() -> str:
    b = git("symbolic-ref", "--short", "HEAD").stdout.strip()
    if not b:
        sys.exit("主ツリーがブランチの上にない（detached HEAD）。取り込み先が決まらない")
    return b


# ---------- 取り込み ----------

_integrate_lock = threading.Lock()


def main_dirty() -> str:
    """主ツリーの未コミットの変更（未追跡のファイルは除く）。"""
    return git("status", "--porcelain", "--untracked-files=no", "--", ".").stdout.strip()


def integrate(quiet=False):
    """loop/w* のコミットのうち、主ツリーのブランチにまだないもの（パッチで比べる）を順に cherry-pick する。
    衝突したらそのブランチの残りを捨てる（同じ仕事は状態からまた導かれる）。
    主ツリーに未コミットの変更があれば取り込まない。"""
    with _integrate_lock, open(STATE / "integrate.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        if main_dirty():
            log("INTEGRATE: 主ツリーに未コミットの変更があるので取り込まない")
            return 0
        target = main_branch()
        branches = [b for b in git("for-each-ref", "--format=%(refname:short)", "refs/heads/loop/").stdout.split() if b]
        taken = 0
        dropped_f = STATE / "loop" / "dropped.json"
        dropped = set(read_json(dropped_f, []) or [])
        for b in branches:
            for c in not_integrated(target, b):
                if c in dropped:
                    break  # 前に衝突して捨てたもの（worker が次の1件でブランチを作り直すまで残っている）
                if git("log", "-1", "--format=%s", c).stdout.startswith("WIP:"):
                    continue  # 途中の作業は取り込まない
                r = git("cherry-pick", "--allow-empty", c)
                if r.returncode != 0:
                    if "nothing to commit" in r.stdout + r.stderr or "empty" in r.stdout + r.stderr:
                        git("cherry-pick", "--skip")
                        continue
                    git("cherry-pick", "--abort")
                    dropped.add(c)
                    write_json(dropped_f, sorted(dropped)[-200:])
                    subj = git("log", "-1", "--format=%s", c).stdout.strip()
                    log(f"INTEGRATE: 衝突したので捨てた: {b} {c[:7]} {subj}")
                    break
                taken += 1
                log(f"INTEGRATE: 取り込んだ {b} {c[:7]} {git('log', '-1', '--format=%s', c).stdout.strip()}")
        if not taken and not quiet:
            log("INTEGRATE: 取り込むものはない")
        return taken


def not_integrated(target: str, branch: str) -> list:
    """branch のコミットのうち target にまだないもの。"""
    return [l[2:] for l in git("cherry", target, branch).stdout.splitlines() if l.startswith("+ ")]


# ---------- worker ----------

class Worker:
    """1件1セッションで AI CLI（claude -p または agy -p）を起こす。worktree は var/worktrees/w<N>、スロット<N>。"""

    def __init__(self, worker_id: int = 1, provider: str = "claude", extra_prompt: str = ""):
        self.i = worker_id
        self.provider = provider
        self.extra_prompt = extra_prompt.strip()
        self.main = main_dir()
        self.proc = None
        self.stopping = False

    def wt(self) -> Path:
        return self.main / "var" / "worktrees" / f"w{self.i}"

    def proj(self) -> Path:
        prefix = git("rev-parse", "--show-prefix").stdout.strip().rstrip("/")
        return self.wt() / prefix

    def env(self):
        e = dict(os.environ, EA_SLOT=str(self.i), EA_CLAIM_PID=str(os.getpid()))
        e.pop("COMPOSE_PROJECT_NAME", None)  # lib.sh がスロットから決める
        return e

    def setup(self) -> bool:
        wt, branch = self.wt(), f"loop/w{self.i}"
        if not (wt / ".git").exists():
            git("worktree", "prune")
            head = git("rev-parse", "HEAD").stdout.strip()
            r = git("worktree", "add", "-q", "-B", branch, str(wt), head)
            if r.returncode != 0:
                log(f"worktree を作れない: {r.stderr.strip()}")
                return False
        # legacy/ は .gitignore にあるので worktree に来ない。AI が現行のコードを読めるよう主ツリーのものを指す
        link, src = self.proj() / "legacy", self.main / "legacy"
        if src.is_dir() and not link.exists():
            link.symlink_to(src)
        r = subprocess.run([str(self.proj() / "scripts" / "slot.sh"), "up"], cwd=self.proj(), env=self.env(),
                           capture_output=True, text=True)
        if r.returncode != 0:
            log(f"スロットを起こせない: {(r.stderr or r.stdout).strip()[-300:]}")
            return False
        return True

    def commit_questions(self, key: str):
        """セッションが docs/handoff/ に書いた問い（申し送り）は、仕事が終わっていなくてもコミットして取り込む（人間に届くように）。"""
        proj = self.proj()
        if git("status", "--porcelain", "--", HANDOFF_REL, cwd=proj).stdout.strip():
            lint = subprocess.run([sys.executable, str(proj / "scripts" / "handoff.py"), "lint"], cwd=proj,
                                  capture_output=True, text=True)
            if lint.returncode:
                log(f"申し送りの欄が足りない（{key}）: {lint.stdout.strip()[:300]}")
            git("add", "-A", "--", HANDOFF_REL, cwd=proj)
            git("commit", "-q", "--no-verify", "-m", f"ai-workflow: 問い（{key}）", "--", HANDOFF_REL, cwd=proj)

    def save_wip(self, key, release=True):
        """作業ツリーに変更が残っていれば、wip/<仕事> のブランチにコミットして残す。"""
        wt = self.wt()
        if not wt.exists():
            return
        dirty = git("status", "--porcelain", "--", ".", cwd=self.proj()).stdout.strip()
        if key and dirty:
            ref = key_ref(key)
            git("add", "-A", "--", ".", cwd=self.proj())
            git("commit", "-q", "--no-verify", "-m", f"WIP: {key}\n\nItem: {key}", cwd=self.proj())
            git("branch", "-f", ref, "HEAD", cwd=wt)
            git("reset", "-q", "--hard", "HEAD~1", cwd=wt)  # WIP は loop/w1 に残さない（取り込まれないように）
            log(f"終わらなかった作業を {ref} に残した")
        if key and release:
            self.release(key)

    def release(self, key: str):
        subprocess.run([sys.executable, str(ROOT / "scripts" / "migrate.py"), "release", key], cwd=ROOT,
                       capture_output=True, env=self.env())

    def sync_reports(self):
        """取り込んだ worker の検証の結果（finish が書いたもの）を主ツリーの var/reports へ写す。"""
        src, dst = self.proj() / "var" / "reports", self.main / "var" / "reports"
        if not src.exists():
            return
        for d in src.iterdir():
            s, t = d / "summary.json", dst / d.name / "summary.json"
            if d.is_dir() and s.exists() and (not t.exists() or s.stat().st_mtime > t.stat().st_mtime):
                shutil.rmtree(dst / d.name, ignore_errors=True)
                shutil.copytree(d, dst / d.name)
        for f in src.glob("*.json"):
            shutil.copy2(f, dst / f.name)

    def reset(self):
        base = git("rev-parse", main_branch()).stdout.strip()
        git("checkout", "-q", "-f", "-B", f"loop/w{self.i}", base, cwd=self.wt())
        git("clean", "-fdq", "--", ".", cwd=self.proj())
        return base

    def take(self, slice_id: str):
        # 仕事は主ツリーで導く（検証の結果 var/reports は主ツリーにある）。その前に数秒の sh の工程を流す
        r = subprocess.run([str(self.main / "scripts" / "migrate.sh"), "refresh"], cwd=self.main, env=self.env(),
                           capture_output=True, text=True, timeout=1800)
        if r.stdout.strip():
            log(r.stdout.strip().splitlines()[-1])
        r = subprocess.run([str(self.main / "scripts" / "migrate.sh"), "next", "--slice", slice_id], cwd=self.main,
                           env=self.env(), capture_output=True, text=True)
        m = re.search(r"^ITEM: (\S+)", r.stdout, re.M)
        return (m.group(1) if m else None), r.stdout

    def peek(self, slice_id: str):
        """そのスライスに AI の仕事があるか（印は付けない。sh の工程は流さない）。あればキー、なければ None。"""
        r = subprocess.run([str(self.main / "scripts" / "migrate.sh"), "next", "--peek", "--slice", slice_id], cwd=self.main,
                           env=self.env(), capture_output=True, text=True)
        m = re.search(r"^ITEM: ([^\s（]+)", r.stdout, re.M)
        return m.group(1) if m else None

    def restore_wip(self, key: str) -> str:
        ref = key_ref(key)
        if not git("rev-parse", "--verify", "-q", ref).stdout.strip():
            return ""
        age = time.time() - int(git("log", "-1", "--format=%ct", ref).stdout.strip() or 0)
        if age > WIP_MAX_AGE:
            git("branch", "-D", ref)
            log(f"1日を超えた WIP を捨てた: {ref}")
            return ""
        r = git("cherry-pick", "--no-commit", ref, cwd=self.wt())
        if r.returncode != 0:
            git("cherry-pick", "--abort", cwd=self.wt())
            git("reset", "-q", "--hard", cwd=self.wt())
            git("branch", "-D", ref)
            log(f"WIP が主ツリーの先頭と衝突したので捨てた: {ref}")
            return ""
        git("reset", "-q", cwd=self.wt())  # 変更は未コミットのまま渡す
        git("branch", "-D", ref)
        return ("\n\n前回の続き: 前のセッションが途中で終わり、その変更が未コミットのまま作業ツリーにある"
                "（git status と git diff で見る）。使えるところは使い、続きから進める。")

    def agent_cmd(self, next_out: str, prompt: str, stream: bool = False):
        m = re.search(r"^実行: claude -p (.*?)（", next_out, re.M)
        args = shlex.split(m.group(1)) if m else []
        if self.provider == "gemini":
            claude_model = opt(args, "--model") or "opus"
            model = GEMINI_MODELS.get(claude_model, "gemini-4-neon-high")
            extra = shlex.split(os.environ.get("AGY_ARGS", ""))
            cmd = shlex.split(os.environ.get("AGY_BIN", "agy")) + ["-p", prompt, "--model", model, "--dangerously-skip-permissions"]
            if stream and "--output-format" not in extra:
                cmd += ["--output-format", "stream-json"]
            if os.environ.get("AGY_SETTINGS"):
                cmd += ["--settings", str(Path(os.environ["AGY_SETTINGS"]).resolve())]
            cmd += extra
            return cmd
        extra = shlex.split(os.environ.get("CLAUDE_ARGS", ""))
        cmd = shlex.split(os.environ.get("CLAUDE_BIN", "claude")) + ["-p", prompt] + args
        if stream and "--output-format" not in extra:
            cmd += ["--output-format", "stream-json", "--verbose"]
        if os.environ.get("CLAUDE_SETTINGS"):
            cmd += ["--settings", str(Path(os.environ["CLAUDE_SETTINGS"]).resolve())]
        cmd += extra
        return cmd

    def _fmt_tool(self, name: str, params) -> str:
        if not isinstance(params, dict):
            return f"[{name}]"
        detail = ""
        for k in ("CommandLine", "command", "AbsolutePath", "TargetFile", "Path", "file_path", "DirectoryPath", "SearchPath", "Query", "pattern"):
            v = params.get(k)
            if isinstance(v, str) and v.strip():
                detail = v.strip().splitlines()[0]
                break
        if detail:
            proj_s = str(self.proj()) + "/"
            if detail.startswith(proj_s):
                detail = detail[len(proj_s):]
            if len(detail) > 100:
                detail = detail[:97] + "..."
            return f"[{name}] {detail}"
        return f"[{name}]"

    def _run_session(self, cmd, logf: Path, key: str, timeout: int, stream: bool = False, est=None) -> int:
        """セッションを実行する。フォアグラウンド（stream=True）は stream-json を読みながら端末へリアルタイム表示する。"""
        started = time.time()
        last_out = [started]
        with open(logf, "w", encoding="utf-8") as fh:
            if not stream:
                self.proc = subprocess.Popen(cmd, cwd=self.proj(), env=self.env(), stdout=fh, stderr=subprocess.STDOUT,
                                             stdin=subprocess.DEVNULL, start_new_session=True)
                try:
                    return self.proc.wait(timeout=timeout)
                except subprocess.TimeoutExpired:
                    kill_group(self.proc.pid, self.proc)
                    rc = self.proc.wait()
                    log(f"{timeout}秒を超えたので止めた: {key}")
                    return rc
                finally:
                    self.proc = None
            self.proc = subprocess.Popen(cmd, cwd=self.proj(), env=self.env(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, text=True, errors="replace", bufsize=1, start_new_session=True)
            done = threading.Event()
            seen_tools = set()
            in_text = [False]

            def emit_line(msg: str):
                if in_text[0]:
                    sys.stdout.write("\n")
                    in_text[0] = False
                sys.stdout.write(f"  {msg}\n")
                sys.stdout.flush()
                fh.write(f"{msg}\n")
                fh.flush()
                last_out[0] = time.time()

            def emit_text(chunk: str):
                if not chunk:
                    return
                sys.stdout.write(chunk)
                sys.stdout.flush()
                fh.write(chunk)
                fh.flush()
                in_text[0] = not chunk.endswith("\n")
                last_out[0] = time.time()

            def handle_json(ev: dict):
                # agy (--output-format stream-json)
                if "event" in ev:
                    et = ev.get("event")
                    if et == "step_update":
                        su = ev.get("step_update") or {}
                        st_type = su.get("step_type")
                        idx = su.get("step_index")
                        if st_type == "tool" and su.get("state") == "ACTIVE" and idx not in seen_tools:
                            seen_tools.add(idx)
                            ti = su.get("tool_info") or {}
                            emit_line(self._fmt_tool(su.get("tool_name") or ti.get("name") or "tool", ti.get("parameters")))
                        elif st_type == "agent_response" and su.get("text_delta"):
                            emit_text(su["text_delta"])
                    elif et == "result":
                        res = ev.get("result") or {}
                        dur = res.get("duration_seconds")
                        st = res.get("status") or ""
                        if st and st != "SUCCESS" and res.get("response"):
                            emit_line(f"[{st}] {str(res['response'])[:300]}")
                        elif dur is not None:
                            emit_line(f"[完了] {dur:.1f}秒")
                    elif et == "error":
                        emit_line(f"[error] {json.dumps(ev, ensure_ascii=False)[:300]}")
                    return
                # claude (--output-format stream-json --verbose)
                et = ev.get("type")
                if et == "assistant":
                    for c in (ev.get("message") or {}).get("content") or []:
                        if not isinstance(c, dict):
                            continue
                        if c.get("type") == "tool_use":
                            emit_line(self._fmt_tool(c.get("name") or "tool", c.get("input")))
                        elif c.get("type") == "text" and c.get("text"):
                            emit_text(c["text"].rstrip("\n") + "\n")
                elif et == "result":
                    if ev.get("is_error") and ev.get("result"):
                        emit_line(f"[error] {str(ev['result'])[:300]}")
                    elif ev.get("duration_ms") is not None:
                        emit_line(f"[完了] {ev['duration_ms'] / 1000:.1f}秒")

            def pump():
                assert self.proc and self.proc.stdout
                for raw in self.proc.stdout:
                    s = raw.strip()
                    if not s:
                        continue
                    if s.startswith("{"):
                        try:
                            handle_json(json.loads(s))
                            continue
                        except ValueError:
                            pass
                    emit_line(s)
                if in_text[0]:
                    sys.stdout.write("\n")
                    sys.stdout.flush()
                    in_text[0] = False

            def heartbeat():
                while not done.wait(30):
                    if time.time() - last_out[0] >= 29:
                        elapsed = time.time() - started
                        eta_s = ""
                        if est:
                            eta_t = datetime.fromtimestamp(started + est).strftime("%H:%M")
                            eta_s = f" / 目安 {fmt_dur(est)}・終了予測 {eta_t}"
                        log(f"  実行中 {key}（経過 {fmt_dur(elapsed)}{eta_s}）")

            t_pump = threading.Thread(target=pump, daemon=True)
            t_beat = threading.Thread(target=heartbeat, daemon=True)
            t_pump.start()
            t_beat.start()
            try:
                return self.proc.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_group(self.proc.pid, self.proc)
                rc = self.proc.wait()
                log(f"{timeout}秒を超えたので止めた: {key}")
                return rc
            finally:
                done.set()
                t_pump.join(timeout=2)
                self.proc = None

    def stop(self):
        """シグナルから。動いているセッションを止める（drive は WIP を残して終わる）。"""
        self.stopping = True
        if self.proc and self.proc.poll() is None:
            kill_group(self.proc.pid, self.proc)

    def run_one(self, slice_id: str, on_start=None):
        """スライスの仕事を1件処理する。戻り値 (結果, 仕事): 結果は none（取れる仕事がない）、done、
        limited（usage limit）、stopped（止められた）、unintegrated（主ツリーに取り込めなかった）。"""
        base = self.reset()
        set_phase("refresh")
        try:
            key, out = self.take(slice_id)
        finally:
            set_phase("drive")
        if key is None:
            return "none", None
        set_phase(phase_of(key))
        try:
            return self._run_item(key, out, base, on_start)
        finally:
            set_phase("drive")

    def _run_item(self, key: str, out: str, base: str, on_start=None):
        if self.stopping:  # refresh と next のあいだに止められた
            undo_attempt(key)
            self.release(key)
            return "stopped", key
        cont = self.restore_wip(key)
        brief = "\n".join(l for l in out.splitlines() if not l.startswith(("実行:", "残り:")))
        if self.provider == "gemini":
            head = "まず `.claude/skills/migrate-item/SKILL.md` を読んで手順に従う。"
        else:
            head = "/migrate-item"
        extra = f"\n\n追加指示（z-drive の実行時に指定）:\n{self.extra_prompt}" if self.extra_prompt else ""
        prompt = (f"{head} z-drive から起こされた。仕事はすでに取ってあるので `scripts/migrate.sh next` は流さない。"
                  f"下の ITEM を処理し、最後に `scripts/migrate.sh finish {key}` を流す。\n\n{brief}{cont}{extra}")
        stream = sys.stdout.isatty()
        cmd = self.agent_cmd(out, prompt, stream=stream)
        (LOG_DIR / "sessions").mkdir(parents=True, exist_ok=True)
        logf = LOG_DIR / "sessions" / f"{datetime.now():%Y%m%d-%H%M%S}-{key.replace('/', '__')}.log"
        kind = item_kind(key)
        est = estimate_duration(kind)
        eta_ts = (time.time() + est) if est else None
        eta_msg = f"（目安 {fmt_dur(est)}・終了予測 {datetime.fromtimestamp(eta_ts):%H:%M}）" if eta_ts else ""
        log(f"着手 {key}（{self.provider}: {' '.join(shlex.quote(a) for a in cmd[3:])}）{eta_msg}")
        if stream:
            log(f"  ログ: {logf.relative_to(ROOT)}")
        if on_start:
            on_start(key, logf, base, eta_ts)
        timeout = int(os.environ.get("EA_ITEM_TIMEOUT", "1800"))
        t0 = time.time()
        rc = self._run_session(cmd, logf, key, timeout, stream=stream, est=est)
        elapsed = time.time() - t0
        text = logf.read_text(errors="replace")
        limited = rc != 0 and LIMIT_RE.search(text[-4000:]) is not None
        if limited or self.stopping:
            undo_attempt(key)  # 止めたセッションの試行は数えない
            self.save_wip(key)
            return ("limited" if limited else "stopped"), key
        if rc == 0:
            record_duration(kind, elapsed)
        self.commit_questions(key)
        # 印は取り込みのあとで外す
        self.save_wip(key, release=False)  # finish まで行かなかった変更があれば WIP に
        taken = integrate(quiet=True)
        self.release(key)
        left = not_integrated(main_branch(), f"loop/w{self.i}")
        if not left:
            self.sync_reports()
        log(f"終了 {key} rc={rc}（{fmt_dur(elapsed)}）" + (f"、{taken}件を取り込んだ" if taken else ""))
        if left and main_dirty():
            return "unintegrated", key
        return "done", key


def kill_group(pid: int, proc=None):
    """プロセスグループごと止める（claude が起こした子も）。自分の子なら proc を渡す（ゾンビを生きていると見ないため）。"""
    alive = (lambda: proc.poll() is None) if proc else (lambda: pid_alive(pid))
    try:
        os.killpg(pid, signal.SIGTERM)
    except OSError:
        return
    for _ in range(20):
        if not alive():
            return
        time.sleep(0.5)
    try:
        os.killpg(pid, signal.SIGKILL)
    except OSError:
        pass


def undo_attempt(key: str):
    f = STATE / "attempts" / key.replace("/", "__")
    try:
        n = int(f.read_text()) - 1
    except (OSError, ValueError):
        return
    if n <= 0:
        f.unlink(missing_ok=True)
    else:
        f.write_text(str(n))


# ---------- drive ----------

def parse_duration(v: str) -> int:
    """3h、90m、1h30m、5400（秒）。"""
    if re.fullmatch(r"\d+", v):
        return int(v)
    m = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?", v)
    if not m or not any(m.groups()):
        sys.exit(f"--timeout の形が読めない: {v}（3h、90m、1h30m、秒）")
    return int(m.group(1) or 0) * 3600 + int(m.group(2) or 0) * 60


def opt(args, name):
    """--name=value か --name value。"""
    for n, a in enumerate(args):
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
        if a == name and n + 1 < len(args):
            return args[n + 1]
    return None


def slice_flag(slice_id: str) -> str:
    r = subprocess.run([sys.executable, str(ROOT / "scripts" / "migrate.py"), "flag", slice_id], cwd=ROOT,
                       capture_output=True, text=True)
    return r.stdout.strip()


def register(controller: Path, entries=None) -> str:
    """どのスライスにもないコントローラーを、slice.json を置いてスライスにする（主ツリーのブランチにコミットする）。
    entries を渡すと、そのアクションだけを入口（legacy_entries）にする（ほかのスライスがすでに一部を持っているとき）。"""
    from ea import SLICES_DIR, all_slices
    nums = [int(m.group(1)) for s in all_slices() if (m := re.match(r"S(\d+)-", s))]
    stem = re.sub(r"_api_v\d+$", "", controller.stem, flags=re.I)
    name = stem.lower().replace("_", "-")
    taken = {s.split("-", 1)[1] for s in all_slices() if "-" in s}
    for suffix in ("", "-web", "-rest", *(f"-rest{n}" for n in range(2, 10))):
        if name + suffix not in taken:  # 同じ名前のスライスがある（例: Customers.php と Customers_api_v1.php）
            name += suffix
            break
    sid = f"S{max(nums, default=0) + 1:02d}-{name}"
    d = SLICES_DIR / sid
    d.mkdir(parents=True)
    meta = {"slice": sid, "endpoints": [], "legacy_files": [controller.name], "tests": [], "mutate": [], "scenarios": []}
    if entries:
        meta["order"] = f"{controller.name} のうち、ほかのスライスに入っていないアクション: {', '.join(entries)}。"
        meta["legacy_entries"] = list(entries)
    (d / "slice.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    what = f"{controller.name} の {', '.join(e.split('::')[-1] for e in entries)}" if entries else controller.name
    cmd_commit([f"ai-workflow: スライス {sid} を登録する（{what}）", str(d.relative_to(ROOT))])
    log(f"登録: {what} → {sid}（次の仕事はシナリオを書くこと）")
    return sid


def controllers_in_spec(spec: str) -> list:
    """--slices の指定のうち、legacy のコントローラーのファイル名だったものの Path。"""
    from ea import LEGACY_CONTROLLERS, all_slices
    out = []
    for t in (x.strip() for x in spec.split(",")):
        if not t or t in all_slices() or re.fullmatch(r"S?\d+|_shared", t):
            continue
        name = (t if t.endswith(".php") else t + ".php").lower()
        hit = [p for p in LEGACY_CONTROLLERS.rglob("*.php") if p.name.lower() == name] if LEGACY_CONTROLLERS.is_dir() else []
        if hit and hit[0] not in out:
            out.append(hit[0])
    return out


def uncovered_entries(controller: Path, slices: list) -> list:
    """コントローラーの public なアクションのうち、どのスライスの入口にも入っていないもの（Booking::index の形）。
    legacy の地図が作れなければ空（登録しない）。"""
    import scan_legacy
    from ea import load_json, SLICES_DIR
    data = scan_legacy.load_map()
    if not data:
        return []
    cls = next((c["name"] for c in data["classes"]
                if c["file"].startswith("controllers/") and Path(c["file"]).name == controller.name), None)
    if cls is None:
        return []
    pub = [s["id"] for s in data["symbols"] if s.get("class") == cls and s.get("public") and not s["name"].startswith("__")]
    covered = set()
    for s in slices:
        meta = load_json(SLICES_DIR / s / "slice.json", {}) or {}
        covered |= set(scan_legacy.entries_for(data, meta))
    return [e for e in pub if e not in covered]


def cmd_drive(args):
    global _LOG_PREFIX
    stop_arg = next((a for a in args if a == "--stop" or a.startswith("--stop=")), None)
    if stop_arg is not None:
        target = stop_arg.split("=", 1)[1] if "=" in stop_arg else None
        return drive_stop(target)
    spec, tmo = opt(args, "--slices"), opt(args, "--timeout")
    if not spec or not tmo:
        sys.exit("使い方: ./z-drive --slices=<コントローラー,...> --timeout=<3h|90m> [--provider=claude|gemini] [--prompt=<追加指示>] [--prompt-file=<ファイル>] [--background]\n"
                 "       ./z-drive --stop[=pid|wN]")
    prov_raw = (opt(args, "--provider") or "claude").lower()
    provider = PROVIDERS.get(prov_raw)
    if not provider:
        sys.exit(f"DRIVE: --provider は claude か gemini（指定: {prov_raw}）")
    extra_parts = []
    if p_text := opt(args, "--prompt"):
        extra_parts.append(p_text.strip())
    if p_file := opt(args, "--prompt-file"):
        pf = Path(p_file)
        if not pf.is_file():
            sys.exit(f"DRIVE: --prompt-file が見つからない: {p_file}")
        extra_parts.append(pf.read_text(encoding="utf-8").strip())
    extra_prompt = "\n\n".join(p for p in extra_parts if p)
    timeout = parse_duration(tmo)
    worker_id, _locks = acquire_worker()
    if worker_id is None:
        sys.exit(f"DRIVE: 空いているスロット（1..{MAX_WORKERS}）がない。止めるなら ./z-drive --stop")
    _LOG_PREFIX = f"[w{worker_id}] "
    if main_dirty():
        sys.exit("DRIVE: 主ツリーに未コミットの変更がある（取り込めないので始めない）。コミットするか戻してから流す")

    resolved, unknown = resolve_slices([t for t in spec.split(",") if t.strip()])
    if unknown:
        sys.exit("DRIVE: スライスにもコントローラーにも当たらない: " + ", ".join(unknown))
    slices = []
    for s in resolved:
        sid = register(s) if isinstance(s, Path) else s
        if sid not in slices and sid != SHARED:  # _shared は指定しなくても仕事の切れ目ごとに見る
            slices.append(sid)
    # コントローラーの一部だけがスライスになっているとき（例: Booking.php の空き時間だけ S15）、残りのアクションを登録する
    for ctl in controllers_in_spec(spec):
        owners = [s for s in slices if ctl.name in (load_json(SLICES_DIR / s / "slice.json", {}) or {}).get("legacy_files", [])]
        if owners and (rest := uncovered_entries(ctl, owners)):
            sid = register(ctl, rest)
            slices.append(sid)

    w = Worker(worker_id=worker_id, provider=provider, extra_prompt=extra_prompt)
    deadline = time.time() + timeout
    state_f = STATE / f"drive-w{worker_id}.json"
    state = {"worker": worker_id, "pid": os.getpid(), "since": time.time(), "deadline": deadline,
             "slices": slices, "provider": provider, "item": None}
    if extra_prompt:
        state["extra_prompt"] = extra_prompt
    write_json(state_f, state)

    def on_start(key, logf, _base, eta_ts=None):
        state.update(item=key, log=str(logf.relative_to(ROOT)), item_since=time.time(), eta=eta_ts)
        write_json(state_f, state)

    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, lambda *_: w.stop())

    ends = {"limited": "usage limit", "stopped": "止められた",
            "unintegrated": f"主ツリーに未コミットの変更ができて取り込めない（loop/w{worker_id} に残した）"}

    def halt_reason():
        if w.stopping:
            return "止められた"
        if time.time() >= deadline:
            return "時間切れ（--timeout）"
        return None

    shared = {"sessions": 0, "taken": {}, "skip": False}

    def run_shared():
        """共通の仕事（_shared）があれば、スライスの仕事より先に片付ける。仕事の切れ目ごとに呼ぶので、
        drive の途中で増えたもの（人間が規則を変えた、全体への問いに答えた、共通コードが落ちた）もここで拾う。
        ほかの z-drive が SHARED_BLOCKING の共通の仕事をしていれば、終わるまで待つ。
        戻り値は drive を終える理由（続けるなら None）。"""
        waiting = None
        while True:
            if halt_reason():
                return halt_reason()
            other = shared_claimed_elsewhere(os.getpid())
            if other:
                if item_kind(other) not in SHARED_BLOCKING:
                    return None  # レビューなどは待たずにスライスの仕事を進める
                if waiting != other:
                    set_phase("wait")
                    log(f"ほかの z-drive が共通の仕事 {other} をしているので、終わるまでスライスの仕事を待つ")
                    set_phase("drive")
                    waiting = other
                for _ in range(WAIT_POLL):
                    if halt_reason():
                        break
                    time.sleep(1)
                continue
            if waiting:
                log(f"共通の仕事 {waiting} が終わった。続ける")
                waiting = None
            if shared["skip"] or not w.peek(SHARED):
                return None
            res, key = w.run_one(SHARED, on_start)
            state.update(item=None, eta=None)
            write_json(state_f, state)
            if res == "none":
                return None
            shared["sessions"] += 1
            if res in ends:
                return ends[res]
            shared["taken"][key] = shared["taken"].get(key, 0) + 1
            if shared["taken"][key] >= MAX_TAKES:
                log(f"{key} を {MAX_TAKES} 回取ったが状態から消えないので、この drive では共通の仕事を飛ばす")
                shared["skip"] = True
                return None

    extra_note = f" 追加指示={extra_prompt.splitlines()[0][:50]!r}" if extra_prompt else ""
    log(f"DRIVE: 開始 pid={os.getpid()} worker=w{worker_id} provider={provider} 終わり={datetime.fromtimestamp(deadline):%m-%d %H:%M} "
        f"スライス={', '.join(slices) or '（_shared だけ）'}{extra_note}")
    results = {}
    end_reason = None
    try:
        if not w.setup():
            sys.exit("DRIVE: worktree かスロットを起こせない")
        integrate(quiet=True)  # 前の drive が取り込めずに残したもの
        end_reason = run_shared()
        for qi, s in enumerate(slices):
            if end_reason:
                break
            state.update(pending_slices=slices[qi + 1:])
            write_json(state_f, state)
            taken = {}
            sessions = 0
            while True:
                end_reason = halt_reason() or run_shared()
                if end_reason:
                    break
                if s in busy_slices(os.getpid()):
                    log(f"{s}: ほかの z-drive が実行中なので飛ばす")
                    break
                res, key = w.run_one(s, on_start)
                state.update(item=None, eta=None)
                write_json(state_f, state)
                if res == "none":
                    break
                sessions += 1
                if res in ends:
                    end_reason = ends[res]
                    break
                taken[key] = taken.get(key, 0) + 1
                if taken[key] >= MAX_TAKES:
                    log(f"{key} を {MAX_TAKES} 回取ったが状態から消えないので、{s} を飛ばす")
                    break
            results[s] = (sessions, slice_flag(s))
            log(f"{s}: セッション {sessions} 件。いま: {results[s][1] or '-'}")
        if not end_reason:
            end_reason = run_shared() or "指定したスライスを一巡した"  # 最後のスライスの途中で増えた共通の仕事
    finally:
        state_f.unlink(missing_ok=True)
    log(f"DRIVE: 終了（{end_reason}）")
    if shared["sessions"]:
        print(f"  {SHARED}: セッション {shared['sessions']} 件、{slice_flag(SHARED) or '-'}")
    for s in slices:
        if s not in results:
            results[s] = (0, slice_flag(s) + "（手を付けていない）")
        print(f"  {s}: セッション {results[s][0]} 件、{results[s][1] or '-'}")


def drive_stop(target=None):
    running = active_drives()
    if target:
        t = target.lstrip("w")
        running = [d for d in running if str(d.get("pid")) == target or str(d.get("worker")) == t]
    if not running:
        print("DRIVE: 動いていない")
        return
    for d in running:
        try:
            os.kill(int(d["pid"]), signal.SIGTERM)
        except OSError:
            pass
    for _ in range(120):
        if not any(pid_alive(d["pid"]) for d in running):
            break
        time.sleep(0.5)
    stopped = ", ".join(f"w{d.get('worker', 1)} pid {d['pid']}" for d in running)
    print(f"DRIVE: 止めた（{stopped}）。作業中だった変更は WIP に残り、次の drive が続きから始める")


def cmd_commit(args):
    if len(args) < 2:
        sys.exit("使い方: loop.py commit <メッセージ> <パス>…")
    with _integrate_lock, open(STATE / "integrate.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        git("add", "-A", "--", *args[1:], check=True)
        if git("diff", "--cached", "--quiet", "--", *args[1:]).returncode != 0:
            git("commit", "-q", "-m", args[0], "--", *args[1:], check=True)
            print(f"COMMIT: {git('rev-parse', '--short', 'HEAD').stdout.strip()} {args[0]}")


def main():
    global STATE
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    STATE = shared_state_dir()
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd == "drive" and ROOT.resolve() != main_dir().resolve():
        sys.exit("drive は主ツリーで流す（worktree の中では流さない）")
    if cmd == "drive":
        cmd_drive(args)
    elif cmd == "integrate":
        integrate()
    elif cmd == "commit":
        cmd_commit(args)
    else:
        sys.exit(f"不明なコマンド: {cmd}")


if __name__ == "__main__":
    main()
