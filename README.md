# 淘天商家营销专家 Agent · 面试作业项目

面向电商商家的「营销专家 Agent」可运行原型：以 **LLM Wiki 知识库 + 千问办公 Skill + 商家 MySQL 存量数据** 为底座，把「怎么参加、怎么定价、备多少货、怎么调券/投放」拆成可溯源、可复算、可评测的确定性链路。

## 0. 零门槛运行（不用懂命令行）

直接双击：

```
D:\淘天面试项目\demo\一键运行演示.bat
```

按数字键选择 17 个抽象化、无具体商家编号与优惠数字的演示问题（如「今年双十二活动的规则是什么？一共有哪些活动？」「老板，我这次双12该主推哪几款货？」「我店里的券能一起用吗？凑一起到手多少钱？」「直通车投产最近掉了，要不要先把预算砍了？」），覆盖活动规则总览、Q1–Q7、复合提问、稀疏表跳过、跨商家越权拦截、知识缺口与无资料示例；输入 `C` 进入**连续对话模式**（记住上一轮商品与活动，支持「那它…」「需要，发给我」等追问）；输入 `E` 可一键重跑 96 条三层评测。

另外提供**本地实时对话演示台**：`python demo\web_demo.py`，浏览器打开 `http://127.0.0.1:8765`：
- 左侧「商家常问」按 **活动规则 / 我的店铺数据 / 优惠与定价 / 备货与投放 / 复合与边界** 5 类收纳 22 条抽象问法，不出现具体商家 ID、价格或优惠数字；
- 中间是**多轮对话窗口**，会话记住店铺、上一轮商品编号与活动，支持「那它报活动会不会亏？」「需要，发给我」以及无资料时的「您是不是想问」建议点击；店铺通过演示店铺下拉切换（真实场景由登录态绑定，不需要手填商家编号）；
- 右侧「开发者依据」逐条展示执行计划、上下文沿用、Wiki/SQL/CALC 依据与四段审计版，商家正文不出现内部溯源标签。

> 如果双击后闪退，说明本机未安装 Python 3.10+，或需先安装 Python 并勾选 "Add Python to PATH"。

## 1. 怎么打开 Bash / 终端（Windows）

三种方式任选其一：

1. **文件夹地址栏**：打开 `D:\淘天面试项目` → 点击顶部地址栏 → 输入 `cmd` 或 `powershell` → 回车，即可在当前目录打开终端。
2. **右键菜单**：在 `D:\淘天面试项目` 文件夹空白处右键 →「在终端中打开」（Windows 11）或「在此处打开 PowerShell 窗口」。
3. **开始菜单**：按 `Win + R` → 输入 `cmd` → 回车 → 执行 `cd /d D:\淘天面试项目`。

进入终端后，复制下面任意一条运行即可：

```bash
python demo\demo_menu.py
python skills\merchant-marketing-agent\scripts\agent_orchestrator.py --seller-id S0001 --query "老板，我这次双12该主推哪几款货？" --out markdown
python skills\merchant-marketing-agent\scripts\agent_orchestrator.py --seller-id S0001 --query "老板，我这次双12该主推哪几款货？" --guidance --out markdown
python skills\merchant-marketing-agent\scripts\agent_orchestrator.py --seller-id S0001 --query "老板，我这次双12该主推哪几款货？" --out audit
python eval\run_eval.py
python eval\test_conversation.py
```

Git Bash 用户把反斜杠换成正斜杠：`cd /d/淘天面试项目`，命令中的路径同理。

## 2. 核心链路

```
商家 Query
  → 槽位补全 / 子意图路由（Q1 参与入口 · Q2 优惠叠加与券清单 · Q3 定价利润 · Q4 备货补货 · Q5 投放复盘 · Q6 选品上货 · Q7 经营诊断与风控）
  → 只取命中意图所需的 Wiki + CLI metric + 确定性计算
  → 证据融合（L1 > L2 > L3、过期降权、稀疏表跳过、租户隔离）
  → 对话式商家回答：问好 → 结论先行 → 衔接语带出明细数据与理由 → 只列有数据的建议 → Wiki 术语释义 → 操作顺带一提 → 征询是否需要指引与风险提示
  → 依据来源、数据表、术语 doc_id 与四段审计版留在 JSON 的 developer 视图（用户不可见）
  → 知识缺口脱敏上报
```

**分工原则**：RAG 出规则，脚本出数值，LLM 只做理解、编排与解释。**问什么答什么**：未命中的意图不取数、不计算、不输出；没有的品/数据不列对应建议（例如没有「引流慎用」商品就不列该条，没有滞销款就不列清仓）。禁止 LLM 心算、预测大盘流量/CTR/CVR、补 0 或编造平台条款。

## 3. 目录导览

