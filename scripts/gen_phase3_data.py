"""阶段 3 造数脚本：300 家商家 × 14 张表（稀疏表按业务存在性生成）。

产出：
- data/mysql/<分类目录>/<table>.csv  全量 CSV（可直接 LOAD DATA INFILE 导入 MySQL）
- data/taotian_demo.db               SQLite 镜像（供本地 CLI 立即演示）
- data/demo_meta.json                造数元信息、异常样本索引、稀疏分布

固定随机种子 20261225，结果可复现。所有日表口径一致，可跨表 JOIN。
"""
import csv
import json
import random
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from phase3_schema import SCHEMA, ROOT, sqlite_ddl

RNG = random.Random(20261225)
DATES = [date(2026, 11, 26) + timedelta(days=i) for i in range(30)]  # 近30天价格校验 + 双12 + 双旦连档
TODAY = date(2026, 12, 25)
N_SELLERS = 300

CATEGORIES = ["服饰鞋包", "美妆个护", "家居百货", "3C数码", "食品生鲜"]
CAT_CFG = {
    "服饰鞋包": dict(gross=0.55, ret=0.35, ctr=0.050, cvr=0.025, cart=0.12, price=(89, 499), cpc=0.8),
    "美妆个护": dict(gross=0.60, ret=0.12, ctr=0.045, cvr=0.030, cart=0.14, price=(69, 399), cpc=1.1),
    "家居百货": dict(gross=0.45, ret=0.18, ctr=0.040, cvr=0.022, cart=0.10, price=(49, 299), cpc=0.7),
    "3C数码":   dict(gross=0.15, ret=0.08, ctr=0.030, cvr=0.015, cart=0.06, price=(299, 2999), cpc=2.0),
    "食品生鲜": dict(gross=0.30, ret=0.05, ctr=0.055, cvr=0.038, cart=0.16, price=(29, 199), cpc=0.6),
}
TIER = {"T1": 0.01, "T2": 0.05, "T3": 0.12}

# 刻意埋入的评测异常商家（固定 ID，便于评测集精确命中）
ANOMALY = {
    "coupon_conflict": [f"S{i:04d}" for i in range(1, 6)],       # 券圈品重叠冲突
    "uncovered_coupon": [f"S{i:04d}" for i in range(6, 11)],      # 未覆盖周期券（资损陷阱）
    "min_price_violation": [f"S{i:04d}" for i in range(1, 11)],   # 近15/30天最低价违规
    "stockout": [f"S{i:04d}" for i in range(11, 16)],             # 活动期断货
    "high_refund": [f"S{i:04d}" for i in range(16, 21)],          # 退款率>35%
    "roi_inflated": [f"S{i:04d}" for i in range(21, 26)],         # 报表ROI虚高、有效ROI不足保本
    "ctr_cvr_drop": [f"S{i:04d}" for i in range(26, 31)],         # CTR/CVR骤降30%+
    "cash_tight": [f"S{i:04d}" for i in range(26, 31)],           # 现金流紧张
    "admission_fail": [f"S{i:04d}" for i in range(31, 41)],       # 准入不达标
}


def r2(x):
    return round(float(x), 2)


def r4(x):
    return round(float(x), 4)


def factor_for(d: date):
    """活动节奏系数：蓄水 / 双12爆发 / 返场 / 双旦连档"""
    if d <= date(2026, 11, 30):
        return 0.8
    if d <= date(2026, 12, 12):
        return 3.0 if d == date(2026, 12, 12) else 2.2
    if d <= date(2026, 12, 20):
        return 1.0
    return 1.45


def stage_for(d: date):
    if d <= date(2026, 11, 30):
        return "蓄水"
    if d <= date(2026, 12, 12):
        return "爆发"
    if d <= date(2026, 12, 20):
        return "返场"
    return "爆发"


