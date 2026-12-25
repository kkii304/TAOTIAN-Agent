---
name: wiki-compiler
description: 把 raw_docs/ 中的营销原始素材（公开规则采集件与自编模拟件）增量编译为 Obsidian 可打开的 LLM Wiki vault，统一 frontmatter、生成每篇摘要与核心概念、百科式 concept 概念页、实体聚合页、预设问题页、双向链接与 backlinks、INDEX.md 总索引、结构化 YAML/CSV、冲突检测与定期 Linting 健康检查。当用户要求「编译 Wiki」「更新知识库」「增量编译」「知识库健康检查/Linting」「把素材整理成 Obsidian 库」或 raw_docs 新增/修改素材后触发。
---

# wiki-compiler · 营销知识库编译与维护 Skill

## 1. 适用场景与输入输出

- **输入**：`raw_docs/*.md`（每篇须带统一 frontmatter）；可选 `raw_docs/images/` 或同目录图片素材
- **输出**：`vault/`（Obsidian vault + LLM 检索库）

| 路径 | 作用 |
|---|---|
| `INDEX.md` | **全量文档索引**：列出所有 Wiki 页与概念页的摘要、链接、层级、来源等级 |
| `00_MOC.md` | 分层导航首页（Obsidian 打开默认落地页） |
| `01_导航_按场景.md` | 按 5 类商家 Query 的检索路由表 |
| `02_来源分级与冲突裁决.md` | 知识优先级与引用契约 |
| `conflicts.md` | 冲突与时效检测报告（保留人工裁决备注） |
| `compile_changelog.md` | 每次编译的创建/更新/跳过文件清单（增量证据） |
| `lint_report.md` | 每周健康检查报告（重复/矛盾概念、缺失互链、建议新增页） |
| `10_platform_rules/` · `20_expert_strategy/` · `30_general_knowledge/` · `40_structured/` | 分层编译后的 Wiki 页 |
| `40_structured/*.yaml` / `*.csv` | 结构化规则表（带 `source_doc_id`，不走纯文本切片） |
| `50_concepts/concept-*.md` | **百科式概念页**：解释关键概念、双向链接、backlinks |
| `60_assets/asset-*.md` | 图片描述页（有图片时生成，链接回对应文章） |
| `70_entities/entity-*.md` | **实体聚合页**：把散落在多篇原文中的同一活动/工具/指标/权益聚为一页，证据自动聚合自 `source_doc_ids` |
| `80_faq/FAQ-*.md` | **预设问题页**：按 5 类商家 Query × 三档商家画像生成商家常见问法、回答骨架、必查原文与数据/计算依赖；可直接作为评测集候选池 |
| `90_gap_log/README.md` | 知识缺口待补队列 |
| `.compile_state.json` | **增量编译状态**：raw 文件 SHA-256 → 输出路径、编译版本、时间 |
| `.obsidian/` | Obsidian 最小配置（启用 graph / backlink / outgoing-link） |

- **执行方式**：`python scripts/compile_wiki.py`（确定性编译，禁止由 LLM 自由改写规则条文）
  - 默认增量：`python scripts/compile_wiki.py`
  - 全量重建：`python scripts/compile_wiki.py --full`
  - 每周健康检查 + 增量编译：`python scripts/compile_wiki.py --lint`
  - 试运行看变更清单：`python scripts/compile_wiki.py --check-only`
  - 进阶定向编译：`python scripts/compile_wiki.py --scope "毛利率"`

## 2. 增量编译流程（默认模式，9 步）

> 核心原则：**只处理新文件或有变化的文件，不重写整个 wiki**。由 `.compile_state.json` 比对每个 `raw_docs/*.md` 的 SHA-256 决定。
> **双层架构**：`10~40/` 是「保真层」（1 份 raw → 1 篇结构化镜像页，保证溯源、增量与评测锚点）；`50/70/80/` 是「知识重组层」（按概念、实体、商家问题重组，回答时优先命中）。重组层**只能从已有原文聚合，禁止补写平台规则**，引用的 `doc_id` 由编译期强校验必须存在。