| 路径 | 内容 |
|---|---|
| `docs/PRD.md`、`docs/DATA_DICTIONARY.md`、`docs/source_manifest.csv` | 产品需求文档、14 表字段口径、179 份素材来源清单 |
| `raw_docs/` | 179 份原始素材（L1 官方 20 / L2 公开 28 / L3 模拟专家 131；含 `RAW-L1-020` 2026 双12官方招商规则、`RAW-L2-027` 时间变更、`RAW-L2-028` 玩法清单、`SIM-RULE-026` 活动总览） |
| `vault/` | LLM Wiki：保真层 `10~40/`（179 篇）+ 重组层 `50_concepts/`（98）、`70_entities/`（27）、`80_faq/`（47，含 `FAQ-Q1-011` 曝光率口径）+ `40_structured/`（13 份 YAML/CSV，含 `campaign_2026d12_catalog.csv`）+ `90_gap_log/` |
| `skills/wiki-compiler/` | Wiki 编译器 Skill v3.0（增量编译、Linting、缺口回流闭环） |
| `skills/merchant-marketing-agent/` | 商家营销专家 Skill：`SKILL.md` + 3 份 references + 编排器、Wiki 检索器、Wiki 术语词典、对话回答渲染器 |
| `data/mysql/` | 统一库 `taotian_demo` 的 14 张表分类 DDL + CSV；`all_schema.sql` 一键建库 |
| `data/taotian_demo.db` | SQLite 镜像（14 表、319,511 行），Navicat 可直接打开，`.gitignore` 忽略 |
| `scripts/` | `compile_wiki.py`、`phase3_schema.py`、`gen_phase3_data.py`、`mysql_cli.py`、`db_mutation_cli.py`、`cli_live_mutation_test.py`、`pricing_calc.py`、`verify_phase3.py` |
| `eval/` | 96 条评测集、生成器、三层评测脚本、多轮对话测试 `test_conversation.py`、评测报告与逐条结果 |
| `docs/CLI_LIVE_MUTATION_TEST.md` | 只读取数 CLI 的实时增删改取数测试报告（27/27，独立测试库副本） |
| `demo/` | 一键演示入口、交互菜单、多轮会话管理 `conversation.py` 与对话演示台 `web_demo.py` / `index.html` |

## 4. 在 Navicat 中查看数据

**免装 MySQL（推荐）**：连接 → SQLite → 数据库文件选 `D:\淘天面试项目\data\taotian_demo.db` → 展开 `main` → `Tables` 即可查看全部 14 张表。

**导入 MySQL**：先执行 `data/mysql/all_schema.sql` 建出 `taotian_demo` 库与 14 张表，再用 Navicat「导入向导」按分类目录导入对应 CSV（UTF-8、逗号分隔、首行字段名）。

14 张表覆盖 300 家商家（180 小 / 90 中 / 30 大）、2351 个 SKU、30 天（2026-11-26 ~ 12-25）。核心表全量 300/300；`ad_campaign_daily`（176）、`cnt_content_daily`（101）、`crm_customer_summary`（237）、`rsk_compliance`（54）、`live_session_daily`（82）按业务稀疏设计，查无记录时返回 `available:false`，用于评测防幻觉能力。

## 5. 评测结果（96 条，22.9% 对抗样本）

运行 `python eval\run_eval.py` 可复现，完整报告见 `eval/eval_report.md`。

| 层级 | 指标 | 裸模型基线 | 加载 Skill |
|---|---|---:|---:|
| 检索层 | Recall@3（严格 doc_id） | 25.31% | 42.08% |
| 检索层 | Recall@3（证据链上游溯源展开） | 25.31% | 60.49% |
| 检索层 | MRR（严格 doc_id / 证据链展开） | 21.81% / 12.14% | 40.53% / 32.30% |
| 检索层 | 过期文档召回率 | 0.78% | 0.00% |
| 工具层 | 取数计划正确率 | 0.00% | 100.00% |
| 工具层 | 数值精确匹配率 / 稀疏处理正确率 | 0.00% | 100.00% |
| 回答层 | 事实与规范符合率 | 58.33% | 100.00% |
| 回答层 | 引用准确率 / 开发者依据完整性 | 0.00% | 100.00% |
| 对话层 | 无内部溯源标签 / 问好 / Wiki 术语解释 / 征询门禁 | 0.00% | 100.00% |
| 对话层 | 无资料/不可预测话术与相关问法建议 | 0.00% | 100.00% |
| 回答层 | 对抗拒答追问正确率 | 0.00% | 100.00% |
| 回答层 | 幻觉率 | 0.00% | 0.00% |
| 工具层 | 租户越权次数 | 6 | 0 |

多轮对话回归 `python eval\test_conversation.py`：8/8 通过（上下文记忆、指代消解、指引确认、新话题隔离、无资料建议可路由、预设抽象化、租户隔离、新会话清空）。

> 基线定义：无 Skill 约束的程序化代理基线，量化 Skill 各机制增量，不代表某个具体 LLM 的真实能力；真实 LLM 盲评与人工满意度 1–5 分需在接入模型 API 后追加。

## 6. Git 分支

- `master`：PRD、数据字典、核心文档
- `wiki`：全量 Wiki、Skill、脚本、数据与评测

远端：`https://github.com/kkii304/TAOTIAN-Agent.git`
