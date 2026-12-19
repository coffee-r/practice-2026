#!/usr/bin/env python3
"""AI のループ（scripts/migrate.sh start / stop / integrate の中身）。推論は使わない。

  loop.py start [--workers N]   ループを裏で起こす。すでに動いていれば何もしない（crontab から何度流してもよい）
  loop.py stop                  ループを止める。動いていた worker の作業は WIP として残し、印を外す
  loop.py integrate             worker のブランチ（loop/w*）のコミットを主ツリーのブランチへ取り込む。衝突したら捨てる
  loop.py commit <msg> <path>…  主ツリーのブランチに、取り込みと同じロックの下でコミットする（refresh の採取が使う）
  loop.py run [--workers N]     ループ本体（start が裏で起こす。手で使うのは調べるときだけ）

仕組み（docs/design/REDESIGN.md の案B）:
- ループは状態を持たない。worker は毎回、主ツリーで数秒の sh の工程（`migrate.sh refresh`: 採取、照合、lint）を
  流してから、主ツリーのブランチの先頭から始め、`migrate.sh next` で1件を取り、
  その「実行:」の行のモデルとエフォートで `claude -p` を1件1セッションで起こす。終わったら取り込む。
- 長い sh の工程（4 変異）はループでは流さない。夜間に `migrate.sh mutate --stale` を流す（いつ流すかは利用者が決める）。
- worker i は固定の worktree（var/worktrees/w<i>、ブランチ loop/w<i>）とスロット i（target のコンテナと DB）を使い回す。
- 落ちたセッションの作業（未コミットの変更）は wip/<仕事> のブランチにコミットして残し、同じ仕事を次に取った
  セッションに「前回の続き」として渡す。1日を超えた WIP は捨てる。
- usage limit を見つけたら、全 worker のセッションを止めて待つ。解除の時刻が出ていればそこまで、なければ15分から倍々
  （上限4時間）。止めたセッションの試行は数えない。
- 状態の置き場: $GIT_COMMON_DIR/ai-workflow/（loop.pid、loop.lock、loop/pause.json、loop/w<i>.json、
  attempts/、claims/）。ログは主ツリーの var/loop/。

環境変数:
  EA_WORKERS        worker の数（既定 2、上限 8。スロット 1..8 を使う。9 は人が確かめる用に空けておく）
  EA_ITEM_TIMEOUT   1件の上限（秒、既定 1800）。超えたらセッションを止め、WIP にする
  EA_IDLE_SECONDS   仕事がないときに次を見るまでの間（既定 120）
  CLAUDE_BIN        claude の代わりに使うコマンド（テスト用）
  CLAUDE_SETTINGS   claude -p に --settings で足す設定（任意）。権限は .claude/settings.json（worker の作業ツリーにも入る）。
                    ループにだけ足したい許可があるときに使う
  CLAUDE_ARGS       claude -p に渡す追加の引数（空白で区切る）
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
from datetime import datetime, timedelta
from pathlib import Path

import proposals
from ea import HANDOFF_REL, ROOT

STATE = None  # shared_state_dir() の結果（main で決める）
LOG_DIR = ROOT / "var" / "loop"
MAX_WORKERS = 8
WIP_MAX_AGE = 24 * 3600
BACKOFF_FIRST, BACKOFF_MAX = 15 * 60, 4 * 3600
LIMIT_RE = re.compile(r"usage limit|hit your limit|limit reached|rate limit reached|out of extra usage", re.I)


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
    line = f"{datetime.now():%F %T} {msg}"
    print(line, flush=True)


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


def integrate(quiet=False):
    """loop/w* のコミットのうち、主ツリーのブランチにまだないもの（パッチで比べる）を順に cherry-pick する。
    衝突したらそのブランチの残りを捨てる（worker は次の1件で主ツリーの先頭から始め直し、同じ仕事はまた導かれる）。
    保護ファイル（contracts/policies.json の protected）を変えたコミットは、その部分を提案として止め、
    残りだけを取り込む（scripts/proposals.py。人間が /decide で通す）。
    主ツリーに未コミットの変更（保護ファイルと未追跡のファイルは除く。人間が書きかけでよい）があれば取り込まない。"""
    with _integrate_lock, open(STATE / "integrate.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        prot = proposals.protected()
        dirty = "\n".join(l for l in git("status", "--porcelain", "--untracked-files=no", "--", ".").stdout.splitlines()
                          if not proposals.is_protected(main_rel(l[3:].split(" -> ")[-1]), prot))
        if dirty:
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
                paths = proposals.protected_paths(c, prot)
                if paths:
                    res = proposals.hold(c, paths, log=log)
                    subj = git("log", "-1", "--format=%s", c).stdout.strip()
                    if res == "conflict":
                        dropped.add(c)
                        write_json(dropped_f, sorted(dropped)[-200:])
                        log(f"INTEGRATE: 衝突したので捨てた（保護ファイルの提案は残した）: {b} {c[:7]} {subj}")
                        break
                    if res == "taken":
                        taken += 1
                        log(f"INTEGRATE: 保護ファイルを除いて取り込んだ {b} {c[:7]} {subj}")
                    continue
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


def main_rel(path: str) -> str:
    """git status --porcelain のパス（リポジトリの先頭からの相対）を、プロジェクトからの相対にする。"""
    path, pre = path.strip('"'), proposals.prefix()
    return path[len(pre):] if path.startswith(pre) else path


def not_integrated(target: str, branch: str) -> list:
    """branch のコミットのうち target にまだないもの。保護ファイルを除いて取り込んだもの（パッチが変わるので
    git cherry には残る）は済んだものとして数えない。"""
    done = proposals.handled()
    return [l[2:] for l in git("cherry", target, branch).stdout.splitlines() if l.startswith("+ ") and l[2:] not in done]


# ---------- worker ----------

class Loop:
    def __init__(self, workers: int):
        self.n = workers
        self.stop = threading.Event()
        self.procs = {}  # worker 番号 -> 動いている claude の Popen
        self.interrupted = set()  # ループが止めたセッション（試行を数えない）
        self.lock = threading.Lock()
        self.main = main_dir()

    # 一時停止（usage limit）
    def paused_until(self) -> float:
        p = read_json(STATE / "loop" / "pause.json", {}) or {}
        return float(p.get("until", 0))

    def pause(self, text: str):
        p = read_json(STATE / "loop" / "pause.json", {}) or {}
        until = parse_reset(text)
        backoff = int(p.get("backoff", 0))
        if until is None:
            backoff = min(BACKOFF_MAX, backoff * 2) if backoff else BACKOFF_FIRST
            until = time.time() + backoff
        write_json(STATE / "loop" / "pause.json", {"until": until, "backoff": backoff,
                                                   "since": time.time(), "reason": LIMIT_RE.search(text).group(0)})
        log(f"PAUSE: usage limit。{datetime.fromtimestamp(until):%F %T} まで全員止める")
        self.kill_all()

    def unpause_ok(self):
        # 制限なしで1件終わったら、倍々の待ち時間を戻す
        f = STATE / "loop" / "pause.json"
        if f.exists() and self.paused_until() <= time.time():
            f.unlink(missing_ok=True)

    def kill_all(self):
        with self.lock:
            for i, p in list(self.procs.items()):
                if p.poll() is None:
                    self.interrupted.add(i)
                    kill_group(p.pid, p)

    def wt(self, i: int) -> Path:
        return self.main / "var" / "worktrees" / f"w{i}"

    def proj(self, i: int) -> Path:
        prefix = git("rev-parse", "--show-prefix").stdout.strip().rstrip("/")
        return self.wt(i) / prefix

    def env(self, i: int):
        e = dict(os.environ, EA_SLOT=str(i), EA_CLAIM_PID=str(os.getpid()))
        e.pop("COMPOSE_PROJECT_NAME", None)  # lib.sh がスロットから決める
        return e

    def setup(self, i: int) -> bool:
        wt, branch = self.wt(i), f"loop/w{i}"
        if not (wt / ".git").exists():
            git("worktree", "prune")
            head = git("rev-parse", "HEAD").stdout.strip()
            r = git("worktree", "add", "-q", "-B", branch, str(wt), head)
            if r.returncode != 0:
                log(f"w{i}: worktree を作れない: {r.stderr.strip()}")
                return False
        # legacy/ は .gitignore にあるので worktree に来ない。AI が現行のコードを読めるよう主ツリーのものを指す
        link, src = self.proj(i) / "legacy", self.main / "legacy"
        if src.is_dir() and not link.exists():
            link.symlink_to(src)
        r = subprocess.run([str(self.proj(i) / "scripts" / "slot.sh"), "up"], cwd=self.proj(i), env=self.env(i),
                           capture_output=True, text=True)
        if r.returncode != 0:
            log(f"w{i}: スロットを起こせない: {(r.stderr or r.stdout).strip()[-300:]}")
            return False
        return True

    def commit_questions(self, i: int, key: str):
        """セッションが docs/handoff/ に書いた問い（申し送り）は、仕事が終わっていなくてもコミットして取り込む（人間に届くように）。"""
        proj = self.proj(i)
        if git("status", "--porcelain", "--", HANDOFF_REL, cwd=proj).stdout.strip():
            # 理由やガイドラインの案が欠けていても、人間に届けるほうを優先してコミットする（ログに残すだけ）
            lint = subprocess.run([sys.executable, str(proj / "scripts" / "handoff.py"), "lint"], cwd=proj,
                                  capture_output=True, text=True)
            if lint.returncode:
                log(f"w{i}: 申し送りの欄が足りない（{key}）: {lint.stdout.strip()[:300]}")
            git("add", "-A", "--", HANDOFF_REL, cwd=proj)
            git("commit", "-q", "--no-verify", "-m", f"ai-workflow: 問い（{key}）", "--", HANDOFF_REL, cwd=proj)

    def save_wip(self, i: int, release=True):
        """worker の作業ツリーに変更が残っていれば、wip/<仕事> のブランチにコミットして残す。
        release=False のときは印を外さない（取り込みのあとで外すため）。"""
        st = read_json(STATE / "loop" / f"w{i}.json", {}) or {}
        wt = self.wt(i)
        if not wt.exists():
            return
        key = st.get("item")
        dirty = git("status", "--porcelain", "--", ".", cwd=self.proj(i)).stdout.strip()
        if key and dirty:
            ref = key_ref(key)
            git("add", "-A", "--", ".", cwd=self.proj(i))
            git("commit", "-q", "--no-verify", "-m", f"WIP: {key}\n\nItem: {key}", cwd=self.proj(i))
            git("branch", "-f", ref, "HEAD", cwd=wt)
            git("reset", "-q", "--hard", "HEAD~1", cwd=wt)  # WIP は loop/w<i> に残さない（取り込まれないように）
            log(f"w{i}: 終わらなかった作業を {ref} に残した")
        if key and release:
            self.release(i, key)
        write_json(STATE / "loop" / f"w{i}.json", {"state": "idle", "at": time.time()})

    def release(self, i: int, key: str):
        subprocess.run([sys.executable, str(ROOT / "scripts" / "migrate.py"), "release", key], cwd=ROOT,
                       capture_output=True, env=self.env(i))

    def sync_reports(self, i: int):
        """取り込んだ worker の検証の結果（finish が書いたもの）を主ツリーの var/reports へ写す。
        コードは取り込みで同じになったので、結果もそのまま主ツリーのものとして使える。"""
        src, dst = self.proj(i) / "var" / "reports", self.main / "var" / "reports"
        if not src.exists():
            return
        for d in src.iterdir():
            s, t = d / "summary.json", dst / d.name / "summary.json"
            if d.is_dir() and s.exists() and (not t.exists() or s.stat().st_mtime > t.stat().st_mtime):
                shutil.rmtree(dst / d.name, ignore_errors=True)
                shutil.copytree(d, dst / d.name)
        for f in src.glob("*.json"):
            shutil.copy2(f, dst / f.name)

    def reset(self, i: int):
        base = git("rev-parse", main_branch()).stdout.strip()
        wt = self.wt(i)
        git("checkout", "-q", "-f", "-B", f"loop/w{i}", base, cwd=wt)
        git("clean", "-fdq", "--", ".", cwd=self.proj(i))
        return base

    def take(self, i: int):
        # 仕事は主ツリーで導く（検証の結果 var/reports は主ツリーにある。worker の作業ツリーは毎回まっさらにする）
        # その前に、数秒の sh の工程（採取、照合、lint）で結果の古いスライスを流す。ほかの worker が流していれば飛ばす
        r = subprocess.run([str(self.main / "scripts" / "migrate.sh"), "refresh"], cwd=self.main, env=self.env(i),
                           capture_output=True, text=True, timeout=1800)
        if r.stdout.strip():
            log(f"w{i}: {r.stdout.strip().splitlines()[-1]}")
        r = subprocess.run([str(self.main / "scripts" / "migrate.sh"), "next"], cwd=self.main, env=self.env(i),
                           capture_output=True, text=True)
        out = r.stdout
        m = re.search(r"^ITEM: (\S+)", out, re.M)
        if not m:
            return None, out
        return m.group(1), out

    def restore_wip(self, i: int, key: str) -> str:
        ref = key_ref(key)
        if not git("rev-parse", "--verify", "-q", ref).stdout.strip():
            return ""
        age = time.time() - int(git("log", "-1", "--format=%ct", ref).stdout.strip() or 0)
        if age > WIP_MAX_AGE:
            git("branch", "-D", ref)
            log(f"w{i}: 1日を超えた WIP を捨てた: {ref}")
            return ""
        r = git("cherry-pick", "--no-commit", ref, cwd=self.wt(i))
        if r.returncode != 0:
            git("cherry-pick", "--abort", cwd=self.wt(i))
            git("reset", "-q", "--hard", cwd=self.wt(i))
            git("branch", "-D", ref)
            log(f"w{i}: WIP が主ツリーの先頭と衝突したので捨てた: {ref}")
            return ""
        git("reset", "-q", cwd=self.wt(i))  # 変更は未コミットのまま渡す
        git("branch", "-D", ref)
        return ("\n\n前回の続き: 前のセッションが途中で終わり、その変更が未コミットのまま作業ツリーにある"
                "（git status と git diff で見る）。使えるところは使い、続きから進める。")

    def claude_cmd(self, next_out: str, prompt: str):
        m = re.search(r"^実行: claude -p (.*?)（", next_out, re.M)
        args = shlex.split(m.group(1)) if m else []
        cmd = shlex.split(os.environ.get("CLAUDE_BIN", "claude")) + ["-p", prompt] + args
        if os.environ.get("CLAUDE_SETTINGS"):
            cmd += ["--settings", str(Path(os.environ["CLAUDE_SETTINGS"]).resolve())]
        cmd += shlex.split(os.environ.get("CLAUDE_ARGS", ""))
        return cmd

    def run_one(self, i: int) -> bool:
        """1件を処理する。仕事がなければ False。"""
        base = self.reset(i)
        key, out = self.take(i)
        if key is None:
            return False
        write_json(STATE / "loop" / f"w{i}.json", {"state": "working", "item": key, "at": time.time(), "base": base})
        cont = self.restore_wip(i, key)
        brief = "\n".join(l for l in out.splitlines() if not l.startswith(("実行:", "残り:")))
        prompt = (f"/migrate-item ループから起こされた。仕事はすでに取ってあるので `scripts/migrate.sh next` は流さない。"
                  f"下の ITEM を処理し、最後に `scripts/migrate.sh finish {key}` を流す。\n\n{brief}{cont}")
        cmd = self.claude_cmd(out, prompt)
        LOG_DIR.joinpath("sessions").mkdir(parents=True, exist_ok=True)
        logf = LOG_DIR / "sessions" / f"{datetime.now():%Y%m%d-%H%M%S-%f}-w{i}-{key.replace('/', '__')}.log"
        log(f"w{i}: 着手 {key}（{' '.join(shlex.quote(a) for a in cmd[3:])}）")
        timeout = int(os.environ.get("EA_ITEM_TIMEOUT", "1800"))
        with open(logf, "w") as fh:
            p = subprocess.Popen(cmd, cwd=self.proj(i), env=self.env(i), stdout=fh, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, start_new_session=True)
            with self.lock:
                self.procs[i] = p
            st = read_json(STATE / "loop" / f"w{i}.json", {})
            st["pid"] = p.pid
            st["log"] = str(logf.relative_to(ROOT))  # status がログの場所を出す
            st["model"] = " ".join(cmd[cmd.index("--model") + 1:cmd.index("--model") + 4:2]) if "--model" in cmd else ""
            write_json(STATE / "loop" / f"w{i}.json", st)
            try:
                rc = p.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                kill_group(p.pid, p)
                rc = p.wait()
                log(f"w{i}: {timeout}秒を超えたので止めた: {key}")
            with self.lock:
                self.procs.pop(i, None)
                interrupted = i in self.interrupted
                self.interrupted.discard(i)
        text = logf.read_text(errors="replace")
        limited = rc != 0 and LIMIT_RE.search(text[-4000:]) is not None
        if limited or interrupted:
            undo_attempt(key)
        if limited:
            self.save_wip(i)
            self.pause(text[-4000:])
            return True
        self.commit_questions(i, key)
        # 印は取り込みのあとで外す。先に外すと、まだ主ツリーに入っていない仕事がほかの worker にまた配られる
        self.save_wip(i, release=False)  # finish まで行かなかった変更があれば WIP に
        if interrupted:
            self.release(i, key)
            log(f"w{i}: 止めた: {key}（試行は数えない）")
            return True
        self.unpause_ok()
        taken = integrate(quiet=True)
        self.release(i, key)
        # 自分のコミットがもう主ツリーにあれば結果を写す（別の worker の終わりの取り込みで入った場合も。
        # 写さないと主ツリーに古い FAIL が残り、済んだ仕事がまた配られる）
        if not not_integrated(main_branch(), f"loop/w{i}"):
            self.sync_reports(i)
        log(f"w{i}: 終了 {key} rc={rc}" + (f"、{taken}件を取り込んだ" if taken else ""))
        return True

    def worker(self, i: int):
        if not self.setup(i):
            return
        self.save_wip(i)  # 前のループが落ちたときの残り
        while not self.stop.is_set():
            wait = self.paused_until() - time.time()
            if wait > 0:
                self.stop.wait(min(wait, 60))
                continue
            try:
                worked = self.run_one(i)
            except Exception as exc:  # 1件の失敗でループを止めない
                log(f"w{i}: 例外 {exc!r}")
                self.save_wip(i)
                worked = False
            if not worked:
                self.stop.wait(int(os.environ.get("EA_IDLE_SECONDS", "120")))

    def run(self):
        log(f"LOOP: 開始 pid={os.getpid()} workers={self.n} 取り込み先={main_branch()}")
        for f in (STATE / "loop").glob("w*.json"):
            if int(f.stem[1:]) > self.n:
                f.unlink()  # 前に多めの worker で動かしたときの残り
        for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
            signal.signal(sig, lambda *_: self.stop.set())
        threads = [threading.Thread(target=self.worker, args=(i,), daemon=True) for i in range(1, self.n + 1)]
        for t in threads:
            t.start()
        while not self.stop.is_set() and any(t.is_alive() for t in threads):
            self.stop.wait(5)
        self.stop.set()
        self.kill_all()
        for t in threads:
            t.join(timeout=60)
        log("LOOP: 停止")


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


def parse_reset(text: str):
    """usage limit の文から解除の時刻（epoch）を読む。読めなければ None。"""
    m = re.search(r"\|(\d{10})\b", text)
    if m:
        return float(m.group(1))
    m = re.search(r"resets?\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text, re.I)
    if m:
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if m.group(3):
            h = h % 12 + (12 if m.group(3).lower() == "pm" else 0)
        now = datetime.now()
        t = now.replace(hour=h % 24, minute=mi, second=0, microsecond=0)
        if t <= now:
            t += timedelta(days=1)
        return t.timestamp() + 60
    return None


# ---------- コマンド ----------

def workers_arg(args):
    n = int(os.environ.get("EA_WORKERS", "2"))
    if "--workers" in args:
        n = int(args[args.index("--workers") + 1])
    return max(1, min(MAX_WORKERS, n))


def running_pid():
    pid = (STATE / "loop.pid").read_text().strip() if (STATE / "loop.pid").exists() else ""
    return pid if pid and pid_alive(pid) else None


def cmd_start(args):
    pid = running_pid()
    if pid:
        print(f"LOOP: すでに動いている（pid {pid}）")
        return
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    out = open(LOG_DIR / "loop.log", "a")
    p = subprocess.Popen([sys.executable, str(Path(__file__).resolve()), "run", "--workers", str(workers_arg(args))],
                         cwd=ROOT, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True)
    for _ in range(20):
        time.sleep(0.25)
        pid = running_pid()
        if pid or p.poll() is not None:
            break
    if pid:
        print(f"LOOP: 起こした（pid {pid}、workers {workers_arg(args)}）。ログ: var/loop/loop.log")
    elif p.poll() is not None and p.returncode == 0:
        print("LOOP: すでに動いている（同時に起こされた別の start が先に取った）")
    else:
        sys.exit(f"LOOP: 起こせなかった（var/loop/loop.log）")


def cmd_run(args):
    lk = open(STATE / "loop.lock", "w")
    try:
        fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)  # 持っているあいだだけ動く。2つ目は黙って終わる
    except OSError:
        return
    (STATE / "loop.pid").write_text(str(os.getpid()))
    try:
        Loop(workers_arg(args)).run()
    finally:
        (STATE / "loop.pid").unlink(missing_ok=True)


def cmd_commit(args):
    if len(args) < 2:
        sys.exit("使い方: loop.py commit <メッセージ> <パス>…")
    with _integrate_lock, open(STATE / "integrate.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        git("add", "-A", "--", *args[1:], check=True)
        if git("diff", "--cached", "--quiet", "--", *args[1:]).returncode != 0:
            git("commit", "-q", "-m", args[0], "--", *args[1:], check=True)
            print(f"COMMIT: {git('rev-parse', '--short', 'HEAD').stdout.strip()} {args[0]}")


def cmd_stop(args):
    pid = running_pid()
    if pid:
        os.kill(int(pid), signal.SIGTERM)
        for _ in range(240):
            if not pid_alive(pid):
                break
            time.sleep(0.5)
        print(f"LOOP: 止めた（pid {pid}）")
    else:
        print("LOOP: 動いていない")
    # ループが落ちていた場合の残り: 動いている claude を止め、作業を WIP に、印を外す
    lp = Loop(MAX_WORKERS)
    for f in sorted((STATE / "loop").glob("w*.json")):
        i = int(f.stem[1:])
        st = read_json(f, {}) or {}
        if st.get("pid") and pid_alive(st["pid"]):
            kill_group(int(st["pid"]))
            if st.get("item"):
                undo_attempt(st["item"])
        if st.get("state") == "working":
            lp.save_wip(i)
    if not running_pid():
        (STATE / "loop.pid").unlink(missing_ok=True)  # 落ちたループの残り


def main():
    global STATE
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    STATE = shared_state_dir()
    cmd, args = sys.argv[1], sys.argv[2:]
    if cmd in ("start", "run", "stop") and ROOT.resolve() != main_dir().resolve():
        sys.exit("ループは主ツリーで動かす（worktree の中では動かさない）")
    if cmd == "start":
        cmd_start(args)
    elif cmd == "run":
        cmd_run(args)
    elif cmd == "stop":
        cmd_stop(args)
    elif cmd == "integrate":
        integrate()
    elif cmd == "commit":
        cmd_commit(args)
    else:
        sys.exit(f"不明なコマンド: {cmd}")


if __name__ == "__main__":
    main()
