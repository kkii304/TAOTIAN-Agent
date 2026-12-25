"""只读取数 CLI：商家经营数据（强制 seller_id 租户隔离 + 稀疏表显式标记）。

用法：
  python scripts/mysql_cli.py --seller-id S0001 --metric sku_profit
  python scripts/mysql_cli.py --seller-id S0001 --metric ad_daily --date 2026-12-01:2026-12-12
  python scripts/mysql_cli.py --seller-id S0001 --metric all_tables
  python scripts/mysql_cli.py --seller-id S0001 --metric sku_list --explain

安全约束：
1. --seller-id 必填且仅允许 S + 4 位数字；所有 SQL 参数化注入 WHERE seller_id = ?
2. 表白名单来自 phase3_schema.SCHEMA，禁止任意表名/列名拼接
3. SQLite 以只读模式打开；MySQL 需只读账号（仅 SELECT）
4. 稀疏表无数据时返回 available:false，禁止补 0 或推断
"""
import argparse
import json
import os
import re
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase3_schema import ROOT, SCHEMA

DB_PATH = Path(os.getenv("TAOTIAN_DB_PATH", str(ROOT / "data" / "taotian_demo.db")))

# metric -> (table, 说明, 是否稀疏)
METRICS = {
    "seller_profile": ("mch_sellers", "商家档案、准入指标、店铺总销量/GMV/访客数", False),
    "sku_list": ("sku_master", "SKU 标价/成本/历史最高最低价/最低价校验基线/库存/费率", False),
    "sku_profit": ("sku_master", "SKU 利润测算输入（含履约与退货损耗）", False),
    "price_history": ("price_history_daily", "逐日标价与普惠券后价（最低价校验）", False),
    "orders": ("txn_orders_daily", "订单、退款、有效订单、GMV 与净成交", False),
    "traffic": ("trf_traffic_daily", "曝光/点击/UV/PV/Visit/DAU/加购/CTR/CVR/公私域", False),
    "promo_config": ("prm_promo_config", "券与活动配置、圈品、官方立减、锁价状态", False),
    "inventory": ("inv_inventory_daily", "可用/活动/占用/在途库存与售罄率", False),
    "ad_daily": ("ad_campaign_daily", "推广计划消耗、报表/有效 ROI、ACOS/TACOS", True),
    "content_daily": ("cnt_content_daily", "素材曝光/点击/疲劳与有效获客成本", True),
    "cashflow": ("fin_cashflow_daily", "结算回款、账期、现金流与广告消耗", False),
    "customer_summary": ("crm_customer_summary", "复购率、CLV、ARPU/ARPPU、RFM", True),
    "compliance": ("rsk_compliance", "违规积分、异常商品与整改状态", True),
    "live_daily": ("live_session_daily", "直播场次 PCU/GPM/投流与退货率", True),
    "gap_log": ("wiki_gap_log", "知识缺口脱敏上报日志", False),
}

SPARSE_HANDLING = {
    "ad_daily": "该商家无付费投放记录；跳过 ROI 止损与预算调度建议，不生成 0 消耗结论",
    "content_daily": "该商家无内容/短视频数据；跳过素材疲劳诊断，不生成 0 点击结论",
    "customer_summary": "该商家缺少客户复购汇总；不输出复购率/CLV 结论，改从订单表按 buyer 口径追问",
    "compliance": "该商家无违规或异常商品记录，可视为风控档案无异常（不推断具体积分）",
    "live_daily": "该商家无直播场次数据；跳过直播 GPM/PCU 复盘",
}


class ReadOnlyDB:
    def __init__(self, backend: str):
        self.backend = backend
        if backend == "sqlite":
            self.con = sqlite3.connect(f"file:{DB_PATH}?mode=ro", uri=True)
            self.con.row_factory = sqlite3.Row
            self.ph = "?"
        else:
            try:
                import pymysql
            except ImportError as e:
                raise SystemExit("MySQL 后端需要安装 pymysql；当前可先用默认 sqlite demo 库。") from e
            self.con = pymysql.connect(
                host=os.getenv("MYSQL_HOST", "127.0.0.1"),
                user=os.getenv("MYSQL_USER", "readonly"),
                password=os.getenv("MYSQL_PASSWORD", ""),
                database=os.getenv("MYSQL_DB", "taotian_demo"),
                charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor,
            )
            self.ph = "%s"

    def query(self, sql: str, params: list):
        cur = self.con.cursor()
        cur.execute(sql, params)
        rows = cur.fetchall()
        return [dict(r) for r in rows]

    def close(self):
        self.con.close()


