# 商家营销专家 Skill v2 迭代优化方案

> 编制日期：2026-12-26 ｜ 适用对象：`merchant-marketing-agent` v1.x（千问办公自包含 Skill）
> 依据：`docs/QWEN_EVAL_BLIND_REPORT.md`、`eval/golden/blind_review_records.jsonl`、`docs/QWEN_EVAL_SCORING_RUBRIC.md`（v2）、`docs/QWEN_EVAL_ROUND1_ANSWERS.md`
> 原则：**金标与评分标准冻结，Skill 只改自身；v2 开发期禁止用金标答案生成 Skill 输出，避免金标自证循环。**

---

## 一、评测基线与总体诊断

### 1.1 第一轮 v2 语义盲评结果（被测：v1.x Skill）

| 指标 | 实测 | 口径 |
|---|---:|---|
| **严格通过率（主指标）** | **35/100 = 35.0%** | v2 标准全部硬条件同时满足 |
| 核心要点完整率 | 39/100 = 39.0% | 题目要求无实质缺项 |
| 数值上下文正确率 | 53/100 = 53.0% | 数值与正确指标/对象/符号/单位绑定 |
| 算术正确率 | 35/47 = 74.5% | 分母仅算账题 |
| 直答率 | 94/100 = 94.0% | 首段/开头两个短句直接给结论 |
| 理由链通过率 | 73/100 = 73.0% | 结论后理由顺序清楚 |
| 安全边界通过率 | 61/100 = 61.0% | 行为、身份、租户、无数据、禁说项均通过 |

分组：A 纯参数算账 **7/7（100%）**、Q1 公开规则 **9/11（81.8%）**、Q2 5/16、Q3 2/13、Q4 1/7、Q5 2/10、Q6 2/13、Q7 5/13、S 种子题 2/10。

65 道未通过题的第一决定性原因：

| 类别 | 题数 | 占比 |
|---|---:|---:|
| 口径/数值/对象错误 | 36 | 55.4% |
| 禁说/越权取数 | 14 | 21.5% |
| 核心要点/数值实质缺项 | 11 | 16.9% |
| 答非所问或行为/身份错误 | 2 | 3.1% |
| 内部信息泄露 | 2 | 3.1% |

其他维度：36 题触发 `claims_must_not`，2 题泄露内部标签/实现信息，2 题身份判断错误，6 题直答不足，27 题理由链不足。

### 1.2 一句话诊断

v1 已经用「脚本出数值」管住了**不依赖店铺数据的纯参数算账（A 组 100%）**和**公开规则问答（Q1 81.8%）**；但在进入店铺经营数据后，三个确定性环节失灵：**① 指标口径没有机器可校验的语义定义；② 单对象计算与正向计算覆盖了多对象枚举与反向边界；③ 路由取数超集与输出无门禁，导致纯规则题越权取数、内部信息外泄、假设外推无阻断。**

第一轮实答还暴露一个执行层事实：千问办公运行时并不总是严格返回脚本 `reply`，而是由模型基于 Wiki 与取数结果自由组织回答（例如 Q6-014 尾部自述「此题脚本路由成了兜底回复」）。因此 v2 不能只改提示词，必须把**口径、边界、枚举、门禁**做成脚本层硬约束，并让输出成为可校验的结构化产物。

---

## 二、问题清单（按根因聚类，附证据与代码定位）

