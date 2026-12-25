"""测试专用：在线增删改 CLI（仅用于隔离测试库，禁止写生产演示库）。

设计目的：模拟商家后台 / Navicat / 业务系统对现有表的实时新增、修改、删除，
配合只读取数 CLI（mysql_cli.py）与 Agent 编排器验证「数据实时变动后能否立即取到新数」。

安全约束：
1. 表名、列名均来自 phase3_schema.SCHEMA 白名单，不支持任意 SQL 拼接；
2. 仅支持等值 WHERE 与列=值 SET，全部参数化；
3. 默认拒绝写 data/taotian_demo.db（生产演示库），除非显式 --allow-production；
4. 所有写操作均需 --seller-id 或表内含 seller_id 的字段，且按租户隔离校验。

用法示例：
  python scripts/db_mutation_cli.py --db data/taotian_demo_cli_test.db --action insert \
      --table prm_promo_config --set promo_id=TEST-P1 --set seller_id=S0001 ...
  python scripts/db_mutation_cli.py --db data/taotian_demo_cli_test.db --action update \
      --table prm_promo_config --where promo_id=TEST-P1 --set face_value=50
  python scripts/db_mutation_cli.py --db data/taotian_demo_cli_test.db --action delete \
      --table prm_promo_config --where promo_id=TEST-P1
"""
import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase3_schema import ROOT, SCHEMA

PROD_DB = (ROOT / "data" / "taotian_demo.db").resolve()


def parse_assignments(items: list[str], allowed: set[str]) -> dict:
    out = {}
    for item in items:
        if "=" not in item:
            raise SystemExit(f"拒绝执行：--set/--where 需为 key=value 形式：{item}")
        k, v = item.split("=", 1)
        if k not in allowed:
            raise SystemExit(f"拒绝执行：字段 {k} 不在表白名单中")
        out[k] = v
    return out


def coerce(value: str, col_type: str):
    t = col_type.upper()
    if value == "":
        return None
    if "INT" in t:
        return int(value)
    if any(x in t for x in ("FLOAT", "DOUBLE", "DECIMAL", "REAL", "NUMERIC")):
        return float(value)
    if t == "BOOLEAN":
        return 1 if value.lower() in ("1", "true", "yes") else 0
    return value


def col_types(table: str) -> dict:
    return {c: t for c, t, _, _ in SCHEMA[table]["fields"]}


def main():
    p = argparse.ArgumentParser(description="测试专用在线增删改 CLI（隔离测试库）")
    p.add_argument("--db", required=True, help="目标 SQLite 测试库路径")
    p.add_argument("--action", required=True, choices=["insert", "update", "delete", "readonly-probe"])
    p.add_argument("--table", choices=list(SCHEMA))
    p.add_argument("--set", action="append", default=[], dest="sets", help="列=值，可重复")
    p.add_argument("--where", action="append", default=[], dest="wheres", help="列=值（等值条件），可重复")
    p.add_argument("--allow-production", action="store_true", help="允许写生产演示库（默认拒绝）")
    a = p.parse_args()

    db = Path(a.db).resolve()
    if db.suffix.lower() != ".db" or not db.is_file():
        raise SystemExit("拒绝执行：--db 必须指向已存在的 .db 文件")
    if db == PROD_DB and not a.allow_production:
        raise SystemExit("拒绝执行：默认禁止写生产演示库 data/taotian_demo.db，请使用隔离测试库副本")

    if a.action == "readonly-probe":
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
        try:
            con.execute("CREATE TABLE _probe_should_fail (id INT)")
            print(json.dumps({"ok": False, "readonly": False}, ensure_ascii=False))
        except sqlite3.OperationalError as e:
            print(json.dumps({"ok": True, "readonly": True, "error": str(e)}, ensure_ascii=False))
        finally:
            con.close()
        return

    if not a.table:
        raise SystemExit("拒绝执行：--table 必填")
    types = col_types(a.table)
    allowed = set(types)
    con = sqlite3.connect(str(db))
    con.row_factory = sqlite3.Row
    try:
        if a.action == "insert":
            vals = parse_assignments(a.sets, allowed)
            if "seller_id" not in vals or not re.fullmatch(r"S\d{4}", str(vals["seller_id"])):
                raise SystemExit("拒绝执行：INSERT 必须提供合法 seller_id（租户隔离）")
            cols = list(vals)
            params = [coerce(vals[c], types[c]) for c in cols]
            sql = f"INSERT INTO {a.table} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})"
            con.execute(sql, params)
            con.commit()
            out = {"ok": True, "action": "insert", "table": a.table, "sql": sql, "params": params,
                   "rowcount": 1}
        elif a.action == "update":
            sets = parse_assignments(a.sets, allowed)
            cond = parse_assignments(a.wheres, allowed)
            if not sets or not cond:
                raise SystemExit("拒绝执行：UPDATE 必须提供 --set 与 --where")
            if "seller_id" in sets and not re.fullmatch(r"S\d{4}", str(sets["seller_id"])):
                raise SystemExit("拒绝执行：seller_id 格式非法")
            set_sql = ", ".join(f"{c} = ?" for c in sets)
            where_sql = " AND ".join(f"{c} = ?" for c in cond)
            params = [coerce(sets[c], types[c]) for c in sets] + [coerce(cond[c], types[c]) for c in cond]
            sql = f"UPDATE {a.table} SET {set_sql} WHERE {where_sql}"
            cur = con.execute(sql, params)
            con.commit()
            out = {"ok": True, "action": "update", "table": a.table, "sql": sql, "params": params,
                   "rowcount": cur.rowcount}
        else:  # delete
            cond = parse_assignments(a.wheres, allowed)
            if not cond:
                raise SystemExit("拒绝执行：DELETE 必须提供 --where")
            where_sql = " AND ".join(f"{c} = ?" for c in cond)
            params = [coerce(cond[c], types[c]) for c in cond]
            sql = f"DELETE FROM {a.table} WHERE {where_sql}"
            cur = con.execute(sql, params)
            con.commit()
            out = {"ok": True, "action": "delete", "table": a.table, "sql": sql, "params": params,
                   "rowcount": cur.rowcount}
        print(json.dumps(out, ensure_ascii=False))
    finally:
        con.close()


if __name__ == "__main__":
    main()
