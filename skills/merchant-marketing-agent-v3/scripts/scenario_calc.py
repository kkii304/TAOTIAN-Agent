"""v3.0 确定性情景计算（遵循 Wiki SIM-STRUCT-012 口径合同）。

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


def _sku_econ(sku: dict, shop_coupon: float, cross_coupon: float, target: float | None,
              rate_override: float | None = None) -> dict:
    """按 Wiki SIM-STRUCT-012 统一公式算单件真实毛利与保本 ROI。"""
    rate = rate_override if rate_override is not None else (
        caliber.official_discount_tier(sku.get("discount_tier")) or 0.0)
    price = float(sku["list_price"])
    off = _r2(price * rate)
    fin = _r2(max(0.0, price - off - shop_coupon - cross_coupon))
    fee = _r2(fin * float(sku.get("platform_fee_rate") or 0))
    profit = _r2(fin - float(sku.get("cost_price") or 0) - fee
                 - float(sku.get("fulfillment_cost") or 0) - float(sku.get("return_loss_per_order") or 0))
    margin = round(profit / fin, 4) if fin > 0 else -1.0
    roi = round(1.0 / (margin - target), 2) if target is not None and margin > target else None
    return {"rate": rate, "official_discount": off, "shop_coupon": shop_coupon,
            "cross_coupon": cross_coupon, "final_price": fin, "platform_fee": fee,
            "unit_profit": profit, "true_margin": margin, "be_roi": roi,
            "safety_roi": round(roi * 1.1, 2) if roi is not None else None}


def campaign_tiering(cli: dict, slots: dict, orch) -> dict:
    """大促报品分层：仅官方立减基线 + 同级店铺券互斥 + 跨店券子订单分摊算例。"""
    items = orch.rows_of(cli, "sku_profit") or orch.rows_of(cli, "sku_list")
    if not items:
        return {"available": False}
    profile = orch.rows_of(cli, "seller_profile")
    prof = profile[0] if profile else {}
    target = float(prof["target_net_margin"]) if prof.get("target_net_margin") not in (None, "") else None
    promos = orch.rows_of(cli, "promo_config")
    top_sales = {r["sku_id"] for r in sorted(items, key=lambda x: -int(x.get("sku_sales_30d") or 0))[:2]}
    rows = []
    for sku in items:
        e = _sku_econ(sku, 0.0, 0.0, target)
        sid = str(sku["sku_id"])
        if int(sku.get("is_slow_moving") or 0) == 1:
            role = "清仓款，系统标记滞销"
        elif sid in top_sales:
            role = "爆款引流"
        elif str(sku.get("discount_tier")) == "T3":
            role = "高让利利润款"
        elif float(sku["list_price"]) < 100:
            role = "低价承接款"
        elif e["true_margin"] >= 0.49:
            role = "利润款"
        else:
            role = "承接款"
        rows.append({"sku_id": sid, "short": sid.split("-")[-1], "tier": str(sku.get("discount_tier") or ""),
                     "list_price": float(sku["list_price"]), "sales": int(sku.get("sku_sales_30d") or 0),
                     "gmv": float(sku.get("sku_gmv_30d") or 0),
                     "turnover": float(sku.get("turnover_days") or 0),
                     "is_slow_moving": int(sku.get("is_slow_moving") or 0), "role": role, **e})

    shop_level = [p for p in promos if p.get("coupon_type") in {"店铺券", "商品券"}
                  and str(p.get("sku_scope")) == "全店"]
    by_id = {r["sku_id"]: r for r in rows}
    by_sku = {str(s["sku_id"]): s for s in items}
    shop_cover = {}
    for p in shop_level:
        pid = p.get("promo_id")
        hit = [r["sku_id"] for r in rows
               if r["list_price"] >= float(p.get("threshold") or 0)]
        shop_cover[pid] = {"promo": p, "hit": hit}
    best_shop = max(shop_level, key=lambda p: float(p.get("face_value") or 0)) if shop_level else None
    p3_rows = []
    if best_shop:
        for sid in shop_cover.get(best_shop["promo_id"], {}).get("hit", []):
            sku = by_sku[sid]
            p3_rows.append({"sku_id": sid, "short": by_id[sid]["short"],
                            **_sku_econ(sku, float(best_shop["face_value"]), 0.0, target)})

    # 跨店券：须同一子订单中圈品金额达门槛；以 2 件单品均价分摊店铺券与跨店券
    cross_case = None
    cross_promos = [p for p in promos if p.get("coupon_type") in {"跨店满减", "品类券"}]
    for cp in cross_promos:
        scope = str(cp.get("sku_scope") or "")
        sku = by_sku.get(scope)
        if not sku:
            continue
        qty = 2
        subtotal = _r2(float(sku["list_price"]) * qty)
        shop_p = None
        if best_shop and subtotal >= float(best_shop["threshold"] or 0):
            shop_p = best_shop
        if subtotal >= float(cp["threshold"] or 0) or shop_p:
            per_cross = _r2(float(cp["face_value"]) / qty)
            per_shop = _r2(float(shop_p["face_value"]) / qty) if shop_p else 0.0
            e = _sku_econ(sku, per_shop, per_cross, target)
            cross_case = {"sku_id": scope, "short": by_id[scope]["short"], "qty": qty,
                          "subtotal": subtotal, "cross_promo": cp, "shop_promo": shop_p,
                          "per_cross": per_cross, "per_shop": per_shop, **e}
            break

    return {
        "available": True, "rows": rows, "target": target,
        "margins": (min(r["true_margin"] for r in rows), max(r["true_margin"] for r in rows)),
        "shop_cover": shop_cover, "best_shop": best_shop, "p3_rows": p3_rows,
        "cross_case": cross_case,
        "response_rate_3min": prof.get("response_rate_3min"),
        "pxi_score": prof.get("pxi_score"),
    }


def full_funnel_diagnosis(cli: dict, slots: dict, orch) -> dict:
    """流量结构与转化漏斗完整诊断：店铺去重 UV、DAU 逐日 MAX、稀疏无记录与分段。"""
    tr = orch.rows_of(cli, "traffic")
    od = orch.rows_of(cli, "orders")
    prof_rows = orch.rows_of(cli, "seller_profile")
    if not tr or not od or not prof_rows:
        return {"available": False}
    prof = prof_rows[0]
    imp = sum(int(r.get("impression") or 0) for r in tr)
    clk = sum(int(r.get("click") or 0) for r in tr)
    cart = sum(int(r.get("cart_count") or 0) for r in tr)
    fav = sum(int(r.get("favorite_count") or 0) for r in tr)
    pay_orders = sum(int(r.get("pay_orders") or 0) for r in od)
    pay_amount = _r2(sum(float(r.get("pay_amount") or 0) for r in od))
    refund_amount = _r2(sum(float(r.get("refund_amount") or 0) for r in od))
    refund_orders = sum(int(r.get("refund_orders") or 0) for r in od)
    shop_uv = int(prof.get("shop_uv_30d") or 0)
    dau_profile = prof.get("shop_dau_30d_avg")
    by_day = {}
    for r in tr:
        by_day.setdefault(str(r.get("stat_date") or ""), []).append(r.get("dau"))
    daus = [max(float(x) for x in vals if x is not None) for vals in by_day.values()
            if any(x is not None for x in vals)]
    dau_avg = _r2(sum(daus) / len(daus)) if daus else None

    def _seg(label: str, a: str, b: str) -> dict:
        rs = [r for r in tr if a <= str(r.get("stat_date") or "") <= b]
        os_ = [r for r in od if a <= str(r.get("stat_date") or "") <= b]
        i = sum(int(r.get("impression") or 0) for r in rs)
        c = sum(int(r.get("click") or 0) for r in rs)
        return {"label": label, "imp": i, "ctr": round(c / i, 4) if i else 0.0,
                "cart": sum(int(r.get("cart_count") or 0) for r in rs),
                "pay_orders": sum(int(r.get("pay_orders") or 0) for r in os_),
                "pay_amount": _r2(sum(float(r.get("pay_amount") or 0) for r in os_)),
                "refund_amount": _r2(sum(float(r.get("refund_amount") or 0) for r in os_))}

    dates = sorted(by_day)
    segs = []
    if len(dates) >= 5:
        cuts = [(dates[0], dates[6]), (dates[7], dates[13]), (dates[14], dates[20]),
                (dates[21], dates[27]), (dates[28], dates[-1])]
        for idx, (a, b) in enumerate(cuts, 1):
            segs.append(_seg(f"{a[5:]}～{b[5:]}", a, b))
    skus = orch.rows_of(cli, "sku_list") or orch.rows_of(cli, "sku_profit")
    refund_skus = sorted(({"sku_id": r.get("sku_id"),
                           "refund_rate": float(r.get("refund_rate_30d") or 0)}
                          for r in skus), key=lambda x: -x["refund_rate"])
    inv = sorted(orch.rows_of(cli, "inventory"), key=lambda r: str(r.get("stat_date") or ""))
    inv_last = [r for r in inv if r.get("stat_date") == inv[-1].get("stat_date")] if inv else []
    inv_avail = sum(int(r.get("available_stock") or 0) for r in inv_last)
    inv_act = sum(int(r.get("activity_stock") or 0) for r in inv_last)
    sparse = {m: len(orch.rows_of(cli, m)) == 0
              for m in ("ad_daily", "content_daily", "live_daily", "customer_summary", "compliance")}
    return {
        "available": True, "impression": imp, "click": clk,
        "ctr": round(clk / imp, 4) if imp else 0.0,
        "shop_uv": shop_uv, "cart": cart, "favorite": fav,
        "pay_orders": pay_orders, "pay_amount": pay_amount,
        "refund_amount": refund_amount, "refund_orders": refund_orders,
        "refund_rate": round(refund_amount / pay_amount, 4) if pay_amount else 0.0,
        "net": _r2(pay_amount - refund_amount),
        "cvr": round(pay_orders / shop_uv, 4) if shop_uv else None,
        "aov": _r2(pay_amount / pay_orders) if pay_orders else None,
        "uv_value": _r2(pay_amount / shop_uv) if shop_uv else None,
        "dau_avg": dau_avg, "dau_min": min(daus) if daus else None,
        "dau_max": max(daus) if daus else None, "dau_profile": dau_profile,
        "ctr_seg_range": (min(s["ctr"] for s in segs), max(s["ctr"] for s in segs)) if segs else None,
        "segments": segs, "refund_skus": refund_skus,
        "inv_date": inv[-1].get("stat_date") if inv else None,
        "inv_rows": inv_last, "inv_avail": inv_avail, "inv_act": inv_act,
        "inv_ratio": round(inv_act / inv_avail, 4) if inv_avail else None,
        "sparse": sparse,
    }
