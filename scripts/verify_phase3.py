"""阶段 3 自检：数据一致性、租户隔离、稀疏性、异常样本、CLI 安全与黄金答案。"""
import csv
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase3_schema import ROOT, SCHEMA
from pricing_calc import run_case
from gen_phase3_data import ANOMALY

DB = ROOT / "data" / "taotian_demo.db"
con = sqlite3.connect(DB)
con.row_factory = sqlite3.Row
report = {"checks": {}}

# 1. CSV 与 SQLite 行数一致
csv_ok, diffs = True, []
for t, s in SCHEMA.items():
    p = ROOT / "data" / "mysql" / s["dir"] / f"{t}.csv"
    with p.open(encoding="utf-8", newline="") as f:
        n_csv = sum(1 for _ in csv.reader(f)) - 1
    n_db = con.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    if n_csv != n_db:
        csv_ok = False
        diffs.append((t, n_csv, n_db))
report["checks"]["csv_sqlite_equal"] = {"ok": csv_ok, "diffs": diffs}

# 2. 租户隔离：所有 seller_id 合法
valid_ids = {f"S{i:04d}" for i in range(1, 301)}
bad = []
for t, s in SCHEMA.items():
    idx = [c for c, _, _, _ in s["fields"]].index("seller_id")
    with (ROOT / "data" / "mysql" / s["dir"] / f"{t}.csv").open(encoding="utf-8", newline="") as f:
        r = csv.reader(f)
        next(r)
        for row in r:
            if row[idx] and row[idx] not in valid_ids:
                bad.append((t, row[idx]))
report["checks"]["tenant_ids_valid"] = {"ok": not bad, "violations": bad[:5]}

# 3. 跨表 JOIN 可用性
join_sql = """
SELECT COUNT(*) FROM sku_master k
JOIN txn_orders_daily o ON k.seller_id=o.seller_id AND k.sku_id=o.sku_id
JOIN trf_traffic_daily t ON o.seller_id=t.seller_id AND o.sku_id=t.sku_id AND o.stat_date=t.stat_date
JOIN inv_inventory_daily i ON t.seller_id=i.seller_id AND t.sku_id=i.sku_id AND t.stat_date=i.stat_date
JOIN price_history_daily p ON i.seller_id=p.seller_id AND i.sku_id=p.sku_id AND i.stat_date=p.stat_date
"""
join_cnt = con.execute(join_sql).fetchone()[0]
report["checks"]["multi_table_join"] = {"ok": join_cnt > 0, "joined_rows": join_cnt}

# 4. 稀疏表覆盖
sparse = {}
for t, s in SCHEMA.items():
    if s["sparse"]:
        sparse[t] = con.execute(f"SELECT COUNT(DISTINCT seller_id) FROM {t}").fetchone()[0]
report["checks"]["sparse_coverage"] = sparse

# 5. 异常样本校验
anom = {}
anom["coupon_conflict"] = con.execute(
    "SELECT COUNT(*) FROM prm_promo_config WHERE seller_id IN ('S0001','S0002','S0003','S0004','S0005') "
    "AND coupon_type IN ('店铺券','商品券') AND sku_scope NOT LIKE '全店%'").fetchone()[0]
anom["uncovered_coupon"] = con.execute(
    "SELECT COUNT(*) FROM price_history_daily WHERE seller_id IN ('S0006','S0007','S0008','S0009','S0010') "
    "AND cover_full_campaign=0").fetchone()[0]
anom["min_price_violation"] = con.execute(
    "SELECT COUNT(*) FROM sku_master WHERE seller_id IN ('S0001','S0002') "
    "AND min_list_price_30d < list_price * 0.75").fetchone()[0]
anom["stockout"] = con.execute(
    "SELECT COUNT(*) FROM inv_inventory_daily WHERE seller_id IN ('S0011','S0012') "
    "AND available_stock=0 AND stat_date>='2026-12-05'").fetchone()[0]
anom["high_refund"] = con.execute(
    "SELECT COUNT(*) FROM sku_master WHERE seller_id IN ('S0016','S0017') "
    "AND refund_rate_30d>0.35").fetchone()[0]
anom["roi_inflated"] = con.execute(
    "SELECT COUNT(*) FROM ad_campaign_daily WHERE seller_id IN ('S0021','S0022') "
    "AND roi_reported > roi_effective * 1.5").fetchone()[0]
anom["admission_fail"] = con.execute(
    "SELECT COUNT(*) FROM mch_sellers WHERE seller_id IN ('S0031','S0032','S0033') "
    "AND (pxi_score<60 OR response_rate_3min<60 OR return_refund_rate>=4)").fetchone()[0]
report["checks"]["anomaly_samples"] = {"ok": all(v > 0 for v in anom.values()), "detail": anom}