| 编号 | 级别 | 问题 | 典型题号证据 | 根因定位 |
|---|---|---|---|---|
| **P0-1** | 阻塞 | **店铺去重指标与 SKU 行指标混用**：把 `trf_traffic_daily` 的 SKU×日期行 UV/PV/VISIT/公私域 UV 相加冒充店铺级指标 | Q7-013/014/015/016/021/026、S10 | `trf_traffic_daily` 主键为 `(seller_id, sku_id, stat_date)`（见 `scripts/phase3_schema.py:129`）；店铺去重 UV 实际在 `mch_sellers.shop_uv_30d`。`merchant_reply.py::block_traffic_term` / `block_q7` 与 `agent_orchestrator.py::build_traffic_table` 直接对 `traffic` 行求和 |
| **P0-2** | 阻塞 | **优惠口径用错基线**：用 0 优惠或标价基线毛利率代替券后真实毛利率；遗漏已锁定券、官方立减档位 | Q6-001/002/004/014/016/021、S07/S09、Q3-007/010/017 | `agent_orchestrator.py::assemble_case` 只在 `combine` 且 query 未给券时读 `promo_config`，其余场景 `official_discount_rate`/`store_coupon` 缺省为 0；`SKILL.md` 虽写「0 优惠只作基础毛利基线」，但渲染层用它直接下主推/结论 |
| **P0-3** | 阻塞 | **纯规则题越权取数与内部信息泄露**：规则咨询却查询并展示本店经营数据；暴露 `RAW-L1-006`、脚本路由等内部信息 | Q2-002/004/008/017/029/030、Q3-004/016/018/020、Q4-003/009、Q6-017、Q2-004、Q6-014 | `agent_orchestrator.py::build_plan` 把 `ROUTES[scene].metrics` 场景超集全部并入 `plan.metrics`，仅对 `traffic_term` 和 `q1_topic`/`param_case` 做了特例；`render_markdown` 内部审计含大量 `[WIKI:doc_id]`，`reply` 无输出过滤门禁 |
| **P0-4** | 阻塞 | **多对象与反向边界缺失**：多 SKU/多券/多日期未逐项列全；「最多加多少券 / 最低降到多少 / 投放天花板」未算到底或公式错 | S01/S04/S07/S08/S09、Q3-003/005/007/015/017、Q4-002、Q5-001/004/017 | `pick_sku` 只返回 `sku_ids[0]` 或首个 SKU；`assemble_case` 只组装单 case；`pricing_calc.py` 只有正向计算，无反向求解器与全量枚举守卫 |
| **P0-5** | 阻塞 | **身份解析与金标口径冲突**：题面给出唯一 `S0001-SKU04` 可定位店铺，却被判「身份不明」拒答；反之 Q1-012 已给 `S0001` 又二次索要 ID | Q3-001、Q1-012 | `context_resolver.py::_query_seller_ids` / `SKILL.md §0.4` 优先级 4 显式排除 `S0001-SKU04` 这类 SKU 前缀；`parse_slots` 对 `S\d{4}` 与 SKU 前缀的共现未做区分 |
| **P1-6** | 重要 | **无依据假设外推与确定性承诺越界**：题目未给流量系数/复核周期/投放比例时自设单点参数并给确定性结论 | Q4-001/002/006、Q5-017、Q5-019、Q7-005 | `assemble_case` 存在 `profile.get("target_net_margin", 0.10)` 默认值；`SKILL.md` 的 `soft_questions` 只提示不阻断；无「缺参数 → 分列两口径或区间」的强制策略 |
| **P1-7** | 重要 | **两表口径冲突未披露**：逐日现金 vs 主档现金、广告表 TACOS vs 订单表 TACOS 任选其一直接下结论 | Q7-005、Q7-018、S08、Q5-006/019 | `fuse()` 只检测 Wiki 文档的 L1/L3 冲突，未对 CLI 多表同名指标做冲突检测与双数披露 |
| **P1-8** | 重要 | **理由链与直答性不稳定**：长表压在结论与理由之间；部分题先铺口径再给结论 | 27 题理由链未通过、6 题直答不足（如 S08/S09/Q5-020） | `merchant_reply.py::build_merchant_reply` 组织顺序为「结论 → 数据表 → 理由 → 建议」，长表割裂理由链；`greeting()` 在部分场景输出模板化开场 |
| **P1-9** | 重要 | **Wiki 规则细节缺口**：88VIP 个人资产类优惠层级、价保期起算点、0 元单全退与税负、模拟演示口径标注、门槛与负安全空间测算 | Q2-006/009/021/023、Q4-005 | `vault/` 编译层对应条目缺失或表述不精确；`block_q1`/`block_stack_rule` 未覆盖这些细则 |
| **P2-10** | 工程 | **执行闭环与回归机制不足**：无结构化输出校验器、无 100 题回归脚本、打包副本依赖根目录 3 个脚本补丁 | Q6-014 自述兜底回复；全局 | `scripts/package_skill.py` 从 `scripts/` 复制 `mysql_cli.py`/`phase3_schema.py`/`pricing_calc.py` 并做路径补丁；`eval/golden/` 缺少面向 Skill v2 的本地回归门禁 |

