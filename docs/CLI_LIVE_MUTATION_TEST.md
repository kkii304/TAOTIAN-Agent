# 只读取数 CLI · 实时增删改取数测试报告

> 运行时间：2026-12-26 14:09:49｜用例数：27｜通过：**27**｜失败：0｜耗时 55.3s

## 1. 测试目的与结论

模拟商家后台 / Navicat / 业务系统对现有 14 张表的**在线新增、修改、删除**，验证只读取数 CLI（`scripts/mysql_cli.py`）与商家营销 Agent 编排器能否在**不重启、不重建索引、不重新编译 Wiki** 的情况下立即取到新数，并同步检查只读约束、租户隔离、稀疏表状态切换与日期窗口边界。

**结论：27/27 项全部通过。** 生产演示库 `data/taotian_demo.db` 文件 SHA-256 前后一致（`22c1635fcbb74680…`），测试副本按全表逐行逻辑指纹核对已回滚至基线。只读取数 CLI 本身不具备写能力（SQLite `mode=ro`），对现有表的在线写入由外部业务系统或 Navicat 完成；测试使用独立测试写入 CLI 模拟这类外部变更，再立即用只读取数 CLI 与 Agent 验证。

## 2. 测试环境与隔离设计

| 项目 | 说明 |
|---|---|
| 生产演示库 | `data/taotian_demo.db`（14 表、300 商家），全程只读，SHA-256 校验零改动 |
| 测试库副本 | `data/taotian_demo_cli_test.db`，由生产库 `copy2` 得到，结构与数据完全一致 |
| 只读取数 CLI | `scripts/mysql_cli.py`，新增 `--db` 指向测试副本；仍以 `sqlite3.connect('file:...?mode=ro', uri=True)` 打开 |
| 测试写入 CLI | `scripts/db_mutation_cli.py`，仅测试用途：表/列白名单、参数化等值条件、**默认拒绝写生产库** |
| Agent 联动 | `agent_orchestrator.py` 读取环境变量 `TAOTIAN_DB_PATH` 后把 `--db` 透传给取数 CLI |

## 3. 测试用例与结果

