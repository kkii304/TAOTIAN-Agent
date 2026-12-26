---
doc_id: "SIM-STRUCT-010"
title: "数据表重合概念与冲突裁决总表"
layer: "structured"
source_level: "L3"
source_url: "内部口径合同（基于 taotian_demo.db 表结构梳理）"
effective_date: "2026-11-26"
expire_date: "2027-12-31"
crawl_date: "2026-12-26"
applicable_scene: ["口径", "取数标准", "跨表冲突", "冲突裁决", "结构化"]
authority: 45
summary: "系统登记 20 组跨表重合概念：每组标明涉及字段、粒度、权威来源与何时取哪个数、冲突时如何双报、禁止的混用做法。口径类冲突以本页为准，L1 平台规则优先。"
core_concepts: ["口径冲突", "重合概念", "权威来源", "取数标准", "双数披露", "粒度", "快照"]
version: "v1.0"
aliases: ["SIM-STRUCT-010", "表间口径", "重合概念总表", "取数标准"]
tags: ["L3", "structured", "口径合同", "跨表冲突", "取数标准"]
status: "active"
---

# 数据表重合概念与冲突裁决总表

## 摘要

本页解决「同一业务概念在多张表都有字段，到底该取哪个」的问题。**先定概念、再定对象、再定时间窗、最后定字段**；严禁看到同名或近义字段就随手取第一行。

裁决总原则（与 [[02_来源分级与冲突裁决规则]] 一致）：
1. **L1 平台规则 > L2 权威公开信息 > L3 模拟经验**；本页为 L3 内部口径合同，用于裁决表间数值冲突，不得覆盖 L1 平台条款。
2. **同一概念跨表出现时，按「本题对象粒度 + 时间语义」选权威来源**；不是任意取其一，也不能相加。
3. **两表权威口径本身不一致且都会影响结论时，必须双数披露 + 标明来源/窗口/粒度，先统一口径再下确定性结论**（如「钱够投」「健康」「可扩量」）。
4. 逐日明细与主档快照冲突时，按本题问法选主口径，另一数作为并列披露，禁止把差值写成时间趋势。
5. 缺字段或稀疏表时输出「不能计算」及所需字段，**不补 0、不拿别的指标代替**。

## 重合概念总表（20 组）

