"""独立取数与复算探针：只读 data/taotian_demo.db + independent_calc.py，不调用任何 Skill 脚本。
仅供撰写 10 道种子金标答案时核对数值，不作为评测代码。
"""
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "eval" / "golden"))
from independent_calc import recalc, r2, r4  # noqa: E402

C = sqlite3.connect(str(ROOT / "data" / "taotian_demo.db"))
C.row_factory = sqlite3.Row


def q(sql, args=()):
    return [dict(r) for r in C.execute(sql, args)]


def sku_margin(s, final_price):
    fee = r2(final_price * s["platform_fee_rate"])
    profit = r2(final_price - s["cost_price"] - fee - s["fulfillment_cost"] - s["return_loss_per_order"])
    margin = r4(profit / final_price) if final_price > 0 else -1.0
    return {"final": final_price, "fee": fee, "profit": profit, "margin": margin}


def show(title, data):
    print("\n===", title, "===")
    if isinstance(data, dict):
        for k, v in data.items():
            print(f"  {k}: {v}")
    else:
        for x in data:
            print(" ", x)


# ---------- A08 ----------
a08 = recalc({"list_price": 299, "cost_price": 120, "store_coupon": 30,
              "official_discount_rate": 0.10, "cross_store_discount": 40,
              "platform_fee_rate": 0.03, "fulfillment_cost": 6,
              "return_loss_per_order": 15, "target_net_margin": 0.10})
show("A08 当前口径", a08)
for target_m in (0.25, 0.15, 0.10, 0.08, 0.0):
    # margin = 0.97 - 141/final  => final = 141/(0.97 - target_m)
    final = 141.0 / (0.97 - target_m)
    extra = a08["final_price"] - final
    print(f"  保持真实毛利率 {target_m*100:>4.1f}% -> 最低到手 {final:8.2f} -> 最多再加券 {extra:6.2f} 元")

# ---------- Q2-014 S0001 ----------
print("\n=== Q2-014 S0001 券与单件SKU组合 ===")
for s in q("SELECT * FROM sku_master WHERE seller_id='S0001' ORDER BY sku_id"):
    tier = {"T1": 0.01, "T2": 0.05, "T3": 0.12}[s["discount_tier"]]
    print(f"  {s['sku_id']} 标价={s['list_price']} 成本={s['cost_price']} 档={tier:.0%} "
          f"refund30d={s['refund_rate_30d']} 销量30d={s['sku_sales_30d']} 库存={s['stock_available']}")
    promos = q("SELECT * FROM prm_promo_config WHERE seller_id='S0001' AND (sku_scope='全店' OR sku_scope=?) ORDER BY promo_id", (s["sku_id"],))
    for p in promos:
        eligible = s["list_price"] >= p["threshold"]
        print(f"    {p['promo_id']} {p['coupon_type']} 面额={p['face_value']} 门槛={p['threshold']} "
              f"圈品={p['sku_scope']} 官方率={p['official_discount_rate']} 达门槛={eligible} 锁价={p['is_locked']}")
    for p in promos:
        if not (s["list_price"] >= p["threshold"]):
            continue
        if p["coupon_type"] in ("跨店满减", "品类券"):
            store_c, cross_c = 0, p["face_value"]
        else:
            store_c, cross_c = p["face_value"], 0
        rate = p["official_discount_rate"]
        calc = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                       "store_coupon": store_c, "official_discount_rate": rate,
                       "cross_store_discount": cross_c, "platform_fee_rate": s["platform_fee_rate"],
                       "fulfillment_cost": s["fulfillment_cost"], "return_loss_per_order": s["return_loss_per_order"],
                       "target_net_margin": 0.0908})
        print(f"    -> 组合 {p['promo_id']} + 官方{rate:.0%}: 到手={calc['final_price']} "
              f"真实毛利率={calc['true_gross_margin']:.4f} 单件净利={calc['unit_gross_profit']} "
              f"保本ROI={calc['breakeven_roi']}")
    # baseline tier only, no coupon
    calc = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                   "official_discount_rate": tier, "platform_fee_rate": s["platform_fee_rate"],
                   "fulfillment_cost": s["fulfillment_cost"], "return_loss_per_order": s["return_loss_per_order"],
                   "target_net_margin": 0.0908})
    print(f"    -> 仅官方{tier:.0%}: 到手={calc['final_price']} 真实毛利率={calc['true_gross_margin']:.4f}")

# ---------- Q2-025 S0007 ----------
print("\n=== Q2-025 S0007 券与SKU ===")
for s in q("SELECT sku_id,list_price,cost_price,discount_tier,refund_rate_30d FROM sku_master WHERE seller_id='S0007' ORDER BY sku_id"):
    print(" ", dict(s))
