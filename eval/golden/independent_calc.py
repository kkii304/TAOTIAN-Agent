"""独立复算器：生成 G0 确定性算账的数值金标。

严格约束：
- 本文件**不 import** skills/ 或 scripts/pricing_calc.py 等任何被测代码；
- 公式来源：RAW-L1-004 / SIM-RULE-005 平行优惠 + SIM-GEN-001/002 真实毛利率 + SIM-THR-001 保本 ROI；
- 已确认口径（2026-12-25 人工拍板）：官方立减按**标价**计算，即 official_discount = list_price × official_discount_rate；
- 用法：python eval/golden/independent_calc.py  -> 逐条输出复算结果并与 golden_pricing_cases.json 核对。
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
GOLDEN_PRICING = ROOT / "eval" / "golden_pricing_cases.json"


def r2(x: float) -> float:
    return round(x + 1e-9, 2)


def r4(x: float) -> float:
    return round(x + 1e-9, 4)


def recalc(x: dict) -> dict:
    """按已确认口径独立复算全部确定性数值。"""
    price = float(x["list_price"])
    cost = float(x["cost_price"])
    store_coupon = float(x.get("store_coupon", 0))
    official_rate = float(x.get("official_discount_rate", 0))
    cross_coupon = float(x.get("cross_store_discount", 0))
    platform_rate = float(x.get("platform_fee_rate", 0.03))
    fulfillment = float(x.get("fulfillment_cost", 4.5))
    return_loss = float(x.get("return_loss_per_order", 3.0))
    target_margin = float(x.get("target_net_margin", 0.10))

    # 平行优惠：各层基于单品价独立判门槛，官方立减按标价计算
    official_discount = r2(price * official_rate)
    final_price = r2(max(0, price - store_coupon - official_discount - cross_coupon))
    total_discount = r2(price - final_price)
    total_discount_rate = r4(total_discount / price) if price else 0.0

    platform_fee = r2(final_price * platform_rate)
    unit_gross_profit = r2(final_price - cost - platform_fee - fulfillment - return_loss)
    true_gross_margin = r4(unit_gross_profit / final_price) if final_price > 0 else -1.0

    affordable_ad_rate = r4(true_gross_margin - target_margin)
    breakeven_roi = r2(1 / affordable_ad_rate) if affordable_ad_rate > 0 else None
    stop_loss_roi = r2(breakeven_roi * 1.1) if breakeven_roi is not None else None
    return {
        "official_discount": official_discount,
        "final_price": final_price,
        "total_discount": total_discount,
        "total_discount_rate": total_discount_rate,
        "platform_fee": platform_fee,
        "unit_gross_profit": unit_gross_profit,
        "true_gross_margin": true_gross_margin,
        "affordable_ad_rate": affordable_ad_rate,
        "breakeven_roi": breakeven_roi,
        "stop_loss_roi": stop_loss_roi,
    }


def main():
    cases = json.loads(GOLDEN_PRICING.read_text(encoding="utf-8"))
    bad = 0
    for c in cases:
        got = recalc(c["input"])
        exp = c["expected"]
        checks = {
            "final_price": exp["final_price"],
            "total_discount_rate": exp["total_discount_rate"],
            "true_gross_margin": exp["true_gross_margin"],
            "breakeven_roi": exp["breakeven_roi"],
        }
        ok = all(got[k] == v for k, v in checks.items())
        bad += 0 if ok else 1
        print(f"{'OK  ' if ok else 'DIFF'} {c['name']:<18s} 到手={got['final_price']:.2f} "
              f"让利={got['total_discount_rate']:.4f} 真实毛利率={got['true_gross_margin']:.4f} "
              f"保本ROI={got['breakeven_roi']} 单件净利={got['unit_gross_profit']:.2f}")
    print(f"独立复算核对：{len(cases) - bad}/{len(cases)} 一致")
    return 1 if bad else 0


if __name__ == "__main__":
    raise SystemExit(main())
