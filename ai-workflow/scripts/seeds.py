#!/usr/bin/env python3
"""仮想データ（data/contracts/seeds/<名前>.json）を legacy の DB に入れる SQL を作る。

使い方:
  seeds.py list                     仮想データの一覧（名前、説明、表ごとの行数）
  seeds.py names <slice>            そのスライスの slice.json の seeds
  seeds.py sql <名前...>            legacy に入れる SQL を出す
  seeds.py sql --slice <slice>      そのスライスの seeds の SQL を出す（seeds がなければ空）

ファイルの形（legacy の表と列の名前で書く。target の seeder LegacyFixtureSeeder が target の表に読み替える）:
  {"description": "...", "tables": {"ea_users": [{"id": 100, ...}, ...], "ea_user_settings": [...]}}
- 表は書いた順に入れる（ea_users を ea_user_settings より前に）。
- 行に "_repeat": N があれば N 行に増やす。i を 1..N として、文字列の "{i}" を i に、整数の id を id + i - 1 にする。
- console install と target の DatabaseSeeder が作る行（id 1〜3、設定）と重ならない id を使う（100 以上）。
- パスワードは legacy と target が同じ bcrypt で読めるので、ea_user_settings.password に bcrypt のハッシュを書く
  （php -r 'echo password_hash("pass", PASSWORD_BCRYPT), "\\n";'）。target は users.password にも同じ値を入れる。
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ea import SEEDS_DIR, load_slice  # noqa: E402


def load(name: str) -> dict:
    f = SEEDS_DIR / f"{name}.json"
    if not f.is_file():
        sys.exit(f"SEEDS: 仮想データがない: {name}（{f.relative_to(SEEDS_DIR.parent.parent.parent)}）")
    return json.loads(f.read_text(encoding="utf-8"))


def expand(rows: list) -> list:
    out = []
    for row in rows:
        n = row.get("_repeat")
        if n is None:
            out.append(row)
            continue
        for i in range(1, int(n) + 1):
            r = {}
            for k, v in row.items():
                if k == "_repeat":
                    continue
                if isinstance(v, str):
                    v = v.replace("{i}", str(i))
                elif k == "id" and isinstance(v, int):
                    v = v + i - 1
                r[k] = v
            out.append(r)
    return out


def tables(names) -> list:
    """[(表, [行...]), ...]（ファイルの順、表の順）。"""
    out = []
    for name in names:
        for t, rows in load(name).get("tables", {}).items():
            out.append((t, expand(rows)))
    return out


def lit(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (dict, list)):
        v = json.dumps(v, ensure_ascii=False)
    return "'" + str(v).replace("\\", "\\\\").replace("'", "''") + "'"


def sql(names) -> str:
    lines = []
    for t, rows in tables(names):
        for r in rows:
            cols = ", ".join(f"`{c}`" for c in r)
            lines.append(f"INSERT INTO `{t}` ({cols}) VALUES ({', '.join(lit(v) for v in r.values())});")
    if not lines:
        return ""
    return "SET NAMES utf8mb4;\nSTART TRANSACTION;\n" + "\n".join(lines) + "\nCOMMIT;\n"


def slice_seeds(slice_id: str) -> list:
    return list(load_slice(slice_id)[0].get("seeds") or [])


def describe() -> list:
    out = []
    for f in sorted(SEEDS_DIR.glob("*.json")):
        d = json.loads(f.read_text(encoding="utf-8"))
        counts = "、".join(f"{t} {len(expand(rows))}行" for t, rows in d.get("tables", {}).items())
        out.append(f"{f.stem}: {d.get('description', '')}（{counts}）")
    return out


def main():
    a = sys.argv[1:]
    if not a:
        print(__doc__, file=sys.stderr)
        sys.exit(2)
    if a[0] == "list":
        print("\n".join(describe()) or "（仮想データはない）")
    elif a[0] == "names" and len(a) == 2:
        print(" ".join(slice_seeds(a[1])))
    elif a[0] == "sql" and a[1:2] == ["--slice"] and len(a) == 3:
        sys.stdout.write(sql(slice_seeds(a[2])))
    elif a[0] == "sql":
        sys.stdout.write(sql(a[1:]))
    else:
        print(__doc__, file=sys.stderr)
        sys.exit(2)


if __name__ == "__main__":
    main()