for p in q("SELECT * FROM prm_promo_config WHERE seller_id='S0007' ORDER BY promo_id"):
    print("  PROMO", p["promo_id"], p["coupon_type"], p["face_value"], "门槛", p["threshold"],
          p["sku_scope"], "官方", p["official_discount_rate"], "锁价", p["is_locked"])

# ---------- Q2-027 S0009 ----------
print("\n=== Q2-027 S0009 ===")
for s in q("SELECT sku_id,list_price,cost_price,discount_tier,platform_fee_rate,fulfillment_cost,return_loss_per_order,min_list_price_30d FROM sku_master WHERE seller_id='S0009' ORDER BY sku_id LIMIT 3"):
    print(" ", dict(s))
for p in q("SELECT * FROM prm_promo_config WHERE seller_id='S0009' ORDER BY promo_id"):
    print("  PROMO", {k: p[k] for k in ("promo_id", "coupon_type", "face_value", "threshold", "sku_scope", "official_discount_rate", "is_locked", "cover_full_campaign")})
s1 = q("SELECT * FROM sku_master WHERE sku_id='S0009-SKU01'")[0]
for label, off, store_c, cross_c in [
    ("平行优惠: 100店铺券+5%官方", 0.05, 100, 0),
    ("直觉错误: 先减100再按5%", None, 100, 0),
    ("仅5%官方", 0.05, 0, 0),
]:
    if off is None:
        final = r2((s1["list_price"] - 100) * 0.95)
        total_disc = r2(s1["list_price"] - final)
    else:
        c = recalc({"list_price": s1["list_price"], "cost_price": s1["cost_price"],
                    "store_coupon": store_c, "official_discount_rate": off, "cross_store_discount": cross_c,
                    "platform_fee_rate": s1["platform_fee_rate"], "fulfillment_cost": s1["fulfillment_cost"],
                    "return_loss_per_order": s1["return_loss_per_order"], "target_net_margin": 0.1121})
        final, total_disc = c["final_price"], c["total_discount"]
    print(f"  {label}: 到手={final} 总让利={total_disc} ({total_disc/s1['list_price']*100:.2f}%)")

# ---------- Q3-009 S0204 滞销款 ----------
print("\n=== Q3-009 S0204 滞销清仓款 ===")
for s in q("SELECT * FROM sku_master WHERE seller_id='S0204' AND is_slow_moving=1 ORDER BY sku_id"):
    tier = {"T1": 0.01, "T2": 0.05, "T3": 0.12}[s["discount_tier"]]
    calc = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                   "official_discount_rate": tier, "platform_fee_rate": s["platform_fee_rate"],
                   "fulfillment_cost": s["fulfillment_cost"], "return_loss_per_order": s["return_loss_per_order"],
                   "target_net_margin": 0.054})
    fixed = s["cost_price"] + s["fulfillment_cost"] + s["return_loss_per_order"]
    be_final = fixed / (1 - s["platform_fee_rate"])
    be_list = be_final / (1 - tier)
    print(f"  {s['sku_id']} 标价={s['list_price']} 成本={s['cost_price']} 档={tier:.0%} 周转={s['turnover_days']} "
          f"库存={s['stock_available']} 校验期最低标价={s['min_list_price_30d']} 最低普惠券后价={s['min_coupon_price_30d']}")
    print(f"    按当前标价+官方{tier:.0%}: 到手={calc['final_price']} 单件净利={calc['unit_gross_profit']} 真实毛利率={calc['true_gross_margin']:.4f} 保本ROI={calc['breakeven_roi']}")
    print(f"    保本到手价={be_final:.2f} 对应最低标价={be_list:.2f}（相对当前标价可降 {s['list_price']-be_list:.2f} 元）")
    p_check = s["min_list_price_30d"]
    chk_final = r2(p_check * (1 - tier))
    chk = sku_margin(s, chk_final)
    print(f"    若按校验期最低标价 {p_check} 报名: 到手={chk['final']} 单件净利={chk['profit']} 真实毛利率={chk['margin']:.4f}")

