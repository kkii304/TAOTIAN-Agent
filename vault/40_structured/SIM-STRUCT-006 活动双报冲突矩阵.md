---
doc_id: "SIM-STRUCT-006"
title: "活动双报冲突矩阵"
layer: "structured"
source_level: "L3"
source_url: "自编模拟（基于公开规则与行业资料整理）"
effective_date: "2026-11-01"
expire_date: "2027-12-31"
crawl_date: "2026-12-25"
applicable_scene: ["双报", "冲突矩阵", "结构化"]
authority: 40
version: "v1.0"
aliases: ["SIM-STRUCT-006"]
tags: ["L3", "structured", "双报", "冲突矩阵", "结构化"]
status: "active"
---

# 活动双报冲突矩阵

## 核心规则与要点

- 超级立减 × 双11预售/现货：可双报，大促期暂停、结束后自动恢复。
- 超级立减 × 大促现货：可报，预热期生效超级立减、售卖期生效大促。
- 超级立减 × 主题营销 / 服饰夏上新：不可双报。
- 超级立减 × 超级品类日：可双报，仅生效品类日氛围。
- 商品维度无法同时报名百亿补贴、淘宝秒杀、日常预售。

## 适用边界与提醒

> DEMO 结构化表，来源 RAW-L1-007。

## 来源与时效

- 来源等级：L3（权威度 40）｜ 生效：2026-11-01 ～ 失效：2027-12-31｜ 状态：`active`
- 来源：自编模拟（基于公开规则与行业资料整理）

## 结构化规则文件

- 检索与计算请优先读取 `40_structured/dual_registration_conflicts.yaml`，避免纯文本切片切断规则表。

## 关联知识

- [[SIM-STRUCT-001 优惠券叠加矩阵]]
- [[SIM-STRUCT-002 2026 双 12 类目让利档位表]]
- [[SIM-STRUCT-003 优惠与保本计算公式集]]
- [[SIM-STRUCT-004 备货系数与补货阈值参数表]]
- [[SIM-STRUCT-005 活动类型计入最低价矩阵]]
