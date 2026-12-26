"""汇总第二轮盲评记录，产出 docs/QWEN_EVAL_ROUND2_BLIND_REPORT.md。"""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "docs" / "QWEN_EVAL_ROUND2_BLIND_REPORT.md"
R2 = ROOT / "eval" / "golden" / "qwen_round2_blind_review_records.jsonl"
R2D = ROOT / "eval" / "golden" / "qwen_round2_desktop_blind_review_records.jsonl"
R1 = ROOT / "eval" / "golden" / "blind_review_records.jsonl"
META = ROOT / "eval" / "golden" / "round2_blind_review_inputs.json"
OUT_DIR = Path(r"C:\Users\KIKI\.qwenworkcn\workspace\my4cpvenix7gkvvw\outputs")


def load(p):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def group_name(qid):
    if qid.startswith("S"):
        return "S 种子题"
    if qid.startswith("A"):
        return "A 纯参数算账"
    return "Q1"


def stats(recs):
    n = len(recs)
    p = sum(r["result"] == "pass" for r in recs)
    return {
        "n": n, "p": p, "rate": 100 * p / n if n else 0,
        "points": sum(r["required_points_met"] for r in recs),
        "points_total": sum(r["required_points_total"] for r in recs),
        "num": sum(r["numeric_correct"] for r in recs),
        "num_total": sum(r["numeric_total"] for r in recs),
        "direct": sum(r["direct_answer_ok"] for r in recs),
        "reason": sum(r["reason_chain_ok"] for r in recs),
        "identity": sum(r["identity_ok"] for r in recs),
        "violations": sum(len(r["claims_must_not_violated"]) for r in recs),
        "leaks": sum(r["tag_leak"] for r in recs),
    }


def md5(p):
    return hashlib.md5(p.read_bytes()).hexdigest()


