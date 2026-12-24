---
doc_id: "SIM-GLOSS-002"
title: "流量与转化指标口径"
layer: "general_knowledge"
source_level: "L3"
source_url: "自编模拟（基于公开信息整理）"
effective_date: "2026-11-01"
expire_date: "2027-12-31"
crawl_date: "2026-12-25"
applicable_scene: ["UV", "PV", "CTR", "CVR", "客单价", "术语"]
authority: 40
version: "v1.0"
aliases: ["SIM-GLOSS-002"]
tags: ["L3", "general_knowledge", "UV", "PV", "CTR", "CVR", "客单价", "术语"]
status: "active"
---

# 流量与转化指标口径

## 核心规则与要点

| 术语 | 含义 | 口径与注意点 |
|---|---|---|
| UV | Unique Visitor，独立访客数 | 一定周期内去重访客；大促按「日均 UV × 活动天数」估算总流量 |
| PV | Page View，页面浏览量 | 同一 UV 可多次浏览，PV/UV 反映浏览深度 |
| CTR | Click-Through Rate，点击率 | 点击 ÷ 曝光；反映主图、标题、价格吸引力，素材约 7–14 天会疲劳 |
| CVR | Conversion Rate，转化率 | 支付订单数 ÷ 访客数；大促蓄水期 CVR 常低于爆发期，不可用日常 CVR 直接套大促 |
| 加购率 | 加购人数 ÷ 访客数 | 蓄水期核心先行指标，通常领先成交 1–7 天 |
| 收藏率 | 收藏人数 ÷ 访客数 | 反映长期意向，低于加购率对成交的指示强度 |
| 客单价 | 支付金额 ÷ 支付订单数 | 满减与多件优惠的核心影响对象，提升客单可摊薄获客成本 |
| UV 价值 | 支付金额 ÷ UV | 综合衡量流量质量，等于 CVR × 客单价 |

## 关键公式

`UV 价值 = 转化率 × 客单价；预计到手净成交 = 日均 UV × 活动天数 × CVR × 客单价 × (1 − 退款率)`

## 适用边界与提醒

> 本页为 L3 术语口径词典（自编模拟）；大促流量、CTR、CVR 属于不可精确预测变量，Skill 应以三档情景推演输出，不得伪装为预测值。

## 来源与时效

- 来源等级：L3（权威度 40）｜ 生效：2026-11-01 ～ 失效：2027-12-31｜ 状态：`active`
- 来源：自编模拟（基于公开信息整理）

## 关联知识

- [[SIM-THR-007 CTR CVR 异常诊断阈值]]
- [[SIM-GLOSS-001 电商基础术语：货品与交易模式]]
- [[SIM-GLOSS-003 投放与广告指标口径]]
- [[SIM-GLOSS-004 成本、费用与利润口径]]
- [[SIM-GLOSS-005 优惠与价格术语对照]]
