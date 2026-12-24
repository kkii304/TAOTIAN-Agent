---
name: wiki-compiler
description: 把 raw_docs/ 中的营销原始素材（公开规则采集件与自编模拟件）编译为 Obsidian 可打开的 LLM Wiki vault，统一 frontmatter、生成双链与 MOC 总索引、把结构化规则转成 YAML/CSV、输出冲突检测报告。当用户要求「编译 Wiki」「更新知识库」「把素材整理成 Obsidian 库」或新增 raw_docs 素材后触发。
---

# wiki-compiler · 营销知识库编译 Skill

## 1. 适用场景与输入输出

- **输入**：`raw_docs/*.md`（每篇须带统一 frontmatter）
- **输出**：`vault/`（Obsidian vault + LLM 检索库）
  - `00_MOC.md`：总索引
  - `01_导航_按场景.md`：按 5 类商家 Query 的导航
  - `02_来源分级与冲突裁决.md`：知识优先级说明
  - `conflicts.md`：冲突与时效检测报告
  - `10_platform_rules/`、`20_expert_strategy/`、`30_general_knowledge/`、`40_structured/`：编译后的 Wiki 页
  - `40_structured/*.yaml` / `*.csv`：结构化规则表（不走纯文本切片）
  - `90_gap_log/README.md`：知识缺口待补队列
- **执行方式**：`python scripts/compile_wiki.py`（确定性编译，禁止由 LLM 自由改写规则条文）

## 2. 编译流程（5 步）

1. **前置校验**：扫描 `raw_docs/*.md`，检查 `doc_id` 唯一、frontmatter 必需字段齐全、正文长度 ≥ 300 字。缺失即停机并列出文件清单，不猜测补全。
2. **分层归档与规范化**：按 `layer` 归入 `10/20/30/40` 目录；补齐 `version`、`aliases`、`tags`、`status`；`expire_date < 编译日` 的页标 `status: expired` 并降权，不直接删除。
3. **结构化转换**：`layer: structured` 及量化阈值页中的规则矩阵、参数表、公式集、分档决策表，必须输出为独立 `YAML/CSV`（带 `source_doc_id` 与 `source_level`），Wiki 页内用链接指向它，防止检索切片切断表格。
4. **双链与索引生成**：基于 `applicable_scene` 重合度与来源等级生成 `[[关联页]]`（每页 4–6 条，优先 L1/L2 与同场景），重建 `00_MOC.md` 与场景导航。
5. **冲突检测**：输出 `conflicts.md`，含三类：① 过期文档；② 同主题 L1 与 L3 口径差异；③ 数值/周期冲突。冲突裁决按 `L1 官方实时规则 > L2 权威公开信息 > L3 自编模拟`，过期文档降权并在回答中标注依据日期。

## 3. Frontmatter Schema（强制）

```yaml
doc_id: "RAW-L1-001"          # 全局唯一
title: "天猫优惠券叠加规则"
layer: "platform_rules"        # platform_rules / expert_strategy / general_knowledge / structured
source_level: "L1"             # L1 官方 / L2 公开策略 / L3 自编模拟
source_url: "https://..."      # 或「自编模拟（基于公开信息整理）」
effective_date: "2026-03-10"
expire_date: "2027-03-10"
crawl_date: "2026-12-25"
applicable_scene: ["优惠券", "叠加规则", "核销"]
authority: 95                  # L1=80~95, L2=65~75, L3=40
version: "v1.0"
aliases: ["RAW-L1-001"]
tags: ["L1", "platform_rules", "优惠券"]
status: "active"               # active / expired / needs_review
```

## 4. LLM Wiki 检索约定（供下游 Skill 消费）

- 检索按「关键词 + 向量」混合召回，过滤条件：`status == active`、当前日期在 `[effective_date, expire_date]`、`applicable_scene` 匹配。
- 排序权重：`authority` × 时效因子 × 场景匹配度；结构化 YAML/CSV 优先于文本页。
- 每条结论必须挂 `[[doc_id]]` 或 `40_structured/*.yaml` 作为溯源，无依据则走拒答/追问。
- 自编阈值页一律标注「L3 模拟专家经验，非平台官方规定」，不得被当成平台条款引用。

## 5. 质量红线与失败兜底

- 不使用 LLM 自由心算或改写规则条文；数值一律以结构化文件为准。
- 不自动覆盖 `conflicts.md` 中已人工确认的裁决；重编译时保留裁决备注。
- 不删除过期文档，只降权并标 `expired`（可能用于评测「问过期规则」样本）。
- 页面中出现「港澳台」等非规范地域表述时，编译时统一规范为「中国香港 / 中国澳门 / 中国台湾」。
- 编译完成后必须校验：0 断链、frontmatter 完整率 100%、`doc_id` 唯一、结构化文件可被 YAML/CSV 解析。
