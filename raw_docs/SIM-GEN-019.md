---
doc_id: "SIM-GEN-019"
title: "商家数据常用表与字段口径"
layer: "general_knowledge"
source_level: "L3"
source_url: "自编模拟（基于公开规则与行业资料整理）"
effective_date: "2026-11-01"
expire_date: "2027-12-31"
applicable_scene: ["数据口径", "表结构", "字段"]
authority: 40
crawl_date: "2026-12-25"
---

# 商家数据常用表与字段口径

## 核心规则与要点

- sellers：商家ID、规模档位、类目、体验分、开通服务。
- skus：SKU ID、标价、成本、库存、类目让利档位、近30天最低标价与最低普惠券后价。
- orders_daily：日期、SKU、支付单量、支付金额、退款单量、退款金额。
- promo_config：券类型、面额、门槛、圈品范围、生效期、限领张数、官方立减比例。
- inventory_daily：日期、SKU、可用库存、在途库存、补货提前期。
- ad_daily：日期、计划、消耗、曝光、点击、加购、支付金额。

## 适用边界与提醒

> 所有表均按 seller_id 隔离，CLI 只读访问。

---
来源等级：L3 ｜ 采集日期：2026-12-25