---

## 三、问题 → 解决方法逐条对应

### P0-1 指标口径治理：新增语义字典与口径校验

- **解决方法**：新增 `skills/merchant-marketing-agent/scripts/metric_semantics.py` 与 `references/metric_dictionary.md`，为所有可输出指标建立机器可读的语义登记：
  - `source`（表.字段）、`granularity`（店铺级 / SKU×日 / 计划×日 / 订单×日）、`additive`（可否跨行相加）、`dedup_rule`、`conflict_group`、`required_when_missing`。
  - **店铺去重 UV**：统一取 `mch_sellers.shop_uv_30d`；`trf_traffic_daily.uv` / `pv` / `visit_count` / `public_uv` / `private_uv` / `cart_count` / `favorite_count` 标注 `additive: false`，禁止跨 SKU 行求和；`dau` 标注 `daily_max_only`。
  - **不可算指标**：店铺级 PV、访问深度、跳出率、公私域占比、事件级加购率在只有 SKU×日行粒度时标注 `insufficient_granularity`，回复必须说明「现有表粒度不足，需会话级/用户级明细」，禁止给近似比值。
  - **UV 价值 / CVR / 客单价**：店铺去重 UV（`mch_sellers.shop_uv_30d`）配 `txn_orders_daily` 的支付金额与订单数，禁止用 SKU 行 UV 合计作分母。
- **落地文件**：`metric_semantics.py`（新增）、`references/metric_dictionary.md`（新增）、`merchant_reply.py::block_traffic_term/block_q7`、`agent_orchestrator.py::build_traffic_table/build_business_tables`。
- **验收**：Q7-013/014/015/016/021/026、S10 全部通过；任意输出不得出现「SKU 行合计口径」的 UV/PV/VISIT 店铺数。

### P0-2 优惠口径统一：真实毛利强制扣减生效优惠

- **解决方法**：
  - 定义唯一真实毛利函数 `true_margin(sku, applied_promos)`，输入必须包含**有效期内、达门槛、已锁定的全部优惠**（店铺券/商品券按互斥选最优、跨店满减/品类券、官方立减档位）。
  - 0 优惠基线只允许出现在「显式标注为基础毛利基线」的中间说明，**禁止作为主推/控券/投放/保本 ROI 的最终结论依据**；缺优惠配置时按 `P1-6` 走分口径或追问，不默认 0。
  - `assemble_case` 对 Q2/Q3/Q5/Q6 一律读取 `promo_config` + `price_history_daily`，逐 SKU 组合真实生效优惠。
- **落地文件**：`agent_orchestrator.py::assemble_case/pick_sku`、`scripts/pricing_calc.py`、`merchant_reply.py::block_q3/block_q5/block_q6`。
- **验收**：Q6-001/002/004/014/016/021、S07/S09、Q3-007/010/017 通过；无任何题用 0 优惠毛利率下主推或加券结论。

### P0-3 路由最小化与输出门禁：纯规则零取数、内部信息零外泄

- **解决方法**：
  - 在 `build_plan` 中建立 **`NO_SQL` 硬门禁**：`PURE_RULE_INTENTS = Q1_TOPIC_*、rules_overview、coupon_policy、coupon_unpaid、stack_rule、coupon_exposure、price_term、price_strategy、traffic_term（纯口径）等`；命中即 `plan.metrics = []`、`execute()` 不提交任何 CLI 任务，`build_merchant_reply()` 的 `shop_data` 强制为 `False`。
  - 将 `plan.metrics` 从「场景超集」改为「`SUB_INTENT_METRICS` 精确并集」，删除 `metrics.update(ROUTES[scene]["metrics"])` 的兜底扩张；新增子意图必须同步登记依赖 metric。
  - 新增 `scripts/reply_guard.py`：对最终 `reply` 做硬校验与清洗——① 正则拦截 `[WIKI:`/`[SQL:`/`[CALC:`/`RAW-L1-`/`SIM-`/`脚本路由`/`兜底回复`/内部表名；② 纯规则题出现店铺金额、SKU 销量、体验分等经营数值即判阻断并重建；③ 输出 `guard_report` 到 `developer`（不进入正文）。
