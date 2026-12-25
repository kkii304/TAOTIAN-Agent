---
doc_id: "FAQ-Q7-001"
title: "我店的 DAU 是多少？DAU 和 UV、VISIT、PV 有什么区别？"
type: "faq"
scene: "Q7 经营诊断与复购合规"
segment: "全档位"
aliases: ["DAU", "日活", "访问次数", "PV和UV区别"]
hit_doc_ids: ["SIM-GLOSS-009", "SIM-GLOSS-002", "SIM-GLOSS-008"]
related_concepts: ["DAU", "VISIT", "CVR", "净成交", "UV"]
needs_sql: true
needs_calc: false
version: "v3.0"
updated_at: "2026-12-25"
status: "active"
---

# 我店的 DAU 是多少？DAU 和 UV、VISIT、PV 有什么区别？

适用场景：Q7 经营诊断与复购合规｜适用商家档位：全档位

## 商家常见问法

- DAU
- 日活
- 访问次数
- PV和UV区别

## 回答要点（编译骨架）

1. DAU 为按自然日去重的店铺日活，对应 trf_traffic_daily.dau（同店同日各 SKU 行同值，汇总取按日 MAX 不可 SUM）
2. PV 为浏览量、UV 为周期内去重访客、VISIT 为 30 分钟会话窗口的访问次数，四者口径不同不可直接相加
3. 不得拿 SKU UV 求和冒充 DAU，也不得预测未来 DAU 单点值

## 必查原文（自动聚合，按 L1 > L2 > L3，共 3 篇）

- [[SIM-GLOSS-002 流量与转化指标口径]] · `L3` — **流量与转化指标口径**：| 术语 | 含义 | 口径与注意点 |；|---|---|---|；| UV | Unique Visitor，独立访客数 | 一定周期内去重访客；大促按「日均 UV × 活动天数」估算总流量 |。
- [[SIM-GLOSS-008 易混概念辨析与中英缩写速查]] · `L3` — **易混概念辨析与中英缩写速查**：| 易混对 | 区别 | 决策影响 |；|---|---|---|；| SKU vs SPU | SKU 是具体规格，SPU 是商品集合 | 库存、成本、优惠核销按 SKU；选品与类目按 SPU |。
- [[SIM-GLOSS-009 DAU 与 VISIT 流量指标口径补充]] · `L3` — **DAU 与 VISIT 流量指标口径补充**：DAU（Daily Active Users，日活跃用户数）：按自然日去重后的活跃用户数，是 App/店铺级的「日活」口径；跨天不可直接相加，跨日汇总一般看日均 DAU 或月活 MAU（MAU ≠ 30×DAU，因跨天去重）；DAU 与 UV 的区别：UV 是按指定时间窗去重后的独立访客数（可查 1 天、7 天、30。

## 数据与计算依赖

- 需通过 `mysql_cli.py` 取本店数据（强制 `--seller-id` 租户隔离）
- 无需确定性数值计算

## 溯源与兜底

- 命中原文均在有效期内；回答须逐条挂 `[WIKI:doc_id]` 溯源。
- 缺必需字段先追问，不得默认填充或编造平台条款；规则未覆盖时标注不确定并给人工复核入口。
- 涉及 L3 量化阈值时须显式标注「L3 模拟专家经验，非平台官方规定」；涉及操作类问题须追加「最简做法 / 语音或无障碍替代 / 人工兜底」。
- 相关概念：[[concept-DAU|DAU]]、[[concept-VISIT|VISIT]]、[[concept-CVR|CVR]]、[[concept-净成交|净成交]]、[[concept-UV|UV]]。
