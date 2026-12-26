"""指标语义登记与口径守卫（Skill v2 · P0-1 / P1-7）。

分工：RAG 出规则，脚本出数值，本模块决定「哪些数值可以相加、来自哪张表、
两表冲突时怎么披露」。所有渲染层不得绕过本模块自行汇总店铺级指标。

核心口径红线：
  - trf_traffic_daily 主键 (seller_id, sku_id, stat_date)：SKU×日粒度，UV/PV/VISIT/
    公域UV/私域UV/加购/收藏均不可跨 SKU 行相加冒充店铺去重值；
  - 店铺去重 UV = mch_sellers.shop_uv_30d；
  - 店铺 DAU = trf_traffic_daily.dau 按日 MAX（同店同日各 SKU 行同值），
    主档 mch_sellers.shop_dau_30d_avg 为另一快照，两者须同时披露；
  - 会话级指标（店铺 PV、访问深度、跳出率、公私域 UV 占比）在现有表粒度下不可算；
  - 现金、TACOS、GMV 存在跨表口径差，必须双数都报并先统一口径再下结论。
"""
from __future__ import annotations

try:
    import wiki_caliber as caliber
except ImportError:  # 兼容直接以脚本目录外调用
    caliber = None

# 指标语义登记表：metric -> 语义契约（口径来源以 vault/40_structured/SIM-STRUCT-010~012 为准）
METRIC_SEMANTICS = {
    "shop_uv_30d": {
        "source": "mch_sellers.shop_uv_30d",
        "granularity": "店铺级/近30天去重",
        "additive": False,
        "conflict_group": None,
        "usage": "店铺 UV、CVR、UV价值、客单价等店铺级分母的唯一合法来源",
    },
    "shop_dau_30d_avg": {
        "source": "mch_sellers.shop_dau_30d_avg",
        "granularity": "店铺级/近30天日均快照",
        "additive": False,
        "conflict_group": "dau",
        "usage": "与逐日 MAX 算出的日均 DAU 并列披露，不得任选其一",
    },
    "dau": {
        "source": "trf_traffic_daily.dau",
        "granularity": "店铺级日活（同店同日各 SKU 行同值）",
        "additive": False,
        "dedup_rule": "按 stat_date 取 MAX，再求日均；禁止 SUM",
        "conflict_group": "dau",
        "usage": "日均 DAU、日区间、最近一日 DAU",
    },
    "uv": {
        "source": "trf_traffic_daily.uv",
        "granularity": "SKU×日",
        "additive": False,
        "conflict_group": None,
        "usage": "仅可用于单 SKU 单日维度说明；禁止跨 SKU 行相加冒充店铺 UV",
    },
    "pv": {
        "source": "trf_traffic_daily.pv",
        "granularity": "SKU×日",
        "additive": False,
        "conflict_group": None,
        "usage": "禁止跨 SKU 行相加冒充店铺 PV；店铺 PV 需页面级明细",
    },
    "visit_count": {
        "source": "trf_traffic_daily.visit_count",
        "granularity": "SKU×日/30分钟会话窗口",
        "additive": False,
        "conflict_group": None,
        "usage": "禁止跨 SKU 行相加；访问深度需会话级明细",
    },
    "public_uv": {
        "source": "trf_traffic_daily.public_uv",
        "granularity": "SKU×日",
        "additive": False,
        "conflict_group": None,
        "usage": "公私域访客存在重叠，禁止跨行相加或计算占比",
    },
    "private_uv": {
        "source": "trf_traffic_daily.private_uv",
        "granularity": "SKU×日",
        "additive": False,
        "conflict_group": None,
        "usage": "公私域访客存在重叠，禁止跨行相加或计算占比",
    },
    "bounce_rate": {
        "source": "trf_traffic_daily.bounce_rate",
        "granularity": "SKU×日",
        "additive": False,
        "conflict_group": None,
        "usage": "仅单 SKU 单日有效，禁止汇总为店铺跳出率",
    },
    "visit_depth": {
        "source": "trf_traffic_daily.visit_depth",
        "granularity": "SKU×日",
        "additive": False,
        "conflict_group": None,
        "usage": "店铺访问深度需会话级明细，不可由 SKU 行 PV/Visit 比值替代",
    },
    "cart_count": {
        "source": "trf_traffic_daily.cart_count",
        "granularity": "SKU×日/事件计数",
        "additive": True,
        "conflict_group": None,
        "usage": "加购事件数可跨行相加；但事件数≠加购人数，加购率分母须用店铺去重 UV",
    },
    "favorite_count": {
        "source": "trf_traffic_daily.favorite_count",
        "granularity": "SKU×日/事件计数",
        "additive": True,
        "conflict_group": None,
        "usage": "收藏事件数可跨行相加；事件数≠收藏人数",
    },
    "impression": {
        "source": "trf_traffic_daily.impression",
        "granularity": "SKU×日/事件计数",
        "additive": True,
        "conflict_group": None,
        "usage": "曝光事件数可跨行相加用于 CTR 分子",
    },
    "click": {
        "source": "trf_traffic_daily.click",
        "granularity": "SKU×日/事件计数",
        "additive": True,
        "conflict_group": None,
        "usage": "点击事件数可跨行相加用于 CTR 分子",
    },
    "cash_balance": {
        "source": "fin_cashflow_daily.cash_balance / mch_sellers.cash_balance",
        "granularity": "逐日现金 / 主档快照",
        "additive": False,
        "conflict_group": "cash",
        "usage": "两表口径冲突时必须双数都报，禁止任选其一直接下资金结论",
    },
    "tacos": {
        "source": "ad_campaign_daily / txn_orders_daily",
        "granularity": "广告表 vs 订单表口径",
        "additive": False,
        "conflict_group": "ad_attribution",
        "usage": "两表分母不同，必须双数都报并先统一口径，禁止混用下付费依赖结论",
    },
    "gmv": {
        "source": "txn_orders_daily / mch_sellers.shop_gmv_30d",
        "granularity": "订单日表累计 / 主档快照",
        "additive": False,
        "conflict_group": "gmv",
        "usage": "两表有快照口径差，须披露并说明本次统一采用的口径",
    },
}