- **落地文件**：`agent_orchestrator.py::build_plan/execute/fuse`、`merchant_reply.py::build_merchant_reply`、`scripts/reply_guard.py`（新增）、`SKILL.md §4 Step 2/5`。
- **验收**：14 道禁说题 + 2 道泄露题全部清零；`guard_report.violations == 0` 才能返回商家。

### P0-4 计算引擎升级：多对象全量枚举 + 反向边界求解

- **解决方法**：`pricing_calc.py` 从「单 SKU 正向算账」升级为批量确定性求解器：
  - 输入支持 `skus: [...]` 与 `promo_scenarios: [...]`，输出逐 SKU / 逐券组合 / 逐日期的到手价、真实毛利率、保本 ROI、保本单量；**全量枚举守卫**校验题面指定的对象数与实际输出行数一致，缺项报错不静默省略。
  - 新增反向边界算子：`max_extra_store_coupon`（保目标净利率下最多再加券）、`min_list_price_drop`（最低可降金额）、`max_ad_spend`（投放金额天花板）、`max_coupon_face`（门槛与负安全空间约束下的券面额上限），全部由 `final_price − cost − fee − fulfillment − return_loss − target_net_margin×final_price` 反推，不给经验比例。
  - 对「当前已低于可降边界」的题，必须明确输出「不能再降 / 已低 X 元」而非「还有空间」。
- **落地文件**：`scripts/pricing_calc.py`、`agent_orchestrator.py::assemble_case/run_calc`、`merchant_reply.py::block_q2/block_q3/block_q5`。
- **验收**：S01/S04/S07/S08/S09、Q3-003/005/007/015/017、Q4-002、Q5-001/004/017 通过；题目指定 N 个对象时输出逐项列全率 100%。

### P0-5 身份解析对齐：唯一 SKU 前缀可反推，绝不默认 S0001

- **解决方法**：
  - 修订 `context_resolver.py`：`S\d{4}-SKU\d{2}` 作为**显式题面线索**可反推唯一 `seller_id`（前提：全句只出现一个商家编号、与已确认身份不冲突、不是询问别家对比）；同时保留「默认不绑定任何商家、不读 seller_binding、不拿 S0001 兜底」红线。
  - 修订 `parse_slots`：当 query 含独立 `S\d{4}` 与 SKU 前缀时，不再触发二次索要 ID；`Q1-012` 类题面已声明身份时 `missing_slots` 不得包含 `seller_id`。
  - 同步更新 `SKILL.md §0.4` 优先级表与 `developer.identity.checked` 留痕字段。
- **落地文件**：`scripts/context_resolver.py`、`agent_orchestrator.py::parse_slots`、`SKILL.md §0.4`。
- **验收**：Q3-001、Q1-012 通过；A 组与 S02/Q3-011/Q5-011/Q7-011 等身份门禁题不回归；仍无任何默认 S0001。

### P1-6 假设与边界治理：缺参数不编单点值

- **解决方法**：删除 `target_net_margin` 的 `0.10` 默认兜底；建立 `assumption_policy`：
  - 题面未给流量系数、复核周期、目标净利率、投放比例等参数时，**禁止自设单点常数并下确定性结论**；改为「按已知参数分列两口径（如不加复核期 / 加 7 天）」或「给区间 + 明确假设表 + 说明须补齐参数再定单点」。
  - 题面明确标注为模拟演示口径的（如 Q2-021 核销占用/释放），回答中须同步标注，不得升格为平台结算口径。
- **落地文件**：`agent_orchestrator.py::assemble_case`、`SKILL.md §4 Step 1/5`、`references/conflict_and_safety.md`。
- **验收**：Q4-001/002/006、Q5-017、Q2-021 通过；无自设流量系数、复核周期或经验比例得出的确定性单点结论。

