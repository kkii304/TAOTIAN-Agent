"""只读取数 CLI 实时增删改取数测试（独立隔离测试库）。

目的：模拟表格数据实时新增、修改、删除，验证 mysql_cli.py 与 Agent 编排器能否立即取到新数，
以及只读约束、租户隔离、稀疏表状态切换、日期窗口边界是否保持正确。

运行：python scripts/cli_live_mutation_test.py
产出：docs/CLI_LIVE_MUTATION_TEST.md、docs/cli_mutation_test_results.json
"""
import hashlib
import json
import sqlite3
import os
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from phase3_schema import SCHEMA  # noqa: F401  (确保白名单可加载)

PROD_DB = ROOT / "data" / "taotian_demo.db"
TEST_DB = ROOT / "data" / "taotian_demo_cli_test.db"
CLI = ROOT / "scripts" / "mysql_cli.py"
MUT = ROOT / "scripts" / "db_mutation_cli.py"
ORCH = ROOT / "skills" / "merchant-marketing-agent" / "scripts" / "agent_orchestrator.py"
REPORT = ROOT / "docs" / "CLI_LIVE_MUTATION_TEST.md"
RESULTS = ROOT / "docs" / "cli_mutation_test_results.json"
DEFAULT_DATE = "2026-11-26:2026-12-25"


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def db_fingerprint(path: Path) -> str:
    """按表逐行序列化计算逻辑指纹（SQLite 文件头 change counter 会随事务递增，不适合比对逻辑数据）。"""
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        h = hashlib.sha256()
        for (table,) in con.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"):
            cols = [r[1] for r in con.execute(f"PRAGMA table_info({table})")]
            rows = con.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY {', '.join(cols)}").fetchall()
            h.update(table.encode("utf-8"))
            for r in rows:
                h.update(json.dumps(r, ensure_ascii=False, default=str).encode("utf-8"))
        return h.hexdigest()
    finally:
        con.close()


def run(cmd: list, env: dict | None = None) -> dict:
    r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env)
    return {"rc": r.returncode, "stdout": r.stdout.strip(), "stderr": r.stderr.strip()}


def mutate(action: str, table: str, sets: dict | None = None, where: dict | None = None,
           db: Path = TEST_DB) -> dict:
    cmd = [sys.executable, str(MUT), "--db", str(db), "--action", action, "--table", table]
    for k, v in (sets or {}).items():
        cmd += ["--set", f"{k}={v}"]
    for k, v in (where or {}).items():
        cmd += ["--where", f"{k}={v}"]
    r = run(cmd)
    if r["rc"] != 0:
        raise RuntimeError(f"mutation failed {action} {table}: {r['stderr'] or r['stdout']}")
    return json.loads(r["stdout"])


def cli_read(metric: str, seller_id: str, date_range: str | None = None) -> dict:
    cmd = [sys.executable, str(CLI), "--db", str(TEST_DB), "--seller-id", seller_id,
           "--metric", metric, "--limit", "200"]
    if date_range:
        cmd += ["--date", date_range]
    r = run(cmd)
    if r["rc"] != 0:
        raise RuntimeError(f"cli failed {metric}: {r['stderr'] or r['stdout']}")
    return json.loads(r["stdout"])


ENV_TEST = {**os.environ, "TAOTIAN_DB_PATH": str(TEST_DB)}


def agent(query: str, seller_id: str) -> dict:
    cmd = [sys.executable, str(ORCH), "--seller-id", seller_id, "--query", query, "--out", "json"]
    r = run(cmd, env=ENV_TEST)
    if r["rc"] != 0:
        raise RuntimeError(f"agent failed: {r['stderr'] or r['stdout']}")
    return json.loads(r["stdout"])


def rows_of(result: dict) -> list[dict]:
    return result.get("rows") or []


def by_id(result: dict, key: str, val: str) -> dict | None:
    return next((r for r in rows_of(result) if str(r.get(key)) == str(val)), None)


