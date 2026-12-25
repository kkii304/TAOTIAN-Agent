---
doc_id: "SIM-GLOSS-001"
title: "电商基础术语：货品与交易模式"
layer: "general_knowledge"
source_level: "L3"
source_url: "自编模拟（基于公开信息整理）"
effective_date: "2026-11-01"
expire_date: "2027-12-31"
crawl_date: "2026-12-25"
applicable_scene: ["SKU", "SPU", "B2B", "B2C", "GMV", "术语"]
authority: 40
summary: "| 术语 | 全称 / 含义 | 商家场景中的用法 |；|---|---|---|；| SKU | Stock Keeping Unit，库存量单位 | 最小货品颗粒度，含规格/颜色/尺码，如「连衣裙-红色-M」；库存、成本、报名、优惠核销均按 SKU 核算 |。"
core_concepts: ["SKU", "SPU", "GMV", "净成交", "有效订单", "B2B", "C2C", "客单价"]
version: "v3.0"
aliases: ["SIM-GLOSS-001"]
tags: ["L3", "general_knowledge", "SKU", "SPU", "B2B", "B2C", "GMV", "术语"]
status: "active"
---

# 电商基础术语：货品与交易模式

## 摘要

| 术语 | 全称 / 含义 | 商家场景中的用法 |；|---|---|---|；| SKU | Stock Keeping Unit，库存量单位 | 最小货品颗粒度，含规格/颜色/尺码，如「连衣裙-红色-M」；库存、成本、报名、优惠核销均按 SKU 核算 |。

## 核心概念

- [[concept-SKU|SKU]]
- [[concept-SPU|SPU]]
- [[concept-GMV|GMV]]
- [[concept-净成交|净成交]]
- [[concept-有效订单|有效订单]]
- [[concept-B2B|B2B]]
- [[concept-C2C|C2C]]
- [[concept-客单价|客单价]]

## 核心规则与要点

| 术语 | 全称 / 含义 | 商家场景中的用法 |
|---|---|---|
| SKU | Stock Keeping Unit，库存量单位 | 最小货品颗粒度，含规格/颜色/尺码，如「连衣裙-红色-M」；库存、成本、报名、优惠核销均按 SKU 核算 |
| SPU | Standard Product Unit，标准化产品单元 | 一组 SKU 的集合，如「某款连衣裙」；用于选品、类目归属与商品聚合展示 |
| B2B | Business to Business | 企业间批量采购，如 1688 批发、大客户团购；特点是客单价高、复购周期长、议价与账期并重 |
| B2C | Business to Consumer | 企业直接面向消费者，如天猫旗舰店；特点是单笔小、订单多、重转化与投放 ROI |
| C2C | Consumer to Consumer | 个人对个人交易，如闲鱼；定价与履约由个人承担 |
| O2O | Online to Offline | 线上引流到线下门店核销，需区分线上成交与到店核销口径 |
| GMV | Gross Merchandise Volume，成交总额 | 含未付款与退款的订单总额，反映规模而非利润；不可直接用于判断赚钱与否 |
| 净成交 / 净 GMV | 剔除退款后的有效成交额 | 计算真实 ROI、复购与利润时应使用净成交口径 |
| 支付金额 | 消费者实际支付的金额 | 已扣除店铺券、平台优惠，是到手价口径的汇总 |
| 订单量 / 有效订单 | 支付订单数 / 剔除退款与异常单后的订单数 | 利润测算用有效订单，不用支付订单 |

## 关键公式

`净成交 = 支付金额 − 退款金额 − 异常单金额`

## 适用边界与提醒

> 本页为 L3 术语口径词典（自编模拟），用于统一 Skill 回答中的概念定义；平台报表字段名以实际后台为准。

## 来源与时效

- 来源等级：L3（权威度 40）｜ 生效：2026-11-01 ～ 失效：2027-12-31｜ 状态：`active`
- 来源：自编模拟（基于公开信息整理）

## 关联知识

- [[SIM-GLOSS-008 易混概念辨析与中英缩写速查]] · `L3` — 易混概念辨析与中英缩写速查
- [[SIM-GLOSS-002 流量与转化指标口径]] · `L3` — 流量与转化指标口径
- [[SIM-GEN-016 净成交与 GMV 口径区分]] · `L3` — 净成交与 GMV 口径区分
- [[SIM-GLOSS-005 优惠与价格术语对照]] · `L3` — 优惠与价格术语对照
- [[RAW-L2-005 2026 天猫双11备战全攻略：目标拆解与预算分配]] · `L2` — 2026 天猫双11备战全攻略：目标拆解与预算分配
