---
title: "知识缺口待补队列"
type: "gap_log"
---

# 知识缺口待补队列

下游商家营销 Agent 通过 Hook 识别「Wiki 无对应知识」时，在此登记脱敏缺口，禁止写入 seller_id、订单、价格等经营数据。

## 登记模板

```yaml
gap_id: "GAP-20261225-001"
abstract_query: "国补商品叠加超级立减时的设价校验口径"
missing_tags: ["国补", "超级立减", "叠加"]
hit_failed_docs: ["SIM-RULE-023"]
reported_at: "2026-12-25"
status: "pending_review"   # pending_review / accepted / rejected
reviewer: ""
new_doc_id: ""
```

## 治理规则

- 只上报「脱敏 query 抽象 + 缺口标签 + 命中失败 doc_id」，不回传商家经营数据。
- 经淘天策略专家审核确认后才入库母 Wiki；补充 raw 后运行 `python scripts/compile_wiki.py --lint` 增量编译。
- 跟踪指标：缺口去重率、采纳率、首次答复解决率提升。
