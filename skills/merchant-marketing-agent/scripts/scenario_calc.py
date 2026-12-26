"""v2.2 确定性情景计算（遵循 Wiki SIM-STRUCT-012 口径合同）。

- clearance_price_check：滞销清仓款保本标价、最高可报标价与最低价双线复核；
  主档基线与逐日明细不一致时双口径分别计算并披露。
- campaign_stock_cash：连档备货、安全库存、新增采购件数与新增采购现金（假设推演）；
  库存账面成本与新增采购现金严格分离，现金余额双数披露。
"""

from __future__ import annotations

import math

import wiki_caliber as caliber


def _r2(x: float) -> float:
    return round(float(x), 2)


def clearance_price_check(cli: dict, slots: dict, orch) -> dict:
    """滞销清仓款：实际到手价、保本标价、最低价双线最高可报标价与盈亏。"""
    items = orch.rows_of(cli, "sku_profit") or orch.rows_of(cli, "sku_list")
    marked = [r for r in items if int(r.get("is_slow_moving") or 0) == 1]
    sku = marked[0] if marked else (items[0] if items else None)
    if not sku:
        return {"available": False}
    eff = orch.effective_promos_for_sku(cli, slots, sku)
    rate = caliber.official_discount_tier(sku.get("discount_tier")) or 0.0
    coupon = eff["store_coupon"]
    price = float(sku["list_price"])
    cost = float(sku["cost_price"])
    fee_rate = float(sku["platform_fee_rate"] or 0)
    fulfillment = float(sku["fulfillment_cost"] or 0)
    return_loss = float(sku["return_loss_per_order"] or 0)
    locked = [p for p in orch.rows_of(cli, "promo_config")
              if str(p.get("sku_scope")) in {"全店", str(sku["sku_id"])}
              and int(p.get("is_locked") or 0) == 1
              and price >= float(p.get("threshold") or 0)]

    def _econ(p: float, cp: float) -> dict:
        off = _r2(p * rate)
        fin = _r2(max(0.0, p - off - cp))
        fee = _r2(fin * fee_rate)
        profit = _r2(fin - cost - fee - fulfillment - return_loss)
        margin = round(profit / fin, 4) if fin > 0 else -1.0
        return {"list_price": p, "official_discount": off, "coupon": cp,
                "final_price": fin, "platform_fee": fee, "unit_profit": profit,
                "true_margin": margin}

    cur = _econ(price, coupon)
    fixed = cost + fulfillment + return_loss
    be_final = fixed / (1 - fee_rate) if fee_rate < 1 else 0.0
    be_list = (be_final + coupon) / (1 - rate) if rate < 1 else 0.0
    profile = orch.rows_of(cli, "seller_profile")
    tnm = float(profile[0]["target_net_margin"]) if profile and profile[0].get("target_net_margin") not in (None, "") else None

    # 两组最低价基线：SKU 主档预计算 vs price_history_daily 逐日明细
    hist = orch.rows_of(cli, "price_history")
    hist_sku = [r for r in hist if str(r.get("sku_id")) == str(sku["sku_id"])]
    daily_min_list = min((float(r["list_price"]) for r in hist_sku if r.get("list_price") is not None), default=None)
    daily_min_coupon = min(
        (float(r["universal_coupon_price"]) for r in hist_sku if r.get("universal_coupon_price") is not None),
        default=None)
    baselines = []
    if sku.get("min_list_price_30d") is not None and sku.get("min_coupon_price_30d") is not None:
        baselines.append(("SKU主档基线", float(sku["min_list_price_30d"]), float(sku["min_coupon_price_30d"])))
    if daily_min_list is not None and daily_min_coupon is not None:
        baselines.append(("逐日价格明细", daily_min_list, daily_min_coupon))
    lines = []
    for label, min_list, min_coupon in baselines:
        cap_list = min(min_list, (min_coupon + coupon) / (1 - rate)) if rate < 1 else min_list
        cap_list = _r2(cap_list)
        cap_econ = _econ(cap_list, coupon)
        lines.append({"label": label, "min_list": min_list, "min_coupon": min_coupon,
                      "cap_list": cap_list, "econ": cap_econ,
                      "below_be": cap_econ["final_price"] < be_final})
    return {
        "available": True, "sku_id": sku["sku_id"], "target_net_margin": tnm,
        "rate": rate, "coupon": coupon, "coupon_ids": eff["locked_promos"],
        "locked_promos": [p.get("promo_id") for p in locked],
        "current": cur, "fixed_cost": _r2(fixed), "be_final": _r2(be_final),
        "be_list": _r2(be_list), "gap_to_be": _r2(price - be_list),
        "baselines": lines, "baseline_conflict": len(lines) > 1 and
        any(abs(a["cap_list"] - b["cap_list"]) > 0.01 for a, b in zip(lines, lines[1:])),
    }


