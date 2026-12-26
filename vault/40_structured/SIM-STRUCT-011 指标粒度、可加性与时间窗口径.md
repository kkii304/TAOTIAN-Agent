---
doc_id: "SIM-STRUCT-011"
title: "指标粒度、可加性与时间窗口径"
layer: "structured"
source_level: "L3"
source_url: "内部口径合同（基于 taotian_demo.db 表结构梳理）"
effective_date: "2026-11-26"
expire_date: "2027-12-31"
crawl_date: "2026-12-26"
applicable_scene: ["口径", "取数标准", "指标粒度", "时间窗", "结构化"]
authority: 45
summary: "定义店铺/SKU/计划/阶段/会话/事件六类粒度、可加性白名单、统一时间窗与最新快照规则，以及稀疏/不可算指标的缺失行为。所有取数与汇总必须先过本页。"
core_concepts: ["粒度", "可加性", "去重", "时间窗", "快照", "稀疏跳过", "不补0"]
version: "v1.0"
aliases: ["SIM-STRUCT-011", "指标粒度", "可加性", "时间窗", "快照规则"]
tags: ["L3", "structured", "口径合同", "指标粒度", "时间窗"]
status: "active"
---

# 指标粒度、可加性与时间窗口径

## 摘要

**粒度决定能不能相加，时间语义决定该取哪一段。** 每个数值在产出前都要声明 `object_scope`（店铺/SKU/计划/阶段/会话）、`grain`（行粒度）、`time_window`（闭区间日期）与 `source_table`；四者不一致时不得进入同一公式。

## 一、粒度与可加性白名单

| 粒度 | 典型表 | 可加字段（可跨行 SUM） | 不可加字段（禁止跨行 SUM） | 正确聚合方式 |
|---|---|---|---|---|
| 店铺快照 | `mch_sellers`、`crm_customer_summary`、`rsk_compliance` | 无（单店一行） | 全部 | 直接取行；`shop_uv_30d`、`target_net_margin`、`cash_balance` 等为唯一店铺级来源 |
| SKU 主档快照 | `sku_master` | 无（单 SKU 一行） | 全部 | 按 `sku_id` 过滤逐款列举；集合题必须枚举全集，不得只取首行 |
| SKU×日 | `trf_traffic_daily`、`inv_inventory_daily`、`price_history_daily` | `impression`、`click`、`cart_count`、`favorite_count`、`sold_qty` | `uv`、`pv`、`visit_count`、`visit_depth`、`bounce_rate`、`public_uv`、`private_uv`、`ctr`、`cvr`、`uv_value`、`stock_days`、`add_cart_cost` | 可加字段按窗口 SUM；去重类按 `user_id` 或店铺级主档取；DAU 按日 MAX |
| 订单 SKU×日 | `txn_orders_daily` | `pay_orders`、`pay_amount`、`cancel_orders`、`cancel_amount`、`refund_orders`、`refund_amount`、`effective_orders`、`effective_amount`、`gmv_amount`、`net_transaction_amount` | `aov` | 先 SUM 分子分母再重算 AOV = `pay_amount ÷ pay_orders`，禁止对行 `aov` 求平均 |
| 计划×SKU×日×阶段 | `ad_campaign_daily` | `spend`、`impression`、`click`、`cart_count`、`pay_orders`、`pay_amount`、`natural_pay_amount` | `cpc`、`cpm`、`cpa`、`roi_reported`、`roi_effective`、`acos`、`tacos`、`budget` | **一律金额或消耗加权**：`Σ(spend×rate) ÷ Σspend`，或按定义 `Σspend ÷ Σ(分母)`；禁止简单平均、禁止取首日行 |
| 内容×日 | `cnt_content_daily` | `impression`、`click`、`cart_count`、`pay_orders`、`pay_amount`、`content_cost` | `ctr`、`cpa_effective`、`age_days` | 先汇总分子分母再重算比率 |
| 直播场次×SKU×日 | `live_session_daily` | `watch_count`、`cart_click_count`、`pay_orders`、`pay_amount`、`live_ad_spend` | `pcu`、`gpm_live`、`return_rate_live`、`duration_minutes` | PCU 按场次取 MAX/分场说明，不可跨场 SUM |
| 会话级（数据缺失） | 无 | — | — | 店铺 PV、访问深度、跳失率、公私域占比需页面级/会话 ID/user_id×来源明细 |

## 二、时间窗口统一规则

