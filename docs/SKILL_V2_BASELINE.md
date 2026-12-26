# Skill v2 迭代基线冻结记录

> 冻结时间：2026-12-26 ｜ 基线分支：`eval-gold-v1`（`a68c619`，已推送 `origin/eval-gold-v1`）
> 基线标签：`skill-v1.0-round1-baseline` ｜ 迭代分支：`skill-v2`（从基线切出）
> 回退方式：`git checkout skill-v1.0-round1-baseline` 或 `git checkout eval-gold-v1`

## 一、当前 Skill 版本

| 项目 | 版本/状态 |
|---|---|
| 被测 Skill 名称 | `merchant-marketing-agent`（千问办公自包含 Skill） |
| 编排器代码标注 | `scripts/agent_orchestrator.py` 文件头 **v1.2**；`merchant_response` 注释 **v1.3** |
| 对外版本语义 | **v1.2/v1.3（评测基线 v1.0）**，即第一轮 100 题千问办公实际被测版本 |
| `SKILL.md` 独立版本号 | 无（v2 起在 frontmatter 之后显式标注 `版本：v2.0`） |
| 代码规模 | `SKILL.md` 330 行 + `references/` 3 篇 + `scripts/` 8 个脚本（其中 3 个由 `scripts/package_skill.py` 从根目录复制并做路径补丁） |
| 打包与安装目录 | `dist/merchant-marketing-agent/` 与 `C:/Users/KIKI/.qwenworkcn/v2/1/identities/hoz32bcinr2qt9fc/skills/merchant-marketing-agent/` 已同步该基线版本 |
| 关键提交 | `7151602` 封版 gold_v1 → `c66fe2f` Q1/A 组改造 → `312925a` 100 题收敛 → `5fd7af0` 独立金标 → `8f1f539` 第一轮归档 → `000cf27` 机判报告 → `fbb3342` v2 盲评报告 → `b90f8ef` v2 迭代方案 → `a68c619` 忽略 Obsidian 状态 |

## 二、各分支提交状态（已全部提交并推送）

| 分支 | 头提交 | 远端 | 工作区 |
|---|---|---|---|
| `eval-gold-v1` | `a68c619` | 已推送 `origin/eval-gold-v1` | 干净 |
| `master` | `9b91c4b` | 与 `origin/master` 一致 | 干净 |
| `wiki` | `0021cb8` | 与 `origin/wiki` 一致 | 干净 |
| `skill-v2` | `a68c619` | 新建迭代分支（本地） | 干净 |

> 已处理 `vault/.obsidian/workspace.json` 追踪残留与 `graph.json` 未跟踪文件：加入 `.gitignore` 并在 `a68c619` 提交，避免 Obsidian 打开后污染分支。

## 三、冻结输入快照（MD5）

| 文件 | MD5 |
|---|---|
| `docs/QWEN_EVAL_ROUND1_ANSWERS.md` | `87c248a9a7cb3f83db227f43916ac5a8` |
| `docs/GOLDEN_SEED_10.md` | `ddb557a03a5858a083f7382fbab6981e` |
| `docs/GOLDEN_REST_90.md` | `90ceede070c854f18458d2b5430b8a85` |
| `docs/QWEN_EVAL_SCORING_RUBRIC.md` | `b8cf56c1530bc56a16cae0b6679dfb7a` |
| `docs/QWEN_EVAL_BLIND_REPORT.md` | `35f292a018388e76e9e9679d4a69c971` |
| `eval/golden/blind_review_records.jsonl` | `df0bb53411abccc88db5be9a811d1e30` |
| `skills/merchant-marketing-agent/SKILL.md` | `c54c774e9bfc501c1a2fa72607f235e2` |
| `skills/merchant-marketing-agent/scripts/agent_orchestrator.py` | `61e1bc98f17bc1e006b07bf72d77e167` |
| `skills/merchant-marketing-agent/scripts/merchant_reply.py` | `b4213101f1f1cb6bdc40457635a132d1` |
| `skills/merchant-marketing-agent/scripts/context_resolver.py` | `50f2778551db1ec0b74ca2d6247f5b8a` |
| `scripts/mysql_cli.py` | `6f47359a6a3e300e2f08e2513f0a8737` |
| `scripts/pricing_calc.py` | `8589db735188cbbee8b8516ce1d664ed` |
| `scripts/package_skill.py` | `771a0af712f4dcdb340df5e4960b7ef5` |

## 四、65 道未通过题根因分布

由 `eval/golden/v2_issue_map.py` 只读 `blind_review_records.jsonl` 生成 `eval/golden/v2_issue_map.csv`，每题唯一主根因 + 关联根因：

| 根因 | 主因题数 | 对应方案条目 |
|---|---:|---|
| P0-1 SKU 行指标冒充店铺去重指标 | 6 | 口径字典与渲染层 |
| P0-2 优惠口径用错基线 | 19 | 真实毛利口径统一 |
| P0-3 纯规则题越权取数与内部泄露 | 14 | `NO_SQL` 门禁 + `reply_guard.py` |
| P0-4 多对象枚举与反向边界缺失 | 11 | `pricing_calc.py` v2 |
| P0-5 身份解析冲突 | 2 | `context_resolver.py` |
| P1-6 无依据假设外推 | 3 | `assumption_policy` |
| P1-7 两表口径冲突未披露 | 5 | `fuse()` 跨表冲突检测 |
| P1-8 理由链/直答不足 | 2 | 渲染顺序调整 |
| P1-9 Wiki 规则细则缺口 | 3 | Wiki 补漏与增量编译 |
| **合计** | **65** | — |

## 五、迭代纪律

1. 所有 v2 代码改动只在 `skill-v2` 分支进行；`eval-gold-v1`、`master`、`wiki` 与标签 `skill-v1.0-round1-baseline` 保持只读。
2. 金标（`docs/GOLDEN_SEED_10.md`、`docs/GOLDEN_REST_90.md`）、100 题题面与 `docs/QWEN_EVAL_SCORING_RUBRIC.md` 全程冻结；Skill 目录内不得预置任何题目或答案。
3. 本地回归只用于发现工程缺陷，不作为最终成绩；最终成绩必须来自千问办公第二轮隔离盲评（只给题、不给金标、每题独立）。
