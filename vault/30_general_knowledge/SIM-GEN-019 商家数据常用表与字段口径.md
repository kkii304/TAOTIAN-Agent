---
doc_id: "SIM-GEN-019"
title: "商家数据常用表与字段口径"
layer: "general_knowledge"
source_level: "L3"
source_url: "自编模拟（基于公开规则与行业资料整理）"
effective_date: "2026-11-01"
expire_date: "2027-12-31"
crawl_date: "2026-12-25"
applicable_scene: ["数据口径", "表结构", "字段"]
authority: 40
summary: "sellers：商家ID、规模档位、类目、体验分、开通服务；skus：SKU ID、标价、成本、库存、类目让利档位、近30天最低标价与最低普惠券后价；ordersdaily：日期、SKU、支付单量、支付金额、退款单量、退款金额。"
core_concepts: ["GMV", "净成交", "加购成本", "官方立减", "最低标价", "普惠券后价", "补货触发点", "限购"]
version: "v2.0"
aliases: ["SIM-GEN-019"]
tags: ["L3", "general_knowledge", "数据口径", "表结构", "字段"]
status: "active"
---

# 商家数据常用表与字段口径

## 摘要

sellers：商家ID、规模档位、类目、体验分、开通服务；skus：SKU ID、标价、成本、库存、类目让利档位、近30天最低标价与最低普惠券后价；ordersdaily：日期、SKU、支付单量、支付金额、退款单量、退款金额。

## 核心概念

- [[concept-GMV|GMV]]
- [[concept-净成交|净成交]]
- [[concept-加购成本|加购成本]]
- [[concept-官方立减|官方立减]]
- [[concept-最低标价|最低标价]]
- [[concept-普惠券后价|普惠券后价]]
- [[concept-补货触发点|补货触发点]]
- [[concept-限购|限购]]

## 核心规则与要点

- sellers：商家ID、规模档位、类目、体验分、开通服务。
- skus：SKU ID、标价、成本、库存、类目让利档位、近30天最低标价与最低普惠券后价。
- orders_daily：日期、SKU、支付单量、支付金额、退款单量、退款金额。
- promo_config：券类型、面额、门槛、圈品范围、生效期、限领张数、官方立减比例。
- inventory_daily：日期、SKU、可用库存、在途库存、补货提前期。
- ad_daily：日期、计划、消耗、曝光、点击、加购、支付金额。

## 适用边界与提醒

> 所有表均按 seller_id 隔离，CLI 只读访问。

## 来源与时效

- 来源等级：L3（权威度 40）｜ 生效：2026-11-01 ～ 失效：2027-12-31｜ 状态：`active`
- 来源：自编模拟（基于公开规则与行业资料整理）

## 关联知识

- [[RAW-L1-002 最低价规则解读]] · `L1` — 最低价规则解读
- [[SIM-GLOSS-002 流量与转化指标口径]] · `L3` — 流量与转化指标口径
- [[SIM-OPS-002 超级立减报名与建议价设置]] · `L3` — 超级立减报名与建议价设置
- [[SIM-OPS-014 批量导入模板与批量设价操作]] · `L3` — 批量导入模板与批量设价操作
- [[RAW-L2-004 2026 天猫双 12 官方立减与连档规则解读]] · `L2` — 2026 天猫双 12 官方立减与连档规则解读
