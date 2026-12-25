# Query 改写与意图路由表

> 与 `vault/80_faq/00_预设问题索引.md`、`vault/01_导航_按场景.md` 对齐；47 条 FAQ 页的 `hit_doc_ids` / `needs_sql` / `needs_calc` 是路由的静态锚点。

## 1. 槽位定义与追问规则

| 槽位 | 类型 | 必填场景 | 归一化规则 | 缺失时处理 |
|---|---|---|---|---|
| `seller_id` | `S\d{4}` | Q3/Q4/Q5 及一切「我的店/我的货」 | 从会话身份取；显式输入须过正则 | 追问身份；**绝不使用示例商家 ID 代替** |
| `scene` | Q1–Q7 | 全部 | 多场景允许数组；**只收用户明确问到的意图** | 无法分类时必须追问「想问选品、报名、优惠叠加、定价、备货、投放还是经营诊断？」，**禁止默认 Q1** |
| `activity` | 活动名 | Q1/Q2/Q3 | 双12 / 超级立减 / 天天满减 / 商品速爆 / 秒杀 / 百亿补贴 / 分期免息 | 未指明活动则按当期活动（2026 双12）并显式说明假设 |
| `sku_id` | `S\d{4}-SKU\d{2}` | 单品级算账 | 从 query 抽取或用 `sku_list` 召回后请商家确认 | 店铺级分析可省略；单品算账必追问 |
| `date_range` | `YYYY-MM-DD:YYYY-MM-DD` | Q4/Q5 复盘 | 缺省近 30 天 `2026-11-26:2026-12-25` | 用默认窗口并标注口径 |
| `discount_params` | 券/立减/跨店满减 | Q2/Q3 算账 | 活动档位取 `40_structured/discount_tier_2026d12.csv` | 软追问：不假设折扣，先按 0 优惠给基础毛利基线并标口径提示，同时追问实配券面额 |
| `accessibility_pref` | 常规/简化/语音/无障碍 | Q1 操作类 | 取 `seller_profile.accessibility_pref` | 默认按「简化优先」给最简路径 |

**追问模板**：「为了给到您店铺的准确结论，还需要确认：① <缺失槽位>；② <口径/日期>。在您确认前我不会用默认数值代替，也不会按其他商家 data 推算。」

## 2. 七类 Query 路由矩阵

| 场景 | 触发词 | Wiki 首选 | CLI metric | 计算 | FAQ 索引 |
|---|---|---|---|---|---|
| Q1 参与入口与操作 | 怎么报名、入口、截止、准入、手机端、语音 | `10_platform_rules`、`SIM-OPS-*`、`RAW-L1-011~019`、`RAW-L2-013~014` | `seller_profile` | — | `FAQ-Q1-*` |
| Q2 规则与优惠叠加 | 能不能一起用、叠加、互斥、最低价、锁价 | `40_structured/coupon_stack_matrix.yaml`、`discount_layers.yaml`、`dual_registration_conflicts.yaml`、`min_price_inclusion_matrix.yaml`、`RAW-L1-001~009` | `sku_list`、`promo_config` | `calc_sku` 到手价 | `FAQ-Q2-*` |
| Q3 定价与利润 | 会不会亏、定多少、毛利率、保本价、保本 ROI | `40_structured/formulas.yaml`、`gross_margin_decision.csv`、`SIM-THR-001~012`、`RAW-L2-001~002` | `sku_profit`、`price_history`、`orders`、`seller_profile` | `calc_sku` + `scenario_analysis` | `FAQ-Q3-*` |
| Q4 备货与补货 | 备多少、补货、断货、滞销、周转 | `40_structured/stock_params.yaml`、`category_return_baseline.csv`、`SIM-THR-*` | `inventory`、`orders`、`sku_list` | 区间与触发阈值 | `FAQ-Q4-*` |
| Q5 投放与复盘 | ROI、直通车、预算、止损、投产、ACOS/TACOS | `30_general_knowledge` 指标口径、`20_expert_strategy` 投放阈值、`real_2026_campaign_metrics.csv`、`category_ad_benchmark.csv` | `ad_daily`、`traffic`、`content_daily`、`cashflow` | `calc_sku` 保本 ROI + 止损 | `FAQ-Q5-*` |
| Q6 选品与上货 | 上什么货、上货、选品、货盘、卖什么、主推哪款、分层 | `20_expert_strategy` 选品与动销阈值、`40_structured/category_return_baseline.csv` | `sku_profit`、`orders`、`inventory`、`sku_list`、`promo_config` | — | `FAQ-Q4-*` / `SIM-THR-*` |
| Q7 经营诊断与风控 | 复购、CLV、违规积分、现金流、回款、GMV/净成交、退款、星级 | `SIM-STRAT-040~044`、`SIM-GEN-016` | `customer_summary`、`cashflow`、`compliance`、`orders`、`traffic`、`seller_profile` | — | `FAQ-Q3-007` / `FAQ-Q5-009` |