1. **前置校验**：扫描 `raw_docs/*.md`，检查 `doc_id` 全局唯一、frontmatter 必需字段齐全、正文长度 ≥ 300 字。缺失即停机并列出文件清单，不猜测补全。
2. **变更判定（增量核心）**：读取 `.compile_state.json`，对每个 raw 文件计算 SHA-256：
   - 新增或 hash 变化 → 纳入 `to_compile`
   - 未变化 → **跳过，不覆写该 Wiki 页**
   - raw 文件已删除 → 对应 Wiki 页标 `status: orphaned`，列入 `compile_changelog.md` 待人工确认，不自动删除
   - 无状态文件或 `--full` → 视为全量编译
3. **为每份 raw 资料生成结构化摘要**：在编译页 frontmatter 写入 `summary`、`core_concepts`，在正文标题下生成「摘要」「核心概念」两节：
   - **标题**：取 `title`（规范自 frontmatter，不自由发挥）
   - **摘要**：从正文要点抽取 1–3 句、≤ 160 字，保留关键数字与规则限定词；不得添加原文没有的结论
   - **核心概念列表**：与 `50_concepts/` 概念词典比对，列出本文涉及的 3–8 个核心概念，并挂 `[[concept-xxx|概念名]]` 双向链接
4. **分层归档与规范化**：按 `layer` 归入 `10/20/30/40` 目录；补齐 `version`、`aliases`、`tags`、`status`；`expire_date < 编译日` 的页标 `status: expired` 并降权，不直接删除；地域表述统一规范为「中国香港 / 中国澳门 / 中国台湾」。
   - **操作类文档强制四段式**：`① 常规入口路径与点击顺序 → ② 简化/一键/批量/手机端路径 → ③ 语音与无障碍替代方式（读屏模式、语音播报、语音自动转文字、快捷短语、人工客服兜底） → ④ 提交前校验点与常见报错`。面向弱势/年长/小规模商家回答「怎么操作」时，优先给最简路径与语音替代方式，不得只堆 PC 后台长菜单。
   - **数据类文档强制标注口径**：真实公开数据须带 `source_url`、统计周期、统计机构与「初步数据/非全周期/头部案例不可外推」等限定；第三方整理基准标「非平台官方统计」；自编阈值保持 `L3 模拟专家经验，非平台官方规定`。
5. **结构化转换**：`layer: structured` 及量化阈值页中的规则矩阵、参数表、公式集、分档决策表，输出为独立 `YAML/CSV`（带 `source_doc_id` 与 `source_level`），Wiki 页内用链接指向它，防止检索切片切断表格。
6. **概念页、双向链接与 Backlinks 自动发现**：
   - 为关键概念生成/更新百科式 `50_concepts/concept-<概念名>.md`：定义、口径与常见误区、关联概念 `[[concept-yyy|概念名]]`、**反向链接（Backlinks）**（列出所有引用该概念的 Wiki 页）
   - 基于 `applicable_scene` 重合度、来源等级、概念共现，为每篇 Wiki 页生成 4–6 条 `[[关联知识]]`，优先 L1/L2 与同场景
   - 概念之间的关系按共现频次自动加权，写入概念页「相关概念」
