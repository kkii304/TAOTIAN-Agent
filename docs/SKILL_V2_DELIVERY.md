# Skill v2 落地交付记录

> 分支：`skill-v2`（从 `eval-gold-v1` 切出） ｜ 版本：`merchant-marketing-agent v2.0`
> 基线：`eval-gold-v1` @ `a68c619`，标签 `skill-v1.0-round1-baseline` ｜ 本分支提交见 `git log --oneline skill-v2`

## 一、版本与回退方式

| 回退目标 | 方式 |
|---|---|
| 代码回退到第一轮被测版本 | `git checkout skill-v1.0-round1-baseline` 或 `git checkout eval-gold-v1` |
| 已安装千问办公包回退到 v1 | 将 `C:/Users/KIKI/.qwenworkcn/v2/1/identities/hoz32bcinr2qt9fc/skills/merchant-marketing-agent_v1_backup_20261226/` 覆盖回 `.../skills/merchant-marketing-agent/` |
| 重新生成 v2 自包含包 | `python scripts/package_skill.py` → `dist/merchant-marketing-agent/` 与 `.zip` |

## 二、按顺序落地完成情况

| 阶段 | 提交 | 落地内容 |
|---|---|---|
| Phase 0 | `4933018` | 冻结基线 MD5、版本说明与 65 道未通过题根因映射（`eval/golden/v2_issue_map.csv`） |
| Phase 1 | `a4e36a6` | 指标语义层 `metric_semantics.py` + `references/metric_dictionary.md`；店铺去重 UV/DAU 按日 MAX/不可算清单；真实优惠口径统一；`pricing_calc.py` v2 双边界反向求解器 + 多对象全量枚举守卫；删除默认净利率与备货系数兜底 |
| Phase 2 | `36d5347` | `NO_SQL` 路由门禁与子意图精确 metric 白名单；唯一 SKU 前缀身份反推；`reply_guard.py` 输出门禁；`fuse()` 跨表冲突检测 |
| Phase 3 | `0ea848a` | `SKILL.md` v2.0 标记与铁律更新；理由链前置（结论→理由→明细→建议）；Wiki 细则补漏 `FAQ-V2-RULE-PATCH.md`；打包脚本同步 |
| Phase 4 | 本次提交 | 本地 100 题工程回归、S01 反向边界接线、表标题去内部表名、打包与安装目录同步 |

## 三、本地回归结果（`docs/SKILL_V2_REGRESSION.md`）

只喂 `eval/golden/qwen_eval_questions.jsonl` 题面，不读金标答案：**不作为最终成绩**。

- 回归 100 题，脚本异常 **0**，工程门禁异常 **0**
- NO_SQL 纯规则题 **38** 题（零店铺取数）
- 触发跨表冲突披露 **27** 题
- 触发全量枚举守卫 **5** 题
- 内部标签/文档编号/表名/实现信息泄露 **0**，纯规则题越权店铺数据 **0**

关键定点验证：
- Q7-013 题面 → 店铺去重 UV `2,381`，明确店铺 PV/访问深度/跳出率/公私域占比不可算（不再把 SKU 行 UV/PV 相加）
- S01 参数算例 → 健康区最多再加券 `¥3.27`、保目标净利率最多加券 `¥37.03`、保本 ROI `6.18`
- Q3-001 `S0001-SKU04` → 从题面 SKU 前缀反推 S0001，不再误判身份不明；无身份题仍追问，跨店 SKU 判 `ambiguous`
- Q2-008「哪些活动会计入近30天最低价」→ `NO_SQL`，零店铺取数，正文无内部表名

## 四、打包与安装同步

- `dist/merchant-marketing-agent/`：399 文件、50.0 MB，10 个脚本（新增 `metric_semantics.py`、`reply_guard.py`）、4 篇 references（新增 `metric_dictionary.md`）
- 千问办公安装目录与 `dist` 逐字节一致，已独立跑通验证
- v1 已安装包备份在 `merchant-marketing-agent_v1_backup_20261226`

## 五、下一步（Phase 5 · 需用户执行）

按 `docs/QWEN_EVAL_RUNBOOK.md` 与冻结的 100 题题面（`docs/QWEN_EVAL_QUESTIONS.md`，与第一轮 MD5 一致）重新在千问办公隔离跑第二轮：每题独立新会话、只给题不给金标、原样回收实答；随后按 `docs/QWEN_EVAL_SCORING_RUBRIC.md`（v2 盲评标准）逐题独立重判，产出 `docs/QWEN_EVAL_ROUND2_BLIND_REPORT.md` 与第一轮对照。