| # | 重合概念 | 涉及表与字段 | 粒度 | 权威来源与取数时机 | 冲突处理 / 禁止做法 |
|---|---|---|---|---|---|
| 1 | 官方立减档位 | `sku_master.discount_tier` + `discount_tier_2026d12.csv`；`prm_promo_config.official_discount_rate` | SKU×活动 | **算真实到手价/毛利一律取 SKU 的 `discount_tier` 映射档位**（T1=1%、T2=5%、T3=12%），按 `商家×类目/SKU×活动×日期` 解析 | `prm_promo_config.official_discount_rate` 是券行冗余字段，**不是 SKU 档位**；禁止取全表 MAX、禁止默认 5%/10% |
| 2 | 商品标价 | `sku_master.list_price`；`price_history_daily.list_price`；`prm_promo_config.activity_price` | 主档 / SKU×日 / 券配置 | 当前算价取 `sku_master.list_price`；**最低价校验**取 `price_history_daily` 逐日明细；活动价仅作报名快照 | 逐日标价与主档标价不同属正常口径差，不可混用同一公式；禁止用 `activity_price` 充当当前标价 |
| 3 | 最低价双线基线 | `sku_master.min_list_price_15d` / `min_list_price_30d` / `min_coupon_price_30d` / `history_min_price`；`price_history_daily.universal_coupon_price` | 主档基线 / SKU×日 | 最低标价线取 `min_list_price_30d`（超级立减为 15 天）；最低普惠券后价线取 `min_coupon_price_30d`；逐日明细用于核对主档是否过期 | 两条线**同时算**，取同时满足两条约束的较小上限；禁止固定断言某一条总是更紧；主档基线与逐日明细不一致时双数披露 |
| 4 | 优惠生效 vs 计入校验基线 | `prm_promo_config.is_locked` / `registration_status` / `cover_full_campaign`；`min_coupon_price_30d` | 券配置 | **两个独立布尔判断**：①是否实际生效并计成本（已锁定券一律计入、有效期+门槛+圈品达标计入）；②是否计入最低价校验基线（按 `min_price_inclusion_matrix.yaml` 与 L1 规则） | 「不纳入校验基线」≠「不生效、不计成本」；禁止因不进基线就把它从到手价里剔除 |
| 5 | 可用/占用/在途/活动库存 | `sku_master.stock_available` / `stock_occupied` / `stock_in_transit` / `activity_stock`；`inv_inventory_daily.available_stock` / `occupied_stock` / `in_transit_stock` / `activity_stock` | 主档快照 / SKU×日 | **最新库存快照按「商家+SKU+最大 stat_date」取 `inv_inventory_daily`**；主档快照用于核对，仅在逐日表稀疏时回退并声明 | 禁止取全表第一条或旧日期；禁止把 `activity_stock`（活动占用额度）与 `occupied_stock`（已占用）混用；限购件数不能替代库存核算 |
| 6 | 库存周转天数 vs 覆盖天数 | `sku_master.turnover_days`；`inv_inventory_daily.stock_days`；公式 `available_stock ÷ 近30天日均销量` | SKU | **周转天数**（资金效率）= 平均库存 ÷ 日均销售成本，取 `sku_master.turnover_days`；**覆盖/可售天数**（断货判断）= 最新可用库存 ÷ 近 30 天日均销量，逐款现算 | 两者单位都是天但含义不同，**禁止互代**；禁止拿 `avail <= lead_days`（件 vs 天）判补货；禁止由 `is_slow_moving` 触发却写死「周转超过 60 天」 |
| 7 | 店铺去重 UV | `mch_sellers.shop_uv_30d`；`sku_master.sku_uv_30d`；`trf_traffic_daily.uv` | 店铺30天 / SKU30天 / SKU×日 | 店铺级 UV、CVR、UV价值、客单价分母**唯一合法来源 = `mch_sellers.shop_uv_30d`**；SKU 行 UV 仅单 SKU 维度说明 | **禁止 SKU 行 UV 跨行相加、禁止跨天日 UV 相加冒充周期 UV**；事件率不得冒充去重人数率 |
| 8 | 店铺 DAU | `mch_sellers.shop_dau_30d_avg`；`trf_traffic_daily.dau` | 店铺30天日均快照 / 店铺×日 | 日区间/最近一日 DAU 取 `trf_traffic_daily.dau` **按 stat_date 取 MAX 再求日均**；主档日均 DAU 并列披露 | **禁止跨 SKU SUM**，禁止把日 DAU 相加当月活；两表日均差 >0.5 必须双数披露 |
| 9 | PV / 会话 / 访问深度 / 跳失率 | `trf_traffic_daily.pv` / `visit_count` / `visit_depth` / `bounce_rate` | SKU×日（含 30 分钟会话窗口） | 只可按单 SKU 单日说明；店铺 PV、访问深度、跳失率**现有表粒度不可算** | 禁止 PV/Visit 行汇总冒充店铺会话指标；须页面级或会话 ID 明细，明确写「不可计算」及所需字段 |
| 10 | 公私域 UV | `trf_traffic_daily.public_uv` / `private_uv`；`mch_sellers.shop_uv_30d` | SKU×日 / 店铺 | 同一用户可跨来源与多 SKU，现有行不可相加；需 `user_id×来源` 明细按期/用户去重后分组 | 禁止用行汇总造公私域占比；不可算时必须说明去重顺序 |
| 11 | 成交 / GMV / 净成交 | `txn_orders_daily.pay_amount` / `effective_amount` / `net_transaction_amount` / `gmv_amount`；`mch_sellers.shop_gmv_30d`；`sku_master.sku_gmv_30d` | 订单SKU×日 / 店铺快照 / SKU快照 | **全量 SKU 经营规划（货盘集中度、广告费上限、可承受投放空间）用 `sku_master.sku_gmv_30d`**（30 天全量快照，分母覆盖全部 SKU）；**付费实绩归因与广告健康度用 `txn_orders_daily.net_transaction_amount`**（扣退款后净成交）；店铺 GMV 规模用订单日表 `gmv_amount`/`pay_amount` 与 `shop_gmv_30d` 并列披露 | 订单日表为稀疏样本，不得作为全店/全 SKU 广告上限的分母；广告表成交≠订单表净成交；两表冲突时**双数都报并先统一归因窗口与退款口径**，禁止单取其一 |
| 12 | 广告归因成交与 ROI | `ad_campaign_daily.pay_amount` / `natural_pay_amount` / `roi_reported` / `roi_effective` / `acos` / `tacos` | 计划×SKU×日×阶段 | **加权有效 ROI / ACOS / TACOS = Σ(消耗×指标) ÷ Σ消耗**（或按定义 Σ消耗÷Σ(支付额−自然成交)）；`roi_reported` 仅作对比，不用于止损决策 | 禁止对计划行取简单平均、禁止只取每个计划首日；禁止把报表 ROI 与有效 ROI 的口径差写成时间趋势 |
| 13 | 广告消耗 | `ad_campaign_daily.spend`；`fin_cashflow_daily.ad_spend` | 计划×SKU×日 / 店铺×日 | 分计划/分 SKU/分阶段聚合取 `ad_campaign_daily.spend`；店铺日现金流对账取 `fin_cashflow_daily.ad_spend` | 两表统计维度不同，差额须披露；无投放记录时写「不能计算」，禁止补 0 |
| 14 | 现金余额 | `fin_cashflow_daily.cash_balance`；`mch_sellers.cash_balance` | 店铺×日 / 店铺主档快照 | 按最新 stat_date 取逐日现金余额；主档可用资金余额**并列披露** | 两表不一致时**双数都报**，统一前禁止下「钱够投 / 资金充足」结论 |
| 15 | 退款率 | `sku_master.refund_rate_30d`；`mch_sellers.return_refund_rate`；`txn_orders_daily.refund_orders / pay_orders`；`live_session_daily.return_rate_live` | SKU / 店铺 / 订单SKU×日 / 直播场次 | **逐 SKU 备货修正与真实毛利取 `sku_master.refund_rate_30d`**；店铺风控取 `mch_sellers.return_refund_rate`；直播复盘取 `return_rate_live` | 备货放大倍率用 `1÷(1−本SKU退款率)`，禁止写成 `1+r`；安全库存、运费险、退货损耗另算，不可混成一个系数 |
| 16 | 加购 / 收藏事件 | `trf_traffic_daily.cart_count` / `favorite_count`；`txn_orders_daily.cart_count` / `favorite_count`；`ad_campaign_daily.cart_count`；`cnt_content_daily.cart_count`；`live_session_daily.cart_click_count` | 事件计数（各来源粒度不同） | 按本题对象选对应来源：全店流量事件取 `trf_traffic_daily`；付费归因取 `ad_campaign_daily`；直播取 `live_session_daily` | **事件数 ≠ 去重人数**；加购事件率不能对标人数率阈值；多源事件不可直接相加去重 |
| 17 | CTR / CVR / UV价值 | `sku_master.ctr_30d` / `cvr_30d`；`trf_traffic_daily.ctr` / `cvr` / `uv_value`；公式重算 | SKU30天 / SKU×日 | 周对比 CTR 取 `trf_traffic_daily` 的 `impression / click` 窗口聚合重算；店铺 CVR = 有效订单数 ÷ 店铺去重 UV；UV价值 = 净成交 ÷ 店铺去重 UV ≈ CVR × 客单价 | 禁止用行 `ctr/cvr/uv_value` 简单平均；分母粒度必须与分子一致 |
| 18 | 商品销量 | `sku_master.sku_sales_30d`；`txn_orders_daily.pay_orders` / `effective_orders`；`inv_inventory_daily.sold_qty` | SKU30天 / SKU×日 | 近 30 天日均销量按 `txn_orders_daily.pay_orders` 在统一闭区间汇总 ÷ 天数；主档 `sku_sales_30d` 作快照核对 | 销量口径与退款口径必须一致；禁止把 `sold_qty` 与 `pay_orders` 混在同一分母 |
| 19 | 目标净利率 | `mch_sellers.target_net_margin`；题面显式给定 | 店铺 / 用户情景 | 店铺结论取主档；**用户题设目标净利率仅用于本次情景**，与库值不同时另报口径冲突 | 禁止把用户题设静默替换成库值，或把库值写成题设 |
| 20 | 客户复购 | `crm_customer_summary.repeat_rate_30d` / `repeat_buyer_count_30d`；`txn_orders_daily.repeat_buyer_orders` | 店铺30天 / 订单SKU×日 | 复购率/CLV/RFM 取 `crm_customer_summary`；稀疏时明确无记录，不补 0 | 禁止用订单行 `repeat_buyer_orders` 自行拼一个与汇总表冲突的复购率 |