7. **实体聚合页生成（`70_entities/`）**：按词典 `scripts/wiki_entities_faq.py:ENTITIES` 将 169 篇原文重组为活动/工具/指标/权益实体页（定义 + 按 `L1 > L2 > L3` 自动聚合的原文摘要证据 + 关联概念 + 关联预设问题 + 引用时效统计）。每个 `source_doc_ids` 必须真实存在，缺失即停机，不允许臆造来源；新增 raw 后若涉及既有实体，重编译会自动把新证据聚合进对应实体页
8. **预设问题页生成（`80_faq/`）**：按 `scripts/wiki_entities_faq.py:FAQ_ITEMS` 生成 5 类 Query × 三档商家画像的预设问题页（商家常见问法、回答骨架、必查原文、是否需 CLI 取数 / 确定性计算、溯源与兜底）。命中已过期原文时自动标 `status: needs_review` 并在页面给告警；预设问题同时作为阶段 5 评测集与下游 Agent 意图路由的候选样本
9. **图片与索引维护**：
   - **图片处理**：扫描 `raw_docs/` 下图片（`png/jpg/jpeg/webp/gif`），为每张生成 `60_assets/asset-<name>.md`，含 `![[图片文件]]` 嵌入、图片内容描述（取自同名说明或标注「待人工补充」）与「对应文章」链接；同时在对应 Wiki 页追加「图片资料」区块。无图片时跳过并记录 `images: 0`
   - **索引与导航**：更新 `70_entities/00_实体索引.md`、`80_faq/00_预设问题索引.md`、`INDEX.md`（169 篇 Wiki 页 + 98 篇概念页 + 26 篇实体页 + 45 条预设问题的标题、摘要、链接）、`00_MOC.md` 与 `01_导航_按场景.md`；仅在内容哈希变化时重写
   - **输出变更清单**：`compile_changelog.md` 记录本次 `新增 / 更新 / 跳过 / 孤儿` 的文件路径与触发原因；仅当内容哈希变化时才写盘，保证增量可验证

## 3. 定期维护与更新流程（Linting，建议每周一次）

> 输入内容会随时间积累矛盾与缺口，因此把「更新」固化为标准运维动作，而非一次性编译。

**触发条件（任一即执行）**：
- 每周定时检查（推荐）；`raw_docs/` 有新增或修改；`90_gap_log/` 有专家审核通过的缺口补丁；L1 官方规则生效/失效日期变更；下游 Agent 评测出现「引用过期/口径冲突」失败样本。

**执行入口**：`python scripts/compile_wiki.py --lint`（等价于「知识库维护专家」Prompt 的确定性落地）

**6 步健康检查**：

| 步骤 | 检查项 | 输出位置与处理 |
|---|---|---|
| 1 | **找出可能重复或矛盾的概念**：标题/别名高相似、同概念多页定义、同指标在不同文档取值不同（如近 15 天 vs 近 30 天最低价、1%/5%/12% vs 1%/5%/15%） | 写入 `lint_report.md`「重复/矛盾候选」，按 `L1 > L2 > L3` 与时效给裁决建议；**不自动删改**，需人工确认后更新 `conflicts.md` |
| 2 | **发现应该互相链接但还没连的概念**：概念共现频次高但概念页之间缺 `[[双向链接]]` | 给出「建议补链」清单，自动补链仅在 `--lint --apply-links` 时执行 |
| 3 | **建议新增或需要补充的概念页面**：正文高频出现但词典未收录的术语、缺定义/缺口径的薄页 | 输出「建议新增概念页」清单（含建议文件名 `concept-xxx.md` 与应引用的 `doc_id`） |
| 4 | **检查并更新 INDEX.md**：比对索引与实际文件，补漏摘要与链接、剔除孤儿项 | 自动增量更新 `INDEX.md` 与 `00_MOC.md` |
| 5 | **raw/ 有新内容则增量编译**：执行第 2 节增量流程，只处理新增/变更文件 | 更新 `compile_changelog.md` 与 `.compile_state.json` |
| 6 | **实体与预设问题层健康检查**：原文覆盖率、5 类场景与三档画像分布、需取数/需计算题数、引用过期原文的风险项、未被实体/FAQ 直接引用的原文清单 | 写入 `lint_report.md` 第 6 节；过期引用对应 FAQ 标 `needs_review`，新增 raw 后按需补充实体/FAQ 挂接 |

**输出契约**：`lint_report.md` 必须给出「需要创建 / 修改的文件路径 + 完整 Markdown 内容建议」，同时在终端打印变更清单；人工审核通过后才写入母 Wiki（与 `90_gap_log` 的专家审核闸口一致）。