| 编号 | 场景 | 操作 | 结果 | 关键证据 |
|---|---|---|---|---|
| T01 | 写入 CLI 拒绝写生产演示库 | `insert -> data/taotian_demo.db` | ✓ 通过 | 拒绝执行：默认禁止写生产演示库 data/taotian_demo.db，请使用隔离测试库副本 |
| T02 | 只读取数连接不可写 | `mode=ro probe` | ✓ 通过 | attempt to write a readonly database |
| T03 | 基线：无投放商家稀疏表返回 available:false | `read ad_daily S0012` | ✓ 通过 | 该商家在稀疏表中无记录（未开展此项业务） |
| T04 | INSERT 新增店铺券后 CLI 立即取到新券 | `insert prm_promo_config` | ✓ 通过 | 行数 4→5；新券面额=80.0 |
| T05 | Agent 券清单与组合叠加立即纳入新券 | `agent Q2 combo_calc` | ✓ 通过 | 回复包含 80 元券=True；含到手价=True |
| T06 | 租户隔离：S0002 看不到 S0001 新增券 | `read promo_config S0002` | ✓ 通过 | S0002 券表不含 TEST-P-001 |
| T07 | UPDATE 修改券面额后 CLI 立即取到新值 | `update face_value 80→120` | ✓ 通过 | face_value=120.0 |
| T08 | Agent 券组合重新按新面额算账 | `agent Q2 combo_calc` | ✓ 通过 | 回复包含 120 元券=True |
| T09 | DELETE 删除券后 CLI 立即不再返回 | `delete prm_promo_config` | ✓ 通过 | 行数恢复到 4 |
| T10 | INSERT 广告记录后稀疏表从 available:false 切为 true | `insert ad_campaign_daily` | ✓ 通过 | available=True；有效投产比=1.5 |
| T11 | Agent 从稀疏跳过切换为投放复盘 | `agent Q5 ad_plan` | ✓ 通过 | 不再跳过=True；给出投放分析=True |
| T12 | UPDATE 有效投产比后 CLI 立即取到新值 | `update roi_effective 1.5→0.8` | ✓ 通过 | roi_effective=0.8 |
| T13 | Agent 按新投产比给出止损判断 | `agent Q5 ad_plan` | ✓ 通过 | 回复包含 0.8=True |
| T14 | DELETE 广告记录后恢复稀疏 available:false | `delete ad_campaign_daily` | ✓ 通过 | 该商家在稀疏表中无记录（未开展此项业务） |
| T15 | INSERT 违规记录后 CLI 立即取到新记录 | `insert rsk_compliance S0001` | ✓ 通过 | violation_points=12 |
| T16 | Agent 准入核对回答立即识别新增风险项 | `agent Q1 shop_score/admission` | ✓ 通过 | 含风险项=True |
| T17 | UPDATE 违规积分后 CLI 立即取到新值 | `update violation_points 12→3` | ✓ 通过 | violation_points=3 |
| T18 | DELETE 违规记录后恢复稀疏状态 | `delete rsk_compliance` | ✓ 通过 | 该商家在稀疏表中无记录（未开展此项业务） |
| T19 | INSERT 新日期订单后指定日期窗口立即可见 | `insert txn_orders_daily 2026-12-26` | ✓ 通过 | 窗口内 pay_orders=5；默认窗口不含该日期 |
| T20 | UPDATE 订单量后 CLI 立即取到新值 | `update pay_orders 5→25` | ✓ 通过 | pay_orders=25；effective_amount=3475.0 |
| T21 | DELETE 新日期订单后该窗口恢复无数据 | `delete txn_orders_daily` | ✓ 通过 | 该商家在指定条件下无数据（不得补0或编造） |
| T22 | INSERT 新 SKU 后 CLI sku_list 立即取到 | `insert sku_master` | ✓ 通过 | SKU 数 4→5 |
| T23 | Agent 选品售卖数据表立即纳入新 SKU | `agent Q6 product_table` | ✓ 通过 | 回复包含 S0001-SKU99=True |
| T24 | UPDATE 标价为新 SKU 后 CLI 立即取到新值 | `update list_price 199→299` | ✓ 通过 | list_price=299.0 |
| T25 | DELETE 新 SKU 后恢复基线 SKU 数 | `delete sku_master` | ✓ 通过 | SKU 数恢复到 4 |
| T26 | INSERT 知识缺口日志后 CLI 立即取到 | `insert wiki_gap_log` | ✓ 通过 | 行数 1→2 |
| T27 | 生产库零改动、测试库回滚至基线 | `sha256 + 行数复核` | ✓ 通过 | 生产库哈希一致=True；测试库哈希一致=True |

## 4. 关键发现

1. **实时性**：新增 / 修改 / 删除提交后，下一次 `mysql_cli.py` 调用立即返回新结果，无需重启服务或重建缓存；Agent 编排器每次调用 CLI 子组件，因此也同步看到新数。
2. **稀疏表动态切换**：给无投放商家 S0012 插入一条 `ad_campaign_daily` 后，CLI 从 `available:false` 切为 `available:true`，Agent 从「没有付费投放记录、跳过投放建议」切换为「有效投产比」复盘；删除后自动回退到稀疏跳过。合规表 S0001 同理。
3. **业务渲染联动**：券表新增 80 元券后，Agent Q2 券清单与合法组合叠加立即纳入该券；把面额改成 120 元后按新面额重算；删除后恢复基线。商品主表新增 SKU 后，Q6 的「近 30 天商品售卖数据」立即出现该 SKU。
4. **边界与隔离**：新日期（2026-12-26）订单只在指定该日期的窗口可见，默认 30 天窗口不受影响；S0002 查询券表时不会看到 S0001 新增的券；写入 CLI 拒绝直接写生产演示库，只读取数连接执行写 SQL 报 `attempt to write a readonly database`。
5. **结论边界**：本测试验证的是「外部数据变更后 CLI 与 Agent 的取数实时性」，不代表 Skill 拥有线上写权限；MVP 遵循最小权限原则，Skill 侧继续保持只读。真实 MySQL 部署时，只需在 Navicat/业务库里改表，CLI 使用只读账号查询即可获得同等效果。

## 5. 复现方式

```bash
python scripts/cli_live_mutation_test.py
# 单独验证只读连接：
python scripts/db_mutation_cli.py --db data/taotian_demo_cli_test.db --action readonly-probe
# 单独验证只读取数：
python scripts/mysql_cli.py --db data/taotian_demo_cli_test.db --seller-id S0001 --metric promo_config
```