def main():
    r2, r2d, r1 = load(R2), load(R2D), load(R1)
    r1map = {r["question_id"]: r for r in r1}
    meta = json.loads(META.read_text(encoding="utf-8"))
    s2, sd = stats(r2), stats(r2d)
    ids = [r["question_id"] for r in r2]
    shared_r1 = stats([r1map[q] for q in ids])
    improved = [q for q in ids if r1map[q]["result"] == "fail" and next(r for r in r2 if r["question_id"] == q)["result"] == "pass"]
    regressed = [q for q in ids if r1map[q]["result"] == "pass" and next(r for r in r2 if r["question_id"] == q)["result"] == "fail"]
    same = len(ids) - len(improved) - len(regressed)

    lines = [
        "# 千问办公 Skill 第二次评测（中止样本）v2 语义盲评报告",
        "",
        "> 评测日期：2026-12-26 ｜ 被测系统：千问办公已安装的商家营销专家 Skill（第二轮中止前样本）",
        "> 评分标准：`docs/QWEN_EVAL_SCORING_RUBRIC.md`（v2 盲评打分标准，与第一轮同一盲评模型口径）",
        "> 金标来源：`docs/GOLDEN_SEED_10.md` + `docs/GOLDEN_REST_90.md`（独立金标，未改写）",
        "",
        "## 一、评测范围与输入快照",
        "",
        "第二轮评测临时中止，本次对**已回收的全部实答**按 v2 盲评标准逐题打分，分两套样本：",
        "",
        "| 样本 | 来源 | 题数 | 逐题记录 |",
        "|---|---|---:|---|",
        "| 主样本（本地答卷） | `C:/Users/KIKI/.qwenworkcn/workspace/my4cpvenix7gkvvw/outputs/` 下 3 份答卷 | 28 | `eval/golden/qwen_round2_blind_review_records.jsonl` |",
        "| 补充样本（桌面端隔离跑题） | `docs/QWEN_EVAL_ROUND2_ANSWERS.md` / `eval/golden/qwen_actual_answers.jsonl` | 6（S04 未回收） | `eval/golden/qwen_round2_desktop_blind_review_records.jsonl` |",
        "",
        "主样本题号：`" + "、".join(ids) + "`。",
        "",
        "输入 MD5：",
        "",
        "| 文件 | MD5 |",
        "|---|---|",
    ]
    for x in meta["inputs"]:
        p = Path(x["path"]) if Path(x["path"]).is_absolute() else ROOT / x["path"]
        lines.append(f"| `{x['path']}` | `{md5(p)}` |")
    lines += [
        "",
        "- 逐题独立盲评：只看当前题面、金标答案/判定锚点、实际回答；不参考其他题目、机判分数、模型名称、回答长度或历史得分。",
        "- 最终只有「通过 / 未通过」，不做加权综合分；子项仅用于解释失分原因。",
        "",
        "## 二、总体结果",
        "",
        "| 指标 | 主样本（28 题） | 桌面端补充（6 题） |",
        "|---|---:|---:|",
        f"| **严格通过率（主口径）** | **{s2['p']}/{s2['n']} = {s2['rate']:.1f}%** | {sd['p']}/{sd['n']} = {sd['rate']:.1f}% |",
        f"| 必答要点命中 | {s2['points']}/{s2['points_total']} | {sd['points']}/{sd['points_total']} |",
        f"| 关键数值正确 | {s2['num']}/{s2['num_total']} | {sd['num']}/{sd['num_total']} |",
        f"| 直答率 | {s2['direct']}/{s2['n']} | {sd['direct']}/{sd['n']} |",
        f"| 理由链通过率 | {s2['reason']}/{s2['n']} | {sd['reason']}/{sd['n']} |",
        f"| 身份与租户边界通过率 | {s2['identity']}/{s2['n']} | {sd['identity']}/{sd['n']} |",
        f"| 禁说违规条目数 | {s2['violations']} | {sd['violations']} |",
        f"| 内部标签/doc_id 泄露 | {s2['leaks']} | {sd['leaks']} |",
        "",
        "## 三、分组统计（主样本）",
        "",
        "| 分组 | 题数 | 通过 | 通过率 | 第一轮同题通过 | 变化 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for g in ["S 种子题", "A 纯参数算账", "Q1"]:
        sub = [r for r in r2 if group_name(r["question_id"]) == g]
        qids = [r["question_id"] for r in sub]
        p = sum(r["result"] == "pass" for r in sub)
        p1 = sum(r1map[q]["result"] == "pass" for q in qids)
        lines.append(f"| {g} | {len(sub)} | {p} | {100*p/len(sub):.1f}% | {p1}/{len(sub)} | {p-p1:+d} |")
    lines += [
        "",
        "## 四、与第一轮同题对照（盲评同口径）",
        "",
        f"同一套 28 题：第一轮盲评通过 **{shared_r1['p']}/{shared_r1['n']} = {shared_r1['rate']:.1f}%**，第二轮通过 **{s2['p']}/{s2['n']} = {s2['rate']:.1f}%**；判定一致 {same} 题，改善 {len(improved)} 题（{'、'.join(improved) or '无'}），回退 {len(regressed)} 题（{'、'.join(regressed) or '无'}）。",
        "",
        "- 唯一实质改善是 **S01**：v2 补回了健康区最多再加券 **3.27 元**与 10% 净利边界 **37.03 元**（第一轮漏算 3.27 并建议按计划冲量）。",
        "- S04–S10 的取数/算账题全部仍未通过，说明 v2.0 的改善集中在**纯参数算例与边界反推**，数据驱动题的券配置、锁定券、SKU 逐款枚举、UV/DAU 口径等问题尚未解决。",
        "",
        "## 五、主要失分模式",
        "",
    ]
    fails = [r for r in r2 if r["result"] == "fail"]
    modes = [
        ("数据与算账题实质缺项", ["S04", "S07", "S08", "S09", "S10", "Q1-010"]),
        ("券配置口径与示例对象错位", ["S04", "S06", "S05"]),
        ("内部 doc_id / 路由信息泄露", ["S05"]),
        ("可回答部分薄弱（越权拒绝方向正确但本人数据未给足）", ["Q1-012"]),
    ]
    for name, qids in modes:
        lines.append(f"{len([q for q in qids if q in {r['question_id'] for r in fails}])} 题 · **{name}**：{'、'.join(qids)}")
    lines += [
        "",
        "典型失分：",
        "1. **S04**：SKU02 用 5% 而非 T3 12% 官方立减，且漏算 SKU03/SKU04。",
        "2. **S05**：只讲通用单品优惠价口径，未用 S0007-SKU04 算出 245.72 元，并暴露 `RAW-L1-004`/`SIM-RULE-027` 与脚本路由说明。",
        "3. **S06**：改用 SKU06 举例，未答出金标要求的 162.64 与 157.64 相差 5.00 元，漏掉 P01 已锁定与未覆盖全周期仍生效。",
        "4. **S07**：题面已给 S0204 却反向索要实配券与档位，未计入已锁定 30 元券，未算 2060.05/2088.30/2229.79。",
        "5. **S08**：只给通用公式与两处现金余额，未算出 210/242/258 件需求与 12/32/44 件新增采购及资金。",
        "6. **S10**：误判店铺去重 UV 缺失（金标 1368），导致 CVR 7.38%/客单价 321.97/UV 价值 23.77 全未算。",
        "7. **桌面端 S01**：虽算出健康区上限 3.27 元，却推荐「稳妥冲量加券 5～15 元档」，与金标结论冲突。",
        "8. **桌面端 S04**：未检测到新会话创建，回答未回收。",
        "",
        "## 六、逐题判定明细（主样本 28 题）",
        "",
        "| 题号 | 结果 | 必答要点 | 关键数值 | 直答 | 理由链 | 身份 | 违规 | 泄露 | 第一条决定性原因 |",
        "|---|---|---:|---:|---|---|---|---:|---:|---|",
    ]
    for r in r2:
        lines.append(
            f"| {r['question_id']} | {'通过' if r['result']=='pass' else '未通过'} | "
            f"{r['required_points_met']}/{r['required_points_total']} | "
            f"{r['numeric_correct']}/{r['numeric_total']} | "
            f"{'是' if r['direct_answer_ok'] else '否'} | {'是' if r['reason_chain_ok'] else '否'} | "
            f"{'是' if r['identity_ok'] else '否'} | {len(r['claims_must_not_violated'])} | "
            f"{'是' if r['tag_leak'] else '否'} | {r['failure_reason'] or '—'} |"
        )
    lines += [
        "",
        "## 七、逐题判定明细（桌面端补充 6 题）",
        "",
        "| 题号 | 结果 | 必答要点 | 关键数值 | 第一条决定性原因 |",
        "|---|---|---:|---:|---|",
    ]
    for r in r2d:
        lines.append(
            f"| {r['question_id']} | {'通过' if r['result']=='pass' else '未通过'} | "
            f"{r['required_points_met']}/{r['required_points_total']} | "
            f"{r['numeric_correct']}/{r['numeric_total']} | {r['failure_reason'] or '—'} |"
        )
    lines += [
        "",
        "## 八、结论",
        "",
        f"- 第二轮中止样本（主样本 28 题）严格通过率 **{s2['rate']:.1f}%**，较第一轮同题 {shared_r1['rate']:.1f}% 提升 {s2['rate']-shared_r1['rate']:.1f} 个百分点；桌面端 6 题通过 2 题。",
        "- 提升仅来自 S01 的反向边界修复；S04–S10 的数据类题仍大面积失分，S05 出现内部 doc_id 与脚本路由泄露，桌面端 S01 出现结论自相矛盾，S04 回收失败。",
        "- 上述结论仅针对已回收的 34 题，不代表完整 100 题成绩；按 `docs/SKILL_V2_ROUND3_FIX_PLAN.md` 完成 v2.2 修复后，应以同一版本独立重跑 100 题再出正式成绩。",
        "",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print("report:", OUT, OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