# 6. CLI 安全测试
import subprocess
def run_cli(*args):
    return subprocess.run([sys.executable, str(ROOT / "scripts" / "mysql_cli.py"), *args],
                          capture_output=True, text=True)
r_bad = run_cli("--seller-id", "S0001 OR 1=1", "--metric", "sku_list")
r_inject = run_cli("--seller-id", "S0001;DROP TABLE sku_master", "--metric", "sku_list")
r_sparse = run_cli("--seller-id", "S0001", "--metric", "ad_daily")
sparse_out = json.loads(r_sparse.stdout)
report["checks"]["cli_security"] = {
    "ok": r_bad.returncode != 0 and r_inject.returncode != 0
          and sparse_out.get("available") is False and bool(sparse_out.get("handling")),
    "bad_id_rejected": r_bad.returncode != 0,
    "injection_rejected": r_inject.returncode != 0,
    "sparse_handled": sparse_out.get("available") is False,
}

# 7. 生成 10 条黄金定价算例（精确判分用）
golden_inputs = [
    dict(name="黄金算例-299平行优惠", list_price=299, cost_price=130, store_coupon=30,
         official_discount_rate=0.15, cross_store_discount=50, platform_fee_rate=0.03,
         fulfillment_cost=4.5, return_loss_per_order=3.0, target_net_margin=0.10),
    dict(name="高毛利健康款", list_price=199, cost_price=60, store_coupon=20,
         official_discount_rate=0.12, cross_store_discount=30, platform_fee_rate=0.03,
         fulfillment_cost=4.0, return_loss_per_order=2.5, target_net_margin=0.10),
    dict(name="薄利危险款", list_price=99, cost_price=62, store_coupon=10,
         official_discount_rate=0.12, cross_store_discount=20, platform_fee_rate=0.03,
         fulfillment_cost=4.5, return_loss_per_order=3.0, target_net_margin=0.08),
    dict(name="确定性亏损款", list_price=89, cost_price=60, store_coupon=15,
         official_discount_rate=0.12, cross_store_discount=20, platform_fee_rate=0.03,
         fulfillment_cost=5.0, return_loss_per_order=4.0, target_net_margin=0.08),
    dict(name="无跨店满减", list_price=259, cost_price=110, store_coupon=25,
         official_discount_rate=0.05, cross_store_discount=0, platform_fee_rate=0.04,
         fulfillment_cost=4.0, return_loss_per_order=3.0, target_net_margin=0.10),
    dict(name="T3档12%立减", list_price=399, cost_price=180, store_coupon=40,
         official_discount_rate=0.12, cross_store_discount=50, platform_fee_rate=0.03,
         fulfillment_cost=6.0, return_loss_per_order=4.5, target_net_margin=0.12),
    dict(name="T1档1%立减", list_price=69, cost_price=28, store_coupon=5,
         official_discount_rate=0.01, cross_store_discount=10, platform_fee_rate=0.02,
         fulfillment_cost=3.5, return_loss_per_order=2.0, target_net_margin=0.10),
    dict(name="高退货类目", list_price=299, cost_price=120, store_coupon=30,
         official_discount_rate=0.10, cross_store_discount=40, platform_fee_rate=0.03,
         fulfillment_cost=6.0, return_loss_per_order=15.0, target_net_margin=0.10),
    dict(name="3C低毛利", list_price=1299, cost_price=1050, store_coupon=50,
         official_discount_rate=0.05, cross_store_discount=100, platform_fee_rate=0.02,
         fulfillment_cost=8.0, return_loss_per_order=5.0, target_net_margin=0.08),
    dict(name="仅官方立减", list_price=159, cost_price=70, store_coupon=0,
         official_discount_rate=0.10, cross_store_discount=0, platform_fee_rate=0.03,
         fulfillment_cost=4.0, return_loss_per_order=2.5, target_net_margin=0.10),
]
golden = []
for c in golden_inputs:
    case = dict(c)
    del case["name"]
    res = run_case(case)["pricing"]
    golden.append({
        "name": c["name"], "input": case,
        "expected": {
            "final_price": res["stack_breakdown"]["final_price"],
            "total_discount_rate": res["stack_breakdown"]["total_discount_rate"],
            "true_gross_margin": res["unit_economics"]["true_gross_margin"],
            "breakeven_roi": res["ad_thresholds"]["breakeven_roi"],
            "decision": res["decision"]["action"],
        },
        "source_doc_ids": res["source_doc_ids"],
    })
(ROOT / "eval" / "golden_pricing_cases.json").write_text(
    json.dumps(golden, ensure_ascii=False, indent=2), encoding="utf-8")
report["golden_cases"] = len(golden)
report["all_ok"] = all(v.get("ok", True) for v in report["checks"].values())
con.close()
print(json.dumps(report, ensure_ascii=False, indent=2))
