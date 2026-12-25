"""确定性计算脚本：平行优惠叠加 / 真实毛利率 / 保本 ROI / 三档情景 / 备货与止损。

原则（写入 SKILL.md）：
- 所有数值由本脚本计算，大模型禁止心算；
- 区分「规则确定值 deterministic」与「假设推演值 assumption」；
- 不预测大盘流量/CTR/CVR，只反推保本门槛并做三档情景推演；
- 数据缺失时返回 missing_fields，不默认填充。

用法：
  python scripts/pricing_calc.py --demo            # 跑内置黄金算例（299元平行优惠）
  python scripts/pricing_calc.py --input case.json # 自定义输入
"""
import argparse
import json
from pathlib import Path

MARGIN_DECISION = [
    (0.0, "确定性亏损", "立即退出/撤销报名，停投放"),
    (0.08, "极薄", "不报或必须调券/上调活动价"),
    (0.15, "薄利", "保守参与，收紧券+砍低毛利投放"),
    (0.25, "可参与", "按保本ROI+安全边际设止损"),
    (0.35, "健康", "主推放量，适度加券换转化"),
    (float("inf"), "高空间", "重点资源位，阶梯优惠冲排名"),
]


def r2(x):
    return round(float(x), 2)


def r4(x):
    return round(float(x), 4)


def decide(margin: float):
    for threshold, risk, action in MARGIN_DECISION:
        if margin < threshold:
            return {"risk": risk, "action": action, "gross_margin_decision_doc": "SIM-THR-001"}
    return {"risk": "高空间", "action": "重点资源位", "gross_margin_decision_doc": "SIM-THR-001"}


def calc_sku(case: dict) -> dict:
    """规则确定值：平行优惠独立判门槛 + 逐层扣减 → 真实毛利率 → 保本 ROI。"""
    required = ["list_price", "cost_price"]
    missing = [k for k in required if k not in case]
    if missing:
        return {"certainty": "deterministic", "available": False, "missing_fields": missing,
                "handling": "缺必需字段，先追问商家，禁止默认填充"}
    price = float(case["list_price"])
    cost = float(case["cost_price"])
    store_coupon = float(case.get("store_coupon", 0))          # 店铺券/商品券（同级取最优一张）
    official_rate = float(case.get("official_discount_rate", 0))  # 官方立减比例（基于单品价）
    cross_coupon = float(case.get("cross_store_discount", 0))  # 跨店满减分摊额
    platform_rate = float(case.get("platform_fee_rate", 0.03))
    fulfillment = float(case.get("fulfillment_cost", 4.5))
    return_loss = float(case.get("return_loss_per_order", 3.0))
    target_margin = float(case.get("target_net_margin", 0.10))

    # 平行优惠：各层独立基于单品优惠价判门槛，再逐层扣减（RAW-L1-004 / SIM-RULE-005）
    official_discount = r2(price * official_rate)
    final_price = r2(max(0, price - store_coupon - official_discount - cross_coupon))
    total_discount = r2(price - final_price)
    discount_rate = r4(total_discount / price) if price else 0.0

    platform_fee = r2(final_price * platform_rate)
    unit_gross_profit = r2(final_price - cost - platform_fee - fulfillment - return_loss)
    true_margin = r4(unit_gross_profit / final_price) if final_price > 0 else -1.0
    affordable_ad_rate = r4(true_margin - target_margin)
    breakeven_roi = r2(1 / affordable_ad_rate) if affordable_ad_rate > 0 else None
    stop_loss_roi = r2(breakeven_roi * 1.1) if breakeven_roi else None
    fixed_cost = float(case.get("activity_fixed_cost", 0))
    breakeven_orders = (int(fixed_cost / unit_gross_profit) + 1) if unit_gross_profit > 0 and fixed_cost > 0 else None

    return {
        "certainty": "deterministic",
        "source_doc_ids": ["RAW-L1-004", "SIM-RULE-005", "SIM-GEN-001", "SIM-GEN-002", "SIM-THR-001"],
        "stack_breakdown": {
            "list_price": price, "store_coupon": store_coupon,
            "official_discount": official_discount, "cross_store_discount": cross_coupon,
            "final_price": final_price, "total_discount": total_discount,
            "total_discount_rate": discount_rate,
        },
        "unit_economics": {
            "platform_fee": platform_fee, "fulfillment_cost": fulfillment,
            "return_loss_per_order": return_loss, "cost_price": cost,
            "unit_gross_profit": unit_gross_profit, "true_gross_margin": true_margin,
        },
        "ad_thresholds": {
            "target_net_margin": target_margin, "affordable_ad_rate": affordable_ad_rate,
            "breakeven_roi": breakeven_roi, "stop_loss_roi": stop_loss_roi,
            "breakeven_orders": breakeven_orders,
        },
        "decision": decide(true_margin),
    }