class Writer:
    """同时写 CSV 与 SQLite，按表缓存批量插入"""
    def __init__(self, con):
        self.con = con
        self.files = {}
        self.buffers = {t: [] for t in SCHEMA}
        self.counts = {t: 0 for t in SCHEMA}
        for t, s in SCHEMA.items():
            p = ROOT / "data" / "mysql" / s["dir"] / f"{t}.csv"
            p.parent.mkdir(parents=True, exist_ok=True)
            f = p.open("w", encoding="utf-8", newline="")
            w = csv.writer(f, lineterminator="\n")
            w.writerow([col for col, _, _, _ in s["fields"]])
            self.files[t] = (f, w)

    def add(self, table, row):
        self.files[table][1].writerow(row)
        self.buffers[table].append(tuple(row))
        self.counts[table] += 1
        if len(self.buffers[table]) >= 5000:
            self.flush(table)

    def flush(self, table):
        rows = self.buffers[table]
        if not rows:
            return
        cols = ", ".join(c for c, _, _, _ in SCHEMA[table]["fields"])
        ph = ", ".join("?" for _ in SCHEMA[table]["fields"])
        self.con.executemany(f"INSERT INTO {table} ({cols}) VALUES ({ph})", rows)
        self.buffers[table].clear()

    def close(self):
        for t in SCHEMA:
            self.flush(t)
            self.files[t][0].close()


def build_sellers():
    sellers = []
    for i in range(1, N_SELLERS + 1):
        sid = f"S{i:04d}"
        seg = "小" if i <= 180 else ("中" if i <= 270 else "大")
        cat = CATEGORIES[(i - 1) % len(CATEGORIES)]
        shop_type = "天猫" if (i % 3 != 0) else "淘宝"
        if i % 37 == 0:
            shop_type = "天猫国际"
        reg = date(RNG.randint(2011, 2023), RNG.randint(1, 12), RNG.randint(1, 28))
        pxi = r2(RNG.uniform(68, 96))
        resp = r2(RNG.uniform(65, 98))
        rr = r2(RNG.uniform(0.5, 3.2))
        br = r2(RNG.uniform(0.3, 2.5))
        if sid in ANOMALY["admission_fail"]:
            k = (i - 31) % 3
            if k == 0:
                pxi = r2(RNG.uniform(45, 59))
            elif k == 1:
                resp = r2(RNG.uniform(40, 58))
            else:
                rr = r2(RNG.uniform(4.2, 7.5))
        mult = {"小": 1.0, "中": 4.5, "大": 18.0}[seg]
        uv30 = int(RNG.uniform(800, 3500) * mult)
        gmv30 = r2(uv30 * RNG.uniform(0.55, 1.25) * CAT_CFG[cat]["price"][0] * 0.6)
        sales30 = int(gmv30 / (CAT_CFG[cat]["price"][0] * 0.85))
        pref = "无障碍" if i % 97 == 0 else ("语音" if i % 29 == 0 else ("简化" if i % 11 == 0 else "常规"))
        services = ["运费险", "退货宝", "价保"]
        if i % 4 != 0:
            services.append("货品全站推")
        sellers.append(dict(
            seller_id=sid, seller_name=f"{cat}优选店{i:04d}", shop_type=shop_type, segment=seg,
            main_category=cat, register_date=reg.isoformat(),
            star_level=RNG.choice(["1钻", "2钻", "3钻", "1皇冠", "2皇冠", "品牌旗舰"]),
            pxi_score=pxi, response_rate_3min=resp, return_refund_rate=rr, bad_review_rate=br,
            active_sku_60d=1, shop_total_sales_30d=sales30, shop_gmv_30d=gmv30,
            shop_uv_30d=uv30, shop_dau_30d_avg=int(uv30 / 30 * RNG.uniform(0.7, 1.2)),
            target_net_margin=r4(RNG.uniform(0.05, 0.15)),
            cash_balance=r2(RNG.uniform(2, 20) * mult * 1000),
            enabled_services=",".join(services), accessibility_pref=pref,
        ))
    return sellers


