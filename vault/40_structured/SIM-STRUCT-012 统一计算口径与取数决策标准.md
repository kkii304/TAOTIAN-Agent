---
doc_id: "SIM-STRUCT-012"
title: "统一计算口径与取数决策标准"
layer: "structured"
source_level: "L3"
source_url: "内部口径合同（与 pricing_calc.py / agent_orchestrator.py 对齐）"
effective_date: "2026-11-26"
expire_date: "2027-12-31"
crawl_date: "2026-12-26"
applicable_scene: ["口径", "取数标准", "统一计算", "取数决策", "结构化"]
authority: 45
summary: "按答案类型规定何时禁止取数、何时必须取数、取哪些表，并统一优惠/到手价/真实毛利/保本ROI/止损线/广告加权/库存覆盖与触发/资金口径的计算公式和数值来源声明。"
core_concepts: ["取数决策", "统一口径", "计算公式", "数值来源类型", "反向边界", "确定性计算"]
version: "v1.0"
aliases: ["SIM-STRUCT-012", "取数决策", "统一计算口径", "计算标准"]
tags: ["L3", "structured", "口径合同", "取数决策", "统一计算"]
status: "active"
---

# 统一计算口径与取数决策标准

## 摘要

**先决定取不取数，再决定取哪些表，最后用同一套公式算。** 纯规则题零取数；混合题规则与店铺取数并行；数据题按 `answer_contract.required_tables` 精确取数；参数算例只用题面参数。正向计算与反向边界（最多加券、最低价、广告上限、新增采购资金）必须由**同一计算器**反解，禁止另写经验比例。

## 一、取数决策树（与 `answer_contract.data_policy` 对齐）

| 问题类型 | `data_policy` | 取数动作 | 允许的证据 |
|---|---|---|---|
| 纯规则 / 口径 / 玩法 / 报名条件 / 双报矩阵 / 往年复用 | `forbidden` | **零店铺取数**（`cli_calls=0`） | 仅 Wiki 规则卡与题设；不得以「举例」为名偷查本店，不得输出表名、doc_id、计算路由 |
| 纯参数算例（题面给全标价/成本/券/费率/目标净利） | `forbidden`（无商家身份） | 零店铺取数，走 `pricing_calc` | 仅题面参数 + 统一公式 |
| 规则 + 本店实值混合题（题面已给商家/SKU，如 Q1-010/012） | `required` | 规则检索与店铺取数**并行** | 规则 + 本店实值 + 基于本店的结论，禁止纯规则模板覆盖数据分支 |
| 店铺经营 / 算价 / 备货 / 投放 / 选品 / 诊断 | `required` | 仅取 `SUB_INTENT_METRICS` 白名单表 | 按 `SIM-STRUCT-010` 选权威字段，按 `SIM-STRUCT-011` 聚合 |
| 身份或对象不明 | `blocked` / `need_clarification` | 不取数、不选默认款 | 只追问 `required_slots − provided_slots`；已给商家 ID 不得重复追问 |
| 强预测（事前曝光/流量/订单增幅） | `blocked` | 不取数、不拍单点值 | 说明平台不承诺事前增幅的边界 |

## 二、统一计算公式（全链路唯一口径）

### 1. 优惠与真实毛利（正向）
- **优惠层级**：店铺券/商品券同级互斥取最优一张；跨店满减与官方立减平行叠加；个人资产类权益（如 88VIP）不参与门槛判断但可抵扣最终实付；各层按原价独立判门槛再逐层扣减。
- **官方立减档位**：由 `sku_master.discount_tier` 按 `discount_tier_2026d12.csv` 解析（T1=1%、T2=5%、T3=12%），按 `商家×类目/SKU×活动×日期` 确定；**不得取 `prm_promo_config.official_discount_rate` 的 MAX**。
- **到手价** = `max(0, 标价 − 店铺券 − 标价×官方立减率 − 跨店满减分摊)`
- **平台费** = `到手价 × 平台费率`
- **单件毛利贡献** = `到手价 − 商品成本 − 平台费 − 履约成本 − 退货损耗`
- **真实毛利率** = `单件毛利贡献 ÷ 到手价`
- **可承受投放费率** = `真实毛利率 − 目标净利率`（目标净利率取主档或用户题设，冲突时另报）
- **保本 ROI** = `1 ÷ 可承受投放费率`（仅在可承受投放费率 > 0 时有解）
- **止损参考线** = `保本 ROI × 1.1`（模拟经验，须标注）
- **保本单量** = `活动固定成本 ÷ 单件毛利贡献`（向上取整，仅单件毛利贡献 > 0 时有解）