def scenario_analysis(case: dict, calc: dict) -> dict:
    """假设推演值：不做单点预测，按商家自填/历史基线做保守·基准·乐观三档。"""
    if not calc.get("available", True):
        return {"certainty": "assumption", "available": False}
    base_orders_day = float(case.get("baseline_daily_orders", 0))
    days = int(case.get("activity_days", 12))
    ad_spend = float(case.get("planned_ad_spend", 0))
    refund_rate = float(case.get("refund_rate", 0.0))
    unit_profit = calc["unit_economics"]["unit_gross_profit"]
    if base_orders_day <= 0:
        return {"certainty": "assumption", "available": False,
                "missing_fields": ["baseline_daily_orders"],
                "handling": "缺历史日均单量，不预测流量/CTR/CVR，先追问或让商家自填假设"}

    out = {}
    for name, mult in [("保守", 0.7), ("基准", 1.0), ("乐观", 1.3)]:
        orders = base_orders_day * days * mult
        eff_orders = orders * (1 - refund_rate)
        ad_cost_eff = ad_spend * (1 - refund_rate)
        net_profit = r2(unit_profit * eff_orders - ad_cost_eff)
        out[name] = {
            "orders": int(orders), "effective_orders": int(eff_orders),
            "gross_profit": r2(unit_profit * eff_orders),
            "ad_spend": r2(ad_cost_eff), "net_profit": net_profit,
        }
    return {
        "certainty": "assumption",
        "source_doc_ids": ["SIM-GEN-005", "SIM-GEN-004"],
        "note": "区间来自历史基线与三档假设，不是对今年流量/CTR/CVR 的预测；商家改一个数字即可重算",
        "assumptions": {"baseline_daily_orders": base_orders_day, "activity_days": days,
                        "planned_ad_spend": ad_spend, "refund_rate": refund_rate,
                        "multipliers": {"保守": 0.7, "基准": 1.0, "乐观": 1.3}},
        "scenarios": out,
    }


def stock_advice(case: dict) -> dict:
    """备货与安全库存：SIM-THR-005 / SIM-STRUCT-004 / SIM-GEN-015"""
    if "baseline_daily_orders" not in case or "replenish_lead_days" not in case:
        return {"certainty": "assumption", "available": False,
                "missing_fields": ["baseline_daily_orders", "replenish_lead_days"],
                "handling": "缺历史日均销量或补货提前期，不推算备货量"}
    daily = float(case["baseline_daily_orders"])
    days = int(case.get("activity_days", 12))
    lead = int(case["replenish_lead_days"])
    factor = float(case.get("flow_factor", 1.5))
    vol = float(case.get("volatility_factor", 1.3))
    safety = r2(daily * lead * vol)
    recommended = int(daily * days * factor + safety)
    trigger = r2(daily * (lead + 3) * vol)
    return {"certainty": "assumption", "source_doc_ids": ["SIM-THR-005", "SIM-STRUCT-004", "SIM-GEN-015"],
            "safety_stock": safety, "recommended_stock": recommended,
            "replenish_trigger_stock": trigger, "note": "L3 模拟专家经验阈值，非平台官方规定"}


def ad_stop_loss(calc: dict, roi_effective) -> dict:
    """有效 ROI 与保本 ROI 对比：SIM-THR-003 / SIM-THR-008"""
    be = calc["ad_thresholds"]["breakeven_roi"]
    if be is None:
        return {"certainty": "deterministic", "action": "立即止损", "reason": "保本 ROI 不可达（可承受投放费率≤0）"}
    if roi_effective is None:
        return {"certainty": "deterministic", "available": False,
                "handling": "缺有效 ROI（需 CLI 取 ad_campaign_daily，稀疏表无数据时不判定）"}
    ratio = r2(roi_effective / be)
    if ratio < 0.8:
        action = "立即止损"
    elif ratio < 1.2:
        action = "观察，不追加预算"
    elif ratio < 1.5:
        action = "加预算 10%"
    else:
        action = "加预算 15%–20%（单次不超 20%）"
    return {"certainty": "deterministic", "source_doc_ids": ["SIM-THR-003", "SIM-THR-008"],
            "breakeven_roi": be, "roi_effective": r2(roi_effective),
            "ratio_to_breakeven": ratio, "action": action}


def run_case(case: dict) -> dict:
    calc = calc_sku(case)
    out = {"pricing": calc, "scenario": scenario_analysis(case, calc)}
    if "replenish_lead_days" in case:
        out["stock"] = stock_advice(case)
    if "roi_effective" in case:
        out["ad"] = ad_stop_loss(calc, case["roi_effective"])
    return out


def main():
    p = argparse.ArgumentParser(description="营销确定性计算脚本（禁止大模型心算）")
    p.add_argument("--demo", action="store_true", help="跑内置黄金算例（标价299平行优惠）")
    p.add_argument("--input", help="输入 JSON 文件路径")
    args = p.parse_args()

    if args.demo:
        case = {
            "list_price": 299, "cost_price": 130, "store_coupon": 30,
            "official_discount_rate": 0.15, "cross_store_discount": 50,
            "platform_fee_rate": 0.03, "fulfillment_cost": 4.5, "return_loss_per_order": 3.0,
            "target_net_margin": 0.10, "activity_fixed_cost": 2000,
            "baseline_daily_orders": 120, "activity_days": 12,
            "planned_ad_spend": 15000, "refund_rate": 0.12,
            "replenish_lead_days": 5, "roi_effective": 4.2,
        }
    elif args.input:
        case = json.loads(Path(args.input).read_text(encoding="utf-8"))
    else:
        raise SystemExit("请指定 --demo 或 --input <file.json>")
    print(json.dumps(run_case(case), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