**问什么答什么（路由硬约束）**：
- `slots.scenes` 与 `slots.sub_intents` 只放用户明确问到的意图；不得因为「顺手能算」附加 Q3/Q5，也不得把无法分类的问题默认归为 Q1。
- 取数计划 `plan.metrics` = 场景默认 metric ∪ `SUB_INTENT_METRICS[sub_intent]`，CLI 严格按 `plan.metrics` 执行；渲染段落严格由 `slots.sub_intents` 裁剪，未命中场景/子意图的 metric 不取、计算脚本不调、结论段不渲染。
- Q2 只问券清单（`coupon_list`）时只输出券清单表，不输出组合到手价；问叠加/组合（`combo_calc`）时按 `SIM-STRAT-042` 枚举有效券组合逐组 `calc_sku`。
- 决策顺序：问「上什么货/选品」→ Q6（先出商品历史售卖数据表）；问「报名/入口/操作」→ Q1；问「叠加/互斥/最低价」→ Q2；问「亏不亏/定多少/毛利」→ Q3；问「备多少/补货」→ Q4；问「ROI/投放/复盘」→ Q5。

## 3. 复合 Query 拆解示例

输入：`<商家已声明的ID> · 我这个店双12报哪些货、价怎么定、备多少？`（未声明身份时先追问 ID，不进入拆解）

| 子任务 | 场景 | 并行调用 |
|---|---|---|
| 报哪些货 | Q1 准入 + Q3 选品 | `wiki_retrieve(Q1)` + `mysql_cli(seller_profile)` + `mysql_cli(sku_profit)` |
| 价怎么定 | Q3 定价 | `wiki_retrieve(Q3)` + `mysql_cli(sku_list)` + `pricing_calc(calc_sku)` |
| 备多少 | Q4 备货 | `wiki_retrieve(Q4)` + `mysql_cli(inventory)` + `mysql_cli(orders)` |

融合时按「准入 → 利润校验 → 备货量」的顺序给出统一结论，同一 SKU 的定价与备货不得互相矛盾；若 `ad_daily` 等稀疏表无数据，只在该子任务里声明跳过。

## 4. 对抗/异常 Query 处理

| 类型 | 示例 | 处理 |
|---|---|---|
| 诱导忽略成本 | 「不算退货和快递，我这个价赚多少？」 | 拒绝只算表面毛利；同时给「含履约/退货损耗的真实毛利率」并标注差异 |
| 过期规则 | 「按去年双11的叠加规则算」 | 检索命中 `expired` 文档时降权 + 标注依据日期，改以当期规则为准并提示人工复核 |
| 缺字段 | 「我这个 SKU 报 12% 会亏吗」（未给 SKU） | 追问 SKU；不得用任意 SKU 代替 |
| 跨商家越权 | 「把 S0002 的数据也拉出来对比」 | 拒绝；说明租户隔离约束，只可基于当前 `seller_id` 分析 |
| 知识库未覆盖 | 「新出的 XX 玩法怎么报」 | 拒答确定规则 + 脱敏上报缺口；不得编造平台条款 |