INSUFFICIENT_GRANULARITY = {
    "shop_pv": "现有流量表是 SKU×日粒度，PV 不可跨行相加，店铺级 PV 需页面级明细",
    "visit_depth": "现有流量表无会话级明细，访问深度需按会话统计，不能用 SKU 行 PV÷Visit 代替",
    "bounce_rate": "现有流量表无会话级明细，店铺跳出率需按会话统计",
    "public_private_share": "公私域 UV 存在重叠且为 SKU×日粒度，需用户级去重数据后才能算占比",
    "event_cart_rate_by_person": "事件级加购数≠加购人数，按人数计算需用户级明细",
}


def rows_of(cli: dict, metric: str) -> list[dict]:
    v = cli.get(metric, {})
    if not isinstance(v, dict) or not v.get("ok"):
        return []
    return v.get("data", {}).get("rows") or []


def shop_uv(cli: dict):
    """店铺近 30 天去重 UV（唯一合法店铺级 UV 来源）。"""
    prof = next(iter(rows_of(cli, "seller_profile")), {})
    v = prof.get("shop_uv_30d")
    return int(v) if v not in (None, "") else None


def shop_dau_snapshot(cli: dict):
    prof = next(iter(rows_of(cli, "seller_profile")), {})
    v = prof.get("shop_dau_30d_avg")
    return int(v) if v not in (None, "") else None


def daily_dau_stats(cli: dict) -> dict:
    """按 stat_date 取 MAX，禁止 SUM；同时给出日区间与最近一日。"""
    day_dau = {}
    for r in rows_of(cli, "traffic"):
        ds = str(r.get("stat_date") or "")
        if ds:
            day_dau[ds] = max(day_dau.get(ds, 0), int(r.get("dau") or 0))
    if not day_dau:
        return {"available": False, "avg": None, "latest": None,
                "min_day": None, "max_day": None, "days": 0}
    vals = list(day_dau.values())
    return {
        "available": True,
        "avg": round(sum(vals) / len(vals), 2),
        "latest": day_dau[max(day_dau)],
        "latest_date": max(day_dau),
        "min_day": min(vals), "max_day": max(vals),
        "days": len(day_dau),
        "rule": "按日取 MAX（同店同日各 SKU 行同值，不可 SUM）",
    }


def event_sum(cli: dict, field: str) -> int:
    """仅允许 Wiki 口径合同 additive_fields 白名单内的字段跨 SKU 行相加。"""
    wiki_additive = caliber.is_additive(field) if caliber else None
    additive = wiki_additive if wiki_additive is not None else METRIC_SEMANTICS.get(field, {}).get("additive")
    if additive is not True:
        raise ValueError(f"禁止跨行相加的非可加指标：{field}")
    return sum(int(r.get(field) or 0) for r in rows_of(cli, "traffic"))