def build_sql(metric: str, seller_id: str, date_range: str | None, limit: int, backend: str):
    table, desc, sparse = METRICS[metric]
    ph = "?" if backend == "sqlite" else "%s"
    cols = [c for c, _, _, _ in SCHEMA[table]["fields"]]
    select = ", ".join(f"`{c}`" if backend == "mysql" else c for c in cols)
    where = ["seller_id = " + ph]
    params = [seller_id]
    if "stat_date" in cols and date_range:
        start, end = date_range.split(":")
        where.append("stat_date BETWEEN " + ph + " AND " + ph)
        params += [start, end]
    order = "stat_date DESC" if "stat_date" in cols else (cols[0] + " DESC")
    sql = f"SELECT {select} FROM {table} WHERE {' AND '.join(where)} ORDER BY {order} LIMIT {ph}"
    params.append(limit)
    return sql, params, table, desc, sparse


def main():
    p = argparse.ArgumentParser(description="商家经营数据只读取数 CLI（强制 seller_id 隔离）")
    p.add_argument("--seller-id", required=True, help="商家ID，格式 S0001")
    p.add_argument("--metric", required=True, choices=list(METRICS) + ["all_tables"],
                   help="取数指标")
    p.add_argument("--date", help="日期范围 YYYY-MM-DD:YYYY-MM-DD（仅日粒度表生效）")
    p.add_argument("--limit", type=int, default=100)
    p.add_argument("--backend", choices=["sqlite", "mysql"], default="sqlite")
    p.add_argument("--db", help="SQLite 数据库路径（默认 data/taotian_demo.db 或环境变量 TAOTIAN_DB_PATH；仍以只读模式打开）")
    p.add_argument("--explain", action="store_true", help="只打印 SQL 与口径，不执行")
    p.add_argument("--format", choices=["json", "csv"], default="json")
    args = p.parse_args()

    global DB_PATH
    if args.db:
        candidate = Path(args.db).resolve()
        if candidate.suffix.lower() != ".db" or not candidate.is_file():
            raise SystemExit("拒绝执行：--db 必须指向已存在的 .db 文件")
        DB_PATH = candidate
    if not re.fullmatch(r"S\d{4}", args.seller_id):
        raise SystemExit("拒绝执行：--seller-id 必须为 S + 4 位数字（租户隔离校验失败）")
    if args.date and not re.fullmatch(r"\d{4}-\d{2}-\d{2}:\d{4}-\d{2}-\d{2}", args.date):
        raise SystemExit("拒绝执行：--date 格式应为 YYYY-MM-DD:YYYY-MM-DD")

    db = ReadOnlyDB(args.backend)
    try:
        if args.metric == "all_tables":
            rows = []
            for t, s in SCHEMA.items():
                cols = [c for c, _, _, _ in s["fields"]]
                idx = cols.index("seller_id")
                ph = db.ph
                sql = f"SELECT COUNT(*) AS cnt FROM {t} WHERE seller_id = {ph}"
                cnt = db.query(sql, [args.seller_id])[0]["cnt"]
                rows.append({"table": t, "dir": s["dir"], "sparse": s["sparse"], "rows": cnt})
            out = {"seller_id": args.seller_id, "tenant_isolation": f"seller_id={args.seller_id}",
                   "tables": rows}
            print(json.dumps(out, ensure_ascii=False, indent=2))
            return

        sql, params, table, desc, sparse = build_sql(
            args.metric, args.seller_id, args.date, args.limit, args.backend)
        base = {
            "seller_id": args.seller_id, "metric": args.metric,
            "tenant_isolation": f"WHERE seller_id = {db.ph} (参数化注入)",
            "sql": sql, "params": params,
            "source_tables": [table], "description": desc, "sparse": sparse,
        }
        if args.explain:
            print(json.dumps({**base, "executed": False}, ensure_ascii=False, indent=2))
            return

        rows = db.query(sql, params)
        if not rows:
            if sparse:
                out = {**base, "available": False, "rows": [],
                       "reason": "该商家在稀疏表中无记录（未开展此项业务）",
                       "handling": SPARSE_HANDLING[args.metric]}
            else:
                out = {**base, "available": False, "rows": [],
                       "reason": "该商家在指定条件下无数据（不得补0或编造）",
                       "handling": "先追问商家确认口径或日期范围，禁止默认填充"}
        else:
            out = {**base, "available": True, "row_count": len(rows), "rows": rows}
        if args.format == "csv" and rows:
            import csv as _csv
            w = _csv.DictWriter(sys.stdout, fieldnames=list(rows[0].keys()), lineterminator="\n")
            w.writeheader()
            w.writerows(rows)
        else:
            print(json.dumps(out, ensure_ascii=False, indent=2))
    finally:
        db.close()


if __name__ == "__main__":
    main()