## 冲突裁决执行顺序

1. **确定本题对象与粒度**（店铺 / SKU / 计划 / 阶段 / 会话），由 `answer_contract.object_scope` 给出；
2. **确定时间语义**（近 30 天闭区间 / 近 7 日 vs 前 7 日 / 最新快照），由 `SIM-STRUCT-011` 给出；
3. **查本表第 1 列概念对应的权威来源**，唯一来源则直接用；
4. **若两表都有权威口径且数值不同**，两数都报、标来源与窗口、声明「先统一口径」，统一前不得给确定性结论；
5. **若所需字段不存在或粒度不足**，输出「不能计算」+ 所需字段，禁止替代与补 0；
6. 写 `developer.citations` 时挂 `SIM-STRUCT-010`，商家正文**不出现**表名、doc_id 与裁决过程。

## 机器可读合同（口径单一事实来源）

```json
{
  "contract_id": "SIM-STRUCT-010",
  "version": "v1.0",
  "concepts": [
    {"concept": "official_discount_rate", "authoritative": "sku_master.discount_tier + discount_tier_2026d12.csv", "rejected": ["prm_promo_config.official_discount_rate"], "when": "算到手价/真实毛利/保本线", "conflict_action": "按SKU档位解析，禁止取全表MAX或默认档位"},
    {"concept": "list_price", "authoritative": "sku_master.list_price", "alternatives": ["price_history_daily.list_price", "prm_promo_config.activity_price"], "when": "当前算价取主档；最低价校验取逐日明细", "conflict_action": "按用途分别取数，禁止跨公式混用"},
    {"concept": "min_price_baseline", "authoritative": ["sku_master.min_list_price_30d", "sku_master.min_coupon_price_30d"], "when": "最低价双线校验（超级立减15天）", "conflict_action": "双线同时算取较小上限；主档与逐日明细不一致时双数披露"},
    {"concept": "promo_effect", "authoritative": "prm_promo_config.is_locked + registration_status + cover_full_campaign + min_price_inclusion_matrix.yaml", "when": "判断优惠是否生效/计成本与是否计入校验基线", "conflict_action": "两个布尔独立判断，不纳入基线不等于不生效"},
    {"concept": "stock_snapshot", "authoritative": "inv_inventory_daily by max(stat_date)", "alternatives": ["sku_master.stock_*"], "when": "最新可用/占用/在途/活动库存", "conflict_action": "按最大统计日取快照，禁止取首行或旧日期"},
    {"concept": "stock_days", "authoritative": "available_stock / avg_daily_sales_30d", "alternatives": ["sku_master.turnover_days", "inv_inventory_daily.stock_days"], "when": "覆盖/可售天数判断货", "conflict_action": "与周转天数严格分离，禁止互代"},
    {"concept": "turnover_days", "authoritative": "sku_master.turnover_days", "when": "资金效率/滞销判断", "conflict_action": "不得充当覆盖天数"},
    {"concept": "shop_uv", "authoritative": "mch_sellers.shop_uv_30d", "rejected": ["sum(trf_traffic_daily.uv)", "sum(sku_master.sku_uv_30d)"], "when": "店铺级UV/CVR/UV价值/客单价分母", "conflict_action": "SKU行UV与跨天日UV均不可相加"},
    {"concept": "dau", "authoritative": "max(trf_traffic_daily.dau) by stat_date", "alternatives": ["mch_sellers.shop_dau_30d_avg"], "when": "日活区间与日均", "conflict_action": "按日MAX；与主档快照差>0.5时双数披露"},
    {"concept": "session_metrics", "authoritative": null, "fields": ["pv", "visit_count", "visit_depth", "bounce_rate", "public_uv", "private_uv"], "when": "店铺级会话指标", "conflict_action": "现有SKU×日粒度不可算，需页面级/会话ID/user_id明细"},
    {"concept": "net_transaction", "authoritative": "txn_orders_daily.net_transaction_amount", "alternatives": ["ad_campaign_daily.pay_amount", "mch_sellers.shop_gmv_30d"], "when": "广告分母、付费健康度、真实成交额", "conflict_action": "与广告表归因成交冲突时双数披露并先统一归因窗口与退款口径"},
    {"concept": "ad_weighted_rate", "authoritative": "sum(spend * rate) / sum(spend)", "when": "加权有效ROI/ACOS/TACOS及阶段/计划/SKU聚合", "conflict_action": "禁止简单平均或取首日行"},
    {"concept": "cash_balance", "authoritative": "fin_cashflow_daily.cash_balance (latest stat_date)", "alternatives": ["mch_sellers.cash_balance"], "when": "资金余额", "conflict_action": "两表不一致必须双数披露，统一前不下资金充足结论"},
    {"concept": "refund_rate", "authoritative": "sku_master.refund_rate_30d", "alternatives": ["mch_sellers.return_refund_rate", "live_session_daily.return_rate_live"], "when": "逐SKU备货修正与毛利", "conflict_action": "放大倍率=1/(1-r)，禁止1+r"},
    {"concept": "target_net_margin", "authoritative": "mch_sellers.target_net_margin", "alternatives": ["user_premise"], "when": "保本线与广告上限", "conflict_action": "用户题设仅用于本次情景，与库值不同另报"}
  ],
  "conflict_groups": [
    {"group": "cash", "sources": ["fin_cashflow_daily.cash_balance", "mch_sellers.cash_balance"], "action": "双数披露，先统一口径再下资金结论"},
    {"group": "dau", "sources": ["trf_traffic_daily.dau", "mch_sellers.shop_dau_30d_avg"], "action": "双数披露并说明按日MAX与主档快照"},
    {"group": "ad_attribution", "sources": ["ad_campaign_daily.pay_amount", "txn_orders_daily.net_transaction_amount"], "action": "双数披露，先统一归因窗口和退款口径"},
    {"group": "gmv", "sources": ["txn_orders_daily.pay_amount", "mch_sellers.shop_gmv_30d"], "action": "双数披露并说明本次统一采用的口径"},
    {"group": "min_price", "sources": ["sku_master.min_*_30d", "price_history_daily.universal_coupon_price"], "action": "双线同时算，主档与逐日明细不一致时双数披露"}
  ]
}
```

## 关联知识

- [[SIM-STRUCT-011 指标粒度、可加性与时间窗口径]] · `L3` — 粒度与窗口
- [[SIM-STRUCT-012 统一计算口径与取数决策标准]] · `L3` — 取数与公式
- [[SIM-STRUCT-003 优惠与保本计算公式集]] · `L3` — 基础公式
- [[02_来源分级与冲突裁决规则]] · `policy` — 来源优先级
- [[conflicts 冲突与时效检测报告]] · `audit` — 已登记冲突与时效