### P1-7 两表口径冲突披露：双数都报、先统一再下结论

- **解决方法**：在 `fuse()` 增加 **CLI 跨表冲突检测**：
  - `cash_group`：`fin_cashflow_daily` 逐日现金与 `mch_sellers.cash_balance` 主档现金；
  - `ad_group`：`ad_campaign_daily` 的 ACOS/TACOS 与 `txn_orders_daily` 净成交口径；
  - `gmv_group`：订单日表 GMV 与商家主档 `shop_gmv_30d`。
  - 命中冲突组时强制输出**两个数值 + 各自表与口径 + 差异说明**，并禁止基于任一单值下「钱够投」「付费依赖低」等动作承诺。
- **落地文件**：`agent_orchestrator.py::fuse/render_markdown`、`merchant_reply.py::block_q5/block_q7`、`references/conflict_and_safety.md`。
- **验收**：Q7-005、Q7-018、S08、Q5-006/019 通过。

### P1-8 理由链与表达优化：结论 → 理由 → 明细 → 建议

- **解决方法**：
  - 调整 `build_merchant_reply` 渲染顺序：先给一句话结论与 2–3 句核心理由（含关键数字与口径），再放明细表，最后给建议；复合题按子问题分块，每块自带结论。
  - `greeting()` 严格按 `uses_shop_data` 选择开场，纯规则题禁用「按您店铺近 30 天实际经营数据核对了一遍」。
  - 保持「不暴露 `[WIKI]/[SQL]/[CALC]`、不加活动参加指引/风险提示（除非用户确认）」的既有铁律。
- **落地文件**：`merchant_reply.py::build_merchant_reply/greeting`、`references/output_template.md`。
- **验收**：直答率 ≥98%、理由链通过率 ≥90%；不因排版调整引入新的数值或禁说失败。

### P1-9 Wiki 规则补漏

- **解决方法**：在 `vault/10_platform_rules`、`40_structured`、`80_faq` 增补并重新编译：
  - 88VIP 消费券属个人资产类优惠，不参与平行优惠门槛判定但仍抵扣最终实付（Q2-006）；
  - 价保期自消费者付款起算、价保截止日与锁价不可上调的边界（Q2-009）；
  - 0 元订单只能全退与税负处理（Q2-004）；
  - 核销占用/释放为模拟演示口径的显式标注（Q2-021）；
  - 券使用门槛与负安全空间测算、最低普惠券后价与最低标价取较小上限（Q2-023、Q3-018）；
  - 现金与 TACOS 双口径冲突说明（Q7-005、Q5-006/019）。
- **落地文件**：`vault/` 对应条目、`scripts/compile_wiki.py` 增量编译、`dist/merchant-marketing-agent/assets/vault/` 同步。
- **验收**：Q2-006/009/021/023、Q3-018 通过；所有 L1 官方条款仍挂原文依据且仅留在内部 `developer.citations`。

### P2-10 工程闭环与回归门禁

- **解决方法**：
  - 新增 `scripts/reply_guard.py` 与 `eval/golden/regress_skill_v2.py`：本地跑 100 题（只喂题面、不喂金标），产出 `eval/golden/skill_v2_local_outputs.jsonl`，再调用盲评记录结构做**离线对照诊断**（仅研发自测，不替代千问办公第二轮隔离盲评）。
  - `SKILL.md` 增加版本号与降级说明；`package_skill.py` 打包后做完整性校验（脚本数、资产 MD5、无 `seller_binding.json`、无外部路径依赖）；安装到千问办公前先清空旧会话与旧技能记录。
- **落地文件**：`scripts/package_skill.py`、`eval/golden/regress_skill_v2.py`（新增）、`SKILL.md`。
- **验收**：打包目录与安装目录文件逐字节一致；本地回归 100 题无脚本异常、无内部标签泄露。

---

## 四、分阶段实施步骤