### 2. 反向边界（与正向同一计算器）
- **保目标净利率的最低到手价** = `(成本 + 履约成本 + 退货损耗) ÷ (1 − 平台费率 − 目标净利率)`
- **最多再加券** = `当前到手价 − 最低到手价`（边界推演，非负；健康区与目标净利率双边界均须声明）
- **最低标价线 / 最低普惠券后价线**：两条线同时算，取同时满足两条约束的较小上限，不固定断言某一条总是更紧。
- **广告费上限** = `Σ_max(0, 各 SKU 近 30 天销售额 `sku_master.sku_gmv_30d` × (该 SKU 实际生效优惠后的真实毛利率 − 目标净利率))`；订单日表 `net_transaction_amount` 是稀疏样本，只用于付费实绩归因核对、不作全量上限分母；上限是天花板，不是建议花满的目标花费，额外叠加券会压低真实毛利率须同步下调。
- **新增采购资金** = `Σ(确认缺口件数 × 对应 SKU 采购成本)`；库存账面价值、活动让利、广告费另列，禁止混成一个自造资金占用公式。
- **清仓保本标价（含已锁定全店券）**：先算不含券保本到手价 = `(成本 + 履约 + 退货损耗) ÷ (1 − 平台费率)`，再反推保本标价 = `(保本到手价 + 已锁定券面额) ÷ (1 − 官方立减档位)`；已锁定券必须计入实际到手价，未达门槛券不计入。
- **最低价双线下的最高可报标价** = `min(基线最低标价, (基线最低普惠券后价 + 已锁定券面额) ÷ (1 − 官方立减档位))`；主档 `min_list_price_30d`/`min_coupon_price_30d` 与 `price_history_daily` 逐日明细若不一致，须双口径分别算最高标价与每单盈亏并同时披露，统一前不下单一结论。

### 3. 广告与投放口径
- 全量 `ad_campaign_daily` 先建三视图：`by_sku_window`、`by_plan_window`、`by_phase_window`，再按对象汇总。
- **加权有效 ROI** = `Σ(消耗 × 有效ROI) ÷ Σ消耗`；**加权 ACOS** = `Σ(消耗 × acos) ÷ Σ消耗`；**加权 TACOS** = `Σ消耗 ÷ Σ广告表支付额`（或按表内 tacos 消耗加权），并与 `消耗 ÷ 订单表净成交` 并列披露。
- **撞线判定**：`budget_capped = 1` 的计划日记录全量计数，只处理撞线计划，按消耗加权算撞线期 ROI。
- **CTR 周对比**：取 `trf_traffic_daily` 近 7 日与前 7 日的 `Σclick ÷ Σimpression`，展示两窗口日期；不得用广告表行 `ctr` 平均，不得把报表 ROI 与有效 ROI 的口径差写成趋势。
- **预算再分配**：按逐 SKU 自身保本/止损线判断，允许从亏损项转给高效项，每次 10%–20% 小步，不新增总预算；费率区间 5%–10% / 8%–15% 等为**模拟经验参考**，非平台规则。

### 4. 库存与备货口径
- **覆盖/可售天数** = `最新可用库存 ÷ 近30天日均销量`（日均按 `txn_orders_daily.pay_orders` 统一闭区间汇总 ÷ 天数）；与**周转天数**（`sku_master.turnover_days`，资金效率）严格分离。
- **补货触发线** = `活动期日均销量 × (补货提前期 + 复核周期) × 波动系数`；缺复核周期时分列「不另设复核期」与「每周复核 7 天」两种假设并显式标注；波动系数、1.2 等为 Wiki 经验值。
- **高退款修正倍率** = `1 ÷ (1 − 本 SKU 退款率)`，与 35% 类目基线比较；安全库存、运费险、退货损耗另列，禁止写成 `1+r`。
- **缺活动天数 / 流量系数 / 波动系数 / 在途**时，只报覆盖天数与公式，不给确定备货件数；不得用「可用库存(件) ≤ 提前期(天)」判补货。
- **活动库存规则**：可用、活动占用、在途、日常保留、预计回收周期与活动期需求分别列示；限购不能替代库存核算，预售尾款支付后才占现货。
- **连档备货与新增采购现金（假设推演，显式标注）**：活动日均需求 = `近30天日均销量 × 流量系数 ÷ (1 − 退货率)`；活动需求 = `ceil(活动日均需求 × 连档天数)`；安全库存 = `ceil(活动日均需求 × 补货提前期 × 波动系数)`（按活动日均需求、不是活动期总需求）；新增采购 = `max(活动需求 + 安全库存 − 当前可用库存, 0)`；新增采购资金 = `Σ(新增采购 × 对应 SKU 成本)`，不计在途库存；「对应库存成本」是理论账面成本，与新增采购现金严格分开；现金余额按逐日现金流与商家主档双数披露，并核对最小起订量与补货提前期。