def campaign_stock_cash(cli: dict, slots: dict, orch, days: int = 16) -> dict:
    """连档备货与新增采购现金（假设推演）：公式见 Wiki SIM-STRUCT-012 §4。"""
    items = orch.rows_of(cli, "sku_profit") or orch.rows_of(cli, "sku_list")
    if not items:
        return {"available": False}
    total_sales = sum(int(r.get("sku_sales_30d") or 0) for r in items)
    daily_avg = total_sales / 30.0
    weighted_cost = (sum(int(r.get("sku_sales_30d") or 0) * float(r.get("cost_price") or 0) for r in items)
                     / total_sales) if total_sales else 0.0
    vol = 1.2  # Wiki 经验波动系数
    scenarios = [
        ("保守：系数 1.3、退货 8%", 1.3, 0.08),
        ("基准：系数 1.5、退货 8%", 1.5, 0.08),
        ("乐观：系数 1.6、退货 8%", 1.6, 0.08),
        ("压力：系数 1.3、退货 22%", 1.3, 0.22),
        ("压力：系数 1.6、退货 22%", 1.6, 0.22),
    ]
    out = []
    for label, coef, refund in scenarios:
        demand = safety = total = book_cost = buy = buy_cash = 0
        by_sku = []
        for r in items:
            d_daily = (int(r.get("sku_sales_30d") or 0) / 30.0) * coef / (1 - refund)
            di = math.ceil(d_daily * days)
            si = math.ceil(d_daily * float(r.get("replenish_lead_days") or 0) * vol)
            ti = di + si
            avail = int(r.get("stock_available") or 0)
            need = max(ti - avail, 0)
            cost = float(r.get("cost_price") or 0)
            demand += di
            safety += si
            total += ti
            book_cost += ti * cost
            buy += need
            buy_cash += need * cost
            by_sku.append({"sku_id": r["sku_id"], "available": avail, "need_total": ti,
                           "gap": need, "gap_cash": _r2(need * cost),
                           "moq": int(r.get("moq") or 0),
                           "lead_days": int(r.get("replenish_lead_days") or 0)})
        out.append({"label": label, "coef": coef, "refund": refund,
                    "demand_raw": round(total_sales / 30.0 * days * coef / (1 - refund)),
                    "demand": demand, "safety": safety, "total": total,
                    "book_cost": _r2(book_cost), "buy": buy, "buy_cash": _r2(buy_cash),
                    "by_sku": by_sku})
    cash = sorted(orch.rows_of(cli, "cashflow"), key=lambda r: str(r.get("stat_date") or ""))
    daily_cash = _r2(cash[-1].get("cash_balance")) if cash and cash[-1].get("cash_balance") is not None else None
    profile = orch.rows_of(cli, "seller_profile")
    master_cash = _r2(profile[0].get("cash_balance")) if profile and profile[0].get("cash_balance") is not None else None
    base = next((x for x in out if x["label"].startswith("基准")), out[0])
    gaps = {x["sku_id"]: x for x in base["by_sku"] if x["gap"] > 0}
    return {
        "available": True, "days": days, "sku_count": len(items),
        "total_sales": total_sales, "daily_avg": _r2(daily_avg),
        "weighted_cost": _r2(weighted_cost), "scenarios": out,
        "daily_cash": daily_cash, "master_cash": master_cash,
        "tight_skus": gaps,
    }