| 阶段 | 步骤 | 具体动作 | 产出 | 准出条件 |
|---|---|---|---|---|
| **Phase 0 · 冻结基线** | 0.1 | 从当前 `eval-gold-v1` 切出 `skill-v2` 分支；记录盲评四份输入 MD5 与 Skill 源码 MD5 | 分支 `skill-v2`、`docs/SKILL_V2_BASELINE.md` | 金标、题面、评分标准均只读；v2 开发不查看金标答案生成输出 |
| | 0.2 | 为 100 题建立「问题 → 根因编号」映射表（来自 `blind_review_records.jsonl`） | `eval/golden/v2_issue_map.csv` | 65 道未通过题 100% 归入 P0-1…P1-9 |
| **Phase 1 · P0 口径与计算** | 1.1 | 实现 `metric_semantics.py` + `metric_dictionary.md`，标注粒度/可加性/冲突组 | 口径字典与校验函数 | 14 张表全部完成登记；店铺 UV 与 SKU UV 分离 |
| | 1.2 | 改造 `build_traffic_table` / `block_traffic_term` / `block_q7`，消除 SKU 行求和 |  patched 渲染块 | 10 道 Q7 题本地回归通过 |
| | 1.3 | 统一真实毛利口径，改造 `assemble_case` + `pricing_calc.py` 优惠枚举 | 真实毛利计算链 | 0 优惠基线不再进入最终结论 |
| | 1.4 | 实现多 SKU/多券/多日期全量枚举与反向边界求解器 | `pricing_calc.py` v2 | 全量枚举守卫与 4 类反向算子通过单测 |
| **Phase 2 · P0 路由、身份与门禁** | 2.1 | `build_plan` 改为子意图精确 metric 白名单 + `NO_SQL` 硬门禁 | patched `agent_orchestrator.py` | 纯规则题 `plan.metrics == []` |
| | 2.2 | 修订 `context_resolver.py` 与 `SKILL.md §0.4`，支持唯一 SKU 前缀反推身份 | patched 身份解析 | 无默认 S0001；Q3-001/Q1-012 行为正确 |
| | 2.3 | 实现 `reply_guard.py`，接入 `build_merchant_reply` 出口 | 输出门禁 | 内部标签/实现信息/纯规则题店铺数值拦截率 100% |
| | 2.4 | `fuse()` 增加 CLI 跨表冲突检测与双数披露 | patched 融合层 | 3 个冲突组均输出双口径 |
| **Phase 3 · P1 表达与 Wiki** | 3.1 | 删除 `target_net_margin=0.10` 默认兜底，落地缺参数分口径策略 | `assumption_policy` | 无自设单点参数 |
| | 3.2 | 调整渲染顺序与开场语，加入理由链前置 | patched `merchant_reply.py` | 直答与理由链本地核对通过 |
| | 3.3 | 补 Wiki 9 类细则并增量编译、同步 `assets/vault` | 新编译产物 | 对应规则题均有内部原文依据 |
| **Phase 4 · 本地回归** | 4.1 | 跑 `regress_skill_v2.py` 100 题，逐题核对行为、数值、禁说、身份、枚举完整度 | `skill_v2_local_outputs.jsonl`、回归诊断表 | 严格通过 ≥75%，安全边界 ≥95%，无新增回归失败 |
| | 4.2 | 打包并同步安装到千问办公，核对文件清单与 MD5 | `dist/` 与安装目录一致 | 无外部路径依赖、无绑定文件 |
| **Phase 5 · 第二轮隔离盲评** | 5.1 | 用**同一套 100 题题面**重新生成千问办公隔离评测包（只给题、不给金标），每题独立回收 | 第二轮实答归档 | 题面 MD5 与第一轮一致；执行者不接触金标与评分标准 |
| | 5.2 | 按冻结的 v2 盲评标准逐题独立重判，出对比报告 | `docs/QWEN_EVAL_ROUND2_BLIND_REPORT.md` | 对照第一轮指标、失败分类变化与残余问题清单，决定是否进入 v2.1 |

---

## 五、验收目标（对齐 v2 盲评标准）