### 5. 店铺级诊断口径
- **店铺去重 UV** = `mch_sellers.shop_uv_30d`（唯一合法来源）
- **店铺 CVR** = `有效订单数 ÷ 店铺去重 UV`；**UV 价值** = `净成交额 ÷ 店铺去重 UV`；**客单价** = `净成交额 ÷ 有效订单数`；`UV价值 ≈ CVR × 客单价`
- **DAU** = `trf_traffic_daily.dau` 按日 MAX 再求日均，与主档 `shop_dau_30d_avg` 并列披露
- **加购成本** = `广告消耗 ÷ 广告归因加购数`，无投放记录时明确「不能计算」，禁止补 0 或用自然流量事件成本代替
- **事件率 vs 人数率**：`加购事件数 ÷ 去重 UV` 只能称「单次曝光/访客加购事件率」，不能对标「加购人数率」阈值

## 三、数值来源类型声明（禁止无依据常数）

每个可见数值必须能归入以下之一，否则不得生成结论：

| 来源类型 | 含义 | 例 |
|---|---|---|
| `deterministic` | 店铺真实数据 + 本页统一公式 | 到手价、真实毛利率、保本 ROI、覆盖天数、加权有效 ROI |
| `wiki_policy` | 平台规则或结构化 Wiki，带 `doc_id` | 叠加层级、最低价双线、双报矩阵 |
| `experience_benchmark` | 模拟经验，**必须标「参考/非平台官方规定」** | 止损 ×1.1、波动系数 1.2、限购 1–3 件、费率 5%–10% / 8%–15%、预算 60/40 |
| `assumption` | 显式假设，列出输入并请用户确认 | 缺复核周期时分列 0 天 / 7 天、流量与退货压力假设 |
| `user_premise` | 用户题设，**仅用于本次情景**；库值不同时另报口径冲突 | Q5-003 保本 2.87 / 当前 2.39、题设目标净利率 |

## 四、机器可读合同

```json
{
  "contract_id": "SIM-STRUCT-012",
  "version": "v1.0",
  "data_policy": {
    "forbidden_intents": ["rules_overview", "coupon_policy", "historical_reuse", "dual_registration", "activity_stock_rule", "purchase_limit_rule", "traffic_term", "param_calc"],
    "required_intents": ["replenish_quantity", "replenish_trigger", "ad_roi_decision", "ad_budget_ceiling", "ad_phase_budget", "uv_value", "product_table"],
    "missing_behavior": "追问required_slots-provided_slots，禁止默认S0001或自选SKU"
  },
  "formulas": {
    "final_price": "max(0, list_price - store_coupon - list_price*official_discount_rate - cross_store_discount)",
    "official_rate_source": "sku_master.discount_tier -> discount_tier_2026d12.csv",
    "unit_gross_profit": "final_price - cost_price - final_price*platform_fee_rate - fulfillment_cost - return_loss_per_order",
    "true_gross_margin": "unit_gross_profit / final_price",
    "affordable_ad_rate": "true_gross_margin - target_net_margin",
    "breakeven_roi": "1 / affordable_ad_rate",
    "stop_loss_roi": "breakeven_roi * 1.1",
    "breakeven_orders": "ceil(activity_fixed_cost / unit_gross_profit)",
    "min_final_price": "(cost_price + fulfillment_cost + return_loss_per_order) / (1 - platform_fee_rate - target_net_margin)",
    "max_extra_coupon": "final_price - min_final_price",
    "ad_budget_ceiling": "sum(max(0, sku_net_transaction * (sku_true_gross_margin - target_net_margin)))",
    "new_purchase_cash": "sum(shortage_qty * sku_cost_price)",
    "weighted_roi": "sum(spend * roi_effective) / sum(spend)",
    "cover_days": "latest_available_stock / avg_daily_pay_orders_30d",
    "replenish_trigger": "activity_daily_sales * (lead_days + review_cycle_days) * volatility_factor",
    "return_adjust_factor": "1 / (1 - sku_refund_rate_30d)",
    "shop_cvr": "effective_orders / mch_sellers.shop_uv_30d",
    "uv_value": "net_transaction_amount / mch_sellers.shop_uv_30d",
    "aov": "net_transaction_amount / effective_orders",
    "shop_dau": "max(trf_traffic_daily.dau) by stat_date, then avg"
  },
  "source_types": ["deterministic", "wiki_policy", "experience_benchmark", "assumption", "user_premise"],
  "conflict_priority": "L1官方规则 > L2权威公开信息 > L3内部口径合同 > L3模拟经验",
  "prohibited": ["凭空经验比例", "可用库存(件)与提前期(天)直接比较", "1+退款率放大备货", "SKU行UV求和冒充店铺UV", "跨表口径差写成时间趋势", "用户题设静默替换成库值", "缺数据补0或替代指标"]
}
```

## 关联知识

- [[SIM-STRUCT-010 数据表重合概念与冲突裁决总表]] · `L3` — 概念→权威来源
- [[SIM-STRUCT-011 指标粒度、可加性与时间窗口径]] · `L3` — 粒度与窗口
- [[SIM-STRUCT-003 优惠与保本计算公式集]] · `L3` — 基础公式