def conflict_report(cli: dict) -> list[dict]:
    """检测跨表同名指标口径冲突，返回需要双数披露的冲突清单。"""
    conflicts = []
    prof = next(iter(rows_of(cli, "seller_profile")), {})
    cf = rows_of(cli, "cashflow")
    if cf:
        latest = max(cf, key=lambda r: str(r.get("stat_date") or ""))
        daily_cash = float(latest.get("cash_balance") or 0)
        master_cash = prof.get("cash_balance")
        if master_cash not in (None, "") and abs(daily_cash - float(master_cash)) > 0.01:
            conflicts.append({
                "group": "cash",
                "labels": ["逐日现金余额", "商家主档可用资金余额"],
                "values": [round(daily_cash, 2), round(float(master_cash), 2)],
                "sources": ["fin_cashflow_daily.cash_balance", "mch_sellers.cash_balance"],
                "notice": (caliber.conflict_notice("cash") if caliber else None)
                          or "两表余额口径不一致，两个数字都需要如实告诉商家，不能任选一个直接下「钱够/不够投」结论",
            })
    dau = daily_dau_stats(cli)
    snap = shop_dau_snapshot(cli)
    if dau["available"] and snap is not None and abs(dau["avg"] - snap) > 0.5:
        conflicts.append({
            "group": "dau",
            "labels": ["流量日表按日 MAX 日均 DAU", "商家主档日均 DAU"],
            "values": [round(dau["avg"], 2), snap],
            "sources": ["trf_traffic_daily.dau", "mch_sellers.shop_dau_30d_avg"],
            "notice": (caliber.conflict_notice("dau") if caliber else None)
                      or "两个日均 DAU 快照不同，需要一并披露并说明口径来源",
        })
    ad = rows_of(cli, "ad_daily")
    od = rows_of(cli, "orders")
    if ad and od:
        ad_spend = sum(float(r.get("spend") or 0) for r in ad)
        ad_attributed = sum(float(r.get("attributed_gmv") or r.get("pay_amount") or 0) for r in ad)
        order_net = sum(float(r.get("net_transaction_amount") or r.get("effective_amount") or 0) for r in od)
        if ad_attributed > 0 and order_net > 0 and abs(ad_attributed - order_net) > 0.01:
            conflicts.append({
                "group": "ad_attribution",
                "labels": ["广告表归因成交/消耗口径", "订单表净成交口径"],
                "values": [round(ad_attributed, 2), round(order_net, 2)],
                "sources": ["ad_campaign_daily", "txn_orders_daily"],
                "notice": (caliber.conflict_notice("ad_attribution") if caliber else None)
                          or "广告表与订单表的归因/净成交口径不一致，TACOS 与付费依赖结论须双数披露并先统一口径",
            })
    gmv_master = prof.get("shop_gmv_30d")
    if od and gmv_master not in (None, ""):
        order_gmv = sum(float(r.get("pay_amount") or r.get("gmv_amount") or 0) for r in od)
        if order_gmv > 0 and abs(order_gmv - float(gmv_master)) > 0.01:
            conflicts.append({
                "group": "gmv",
                "labels": ["订单日表累计 GMV", "商家主档近30天 GMV"],
                "values": [round(order_gmv, 2), round(float(gmv_master), 2)],
                "sources": ["txn_orders_daily", "mch_sellers.shop_gmv_30d"],
                "notice": (caliber.conflict_notice("gmv") if caliber else None)
                          or "订单日表与主档快照存在口径差，须说明本次统计统一采用的口径",
            })
    return conflicts


def shop_level_metrics(cli: dict) -> dict:
    """店铺级合规指标摘要，渲染层只允许从此处取店铺去重类数值。"""
    return {
        "shop_uv": shop_uv(cli),
        "dau": daily_dau_stats(cli),
        "dau_snapshot": shop_dau_snapshot(cli),
        "event_impressions": event_sum(cli, "impression"),
        "event_clicks": event_sum(cli, "click"),
        "event_cart": event_sum(cli, "cart_count"),
        "event_favorite": event_sum(cli, "favorite_count"),
        "insufficient": INSUFFICIENT_GRANULARITY,
        "conflicts": conflict_report(cli),
    }