1. **默认统计窗**：`2026-11-26 ~ 2026-12-25`，闭区间（`BETWEEN`），30 天；题面指定日期或相对窗口时以题面为准并展示起止日。
2. **近 7 日 / 前 7 日**：以窗口末日为锚点，`近7 = [end-6, end]`、`前7 = [end-13, end-7]`，展示两段的实际起止日期；**不得临时取 12/18–12/25 冒充 12/19–12/25**。
3. **「上周」**：按日历周（周一至周日）解析，展示具体日期，不允许用「近 7 日」近似。
4. **快照类**（库存、主档基线、现金余额）：按「商家 + 对象 + 指标 + **最大 stat_date**」各取一条最新快照；禁止取全表第一条，禁止把不同快照日混在一张表。
5. **`as_of_date` 统一**：一次回答内所有数值使用同一 `as_of_date` 与同一窗口；若某指标只有旧快照，须显式标注快照日期。
6. **窗口变化不是趋势**：同一时点不同口径（如报表 ROI 与有效 ROI、广告表归因与订单净成交）的差值**不是时间变化**，不得写成「从 X 掉到 Y」。
7. **历史 / 模拟规则**：历史规则标「历史材料，不与当期合并」；模拟经验标「模拟经验，非平台官方规定」。

## 三、稀疏与缺失行为（禁止补 0 / 禁止替代）

| 情形 | 正确行为 | 禁止行为 |
|---|---|---|
| `ad_daily` 无记录 | 说明「无付费投放记录，不能计算加购成本 / ROI / 止损」，列出所需字段 | 补 0 消耗、算「单次加购成本 ¥0」、判「达标」 |
| `cnt_content_daily` / `live_daily` / `customer_summary` 稀疏 | 说明「无对应记录」，跳过该维度结论 | 用自然流量事件成本、行业经验或其他表数据代替 |
| 分子分母粒度不一致 | 说明「不能计算」，指出所需去重粒度 | 用 SKU 行 UV 相加凑店铺 UV、用事件率冒充人数率 |
| 券/库存/参数缺项 | 只报可得部分（如覆盖天数、公式），列清缺失项 | 用「我把优先补的款标出来了」伪装完成，或自造系数承诺件数/预算 |

## 四、机器可读合同

```json
{
  "contract_id": "SIM-STRUCT-011",
  "version": "v1.0",
  "default_window": {"start": "2026-11-26", "end": "2026-12-25", "inclusive": true},
  "additive_fields": ["impression", "click", "cart_count", "favorite_count", "sold_qty", "pay_orders", "pay_amount", "cancel_orders", "cancel_amount", "refund_orders", "refund_amount", "effective_orders", "effective_amount", "gmv_amount", "net_transaction_amount", "content_cost", "live_ad_spend", "spend", "natural_pay_amount", "watch_count", "cart_click_count"],
  "non_additive_fields": ["uv", "pv", "visit_count", "visit_depth", "bounce_rate", "public_uv", "private_uv", "ctr", "cvr", "uv_value", "stock_days", "add_cart_cost", "aov", "cpc", "cpm", "cpa", "roi_reported", "roi_effective", "acos", "tacos", "budget", "pcu", "gpm_live", "return_rate_live", "duration_minutes", "age_days", "cpa_effective"],
  "dedup_rules": {
    "shop_uv": "mch_sellers.shop_uv_30d，不跨SKU/日相加",
    "dau": "trf_traffic_daily.dau 按 stat_date MAX 再求日均；与主档快照差>0.5双报",
    "weighted_rate": "sum(spend * rate) / sum(spend) 或 sum(spend) / sum(分母)",
    "ratio_recalc": "先汇总分子分母再相除，禁止行比率求平均",
    "snapshot": "按商家+对象+指标+max(stat_date)取最新"
  },
  "windows": {
    "last7": "[end-6, end]",
    "prev7": "[end-13, end-7]",
    "last_week": "上一个自然周（周一至周日），展示具体日期",
    "as_of_date": "一次回答内所有数值统一 as_of_date 与闭区间"
  },
  "insufficient": {
    "shop_pv": "现有流量表为SKU×日粒度，店铺PV需页面级明细",
    "visit_depth": "需会话级明细，不可用SKU行PV÷Visit替代",
    "bounce_rate": "需会话首尾页行为明细",
    "public_private_share": "需user_id×来源明细，按期/用户去重后分组",
    "event_cart_rate_by_person": "事件数≠加购人数，需用户级去重明细",
    "ad_cart_cost": "无付费投放记录时不能计算，禁止补0"
  },
  "missing_behavior": "输出不能计算及所需字段，禁止补0、禁止替代指标"
}
```

## 关联知识

- [[SIM-STRUCT-010 数据表重合概念与冲突裁决总表]] · `L3` — 概念→权威来源
- [[SIM-STRUCT-012 统一计算口径与取数决策标准]] · `L3` — 取数决策与公式
