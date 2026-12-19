#!/usr/bin/env python3
"""保護ファイルへの AI の変更を、提案として止めて人間の判断（/z-decide）で取り込む。推論は使わない。

保護ファイルは data/contracts/workflow.json の "protected" の "paths" に書く（"dir/" で終わるものはその下の全部）。
人間の承認なしに変えたくない高レベルの資料（基準、AI の権限、方針）を置く。

- 取り込み（loop.py integrate）は、worker のコミットが保護ファイルを変えていれば、その部分を main に入れない。
  保護ファイルの変更だけを提案のコミットにして refs/heads/proposal/<元のコミットの sha 7桁> に置き、
  残り（保護ファイル以外の変更）は main に取り込む。仕事は止まらず、保護ファイルだけが判断を待つ。
- 提案のコミットは「元のコミットの親 + 保護ファイルだけ元のコミットの中身」。取り込むときは cherry-pick なので、
  そのあいだに main が進んでいても3方向で合わせられる。
- status と pending の判断待ちに PROP-<sha 7桁> として並び、`migrate.sh decide PROP-xxxxxxx a|b` で決める。
  a は主ツリーのブランチに取り込んでコミットし、b は捨てる。捨てた変更（patch-id）は覚えておき、
  同じ変更がまた来ても提案にしない。
- 人間が主ツリーで直接コミットしたもの（/z-decide の記録、人間の編集）はこの仕組みを通らない。止めるのは取り込みだけ。

状態: 提案は git の ref（作業ツリーをまたいで見える）。処理済みのコミットと捨てた patch-id は
$GIT_COMMON_DIR/ai-workflow/loop/proposals.json。
"""

import fcntl
import os
import subprocess
import tempfile
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from ea import ROOT, load_json, write_json

WORKFLOW = ROOT / "data" / "contracts" / "workflow.json"
REF_PREFIX = "refs/heads/proposal/"


def git(*args, cwd=None, env=None, input=None, check=False):
    return subprocess.run(["git", *args], cwd=cwd or ROOT, env=env, input=input, capture_output=True, text=True,
                          check=check)


def toplevel() -> Path:
    return Path(git("rev-parse", "--show-toplevel", check=True).stdout.strip())


def prefix() -> str:
    return git("rev-parse", "--show-prefix", check=True).stdout.strip()  # 例: ai-workflow/


def state_dir() -> Path:
    common = git("rev-parse", "--git-common-dir", check=True).stdout.strip()
    d = (ROOT / common).resolve() / "ai-workflow" / "loop"
    d.mkdir(parents=True, exist_ok=True)
    return d


def main_dir() -> Path:
    common = git("rev-parse", "--git-common-dir", check=True).stdout.strip()
    return (ROOT / common).resolve().parent / prefix().rstrip("/")