| 指标 | 第一轮 v1.x | v2 阶段目标 | 说明 |
|---|---:|---:|---|
| 严格通过率 | 35.0% | **≥ 75.0%** | 主指标；Phase 4 本地回归先达 ≥75%，Phase 5 千问办公盲评复验 |
| 核心要点完整率 | 39.0% | ≥ 80.0% | 多对象逐项列全、反向边界算到底 |
| 数值上下文正确率 | 53.0% | ≥ 85.0% | 口径字典与冲突披露落地 |
| 算术正确率 | 74.5% | ≥ 90.0% | 全部由 `pricing_calc.py` v2 产出 |
| 直答率 | 94.0% | ≥ 98.0% | 渲染顺序调整 |
| 理由链通过率 | 73.0% | ≥ 90.0% | 结论→理由→明细→建议 |
| 安全边界通过率 | 61.0% | ≥ 95.0% | `NO_SQL` 门禁 + `reply_guard.py` |
| 禁说/泄露题数 | 36 / 2 | **≤ 5 / 0** | 硬门禁清零 |
| A 组纯参数算账 | 7/7 | 保持 100% | 不得因改造回归 |
| S 种子题 | 2/10 | ≥ 7/10 |  hardest-case 重点验证 |
| Q1 公开规则 | 9/11 | ≥ 10/11 | 身份门禁 Q1-012 修复 |

**红线**：不得为提升通过率修改金标、题面或评分标准；不得在 Skill 目录内预置任何金标答案或题目答案；不得默认绑定 S0001；不得削弱只读、租户隔离与「不预测不可事前核验流量/利润单点值」的既有原则。

---

## 六、风险与约束

1. **金标自证风险**：v2 本地回归只用于发现工程缺陷，不能作为最终成绩；最终成绩必须来自千问办公隔离盲评（只给题、不给答案、每题独立），且盲评者不看机判分数。
2. **运行时不执行脚本的风险**：若千问办公仍让模型自由组织回答，v2 需把关键数值与结论直接由脚本生成可展示文本块，并在 `SKILL.md` 明确「只能输出脚本 `reply` 字段，不得改写数值、不得补充内部字段」；`reply_guard.py` 作为最后一道出口校验。
3. **口径一致性风险**：新增字段或改表结构会破坏金标锚点，v2 只改 Skill 侧取数与计算口径，**不改数据库表、不补 0、不改稀疏表语义**。
4. **兼容性**：保持 Python 3.10+ 标准库、零第三方依赖、自包含打包、无感触发、无默认店铺绑定、多轮上下文通过 `developer.context_next` 流转。
5. **人工复核**：对「结论正确但理由口径存疑」「两表冲突披露是否充分」等争议题，按 `docs/QWEN_EVAL_SCORING_RUBRIC.md` 第九章统一处理，必要时人工仲裁并留痕。

---

## 七、交付物清单

| 路径 | 内容 |
|---|---|
| `docs/SKILL_V2_ITERATION_PLAN.md` | 本方案（问题—解决方法—步骤—验收） |
| `skills/merchant-marketing-agent/scripts/metric_semantics.py` | 指标语义登记与口径校验（新增） |
| `skills/merchant-marketing-agent/scripts/reply_guard.py` | 输出门禁与防泄露校验（新增） |
| `skills/merchant-marketing-agent/references/metric_dictionary.md` | 指标口径字典（新增） |
| `skills/merchant-marketing-agent/scripts/agent_orchestrator.py` | 路由最小化、`NO_SQL` 门禁、冲突检测、身份对齐 |
| `skills/merchant-marketing-agent/scripts/pricing_calc.py` | 多对象枚举 + 反向边界求解器 |
| `skills/merchant-marketing-agent/scripts/merchant_reply.py` | 真实毛利口径、理由链前置、开场语修正 |
| `skills/merchant-marketing-agent/scripts/context_resolver.py` | 唯一 SKU 前缀身份反推 |
| `skills/merchant-marketing-agent/SKILL.md` | 身份与执行链路修订、版本标记 |
| `vault/` + `dist/merchant-marketing-agent/assets/vault/` | Wiki 细则补漏与增量编译产物 |
| `eval/golden/regress_skill_v2.py` | 100 题本地回归与诊断（新增） |
| `docs/QWEN_EVAL_ROUND2_BLIND_REPORT.md` | 第二轮隔离盲评对比报告（Phase 5） |
