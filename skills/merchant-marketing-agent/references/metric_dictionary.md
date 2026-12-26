# 指标口径字典（Skill v2 · 机器可校验）

> 配套脚本：`scripts/metric_semantics.py`。渲染层不得绕过该模块自行汇总店铺级指标。
> 分工：RAG 出规则与术语，脚本出数值与口径判定，大模型只做理解与解释。

## 一、粒度与可加性总表

| 指标 | 来源表.字段 | 粒度 | 可否跨 SKU 行相加 | 正确用法 |
|---|---|---|---|---|
| 店铺去重 UV | `mch_sellers.shop_uv_30d` | 店铺级/近 30 天 | 不适用 | 店铺 UV、CVR、UV 价值、客单价的唯一合法分母 |
| 店铺日均 DAU（主档） | `mch_sellers.shop_dau_30d_avg` | 店铺级快照 | 否 | 与逐日 MAX 结果并列披露 |
| 店铺日活 DAU | `trf_traffic_daily.dau` | 店铺级日活，同店同日各 SKU 行同值 | **否，按日 MAX** | 日均/最近日/日区间；禁止 SUM |
| UV | `trf_traffic_daily.uv` | SKU×日 | **否** | 仅单 SKU 单日说明，不可当店铺 UV |
| PV | `trf_traffic_daily.pv` | SKU×日 | **否** | 店铺 PV 需页面级明细，不可由行合计代替 |
| VISIT | `trf_traffic_daily.visit_count` | SKU×日/30 分钟会话 | **否** | 店铺访问深度/跳出率需会话级明细 |
| 公域/私域 UV | `public_uv` / `private_uv` | SKU×日 | **否** | 人群重叠，占比需用户级去重数据 |
| 跳出率 / 访问深度 | `bounce_rate` / `visit_depth` | SKU×日 | **否** | 仅单 SKU 单日，店铺级不可算 |
| 曝光 / 点击 / 加购事件 / 收藏事件 | `impression` / `click` / `cart_count` / `favorite_count` | SKU×日/事件计数 | **是** | 可相加用于 CTR 分子或事件总量；事件数≠人数 |
| 支付金额 / 退款 / 净成交 / 支付单量 | `txn_orders_daily` | 店铺×日 | 是（窗口累计） | 与店铺去重 UV 配对算 CVR、UV 价值、客单价 |
| 券与活动配置 | `prm_promo_config` | 券记录 | 按生效范围判 | 店铺券/商品券同级互斥，跨店级与官方立减平行叠加 |
| 库存 / 价格史 / 商品主档 | `inv_inventory_daily` / `price_history_daily` / `sku_master` | SKU×日 / SKU | 按 SKU 逐项 | 禁止用自选示例款代替题目指定商品 |
| 广告计划 | `ad_campaign_daily` | 计划×日（稀疏） | 按计划汇总 | 与订单表净成交口径需双数披露 |
| 现金流 | `fin_cashflow_daily` | 店铺×日 | 取最新日 | 与商家主档现金余额需双数披露 |
| 客户 / 合规 / 直播 / 内容 | `crm_customer_summary` / `rsk_compliance` / `live_session_daily` / `cnt_content_daily` | 店铺或场次（稀疏） | 不适用 | `available:false` 时跳过，不补 0、不推断 |

## 二、不可算清单（必须说明粒度不足）

以下指标在现有表粒度下**不得给出数值**，只能说明「现有数据粒度不足，需要会话级或用户级明细」：

1. 店铺级 PV、PV÷UV 比值、访问深度、跳出率；
2. 公域/私域 UV 占比；
3. 按人数统计的加购率、收藏率（只能报事件数与事件/UV 比值并标明「事件口径」）；
4. 按 SKU 行 UV 合计计算的店铺 CVR、UV 价值、客单价。

## 三、跨表冲突组（必须双数披露）

| 冲突组 | 双数来源 | 处理规则 |
|---|---|---|
| `cash` | `fin_cashflow_daily.cash_balance` vs `mch_sellers.cash_balance` | 两数都报，不得任选一个下「钱够投/不够投」结论 |
| `dau` | `trf_traffic_daily.dau` 按日 MAX 日均 vs `mch_sellers.shop_dau_30d_avg` | 两数都报并标来源，给日区间 |
| `ad_attribution` | `ad_campaign_daily` 归因成交 vs `txn_orders_daily` 净成交 | 两数都报，先统一口径再谈 TACOS 与付费依赖 |
| `gmv` | `txn_orders_daily` 累计 GMV vs `mch_sellers.shop_gmv_30d` | 披露快照差，并声明本次统一采用的口径 |

## 四、优惠与真实毛利口径

- 真实毛利 = `(最终到手价 − 商品成本 − 平台服务费 − 履约成本 − 单均退货损耗) ÷ 最终到手价`；
- 最终到手价 = `标价 − 店铺/商品券 − 标价×官方立减比例 − 跨店满减分摊额`；
- **0 优惠基线**只可作为中间说明，不得作为主推、控券、投放上限或保本 ROI 的最终结论依据；
- 必须计入有效期内、达门槛且已锁定的券与官方立减档位；缺优惠参数时走分口径或追问，不默认 0。
