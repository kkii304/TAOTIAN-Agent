---
doc_id: "SIM-STRUCT-001"
title: "优惠券叠加矩阵"
layer: "structured"
source_level: "L3"
source_url: "自编模拟（基于公开信息整理）"
effective_date: "2026-11-01"
expire_date: "2027-12-31"
crawl_date: "2026-12-25"
applicable_scene: ["叠加矩阵", "优惠券", "结构化"]
authority: 40
version: "v1.0"
aliases: ["SIM-STRUCT-001"]
tags: ["L3", "structured", "叠加矩阵", "优惠券", "结构化"]
status: "active"
---

# 优惠券叠加矩阵

## 核心规则与要点

- 店铺级优惠券与跨店级优惠可叠加。
- 店铺级优惠券与店铺级优惠券不可叠加。
- 店铺级优惠券与单品级活动可叠加。
- 店铺级优惠券与赠品、淘金币、红包可叠加。

## 适用边界与提醒

> 以 YAML 结构化表为准，避免纯文本切片切断规则。

## 来源与时效

- 来源等级：L3（权威度 40）｜ 生效：2026-11-01 ～ 失效：2027-12-31｜ 状态：`active`
- 来源：自编模拟（基于公开信息整理）

## 结构化规则文件

- 检索与计算请优先读取 `40_structured/coupon_stack_matrix.yaml`，避免纯文本切片切断规则表。

## 关联知识

- [[SIM-STRUCT-007 优惠层级与叠加规则表]]
- [[RAW-L1-001 天猫优惠券叠加规则]]
- [[RAW-L1-009 优惠券与多件优惠叠加补充规则]]
- [[SIM-STRUCT-002 2026 双 12 类目让利档位表]]
- [[SIM-STRUCT-003 优惠与保本计算公式集]]