# ---------- Q4-004 S0004 16天备货与资金占用 ----------
print("\n=== Q4-004 S0004 16天连档 ===")
s4 = q("SELECT * FROM sku_master WHERE seller_id='S0004' ORDER BY sku_id")
total_daily = sum(x["sku_sales_30d"] for x in s4) / 30.0
cost_wavg = sum(x["sku_sales_30d"] * x["cost_price"] for x in s4) / sum(x["sku_sales_30d"] for x in s4)
print(f"  近30天总销量={sum(x['sku_sales_30d'] for x in s4)} 日均={total_daily:.2f} 件；销量加权单位成本={cost_wavg:.2f} 元")
for coef, vol in [(1.3, 1.2), (1.5, 1.2), (1.6, 1.2)]:
    for rr in (0.08, 0.22):
        qty = total_daily * 16 * coef / (1 - rr)
        capital = qty * cost_wavg
        print(f"  流量系数={coef} 波动={vol} 退货率={rr:.0%}: 预计销量={qty:.0f} 件, 资金占用≈{capital:.2f} 元")
print("  分SKU按系数1.3/退货率8%:")
for x in s4:
    daily = x["sku_sales_30d"] / 30.0
    qty = daily * 16 * 1.3 / (1 - 0.08)
    safety = daily * 1.3 * x["replenish_lead_days"] * 1.2
    print(f"    {x['sku_id']} 日均={daily:.2f} 备货={qty:.0f} 安全库存={safety:.0f} "
          f"当前可用={x['stock_available']} 成本={x['cost_price']} 资金={qty*x['cost_price']:.0f} "
          f"MOQ={x['moq']} 提前期={x['replenish_lead_days']} 天")
print("  fin_cashflow:", q("SELECT * FROM fin_cashflow_daily WHERE seller_id='S0004' ORDER BY stat_date DESC LIMIT 3"))

# ---------- Q6-009 S0202 分层 ----------
print("\n=== Q6-009 S0202 全SKU真实毛利率（仅官方立减档位，无额外券）===")
rows = []
for s in q("SELECT * FROM sku_master WHERE seller_id='S0202' ORDER BY sku_id"):
    tier = {"T1": 0.01, "T2": 0.05, "T3": 0.12}[s["discount_tier"]]
    c = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                "official_discount_rate": tier, "platform_fee_rate": s["platform_fee_rate"],
                "fulfillment_cost": s["fulfillment_cost"], "return_loss_per_order": s["return_loss_per_order"],
                "target_net_margin": 0.1216})
    rows.append((s["sku_id"], s["discount_tier"], tier, s["list_price"], c["final_price"],
                 c["true_gross_margin"], c["breakeven_roi"], s["sku_sales_30d"], s["sku_gmv_30d"],
                 s["turnover_days"], s["is_slow_moving"], s["is_new_sku"], s["stock_available"]))
for r in rows:
    print(f"  {r[0]} {r[1]}({r[2]:.0%}) 标价={r[3]} 到手={r[4]} 真实毛利率={r[5]*100:.2f}% "
          f"保本ROI={r[6]} 销量30d={r[7]} GMV30d={r[8]} 周转={r[9]} 滞销={r[10]} 新品={r[11]} 库存={r[12]}")
print("  S0202 promo:", q("SELECT * FROM prm_promo_config WHERE seller_id='S0202' ORDER BY promo_id"))

# ---------- Q7-025 S0011 流量漏斗 ----------
print("\n=== Q7-025 S0011 流量与漏斗 ===")
tr = q("SELECT * FROM trf_traffic_daily WHERE seller_id='S0011' ORDER BY stat_date, sku_id")
print("  日期范围", tr[0]["stat_date"], "~", tr[-1]["stat_date"], "行数", len(tr), "SKU数", len({x['sku_id'] for x in tr}))
days = {}
for x in tr:
    days.setdefault(x["stat_date"], []).append(x)
daily_dau = {d: max(r["dau"] for r in rows) for d, rows in days.items()}
print("  按日MAX(dau)日均=", round(sum(daily_dau.values()) / len(daily_dau), 2),
      " 错误SUM(dau)=" , sum(r["dau"] for r in tr))
print("  SUM(impression)=", sum(r["impression"] for r in tr),
      "SUM(click)=", sum(r["click"] for r in tr),
      "SUM(pv)=", sum(r["pv"] for r in tr),
      "SUM(uv)=", sum(r["uv"] for r in tr),
      "SUM(visit_count)=", sum(r["visit_count"] for r in tr),
      "SUM(cart_count)=", sum(r["cart_count"] for r in tr),
      "SUM(favorite_count)=", sum(r["favorite_count"] for r in tr))
