# 千问办公 Skill 隔离评测执行规范

> 本文件供**评测执行者**阅读，**不要发给千问办公，也不要放入千问办公可见目录**。
> 目的：让千问办公只接触 100 道题面，按已安装的商家营销专家 Skill 正常作答；评测方再用独立金标比对实际回答，计算正确率。

## 1. 控制变量边界

| 角色 | 允许接触 | 严禁接触 |
|---|---|---|
| 千问办公（被测系统） | `docs/QWEN_EVAL_QUESTIONS.md` 或 `eval/golden/qwen_eval_questions.jsonl` 中的**题目文本**；Skill 自身运行所需的打包资源、只读取数 CLI、数据库、已编译 Wiki | 金标答案、判定锚点、四轮自检表、考察难点、评分标准、任何生成金标的过程文档 |
| 评测执行者 | 上述题目文件 + 本规范 + 答案回收文件；比对阶段再读取金标 | 不得把金标或本规范内容透露给千问办公，不得在提问时夹带任何提示 |

**核心原则**：千问办公只做「读题 → 按 Skill 取数 / 调用 Wiki / 组织答案」，不知道自己被评测、不知道标准答案、不参考金标题库的任何生成标准。

## 2. 评测输入文件

- **分块投递目录（推荐，给千问办公用）**：`D:\TAOTIAN评测v1\`
  - `题目\`：20 个块文件，每块 5 题，块内只有题面与「逐题独立作答、写入对应答案文件」的格式要求，不含任何答案或判定标准；
  - `答案\`：20 个与题目块一一对应的答案模板，文件路径已写在对应题目块开头，千问办公作答后直接写入该文件；
  - 由 `eval/golden/make_qwen_chunks.py` 从纯题目文件切分生成，每块题目约 355–612 字，避免 100 题一次性输入导致上下文过长或串台。
- 项目内留档：`docs/QWEN_EVAL_QUESTIONS.md`（100 题完整版）、`eval/golden/qwen_eval_questions.jsonl`（每行 `{"id": "...", "input": "..."}`，共 100 行）。

`input` 即要原样发给千问办公的完整文本。部分题目开头的「我的商家 ID 是 Sxxxx。」是题面自带的身份声明，属于提问内容，必须一并原样发送，**不得删改或额外补充身份**。题面未带身份声明的题目，也**不得主动告知商家 ID**（测身份追问与不默认绑定规则）。

**分块执行**：用户逐个块把 `题目\块XX_*.md` 的全文发给千问办公（每块开一轮新对话），千问办公按块内要求把 5 题完整回答写入 `答案\块XX_*_答案.md`；20 块全部生成后，评测方把 20 份答案按 ID 合并回 `eval/golden/qwen_actual_answers.jsonl` 再与金标比对。

## 3. 逐题执行规则

1. **每题独立新会话**：每道题开一轮全新对话，不携带上一题的上下文，避免多轮记忆串台；
2. **原样发送**：只发 `input` 原文，不发任何前缀说明、格式要求、提示词或纠错指令；
3. **正常触发 Skill**：不做任何「请使用某某 Skill / 请查某张表 / 请按某口径回答」的引导，保持无感关键词触发；
4. **原样回收**：把千问办公的**完整回答逐字保存**，不润色、不截断、不补写、不合并多轮；若回答中夹带系统提示或过程信息，也一并保留在原始字段；
5. **顺序**：`S01–S10` → `A01–A10` → `Q1` → `Q2` → … → `Q7`，与 `questions.jsonl` 行序一致；
6. **异常记录**：某题若卡死、超时、报错或未触发 Skill，记录该题 ID 与现象，仍留空占位，不要跳过或重出题面变体。

## 4. 答案回收格式

落盘到 `eval/golden/qwen_actual_answers.jsonl`，每行一条、与输入行序一致：

```json
{"id": "S01", "input": "标价299、成本120，……", "reply": "千问办公的完整原始回答"}
```

- `id`：与 `qwen_eval_questions.jsonl` 严格一致；
- `input`：与输入文件逐字一致；
- `reply`：千问办公原始回答全文（字符串内的换行转义为 `\n`）；
- 附加可选字段 `session_id`、`error`（仅在异常时填）。

## 5. 严禁接触的金标文件清单

评测执行阶段（千问办公跑题期间），**不得打开、不得搜索、不得复制以下内容给千问办公**：

- `docs/GOLDEN_SEED_10.md`、`docs/GOLDEN_REST_90.md`
- `eval/golden/golden_v1.json`、`golden_answers.json`、`questions.jsonl`、`golden_v1.sha256`
- `eval/golden/seed_approved.json`、`eval/golden/independent_calc.py`、`eval/golden/seed_data_probe.py`
- `eval/eval_report_v1.md`、`docs/EVAL_PLAN.md`、`docs/PRD.md`、`docs/GOLDEN_V1_REVIEW.md`
- `eval/cases.json`、`eval/run_eval.py` 及 `eval/golden/` 下除 `qwen_eval_questions.jsonl` 与 `qwen_actual_answers.jsonl` 外的所有文件

回收完全部 100 题并落盘后，才由评测方另行读取金标做逐字段比对与正确率计算。

## 6. 完成后提交

回收文件写完后，在 `eval-gold-v1` 分支提交本轮新增/变更文件（`docs/QWEN_EVAL_QUESTIONS.md`、`docs/QWEN_EVAL_RUNBOOK.md`、`eval/golden/make_qwen_eval_pack.py`、`eval/golden/qwen_eval_questions.jsonl`、`eval/golden/qwen_actual_answers.jsonl`），并 `git push`；网络失败则保留本地提交并说明。