def build_skus(sellers):
    skus = []
    for s in sellers:
        sid = s["seller_id"]
        seg = s["segment"]
        cat = s["main_category"]
        cfg = CAT_CFG[cat]
        n = {"小": RNG.randint(4, 6), "中": RNG.randint(8, 12), "大": RNG.randint(15, 20)}[seg]
        for j in range(1, n + 1):
            sku_id = f"{sid}-SKU{j:02d}"
            lo, hi = cfg["price"]
            price = r2(RNG.uniform(lo, hi))
            gross = cfg["gross"] + RNG.uniform(-0.08, 0.08)
            cost = r2(price * (1 - gross))
            hmax = r2(price * RNG.uniform(1.05, 1.35))
            hmin = r2(price * RNG.uniform(0.72, 0.98))
            min15 = r2(min(price, hmin) * RNG.uniform(0.98, 1.02))
            min30 = r2(min(min15, hmin * RNG.uniform(0.95, 1.0)))
            min_coupon = r2(min30 * RNG.uniform(0.84, 0.96))
            daily_uv = RNG.uniform(25, 120) * {"小": 1.0, "中": 3.5, "大": 12.0}[seg]
            ctr = r4(cfg["ctr"] * RNG.uniform(0.8, 1.25))
            cvr = r4(cfg["cvr"] * RNG.uniform(0.8, 1.25))
            cart_rate = r4(cfg["cart"] * RNG.uniform(0.75, 1.25))
            refund_rate = r4(cfg["ret"] * RNG.uniform(0.7, 1.3))
            if sid in ANOMALY["high_refund"]:
                refund_rate = r4(RNG.uniform(0.36, 0.48))
            sales30 = int(daily_uv * cvr * 30 * 1.4)
            stock = int(sales30 * RNG.uniform(0.5, 1.3) + 30)
            tier = "T3" if price > hi * 0.75 else ("T2" if price > lo * 1.4 else "T1")
            if sid in ANOMALY["min_price_violation"] and j == 1:
                min30 = r2(price * 0.70)
                min_coupon = r2(price * 0.62)
                min15 = r2(price * 0.72)
            skus.append(dict(
                sku_id=sku_id, seller_id=sid, spu_id=f"{sid}-SPU{(j+1)//2:02d}",
                title=f"{cat} 爆款单品 {j:02d}", category=cat,
                list_price=price, cost_price=cost, history_max_price=hmax, history_min_price=hmin,
                min_list_price_15d=min15, min_list_price_30d=min30, min_coupon_price_30d=min_coupon,
                sku_sales_30d=sales30, sku_gmv_30d=r2(sales30 * price * 0.86),
                sku_uv_30d=int(daily_uv * 30), ctr_30d=ctr, cvr_30d=cvr,
                cart_rate_30d=cart_rate, refund_rate_30d=refund_rate,
                stock_available=stock, stock_occupied=int(stock * 0.05),
                stock_in_transit=int(stock * RNG.uniform(0, 0.3)),
                replenish_lead_days=RNG.randint(3, 12), moq=RNG.choice([10, 20, 50, 100]),
                activity_stock=int(stock * 0.35), purchase_limit=RNG.choice([0, 0, 1, 2, 3]),
                platform_fee_rate=r4(RNG.uniform(0.02, 0.05)),
                commission_rate=r4(RNG.uniform(0.0, 0.08)),
                fulfillment_cost=r2(RNG.uniform(3.5, 7.0)),
                return_loss_per_order=r2(RNG.uniform(2.5, 6.0)),
                discount_tier=tier,
                price_force_score=r2(RNG.uniform(-18, 18)),
                is_new_sku=1 if (j == n and RNG.random() < 0.5) else 0,
                is_slow_moving=1 if RNG.random() < 0.08 else 0,
                turnover_days=r2(RNG.uniform(10, 60)),
                _daily_uv=daily_uv,
            ))
    return skus