@contextmanager
def integrate_lock():
    """取り込み（loop.py integrate、loop.py commit）と同じロック。主ツリーのブランチに書くものはこれを取る。"""
    with open(state_dir().parent / "integrate.lock", "w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX)
        yield


def protected() -> dict:
    """保護ファイル（プロジェクトからの相対パス）→ 理由。主ツリーの workflow.json を読む（コミットの側のものは信じない）。"""
    return ((load_json(WORKFLOW, {}) or {}).get("protected") or {}).get("paths") or {}


def is_protected(rel: str, prot=None) -> bool:
    prot = protected() if prot is None else prot
    return any(rel == p or (p.endswith("/") and rel.startswith(p)) for p in prot)


def protected_paths(commit: str, prot=None) -> list:
    """コミットが変えた保護ファイル（リポジトリの先頭からのパス）。"""
    prot = protected() if prot is None else prot
    pre = prefix()
    out = git("diff", "--name-only", "--no-renames", f"{commit}^", commit, cwd=toplevel()).stdout.split("\n")
    return [p for p in out if p.startswith(pre) and is_protected(p[len(pre):], prot)]


def patch_id(commit: str, paths: list) -> str:
    diff = git("diff", "--binary", "--no-renames", f"{commit}^", commit, "--", *paths, cwd=toplevel()).stdout
    r = subprocess.run(["git", "patch-id", "--stable"], input=diff, capture_output=True, text=True, cwd=ROOT)
    return (r.stdout.split() or [""])[0]


def load_state() -> dict:
    st = load_json(state_dir() / "proposals.json", {}) or {}
    return {"handled": st.get("handled", []), "rejected": st.get("rejected", [])}


def save_state(st: dict):
    write_json(state_dir() / "proposals.json", {"handled": st["handled"][-500:], "rejected": st["rejected"][-500:]})


def listing() -> list:
    """判断待ちの提案。古い順。"""
    out = []
    fmt = "%(refname)%09%(objectname)%09%(committerdate:unix)%09%(contents:subject)"
    for line in git("for-each-ref", "--sort=committerdate", f"--format={fmt}", REF_PREFIX).stdout.splitlines():
        ref, sha, at, subj = (line.split("\t") + ["", "", "", ""])[:4]
        short = ref.removeprefix(REF_PREFIX)
        files = git("diff", "--name-only", "--no-renames", f"{sha}^", sha, cwd=toplevel()).stdout.split()
        pre = prefix()
        body = git("log", "-1", "--format=%b", sha).stdout
        why = "\n".join(l for l in body.strip().splitlines() if not l.startswith("Proposal-Of:")).strip()
        out.append({"id": f"PROP-{short}", "ref": ref, "sha": sha, "at": int(at or 0), "why": why,
                    "subject": subj.removeprefix("提案: "),
                    "files": [f[len(pre):] if f.startswith(pre) else f for f in files]})
    return out


def _tree_with(base: str, src: str, paths: list, env_dir: str) -> str:
    """base の木のうち、paths だけを src の中身にした木を作る（作業ツリーと index は触らない）。"""
    top = toplevel()
    env = {**os.environ, "GIT_INDEX_FILE": str(Path(env_dir) / "index")}
    git("read-tree", base, cwd=top, env=env, check=True)
    for p in paths:
        ls = git("ls-tree", src, "--", p, cwd=top).stdout.strip()
        if ls:
            mode, _typ, blob = ls.split("\t")[0].split()
            git("update-index", "--add", "--cacheinfo", f"{mode},{blob},{p}", cwd=top, env=env, check=True)
        else:
            git("update-index", "--force-remove", "--", p, cwd=top, env=env, check=True)
    return git("write-tree", cwd=top, env=env, check=True).stdout.strip()


def _commit_like(commit: str, tree: str, parent: str, msg: str) -> str:
    info = git("log", "-1", "--format=%an%x00%ae%x00%aI", commit).stdout.strip().split("\x00")
    env = {**os.environ, "GIT_AUTHOR_NAME": info[0], "GIT_AUTHOR_EMAIL": info[1], "GIT_AUTHOR_DATE": info[2]}
    return git("commit-tree", tree, "-p", parent, "-F", "-", input=msg, env=env, check=True).stdout.strip()


def _split(commit: str, paths: list):
    """元のコミットを、保護ファイルだけの提案と、保護ファイルを除いた残りの2つのコミットに分ける（どちらも親は元の親）。
    残りが空なら None。"""
    parent = git("rev-parse", f"{commit}^", check=True).stdout.strip()
    with tempfile.TemporaryDirectory() as d:
        prop_tree = _tree_with(parent, commit, paths, d)
    with tempfile.TemporaryDirectory() as d:
        rest_tree = _tree_with(git("rev-parse", f"{commit}^{{tree}}", check=True).stdout.strip(), parent, paths, d)
    subj = git("log", "-1", "--format=%s", commit).stdout.strip()
    body = git("log", "-1", "--format=%b", commit).stdout.strip()
    why = "\n".join(l for l in body.splitlines() if not l.startswith(("Item:", "Co-Authored-By:"))).strip()
    prop_msg = f"提案: {subj.removeprefix('提案: ')}\n\n" + (f"{why}\n\n" if why else "") + f"Proposal-Of: {commit}\n"
    prop = _commit_like(commit, prop_tree, parent, prop_msg)
    parent_tree = git("rev-parse", f"{parent}^{{tree}}", check=True).stdout.strip()
    rest = None
    if rest_tree != parent_tree:
        lines = git("log", "-1", "--format=%B", commit).stdout.rstrip().splitlines()
        at = next((n for n, l in enumerate(lines) if n and l.startswith(("Item:", "Co-Authored-By:"))), len(lines))
        note = [f"保護ファイルの変更は提案 PROP-{commit[:7]} に分けた", ""]
        if at == len(lines):
            note = [""] + note[:1]
        rest_msg = "\n".join(lines[:at] + note + lines[at:]) + "\n"
        rest = _commit_like(commit, rest_tree, parent, rest_msg)
    return prop, rest


def hold(commit: str, paths: list, log=print):
    """integrate から呼ぶ（ロックは呼び手が持つ）。保護ファイルの変更を提案にし、残りを主ツリーのブランチへ取り込む。
    主ツリーの保護ファイルは触らない（人間が書きかけでもよい）。
    戻り値: "taken"（残りを取り込んだ）、"held"（保護ファイルの変更だけだった）、"conflict"（残りが衝突した）。"""
    st = load_state()
    prop, rest = _split(commit, paths)
    pid_ = patch_id(commit, paths)
    known = {patch_id(p["sha"], [prefix() + f for f in p["files"]]) for p in listing()}
    subj = git("log", "-1", "--format=%s", commit).stdout.strip()
    if pid_ in st["rejected"]:
        log(f"PROPOSAL: 前に却下された保護ファイルの変更なので捨てた: {commit[:7]} {subj}")
    elif pid_ in known:
        log(f"PROPOSAL: 同じ変更の提案がもう判断待ちにある: {commit[:7]} {subj}")
    else:
        git("update-ref", REF_PREFIX + commit[:7], prop, check=True)
        rel = ", ".join(p[len(prefix()):] for p in paths)
        log(f"PROPOSAL: 保護ファイルの変更を PROP-{commit[:7]} として止めた（{rel}）: {subj}")

    result = "held"
    if rest:
        r = git("cherry-pick", "--allow-empty", rest)
        if r.returncode == 0:
            result = "taken"
        elif "nothing to commit" in r.stdout + r.stderr or "empty" in r.stdout + r.stderr:
            git("cherry-pick", "--skip")
        else:
            git("cherry-pick", "--abort")  # 取り込む前に戻す（関係のない書きかけは残る）
            result = "conflict"
    if result != "conflict":
        st = load_state()
        st["handled"].append(commit)
        save_state(st)
    return result


def handled() -> set:
    return set(load_state()["handled"])


def find(pid: str):
    short = pid.removeprefix("PROP-")
    return next((p for p in listing() if p["id"] == f"PROP-{short}" or p["sha"].startswith(short)), None)


def decide(pid: str, decision: str, note: str = ""):
    """/z-decide から（migrate.sh decide PROP-xxx a|b）。approved は主ツリーのブランチに取り込み、rejected は捨てる。"""
    p = find(pid)
    if p is None:
        raise SystemExit(f"見つからない: {pid}（判断待ちの提案は scripts/migrate.sh pending）")
    if ROOT.resolve() != main_dir().resolve():
        raise SystemExit("提案の取り込みは主ツリーで流す（worktree の中では流さない）")
    pre = prefix()
    with integrate_lock():
        if decision == "rejected":
            st = load_state()
            st["rejected"].append(patch_id(p["sha"], [pre + f for f in p["files"]]))
            save_state(st)
            git("update-ref", "-d", p["ref"], check=True)
            print(f"DECIDED: {p['id']} 却下（捨てた。同じ変更がまた来ても提案にしない）")
            return
        dirty = git("status", "--porcelain", "--", *p["files"]).stdout.strip()
        if dirty:
            raise SystemExit(f"主ツリーの {', '.join(p['files'])} に未コミットの変更がある。コミットするか戻してから流す")
        r = git("cherry-pick", "--no-commit", p["sha"])
        if r.returncode != 0:
            if git("cherry-pick", "--abort").returncode != 0:
                git("reset", "-q", "--merge")  # 取り込む前に戻す（関係のない書きかけは残る）
            raise SystemExit(f"{p['id']} は主ツリーの今の中身と衝突した（提案のあとで同じところが変わった）。"
                             f"却下（b）して、要るなら AI に作り直させる")
        msg = f"ai-workflow: 提案 {p['id']} を取り込む（{p['subject']}）\n\n"
        if note:
            msg += f"人間の補足: {note}\n"
        msg += f"判断: {datetime.now():%Y-%m-%d} 採用\n"
        if git("diff", "--cached", "--quiet").returncode == 0:
            git("cherry-pick", "--quit")
            print(f"DECIDED: {p['id']} 採用（もう主ツリーと同じだったので、コミットはない）")
        else:
            git("commit", "-q", "--no-verify", "-m", msg, check=True)
            print(f"DECIDED: {p['id']} 採用（{git('rev-parse', '--short', 'HEAD').stdout.strip()} で取り込んだ）")
        git("update-ref", "-d", p["ref"], check=True)


def show(p: dict, max_lines=40) -> str:
    """pending 用: 提案の差分（長ければ先頭だけ）。"""
    diff = git("diff", "--no-renames", f"{p['sha']}^", p["sha"], cwd=toplevel()).stdout.splitlines()
    head = diff[:max_lines]
    if len(diff) > max_lines:
        head.append(f"  …（残り {len(diff) - max_lines} 行。全部は git show {p['ref'].removeprefix('refs/heads/')}）")
    return "\n".join(head)
