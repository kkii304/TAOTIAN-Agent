---
doc_id: "SIM-STRUCT-003"
title: "优惠与保本计算公式集"
layer: "structured"
source_level: "L3"
source_url: "自编模拟（基于公开信息整理）"
effective_date: "2026-11-01"
expire_date: "2027-12-31"
crawl_date: "2026-12-25"
applicable_scene: ["公式", "保本ROI", "结构化"]
authority: 40
version: "v1.0"
aliases: ["SIM-STRUCT-003"]
tags: ["L3", "structured", "公式", "保本ROI", "结构化"]
status: "active"
---

# 优惠与保本计算公式集

## 核心规则与要点

- 平行优惠到手价 = 标价 − 店铺券 − 标价×官方立减比例 − 跨店满减分摊。
- 真实毛利率 = (到手价 − 平台费 − 履约损耗 − 商品成本) ÷ 到手价。
- 可承受投放费率 = 真实毛利率 − 目标净利率。
- 保本 ROI = 1 ÷ 可承受投放费率。
- 保本单量 = 活动固定投入 ÷ 单件净利。

## 来源与时效

- 来源等级：L3（权威度 40）｜ 生效：2026-11-01 ～ 失效：2027-12-31｜ 状态：`active`
- 来源：自编模拟（基于公开信息整理）

## 结构化规则文件

- 检索与计算请优先读取 `40_structured/formulas.yaml`，避免纯文本切片切断规则表。

## 关联知识

- [[SIM-GEN-002 保本 ROI 与可承受投放费率]]
- [[RAW-L2-002 2026 电商广告 ROI 难打正的原因与应对打法]]
- [[SIM-STRUCT-001 优惠券叠加矩阵]]
- [[SIM-STRUCT-002 2026 双 12 类目让利档位表]]
- [[SIM-STRUCT-004 备货系数与补货阈值参数表]]