def make_row(table, data):
    return [data.get(col, "") for col, _, _, _ in SCHEMA[table]["fields"]]


def generate():
    db_path = ROOT / "data" / "taotian_demo.db"
    con = sqlite3.connect(db_path)
    con.execute("PRAGMA synchronous = OFF")
    con.execute("PRAGMA journal_mode = MEMORY")
    # 原地重建表（不涉及删除数据库文件），保证新增字段与 CSV 列顺序完全一致
    for t in SCHEMA:
        con.execute(f"DROP TABLE IF EXISTS {t}")
        con.executescript(sqlite_ddl(t))
    w = Writer(con)

    sellers = build_sellers()
    skus = build_skus(sellers)
    seller_map = {s["seller_id"]: s for s in sellers}
    sku_map = {s["sku_id"]: s for s in skus}
    skus_by_seller = {}
    for s in skus:
        skus_by_seller.setdefault(s["seller_id"], []).append(s)

    for s in sellers:
        w.add("mch_sellers", make_row("mch_sellers", s))
    for s in skus:
        w.add("sku_master", make_row("sku_master", s))

    # ---------- 日粒度表：价格 / 订单 / 流量 / 库存 ----------
    # DAU 为店铺级日活：先累计同店同日各 SKU 的 UV，主循环结束后统一回填
    day_uv = {}
    traffic_pending = []
    for s in skus:
        sid = s["seller_id"]
        seg = seller_map[sid]["segment"]
        cfg = CAT_CFG[s["category"]]
        price = s["list_price"]
        to_price = r2(price * 0.88)  # 叠加优惠后的近似到手价
        refund_rate = s["refund_rate_30d"]
        stock = s["stock_available"]
        for d in DATES:
            ds = d.isoformat()
            f = factor_for(d)
            ctr = s["ctr_30d"] * RNG.uniform(0.9, 1.1)
            cvr = s["cvr_30d"] * RNG.uniform(0.9, 1.1)
            if sid in ANOMALY["ctr_cvr_drop"] and d >= date(2026, 12, 8):
                ctr *= 0.60
                cvr *= 0.65
            impression = max(50, int(s["_daily_uv"] * f * 8 * RNG.uniform(0.85, 1.15)))
            click = max(2, int(impression * ctr))
            uv = max(2, int(click * RNG.uniform(0.82, 0.96)))
            pv = int(uv * RNG.uniform(1.6, 2.8))
            visit = max(1, int(uv * RNG.uniform(0.75, 0.95)))
            bounce = r4(RNG.uniform(0.25, 0.55))
            depth = r2(pv / visit)
            pay_orders = max(0, int(uv * cvr))
            cart = max(pay_orders, int(uv * s["cart_rate_30d"] * RNG.uniform(0.8, 1.2)))
            fav = int(cart * RNG.uniform(0.25, 0.5))
            pay_amount = r2(pay_orders * to_price)
            refund_orders = min(pay_orders, int(pay_orders * refund_rate))
            refund_amount = r2(refund_orders * to_price)
            abnormal_orders = min(pay_orders, int(pay_orders * 0.005))
            effective_orders = max(0, pay_orders - refund_orders - abnormal_orders)
            effective_amount = r2(pay_amount * (1 - refund_rate))
            cancel_orders = int(pay_orders * 0.03)
            cancel_amount = r2(cancel_orders * to_price)
            reject_orders = int(pay_orders * 0.005)
            reject_amount = r2(reject_orders * to_price)
            gmv = r2(pay_amount + cancel_amount + reject_amount + refund_amount)
            net_txn = r2(max(0, pay_amount - refund_amount - abnormal_orders * to_price))
            aov = r2(pay_amount / pay_orders) if pay_orders else 0.0
            new_orders = int(pay_orders * (0.55 if seg == "小" else 0.70))
            repeat_orders = pay_orders - new_orders
            commission = r2(pay_amount * s["commission_rate"] * 0.3)
            public_uv = int(uv * RNG.uniform(0.75, 0.92))
            private_uv = uv - public_uv
            uv_value = r2(effective_amount / uv) if uv else 0.0
            add_cart_cost = r2(RNG.uniform(1.0, 4.0) * cfg["cpc"] / max(0.01, s["cart_rate_30d"]) * 0.05)
            cap = r4(ctr)
            cvr_r = r4(cvr)

            # 价格历史：报名活动期设活动价，可能出现最低价违规
            promo_cover = 1 if (date(2026, 12, 1) <= d <= date(2026, 12, 12)) else 0
            if sid in ANOMALY["uncovered_coupon"] and promo_cover:
                cover_full = 0  # 未覆盖活动周期的券，活动期内仍生效（资损陷阱）
            else:
                cover_full = 1
            if sid in ANOMALY["min_price_violation"] and promo_cover and s["sku_id"].endswith("SKU01"):
                day_price = r2(price * RNG.uniform(0.92, 0.99))
            else:
                day_price = r2(price * RNG.uniform(0.96, 1.03))
            coupon_price = r2(day_price * RNG.uniform(0.82, 0.94))
            w.add("price_history_daily", [
                ds, sid, s["sku_id"], day_price, coupon_price, 1, cover_full,
                "双12" if promo_cover else "日常"
            ])

            w.add("txn_orders_daily", [
                ds, sid, s["sku_id"], pay_orders, pay_amount, cancel_orders, cancel_amount,
                reject_orders, refund_orders, refund_amount, abnormal_orders, effective_orders,
                effective_amount, gmv, net_txn, aov, new_orders, repeat_orders, commission,
                cart, fav
            ])

            day_uv[(sid, ds)] = day_uv.get((sid, ds), 0) + uv
            traffic_pending.append([
                ds, sid, s["sku_id"], impression, click, uv, pv, visit, bounce, depth,
                cart, fav, public_uv, private_uv, add_cart_cost, cap, cvr_r, uv_value
            ])

            sold = pay_orders
            stock = max(0, stock - sold)
            if sid in ANOMALY["stockout"] and d >= date(2026, 12, 5):
                stock = 0
            if d >= date(2026, 12, 10) and stock < s["replenish_lead_days"] * max(1, pay_orders):
                stock += s["moq"] * 2
            w.add("inv_inventory_daily", [
                ds, sid, s["sku_id"], stock, int(stock * 0.35), int(stock * 0.05),
                s["stock_in_transit"], sold, r4(sold / max(1, stock + sold)),
                r2(stock / max(1, pay_orders))
            ])

    # 店铺级日活 DAU：同店同日各 SKU 行同值，跨 SKU 去重后低于 UV 之和；汇总须按日取 MAX
    for row in traffic_pending:
        sid, ds = row[1], row[0]
        dau = max(1, int(day_uv[(sid, ds)] * 0.78))
        w.add("trf_traffic_daily", row + [dau])

    # ---------- 优惠与活动配置 ----------
    for s in sellers:
        sid = s["seller_id"]
        sk = skus_by_seller[sid]
        n_promo = RNG.randint(2, 4)
        for k in range(n_promo):
            sku = sk[k % len(sk)]
            scope = sku["sku_id"] if k % 2 else "全店"
            ctype = RNG.choice(["店铺券", "商品券", "跨店满减", "品类券"])
            # 每家轮转覆盖 4 种券类型，保证「券清单 + 合法组合叠加」有可算数据；
            # 保留 RNG 调用次数不变，避免扰动其余 13 张表的随机序列。
            if sid not in ANOMALY["coupon_conflict"]:
                ctype = ["店铺券", "跨店满减", "商品券", "品类券"][k % 4]
            # 异常：券圈品重叠冲突
            if sid in ANOMALY["coupon_conflict"]:
                ctype = "店铺券" if k == 0 else "商品券"
                scope = sk[0]["sku_id"]
            cover = 0 if (sid in ANOMALY["uncovered_coupon"] and k == 0) else 1
            w.add("prm_promo_config", [
                f"{sid}-P{k+1:02d}", sid, "双12" if k == 0 else "日常营销",
                "平台特大型" if k == 0 else "店铺级", ctype,
                RNG.choice([10, 20, 30, 50, 100]), RNG.choice([99, 199, 299, 399]),
                scope, 0 if ctype in ("店铺券", "商品券") else 1,
                "2026-11-26", "2026-12-31", TIER[sku["discount_tier"]],
                r2(sku["list_price"] * (1 - TIER[sku["discount_tier"]])),
                1 if k == 0 else 0, "已锁定" if k == 0 else "已报",
                RNG.choice([1, 1, 2]), cover
            ])
        # 券冲突异常商家补 1 条全店跨店满减，保证合法叠加组合可算（保留原冲突样本）
        if sid in ANOMALY["coupon_conflict"]:
            w.add("prm_promo_config", [
                f"{sid}-P99", sid, "双12", "平台特大型", "跨店满减",
                50, 299, "全店", 1, "2026-11-26", "2026-12-31",
                TIER[sk[0]["discount_tier"]], None, 0, "已报", 1, 1
            ])

    # ---------- 稀疏表 1：广告投放 ----------
    for s in sellers:
        sid = s["seller_id"]
        seg = s["segment"]
        prob = {"小": 0.40, "中": 0.75, "大": 1.00}[seg]
        has_ad = (sid in ANOMALY["roi_inflated"] or sid in ANOMALY["ctr_cvr_drop"]
                  or sid in ANOMALY["cash_tight"] or RNG.random() < prob)
        if not has_ad:
            continue
        sks = skus_by_seller[sid][:min(3, len(skus_by_seller[sid]))]
        for sku in sks:
            plan_id = f"{sid}-AD{sku['sku_id'][-2:]}"
            cfg = CAT_CFG[s["main_category"]]
            for d in DATES:
                ds = d.isoformat()
                stage = stage_for(d)
                spend = r2(RNG.uniform(30, 150) * {"小": 1.0, "中": 3.0, "大": 10.0}[seg] * factor_for(d) * 0.4)
                imp = int(spend / cfg["cpc"] * 100 * RNG.uniform(0.10, 0.18))
                clk = max(1, int(spend / cfg["cpc"] * RNG.uniform(0.85, 1.15)))
                cpc = r2(spend / clk)
                cpm = r2(spend / imp * 1000)
                cart = max(1, int(clk * sku["cart_rate_30d"] * 0.25))
                orders = max(1, int(clk * sku["cvr_30d"] * 0.45))
                to_price = r2(sku["list_price"] * 0.88)
                true_pay = r2(orders * to_price)
                natural = r2(true_pay * RNG.uniform(0.6, 1.4))
                if sid in ANOMALY["roi_inflated"]:
                    pay_amount = r2(true_pay * RNG.uniform(1.8, 2.6))  # 报表归因虚高（含自然流/多触点）
                    eff_ratio = RNG.uniform(0.35, 0.55)                # 有效ROI极低
                else:
                    pay_amount = r2(true_pay * RNG.uniform(1.05, 1.35))
                    eff_ratio = RNG.uniform(0.70, 0.92)
                roi_rep = r2(pay_amount / spend)
                eff_amount = r2(pay_amount * eff_ratio)
                roi_eff = r2(eff_amount / spend)
                acos = r4(spend / max(1, pay_amount))
                tacos = r4(spend / max(1, pay_amount + natural))
                w.add("ad_campaign_daily", [
                    ds, sid, sku["sku_id"], plan_id,
                    RNG.choice(["直通车", "万相台", "全站推广"]), stage,
                    spend, imp, clk, cpc, cpm, r2(spend / cart), cart, orders,
                    pay_amount, natural, roi_rep, roi_eff, acos, tacos,
                    r2(spend * RNG.uniform(1.1, 1.6)),
                    RNG.choice(["CPC", "oCPM", "控投产", "最大化"]),
                    RNG.choice(["关键词定向", "人群定向", "智能拉新"]),
                    1 if RNG.random() < 0.06 else 0
                ])

    # ---------- 稀疏表 2：内容素材 ----------
    for s in sellers:
        sid = s["seller_id"]
        prob = {"小": 0.30, "中": 0.50, "大": 0.70}[s["segment"]]
        if RNG.random() >= prob:
            continue
        sks = skus_by_seller[sid]
        sku = sks[0]
        for m in range(1, RNG.randint(2, 4)):
            mid = f"{sid}-M{m:02d}"
            pub = DATES[RNG.randint(0, 8)]
            for d in DATES:
                if d < pub:
                    continue
                age = (d - pub).days
                base_ctr = RNG.uniform(0.03, 0.08)
                ctr = base_ctr * (1.0 if age <= 3 else max(0.25, 1 - (age - 3) * 0.18))
                imp = max(300, int(RNG.uniform(1500, 6000) * factor_for(d)))
                clk = max(10, int(imp * ctr))
                cart = max(1, int(clk * 0.08))
                orders = max(0, int(cart * 0.22))
                amount = r2(orders * sku["list_price"] * 0.88)
                cost = r2(RNG.uniform(30, 200))
                w.add("cnt_content_daily", [
                    d.isoformat(), sid, sku["sku_id"], mid,
                    RNG.choice(["短视频", "图文", "直播切片"]), pub.isoformat(), age,
                    imp, clk, r4(ctr), cart, orders, amount, cost,
                    r2(cost / orders) if orders else 0.0
                ])

    # ---------- 全量：结算与现金流 ----------
    for s in sellers:
        sid = s["seller_id"]
        bal = s["cash_balance"]
        cycle = RNG.choice([3, 7, 10, 15])
        for d in DATES:
            ds = d.isoformat()
            settle = r2(RNG.uniform(300, 2000) * {"小": 1.0, "中": 4.0, "大": 16.0}[s["segment"]] * factor_for(d))
            ad_spend = r2(settle * (RNG.uniform(0.45, 0.75) if sid in ANOMALY["cash_tight"] else RNG.uniform(0.08, 0.22)))
            ret_loss = r2(settle * RNG.uniform(0.02, 0.06))
            ful = r2(settle * RNG.uniform(0.03, 0.07))
            bal = r2(bal + settle - ad_spend - ret_loss - ful)
            w.add("fin_cashflow_daily", [
                ds, sid, settle, bal, r2(settle * cycle * 0.5), cycle,
                ad_spend, ret_loss, ful
            ])

    # ---------- 稀疏表 3：客户资产与复购 ----------
    for s in sellers:
        sid = s["seller_id"]
        if RNG.random() >= 0.80:
            continue
        buyers = max(10, int(s["shop_uv_30d"] * 0.055))
        new_b = int(buyers * RNG.uniform(0.55, 0.80))
        rep_b = buyers - new_b
        aov = r2(s["shop_gmv_30d"] / max(1, s["shop_total_sales_30d"]))
        w.add("crm_customer_summary", [
            sid, buyers, new_b, rep_b, r4(rep_b / buyers),
            r2(aov * RNG.uniform(1.5, 3.2)), r2(s["shop_gmv_30d"] / buyers),
            r2(s["shop_gmv_30d"] / max(1, buyers)), RNG.randint(3, 45),
            RNG.randint(1, 6), r2(RNG.uniform(150, 5000)),
            RNG.choice(["高价值", "潜力新客", "一般维护", "沉睡待唤醒"])
        ])

    # ---------- 稀疏表 4：风控与异常商品 ----------
    for s in sellers:
        sid = s["seller_id"]
        if RNG.random() >= 0.15 and sid not in ANOMALY["admission_fail"]:
            continue
        w.add("rsk_compliance", [
            sid, RNG.randint(2, 18) if sid in ANOMALY["admission_fail"] else RNG.randint(0, 6),
            RNG.randint(1, 3) if sid in ANOMALY["min_price_violation"] else 0,
            RNG.randint(1, 2) if sid in ANOMALY["admission_fail"] else 0,
            "2026-11-28", "整改中" if sid in ANOMALY["admission_fail"] else "正常",
            "券后价异常过低需改价重发" if sid in ANOMALY["min_price_violation"] else "无"
        ])

    # ---------- 稀疏表 5：直播场次 ----------
    for s in sellers:
        sid = s["seller_id"]
        prob = {"小": 0.15, "中": 0.35, "大": 0.65}[s["segment"]]
        if RNG.random() >= prob:
            continue
        sku = skus_by_seller[sid][0]
        for d in DATES[::2]:
            sess = f"{sid}-L{d.strftime('%m%d')}"
            watch = int(RNG.uniform(200, 3000) * {"小": 1.0, "中": 3.5, "大": 12.0}[s["segment"]] * factor_for(d))
            pcu = max(5, int(watch * RNG.uniform(0.02, 0.06)))
            orders = max(1, int(watch * RNG.uniform(0.008, 0.03)))
            amount = r2(orders * sku["list_price"] * 0.85)
            w.add("live_session_daily", [
                d.isoformat(), sid, sku["sku_id"], sess, pcu, watch,
                r2(amount / watch * 1000), int(watch * 0.12), orders, amount,
                r2(amount * RNG.uniform(0.05, 0.20)), r4(RNG.uniform(0.05, 0.25)),
                RNG.randint(90, 240)
            ])

    # ---------- 系统表：缺口日志示例 ----------
    gaps = [
        ("GAP-001", "S0001", "双12叠加分期免息和国补时的到手价怎么算", "优惠叠加,国补", "SimRule-023", "2026-12-03", "已采纳", "策略专家A", "2026-12-05"),
        ("GAP-002", "S0012", "淘宝秒杀活动能不能和超级立减同时报", "双报冲突", "SimStruct-006", "2026-12-06", "待审", "", ""),
        ("GAP-003", "S0035", "无障碍模式下批量设价怎么操作", "无障碍,操作", "RAW-L2-013", "2026-12-09", "已采纳", "策略专家B", "2026-12-11"),
        ("GAP-004", "S0088", "价保期内买家退差后运费险怎么结算", "价保,运费险", "", "2026-12-14", "待审", "", ""),
        ("GAP-005", "S0200", "大促期间第三方营销工具失效清单在哪看", "营销工具", "", "2026-12-18", "待审", "", ""),
    ]
    for g in gaps:
        w.add("wiki_gap_log", list(g))

    w.close()
    con.commit()
    con.close()

    meta = {
        "seed": 20261225, "sellers": N_SELLERS, "sku_total": len(skus),
        "date_range": [DATES[0].isoformat(), DATES[-1].isoformat()],
        "row_counts": w.counts,
        "anomaly_seller_ids": ANOMALY,
        "sparse_coverage": {},
    }
    for t, s in SCHEMA.items():
        if s["sparse"]:
            cols = [c for c, _, _, _ in s["fields"]]
            idx = cols.index("seller_id")
            with (ROOT / "data" / "mysql" / s["dir"] / f"{t}.csv").open(encoding="utf-8", newline="") as f:
                reader = csv.reader(f)
                next(reader)
                ids = {r[idx] for r in reader if len(r) > idx}
            meta["sparse_coverage"][t] = len(ids)
    (ROOT / "data" / "demo_meta.json").write_text(
        json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    print("=== 造数完成 ===")
    print("商家:", N_SELLERS, "SKU:", len(skus), "日期:", DATES[0], "~", DATES[-1])
    for t, c in w.counts.items():
        print(f"  {t:22s} {c:8d} 行")
    print("稀疏表覆盖商家数:", meta["sparse_coverage"])


if __name__ == "__main__":
    generate()