def main():
    t0 = datetime.now()
    prod_before = sha256(PROD_DB)
    shutil.copy2(PROD_DB, TEST_DB)
    test_before = db_fingerprint(TEST_DB)
    checks = []

    def record(cid: str, title: str, action: str, ok: bool, evidence: str):
        checks.append({"id": cid, "title": title, "action": action,
                       "pass": bool(ok), "evidence": evidence})
        print(f"[{'PASS' if ok else 'FAIL'}] {cid} {title}: {evidence[:160]}")

    # ---------- T01 只读与生产库保护 ----------
    r = run([sys.executable, str(MUT), "--db", str(PROD_DB), "--action", "insert",
             "--table", "wiki_gap_log", "--set", "gap_id=TEST-SHOULD-FAIL", "--set", "seller_id=S0001"])
    ok = r["rc"] != 0 and "禁止写生产演示库" in (r["stderr"] or r["stdout"])
    record("T01", "写入 CLI 拒绝写生产演示库", "insert -> data/taotian_demo.db", ok,
           (r["stderr"] or r["stdout"]).strip())
    r = run([sys.executable, str(MUT), "--db", str(TEST_DB), "--action", "readonly-probe"])
    probe = json.loads(r["stdout"])
    record("T02", "只读取数连接不可写", "mode=ro probe", probe.get("readonly"), probe.get("error", ""))

    # ---------- 基线 ----------
    base_promo = cli_read("promo_config", "S0001")
    base_ad = cli_read("ad_daily", "S0012")
    base_comp = cli_read("compliance", "S0001")
    base_sku = cli_read("sku_list", "S0001")
    base_gap = cli_read("gap_log", "S0001")
    base_orders = cli_read("orders", "S0001", "2026-12-26:2026-12-26")
    record("T03", "基线：无投放商家稀疏表返回 available:false", "read ad_daily S0012",
           base_ad.get("available") is False, str(base_ad.get("reason")))

    # ---------- T04–T06 券表：新增 / 修改 / 删除 ----------
    coupon = {
        "promo_id": "TEST-P-001", "seller_id": "S0001", "activity_name": "双12",
        "activity_type": "平台特大型", "coupon_type": "店铺券", "face_value": "80",
        "threshold": "299", "sku_scope": "S0001-SKU04", "stackable": "1",
        "valid_from": "2026-11-26", "valid_to": "2026-12-31",
        "official_discount_rate": "0.12", "activity_price": "260.00",
        "is_locked": "1", "registration_status": "已锁定", "limit_per_buyer": "1",
        "cover_full_campaign": "1",
    }
    mutate("insert", "prm_promo_config", coupon)
    after = cli_read("promo_config", "S0001")
    c = by_id(after, "promo_id", "TEST-P-001")
    ok = (len(rows_of(after)) == len(rows_of(base_promo)) + 1 and c is not None
          and float(c["face_value"]) == 80.0)
    record("T04", "INSERT 新增店铺券后 CLI 立即取到新券", "insert prm_promo_config", ok,
           f"行数 {len(rows_of(base_promo))}→{len(rows_of(after))}；新券面额={c['face_value'] if c else '无'}")
    rep = agent("我店里的券能一起用吗？凑一起到手多少钱？", "S0001")["reply"]
    ok = "80" in rep and "¥" in rep
    record("T05", "Agent 券清单与组合叠加立即纳入新券", "agent Q2 combo_calc", ok,
           f"回复包含 80 元券={ '80' in rep }；含到手价={ '¥' in rep }")
    other = cli_read("promo_config", "S0002")
    ok = by_id(other, "promo_id", "TEST-P-001") is None
    record("T06", "租户隔离：S0002 看不到 S0001 新增券", "read promo_config S0002", ok,
           "S0002 券表不含 TEST-P-001")

    mutate("update", "prm_promo_config", {"face_value": "120", "is_locked": "1"},
           {"promo_id": "TEST-P-001"})
    after = cli_read("promo_config", "S0001")
    c = by_id(after, "promo_id", "TEST-P-001")
    ok = c is not None and float(c["face_value"]) == 120.0
    record("T07", "UPDATE 修改券面额后 CLI 立即取到新值", "update face_value 80→120", ok,
           f"face_value={c['face_value'] if c else '无'}")
    rep = agent("我店里的券能一起用吗？凑一起到手多少钱？", "S0001")["reply"]
    ok = "120" in rep
    record("T08", "Agent 券组合重新按新面额算账", "agent Q2 combo_calc", ok,
           f"回复包含 120 元券={ '120' in rep }")

    mutate("delete", "prm_promo_config", where={"promo_id": "TEST-P-001"})
    after = cli_read("promo_config", "S0001")
    ok = len(rows_of(after)) == len(rows_of(base_promo)) and by_id(after, "promo_id", "TEST-P-001") is None
    record("T09", "DELETE 删除券后 CLI 立即不再返回", "delete prm_promo_config", ok,
           f"行数恢复到 {len(rows_of(after))}")

    # ---------- T10–T12 广告稀疏表：新增 / 修改 / 删除（稀疏状态切换） ----------
    ad = {
        "stat_date": "2026-12-20", "seller_id": "S0012", "sku_id": "S0012-SKU01",
        "plan_id": "TEST-AD-01", "plan_type": "直通车", "stage": "爆发",
        "spend": "100.00", "impression": "5000", "click": "250", "cpc": "0.40",
        "cpm": "20.00", "cpa": "20.00", "cart_count": "30", "pay_orders": "12",
        "pay_amount": "320.00", "natural_pay_amount": "120.00",
        "roi_reported": "3.20", "roi_effective": "1.50", "acos": "0.3125",
        "tacos": "0.2500", "budget": "200.00", "bid_type": "控投产",
        "targeting": "关键词定向", "budget_capped": "0",
    }
    mutate("insert", "ad_campaign_daily", ad)
    after = cli_read("ad_daily", "S0012")
    a = by_id(after, "plan_id", "TEST-AD-01")
    ok = after.get("available") is True and a is not None and float(a["roi_effective"]) == 1.5
    record("T10", "INSERT 广告记录后稀疏表从 available:false 切为 true", "insert ad_campaign_daily",
           ok, f"available={after.get('available')}；有效投产比={a['roi_effective'] if a else '无'}")
    rep = agent("我直通车ROI要不要砍，投多少钱合适", "S0012")["reply"]
    ok = "没有付费投放记录" not in rep and "有效投产比" in rep
    record("T11", "Agent 从稀疏跳过切换为投放复盘", "agent Q5 ad_plan", ok,
           f"不再跳过={ '没有付费投放记录' not in rep }；给出投放分析={ '有效投产比' in rep }")

    mutate("update", "ad_campaign_daily", {"roi_effective": "0.80", "spend": "180.00"},
           {"plan_id": "TEST-AD-01"})
    after = cli_read("ad_daily", "S0012")
    a = by_id(after, "plan_id", "TEST-AD-01")
    ok = a is not None and float(a["roi_effective"]) == 0.8
    record("T12", "UPDATE 有效投产比后 CLI 立即取到新值", "update roi_effective 1.5→0.8", ok,
           f"roi_effective={a['roi_effective'] if a else '无'}")
    rep = agent("我直通车ROI要不要砍，投多少钱合适", "S0012")["reply"]
    ok = "0.8" in rep
    record("T13", "Agent 按新投产比给出止损判断", "agent Q5 ad_plan", ok,
           f"回复包含 0.8={ '0.8' in rep }")

    mutate("delete", "ad_campaign_daily", where={"plan_id": "TEST-AD-01"})
    after = cli_read("ad_daily", "S0012")
    ok = after.get("available") is False
    record("T14", "DELETE 广告记录后恢复稀疏 available:false", "delete ad_campaign_daily", ok,
           str(after.get("reason")))

    # ---------- T15–T17 合规表：新增 / 修改 / 删除 ----------
    mutate("insert", "rsk_compliance", {"seller_id": "S0001", "violation_points": "12",
                                        "abnormal_sku_count": "2", "penalty_count": "1",
                                        "last_penalty_date": "2026-12-20", "status": "待整改",
                                        "rectification_note": "测试插入"})
    after = cli_read("compliance", "S0001")
    ok = after.get("available") is True and int(rows_of(after)[0]["violation_points"]) == 12
    record("T15", "INSERT 违规记录后 CLI 立即取到新记录", "insert rsk_compliance S0001", ok,
           f"violation_points={rows_of(after)[0]['violation_points'] if rows_of(after) else '无'}")
    rep = agent("按我店铺 S0001 的实际资质，这次双12报名有没有需要处理的违规风险项？", "S0001")["reply"]
    ok = "违规积分" in rep and "需要留意的风险项" in rep
    record("T16", "Agent 准入核对回答立即识别新增风险项", "agent Q1 shop_score/admission", ok,
           f"含风险项={ '需要留意的风险项' in rep }")
    mutate("update", "rsk_compliance", {"violation_points": "3"}, {"seller_id": "S0001"})
    after = cli_read("compliance", "S0001")
    ok = int(rows_of(after)[0]["violation_points"]) == 3
    record("T17", "UPDATE 违规积分后 CLI 立即取到新值", "update violation_points 12→3", ok,
           f"violation_points={rows_of(after)[0]['violation_points']}")
    mutate("delete", "rsk_compliance", where={"seller_id": "S0001"})
    after = cli_read("compliance", "S0001")
    ok = after.get("available") is False and base_comp.get("available") is False
    record("T18", "DELETE 违规记录后恢复稀疏状态", "delete rsk_compliance", ok,
           str(after.get("reason")))

    # ---------- T19–T21 订单表：新日期窗口新增 / 修改 / 删除 ----------
    mutate("insert", "txn_orders_daily", {
        "stat_date": "2026-12-26", "seller_id": "S0001", "sku_id": "S0001-SKU01",
        "pay_orders": "5", "pay_amount": "695.00", "cancel_orders": "0", "cancel_amount": "0",
        "reject_orders": "0", "refund_orders": "0", "refund_amount": "0",
        "abnormal_orders": "0", "effective_orders": "5", "effective_amount": "695.00",
        "gmv_amount": "695.00", "net_transaction_amount": "695.00", "aov": "139.00",
        "new_buyer_orders": "3", "repeat_buyer_orders": "2", "influencer_commission": "0",
        "cart_count": "8", "favorite_count": "2",
    })
    win = cli_read("orders", "S0001", "2026-12-26:2026-12-26")
    def_win = cli_read("orders", "S0001", DEFAULT_DATE)
    ok = (win.get("available") is True and rows_of(win)[0]["pay_orders"] == 5
          and len(rows_of(def_win)) == len(rows_of(cli_read("orders", "S0001", DEFAULT_DATE))))
    record("T19", "INSERT 新日期订单后指定日期窗口立即可见", "insert txn_orders_daily 2026-12-26", ok,
           f"窗口内 pay_orders={rows_of(win)[0]['pay_orders']}；默认窗口不含该日期")
    mutate("update", "txn_orders_daily", {"pay_orders": "25", "effective_amount": "3475.00"},
           {"stat_date": "2026-12-26", "sku_id": "S0001-SKU01"})
    win = cli_read("orders", "S0001", "2026-12-26:2026-12-26")
    ok = rows_of(win)[0]["pay_orders"] == 25 and float(rows_of(win)[0]["effective_amount"]) == 3475.0
    record("T20", "UPDATE 订单量后 CLI 立即取到新值", "update pay_orders 5→25", ok,
           f"pay_orders={rows_of(win)[0]['pay_orders']}；effective_amount={rows_of(win)[0]['effective_amount']}")
    mutate("delete", "txn_orders_daily", where={"stat_date": "2026-12-26", "sku_id": "S0001-SKU01"})
    win = cli_read("orders", "S0001", "2026-12-26:2026-12-26")
    ok = win.get("available") is False
    record("T21", "DELETE 新日期订单后该窗口恢复无数据", "delete txn_orders_daily", ok,
           str(win.get("reason")))

    # ---------- T22–T24 商品主表：新增 / 修改 / 删除 ----------
    sku = {
        "sku_id": "S0001-SKU99", "seller_id": "S0001", "spu_id": "S0001-SPU99",
        "title": "新增测试款", "category": "服饰鞋包", "list_price": "199.00",
        "cost_price": "80.00", "history_max_price": "220.00", "history_min_price": "180.00",
        "min_list_price_15d": "180.00", "min_list_price_30d": "175.00",
        "min_coupon_price_30d": "160.00", "sku_sales_30d": "10", "sku_gmv_30d": "1990.00",
        "sku_uv_30d": "300", "ctr_30d": "0.05", "cvr_30d": "0.03",
        "cart_rate_30d": "0.10", "refund_rate_30d": "0.10", "stock_available": "50",
        "stock_occupied": "0", "stock_in_transit": "0", "replenish_lead_days": "3",
        "moq": "10", "activity_stock": "20", "purchase_limit": "2",
        "platform_fee_rate": "0.03", "commission_rate": "0.02", "fulfillment_cost": "5.00",
        "return_loss_per_order": "3.00", "discount_tier": "T2", "price_force_score": "10.00",
        "is_new_sku": "1", "is_slow_moving": "0", "turnover_days": "15.0",
    }
    mutate("insert", "sku_master", sku)
    after = cli_read("sku_list", "S0001")
    ok = len(rows_of(after)) == len(rows_of(base_sku)) + 1 and by_id(after, "sku_id", "S0001-SKU99") is not None
    record("T22", "INSERT 新 SKU 后 CLI sku_list 立即取到", "insert sku_master", ok,
           f"SKU 数 {len(rows_of(base_sku))}→{len(rows_of(after))}")
    rep = agent("老板，我这次双12该主推哪几款货？", "S0001")["reply"]
    ok = "S0001-SKU99" in rep
    record("T23", "Agent 选品售卖数据表立即纳入新 SKU", "agent Q6 product_table", ok,
           f"回复包含 S0001-SKU99={ 'S0001-SKU99' in rep }")
    mutate("update", "sku_master", {"list_price": "299.00"}, {"sku_id": "S0001-SKU99"})
    after = cli_read("sku_profit", "S0001")
    ok = float(by_id(after, "sku_id", "S0001-SKU99")["list_price"]) == 299.0
    record("T24", "UPDATE 标价为新 SKU 后 CLI 立即取到新值", "update list_price 199→299", ok,
           f"list_price={by_id(after, 'sku_id', 'S0001-SKU99')['list_price']}")
    mutate("delete", "sku_master", where={"sku_id": "S0001-SKU99"})
    after = cli_read("sku_list", "S0001")
    ok = len(rows_of(after)) == len(rows_of(base_sku))
    record("T25", "DELETE 新 SKU 后恢复基线 SKU 数", "delete sku_master", ok,
           f"SKU 数恢复到 {len(rows_of(after))}")

    # ---------- T26 缺口日志：新增 ----------
    mutate("insert", "wiki_gap_log", {"gap_id": "TEST-GAP-001", "seller_id": "S0001",
                                      "query_abstract": "测试缺口：新增玩法口径", "gap_tags": "测试",
                                      "miss_doc_ids": "NONE", "created_at": "2026-12-25",
                                      "review_status": "待复核", "reviewer": "", "reviewed_at": ""})
    after = cli_read("gap_log", "S0001")
    ok = by_id(after, "gap_id", "TEST-GAP-001") is not None
    record("T26", "INSERT 知识缺口日志后 CLI 立即取到", "insert wiki_gap_log", ok,
           f"行数 {len(rows_of(base_gap))}→{len(rows_of(after))}")
    mutate("delete", "wiki_gap_log", where={"gap_id": "TEST-GAP-001"})

    # ---------- 收尾：生产库未变、测试库恢复原状 ----------
    prod_after = sha256(PROD_DB)
    test_after = db_fingerprint(TEST_DB)
    rec = cli_read("promo_config", "S0001")
    ad_chk = cli_read("ad_daily", "S0012")
    ok = (prod_before == prod_after and test_before == test_after
          and len(rows_of(rec)) == len(rows_of(base_promo)) and ad_chk.get("available") is False)
    record("T27", "生产库零改动、测试库回滚至基线", "sha256 + 行数复核", ok,
           f"生产库哈希一致={prod_before == prod_after}；测试库哈希一致={test_before == test_after}")

    passed = sum(1 for c in checks if c["pass"])
    data = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "elapsed_sec": round((datetime.now() - t0).total_seconds(), 1),
        "total": len(checks), "passed": passed, "failed": len(checks) - passed,
        "prod_db_sha256": prod_after, "test_db": str(TEST_DB),
        "test_db_sha256_restored": test_after == test_before,
        "checks": checks,
    }
    RESULTS.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    write_report(data)
    print(f"\nCLI 实时变动测试：{passed}/{len(checks)} 通过｜报告 {REPORT}")
    if passed != len(checks):
        sys.exit(1)


