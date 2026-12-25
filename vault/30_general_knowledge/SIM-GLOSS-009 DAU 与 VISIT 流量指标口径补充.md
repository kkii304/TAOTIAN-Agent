---
doc_id: "SIM-GLOSS-009"
title: "DAU 与 VISIT 流量指标口径补充"
layer: "general_knowledge"
source_level: "L3"
source_url: "基于 SIM-GLOSS-002 / concept-PV / concept-UV 与 trf_traffic_daily 字段口径补充（演示口径）"
effective_date: "2026-11-01"
expire_date: "2027-12-31"
crawl_date: "2026-12-25"
applicable_scene: ["DAU", "VISIT", "PV", "UV", "流量指标", "术语"]
authority: 40
summary: "DAU（Daily Active Users，日活跃用户数）：按自然日去重后的活跃用户数，是 App/店铺级的「日活」口径；跨天不可直接相加，跨日汇总一般看日均 DAU 或月活 MAU（MAU ≠ 30×DAU，因跨天去重）；DAU 与 UV 的区别：UV 是按指定时间窗去重后的独立访客数（可查 1 天、7 天、30。"
core_concepts: ["UV", "PV", "DAU", "VISIT", "CVR", "平行优惠", "生意参谋"]
version: "v3.0"
aliases: ["SIM-GLOSS-009"]
tags: ["L3", "general_knowledge", "DAU", "VISIT", "PV", "UV", "流量指标", "术语"]
status: "active"
---

# DAU 与 VISIT 流量指标口径补充

## 摘要

DAU（Daily Active Users，日活跃用户数）：按自然日去重后的活跃用户数，是 App/店铺级的「日活」口径；跨天不可直接相加，跨日汇总一般看日均 DAU 或月活 MAU（MAU ≠ 30×DAU，因跨天去重）；DAU 与 UV 的区别：UV 是按指定时间窗去重后的独立访客数（可查 1 天、7 天、30。

## 核心概念

- [[concept-UV|UV]]
- [[concept-PV|PV]]
- [[concept-DAU|DAU]]
- [[concept-VISIT|VISIT]]
- [[concept-CVR|CVR]]
- [[concept-平行优惠|平行优惠]]
- [[concept-生意参谋|生意参谋]]

## 核心规则与要点

- **DAU（Daily Active Users，日活跃用户数）**：按自然日去重后的活跃用户数，是 App/店铺级的「日活」口径；跨天不可直接相加，跨日汇总一般看日均 DAU 或月活 MAU（MAU ≠ 30×DAU，因跨天去重）。
- **DAU 与 UV 的区别**：UV 是按指定时间窗去重后的独立访客数（可查 1 天、7 天、30 天），DAU 固定以「单日」为去重窗口；在「按日、按店铺」这一特定条件下，店铺日 UV 与 DAU 接近但不必然等同（取决于活跃行为定义与去重维度），**不能把任意周期的 UV 直接当 DAU 报数，也不能把各 SKU 的 UV 相加当店铺 DAU**。
- **VISIT（访问次数）**：对应 `trf_traffic_daily.visit_count`，按 30 分钟会话窗口切分的一次访问，同一访客一天可产生多次 VISIT；VISIT ≠ UV，也 ≠ PV，`visit_depth = PV ÷ visit_count` 为访问深度。
- **PV / UV / VISIT / DAU 口径对照**：PV 页面浏览量（同一访客多次浏览重复计数）；UV 独立访客数（周期内去重）；VISIT 访问次数（会话窗口计数）；DAU 日活跃用户数（单日去重、店铺级）。四者口径不同，**不可直接相加**，也不可把 PV/UV 比值当转化率。
- **演示库字段口径（与 14 表一致）**：`trf_traffic_daily` 表新增 `dau` 列，语义为「该店铺该自然日的活跃用户数（店铺级日活，同店同日各 SKU 行同值）」；汇总多日时取按日 `MAX(dau)` 后再求日均或按日展示，**禁止对同店同日多行 SUM(dau)**，否则会按 SKU 数重复放大。表内另有 `pv`、`uv`、`visit_count`、`bounce_rate`、`visit_depth`、`public_uv`、`private_uv`、`ctr`、`cvr`、`uv_value`。
- **回答口径**：商家问「我店的 DAU 是多少」时，直接按 `trf_traffic_daily.dau` 取数并说明「店铺级日活按自然日去重，同店同日不随 SKU 叠加」，同时解释 DAU 与 UV/VISIT 的区别；不得拿 SKU UV 求和冒充 DAU，也不得预测未来 DAU 单点值。

## 适用边界与提醒

> 本页为 L3 术语口径补充（自编模拟），字段口径与 `data/taotian_demo.db` 的 `trf_traffic_daily.dau` 一致；真实平台后台的活跃定义与统计维度以生意参谋/平台官方口径为准。

## 来源与时效

- 来源等级：L3（权威度 40）｜ 生效：2026-11-01 ～ 失效：2027-12-31｜ 状态：`active`
- 来源：基于 SIM-GLOSS-002 / concept-PV / concept-UV 与流量日表字段口径补充整理

## 关联知识

- [[SIM-GLOSS-002 流量与转化指标口径]]
- [[SIM-GLOSS-008 易混概念辨析与中英缩写速查]]

## 来源与时效

- 来源等级：L3（权威度 40）｜ 生效：2026-11-01 ～ 失效：2027-12-31｜ 状态：`active`
- 来源：基于 SIM-GLOSS-002 / concept-PV / concept-UV 与 trf_traffic_daily 字段口径补充（演示口径）

## 关联知识

- [[SIM-GLOSS-002 流量与转化指标口径]] · `L3` — 流量与转化指标口径
- [[SIM-GLOSS-005 优惠与价格术语对照]] · `L3` — 优惠与价格术语对照
- [[SIM-GLOSS-008 易混概念辨析与中英缩写速查]] · `L3` — 易混概念辨析与中英缩写速查
- [[RAW-L1-019 千牛 9.0 官方发布：简洁、高效、普惠与移动端报名]] · `L1` — 千牛 9.0 官方发布：简洁、高效、普惠与移动端报名
- [[RAW-L2-013 千牛无障碍模式（页面讲述人模式）设置与交叉印证]] · `L2` — 千牛无障碍模式（页面讲述人模式）设置与交叉印证