**知识缺口回流闭环**：下游商家营销 Agent 的 Hook 识别到「Wiki 无对应知识」→ 脱敏写入 `90_gap_log/` → 淘天策略专家审核 → 补充 `raw_docs/SIM-*.md` → 运行 `--lint` 增量编译 → 同 query 复测通过。禁止自动写入母库，禁止上报 `seller_id` / 订单 / 价格等经营数据。

## 4. Frontmatter Schema（强制）

```yaml
doc_id: "RAW-L1-001"          # 全局唯一
title: "天猫优惠券叠加规则"
summary: "店铺级券不可与其他店铺级券叠加，可与跨店满减、品类券、单品宝叠加；每件商品至多核销1张券。"  # 编译生成
core_concepts: ["平行优惠", "店铺券", "跨店满减", "核销"]  # 编译生成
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
status: "active"               # active / expired / needs_review / orphaned
```

派生页轻量 Schema：
- 概念页 `50_concepts/concept-*.md`：`title / type: concept / aliases / category / related_concepts / source_doc_ids / updated_at`
- 实体页 `70_entities/entity-*.md`：`doc_id / title / type: entity / category / aliases / source_doc_ids / related_concepts / related_faq_ids / version / updated_at / status`
- 预设问题页 `80_faq/FAQ-*.md`：`doc_id / title / type: faq / scene / segment / aliases / hit_doc_ids / related_concepts / needs_sql / needs_calc / version / updated_at / status`

## 5. LLM Wiki 检索约定（供下游 Skill 消费）

- 检索按「关键词 + 向量」混合召回，过滤条件：`status == active`、当前日期在 `[effective_date, expire_date]`、`applicable_scene` 匹配。
- 排序权重：`authority` × 时效因子 × 场景匹配度；结构化 YAML/CSV 优先于文本页；概念页用于术语消歧与概念解释，不单独作为平台规则依据。
- **检索优先级**：商家 query 先按意图命中 `80_faq/`（预设问题）与 `70_entities/`（实体聚合）拿到回答骨架与证据清单，再回溯 `10~40/` 原文与结构化表核验数值；概念页辅助消歧。任何派生页结论都必须可回溯到 `source_doc_ids` / `hit_doc_ids`。
- 每条结论必须挂 `[WIKI:doc_id]` 或 `40_structured/*.yaml` 作为溯源，无依据则走拒答/追问。
- 自编阈值页一律标注「L3 模拟专家经验，非平台官方规定」，不得被当成平台条款引用。
- 真实数据引用遵循「L1 官方规则/手册 > L2 权威公开数据与案例 > L3 自编模拟」；不同机构统计口径（如 618 全网增速 4.0% vs 9.16%、双11 大盘 +2.4% vs +4%）不得混用相加，须注明来源与口径。
- 操作类 query 命中时，回答模板追加「最简做法 / 语音或无障碍替代方式 / 人工兜底」三项，优先服务年长、视力受限、行动不便及小规模商家。

## 6. 质量红线与失败兜底

- 不使用 LLM 自由心算或改写规则条文；数值一律以结构化文件为准。
- 实体页与预设问题页只允许聚合已有原文证据，禁止补写平台规则；所有 `doc_id` 引用在编译期强校验，不存在即停机。
- 增量编译不得覆写未变化的 Wiki 页；`conflicts.md` 中已人工确认的裁决备注必须保留。
- 不删除过期文档与孤儿页，只标 `expired` / `orphaned` 并降权（过期页可用于「问过期规则」评测样本）。
- 所有文件保持干净 Markdown：单一一级标题、规范 frontmatter、无断链、无裸 HTML、无「港澳台」等非规范地域表述。
- 编译完成后必须校验：0 断链、frontmatter 完整率 100%、`doc_id` 唯一、结构化文件可被 YAML/CSV 解析、INDEX.md 文件数与实际一致。
- Obsidian 验证：打开 `vault/`，从 `INDEX.md` / `00_MOC.md` 进入，用「关系图谱（Graph）」与「反向链接（Backlinks）」确认概念网络连通。