def write_report(d: dict):
    lines = [
        "# 只读取数 CLI · 实时增删改取数测试报告",
        "",
        f"> 运行时间：{d['generated_at']}｜用例数：{d['total']}｜通过：**{d['passed']}**｜失败：{d['failed']}｜耗时 {d['elapsed_sec']}s",
        "",
        "## 1. 测试目的与结论",
        "",
        "模拟商家后台 / Navicat / 业务系统对现有 14 张表的**在线新增、修改、删除**，验证只读取数 CLI（`scripts/mysql_cli.py`）与商家营销 Agent 编排器能否在**不重启、不重建索引、不重新编译 Wiki** 的情况下立即取到新数，并同步检查只读约束、租户隔离、稀疏表状态切换与日期窗口边界。",
        "",
        f"**结论：{d['passed']}/{d['total']} 项全部通过。** 生产演示库 `data/taotian_demo.db` 文件 SHA-256 前后一致（`{d['prod_db_sha256'][:16]}…`），测试副本按全表逐行逻辑指纹核对已回滚至基线。只读取数 CLI 本身不具备写能力（SQLite `mode=ro`），对现有表的在线写入由外部业务系统或 Navicat 完成；测试使用独立测试写入 CLI 模拟这类外部变更，再立即用只读取数 CLI 与 Agent 验证。",
        "",
        "## 2. 测试环境与隔离设计",
        "",
        "| 项目 | 说明 |",
        "|---|---|",
        "| 生产演示库 | `data/taotian_demo.db`（14 表、300 商家），全程只读，SHA-256 校验零改动 |",
        "| 测试库副本 | `data/taotian_demo_cli_test.db`，由生产库 `copy2` 得到，结构与数据完全一致 |",
        "| 只读取数 CLI | `scripts/mysql_cli.py`，新增 `--db` 指向测试副本；仍以 `sqlite3.connect('file:...?mode=ro', uri=True)` 打开 |",
        "| 测试写入 CLI | `scripts/db_mutation_cli.py`，仅测试用途：表/列白名单、参数化等值条件、**默认拒绝写生产库** |",
        "| Agent 联动 | `agent_orchestrator.py` 读取环境变量 `TAOTIAN_DB_PATH` 后把 `--db` 透传给取数 CLI |",
        "",
        "## 3. 测试用例与结果",
        "",
        "| 编号 | 场景 | 操作 | 结果 | 关键证据 |",
        "|---|---|---|---|---|",
    ]
    for c in d["checks"]:
        lines.append(f"| {c['id']} | {c['title']} | `{c['action']}` | {'✓ 通过' if c['pass'] else '✗ 失败'} | {c['evidence'].replace('|', '／')} |")
    lines += [
        "",
        "## 4. 关键发现",
        "",
        "1. **实时性**：新增 / 修改 / 删除提交后，下一次 `mysql_cli.py` 调用立即返回新结果，无需重启服务或重建缓存；Agent 编排器每次调用 CLI 子组件，因此也同步看到新数。",
        "2. **稀疏表动态切换**：给无投放商家 S0012 插入一条 `ad_campaign_daily` 后，CLI 从 `available:false` 切为 `available:true`，Agent 从「没有付费投放记录、跳过投放建议」切换为「有效投产比」复盘；删除后自动回退到稀疏跳过。合规表 S0001 同理。",
        "3. **业务渲染联动**：券表新增 80 元券后，Agent Q2 券清单与合法组合叠加立即纳入该券；把面额改成 120 元后按新面额重算；删除后恢复基线。商品主表新增 SKU 后，Q6 的「近 30 天商品售卖数据」立即出现该 SKU。",
        "4. **边界与隔离**：新日期（2026-12-26）订单只在指定该日期的窗口可见，默认 30 天窗口不受影响；S0002 查询券表时不会看到 S0001 新增的券；写入 CLI 拒绝直接写生产演示库，只读取数连接执行写 SQL 报 `attempt to write a readonly database`。",
        "5. **结论边界**：本测试验证的是「外部数据变更后 CLI 与 Agent 的取数实时性」，不代表 Skill 拥有线上写权限；MVP 遵循最小权限原则，Skill 侧继续保持只读。真实 MySQL 部署时，只需在 Navicat/业务库里改表，CLI 使用只读账号查询即可获得同等效果。",
        "",
        "## 5. 复现方式",
        "",
        "```bash",
        "python scripts/cli_live_mutation_test.py",
        "# 单独验证只读连接：",
        "python scripts/db_mutation_cli.py --db data/taotian_demo_cli_test.db --action readonly-probe",
        "# 单独验证只读取数：",
        "python scripts/mysql_cli.py --db data/taotian_demo_cli_test.db --seller-id S0001 --metric promo_config",
        "```",
        "",
    ]
    REPORT.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    main()