impr = sum(r["impression"] for r in tr)
clk = sum(r["click"] for r in tr)
uv = sum(r["uv"] for r in tr)
cart = sum(r["cart_count"] for r in tr)
print(f"  CTR(click/impression)={clk/impr*100:.2f}% 加购率(cart/uv)={cart/uv*100:.2f}%")
tx = q("SELECT * FROM txn_orders_daily WHERE seller_id='S0011'")
print("  订单行数", len(tx), "日期范围", min(x["stat_date"] for x in tx), "~", max(x["stat_date"] for x in tx))
for k in ("pay_orders", "pay_amount", "refund_orders", "refund_amount", "effective_orders",
          "effective_amount", "gmv_amount", "net_transaction_amount", "cart_count", "favorite_count"):
    print(f"    SUM({k})={round(sum(x[k] for x in tx), 2)}")
po = sum(x["pay_orders"] for x in tx)
pa = sum(x["pay_amount"] for x in tx)
ra = sum(x["refund_amount"] for x in tx)
print(f"  CVR(pay_orders/uv)={po/uv*100:.2f}% AOV={pa/po:.2f} UV价值={pa/uv:.2f} 退款率(金额)={ra/pa*100:.2f}% 净成交={pa-ra:.2f}")
for tbl in ("ad_campaign_daily", "cnt_content_daily", "live_session_daily", "fin_cashflow_daily", "inv_inventory_daily", "crm_customer_summary", "rsk_compliance"):
    rows = q(f"SELECT * FROM {tbl} WHERE seller_id='S0011'")
    print(f"  {tbl}: {len(rows)} 行")
ad = q("SELECT * FROM ad_campaign_daily WHERE seller_id='S0011'")
if ad:
    print("  ad SUM(spend)=", sum(x["spend"] for x in ad), "SUM(impression)=", sum(x["impression"] for x in ad),
          "SUM(click)=", sum(x["click"] for x in ad))
inv = q("SELECT * FROM inv_inventory_daily WHERE seller_id='S0011' ORDER BY stat_date DESC LIMIT 5")
print("  inv latest:", inv)

print("\n=== Q7-025 周趋势 S0011 ===")
for label, lo, hi in [("11-26~12-02", "2026-11-26", "2026-12-02"),
                      ("12-03~12-09", "2026-12-03", "2026-12-09"),
                      ("12-10~12-16", "2026-12-10", "2026-12-16"),
                      ("12-17~12-23", "2026-12-17", "2026-12-23"),
                      ("12-24~12-25", "2026-12-24", "2026-12-25")]:
    trw = q("SELECT * FROM trf_traffic_daily WHERE seller_id='S0011' AND stat_date BETWEEN ? AND ?", (lo, hi))
    txw = q("SELECT * FROM txn_orders_daily WHERE seller_id='S0011' AND stat_date BETWEEN ? AND ?", (lo, hi))
    im = sum(x["impression"] for x in trw)
    cl = sum(x["click"] for x in trw)
    uv = sum(x["uv"] for x in trw)
    ct = sum(x["cart_count"] for x in trw)
    po = sum(x["pay_orders"] for x in txw)
    pa = sum(x["pay_amount"] for x in txw)
    ra = sum(x["refund_amount"] for x in txw)
    print(f"  {label}: 曝光={im} 点击={cl} CTR={cl/im*100:.2f}% UV={uv} 加购={ct} "
          f"加购率={ct/uv*100:.2f}% 支付单={po} CVR={po/uv*100:.2f}% 支付额={pa:.2f} 退款={ra:.2f} 净成交={pa-ra:.2f}")
print("=== Q7-025 分SKU ===")
for s in q("SELECT sku_id,list_price,cost_price,sku_gmv_30d,refund_rate_30d,cvr_30d,ctr_30d FROM sku_master WHERE seller_id='S0011' ORDER BY sku_gmv_30d DESC"):
    print(" ", s)

print("\n=== Q6-009 S0202 叠加店铺券 P03(30元/199) 最坏场景 ===")
for s in q("SELECT * FROM sku_master WHERE seller_id='S0202' ORDER BY sku_id"):
    tier = {"T1": 0.01, "T2": 0.05, "T3": 0.12}[s["discount_tier"]]
    store = 30 if s["list_price"] >= 199 else 0
    if store == 0:
        continue
    cc = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                 "store_coupon": store, "official_discount_rate": tier,
                 "platform_fee_rate": s["platform_fee_rate"], "fulfillment_cost": s["fulfillment_cost"],
                 "return_loss_per_order": s["return_loss_per_order"], "target_net_margin": 0.1216})
    print(f"  {s['sku_id']} +P03 30元 +官方{tier:.0%}: 到手={cc['final_price']} "
          f"真实毛利率={cc['true_gross_margin']*100:.2f}% 保本ROI={cc['breakeven_roi']}")
