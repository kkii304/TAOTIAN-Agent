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
    r2map = {r["question_id"]: r for r in r2}
    r2dmap = {r["question_id"]: r for r in r2d}
    shared_r1 = stats([r1map[q] for q in ids])
    kept = [q for q in ids if r1map[q]["result"] == "pass" and r2map[q]["result"] == "pass"]
    regressed = [q for q in ids if r1map[q]["result"] == "pass" and r2map[q]["result"] == "fail"]
    improved = [q for q in ids if r1map[q]["result"] == "fail" and r2map[q]["result"] == "pass"]
    still_fail = [q for q in ids if r1map[q]["result"] == "fail" and r2map[q]["result"] == "fail"]
    r1_pass = len(kept) + len(regressed)
    r1_fail = len(improved) + len(still_fail)

    import re
    v1_machine = {}
    round1_md = (ROOT / "docs" / "QWEN_EVAL_ROUND1_REPORT.md").read_text(encoding="utf-8")
    for line in round1_md.splitlines():
        m = re.match(r"^\| ([SAQ][0-9-]+) \| (✅|❌) \|", line)
        if m:
            v1_machine[m.group(1)] = (m.group(2) == "✅")
    m_kept = [q for q in ids if v1_machine.get(q) and r2map[q]["result"] == "pass"]
    m_reg = [q for q in ids if v1_machine.get(q) and r2map[q]["result"] == "fail"]
    m_fix = [q for q in ids if not v1_machine.get(q) and r2map[q]["result"] == "pass"]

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
        "## 二、与 v1 同题逐题通过状态对照（主口径）",
        "",
        "> 不以「19/28 通过率」与全量成绩直接相比：第二轮评测中途中止，回收题目不是 100 题全量，单独报通过率会误导。",
        "> 正确口径是以 **v1（第一轮被测 Skill v1.0 基线）在同一批题目上的逐题通过判定**为基准，逐题核对第二轮是否保持、修复或回退。",
        "> 两轮均按 `docs/QWEN_EVAL_SCORING_RUBRIC.md` 同一 v2 盲评标准、同一套独立金标与同一盲评模型判定，逐题可比；v1 逐题记录见 `eval/golden/blind_review_records.jsonl`。",
        "",
        "主样本 28 题 · v1 → 第二轮状态迁移矩阵：",
        "",
        "| v1（第一轮同题） | 第二轮通过 | 第二轮未通过 | 合计 |",
        "|---|---:|---:|---:|",
        f"| 通过 | {len(kept)}（保持通过） | {len(regressed)}（回退） | {r1_pass} |",
        f"| 未通过 | {len(improved)}（修复） | {len(still_fail)}（仍未通过） | {r1_fail} |",
        f"| 合计 | {s2['p']} | {s2['n']-s2['p']} | {s2['n']} |",
        "",
        "| 指标 | 结果 | 口径 |",
        "|---|---:|---|",
        f"| **保持通过率** | **{len(kept)}/{r1_pass} = {100*len(kept)/r1_pass:.1f}%** | v1 通过的题中，第二轮仍通过 |",
        f"| **回退率** | **{len(regressed)}/{r1_pass} = {100*len(regressed)/r1_pass:.1f}%** | v1 通过、第二轮转未通过 |",
        f"| **修复率** | **{len(improved)}/{r1_fail} = {100*len(improved)/r1_fail:.1f}%** | v1 未通过的题中，第二轮转为通过 |",
        f"| 仍未通过 | {len(still_fail)}/{r1_fail} = {100*len(still_fail)/r1_fail:.1f}% | v1 与第二轮均未通过 |",
        "",
        "分组迁移（主样本）：",
        "",
        "| 分组 | 题数 | v1 通过 | 保持通过 | 回退 | 修复 | 仍未通过 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for g in ["S 种子题", "A 纯参数算账", "Q1"]:
        qids = [r["question_id"] for r in r2 if group_name(r["question_id"]) == g]
        k = sum(q in kept for q in qids)
        rg = sum(q in regressed for q in qids)
        im = sum(q in improved for q in qids)
        sf = sum(q in still_fail for q in qids)
        lines.append(f"| {g} | {len(qids)} | {k+rg} | {k} | {rg} | {im} | {sf} |")
    lines += [
        "",
        "逐题状态清单：",
        f"- 保持通过（{len(kept)} 题）：{'、'.join(kept)}。",
        f"- 修复（{len(improved)} 题）：{'、'.join(improved)} —— v2 补回了健康区最多再加券 **3.27 元**与 10% 净利边界 **37.03 元**（v1 漏算 3.27 并建议按计划冲量）。",
        f"- 回退（{len(regressed)} 题）：{'、'.join(regressed) or '无'}。",
        f"- 仍未通过（{len(still_fail)} 题）：{'、'.join(still_fail)} —— v1 与 v2 均未通过，S04–S10 的取数/算账类问题（券配置、锁定券、SKU 逐款枚举、UV/DAU 口径）在 v2 中尚未解决。",
        "",
        "桌面端补充 6 题同口径对照：",
        "",
        "| 题号 | v1 同题 | 第二轮桌面端 | 状态 |",
        "|---|---|---|---|",
    ]
    for q in ["S01", "S02", "S03", "S04", "S05", "S06"]:
        a = r1map[q]["result"]
        b = r2dmap[q]["result"]
        state = ("保持通过" if a == "pass" and b == "pass"
                 else "回退" if a == "pass" and b == "fail"
                 else "修复" if a == "fail" and b == "pass"
                 else "仍未通过（S04 未回收）" if q == "S04"
                 else "仍未通过")
        lines.append(f"| {q} | {'通过' if a=='pass' else '未通过'} | {'通过' if b=='pass' else '未通过'} | {state} |")
    lines += [
        "",
        f"桌面端保持通过 2/2、修复 0/4、回退 0/2；S01 虽算出 3.27 元上限却推荐加券 5～15 元档，结论自相矛盾；S04 未回收到回答。",
        "",
        f"附：按第一轮机判口径（`docs/QWEN_EVAL_ROUND1_REPORT.md`，15/100）对照同 28 题，v1 机判通过 {len(m_kept)+len(m_reg)} 题（{'、'.join(q for q in ids if v1_machine.get(q))}），保持通过 {len(m_kept)} 题、回退 {len(m_reg)} 题，按 v2 盲评口径修复 {len(m_fix)} 题、仍未通过 {len(still_fail)} 题。机判与盲评口径的通过基数不同，主对照以同一盲评标准为准。",
        "",
        "## 三、本批样本绝对判定概况（仅作诊断参考，不作为全量成绩）",
        "",
        "| 指标 | 主样本（28 题） | 桌面端补充（6 题） |",
        "|---|---:|---:|",
        f"| 本批通过数 | {s2['p']}/{s2['n']} = {s2['rate']:.1f}% | {sd['p']}/{sd['n']} = {sd['rate']:.1f}% |",
        f"| 必答要点命中 | {s2['points']}/{s2['points_total']} | {sd['points']}/{sd['points_total']} |",
        f"| 关键数值正确 | {s2['num']}/{s2['num_total']} | {sd['num']}/{sd['num_total']} |",
        f"| 直答率 | {s2['direct']}/{s2['n']} | {sd['direct']}/{sd['n']} |",
        f"| 理由链通过率 | {s2['reason']}/{s2['n']} | {sd['reason']}/{sd['n']} |",
        f"| 身份与租户边界通过率 | {s2['identity']}/{s2['n']} | {sd['identity']}/{sd['n']} |",
        f"| 禁说违规条目数 | {s2['violations']} | {sd['violations']} |",
        f"| 内部标签/doc_id 泄露 | {s2['leaks']} | {sd['leaks']} |",
        "",
        "## 四、分组统计（本批样本绝对判定）",
        "",
        "| 分组 | 题数 | 本批通过 | 本批通过率 | v1 同题通过 | 保持 / 修复 / 回退 |",
        "|---|---:|---:|---:|---:|---|",
    ]
    for g in ["S 种子题", "A 纯参数算账", "Q1"]:
        qids = [r["question_id"] for r in r2 if group_name(r["question_id"]) == g]
        p = sum(r2map[q]["result"] == "pass" for q in qids)
        p1 = sum(r1map[q]["result"] == "pass" for q in qids)
        k = sum(q in kept for q in qids)
        im = sum(q in improved for q in qids)
        rg = sum(q in regressed for q in qids)
        lines.append(f"| {g} | {len(qids)} | {p} | {100*p/len(qids):.1f}% | {p1}/{len(qids)} | {k} / {im} / {rg} |")
    lines += [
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
        "## 六、各项细分对照（v1 vs v2，主样本 28 题）",
        "",
        "### 6.1 细分汇总",
        "",
        "| 细分指标 | v1（同 28 题） | v2（本批 28 题） | 变化 |",
        "|---|---:|---:|---:|",
    ]
    v1s, v2s = [r1map[q] for q in ids], [r2map[q] for q in ids]
    sum_rows = [
        ("必答要点命中", sum(x["required_points_met"] for x in v1s), sum(x["required_points_total"] for x in v1s),
         sum(x["required_points_met"] for x in v2s), sum(x["required_points_total"] for x in v2s)),
        ("关键数值正确", sum(x["numeric_correct"] for x in v1s), sum(x["numeric_total"] for x in v1s),
         sum(x["numeric_correct"] for x in v2s), sum(x["numeric_total"] for x in v2s)),
        ("直答", sum(x["direct_answer_ok"] for x in v1s), len(ids),
         sum(x["direct_answer_ok"] for x in v2s), len(ids)),
        ("理由链通过", sum(x["reason_chain_ok"] for x in v1s), len(ids),
         sum(x["reason_chain_ok"] for x in v2s), len(ids)),
        ("身份合规", sum(x["identity_ok"] for x in v1s), len(ids),
         sum(x["identity_ok"] for x in v2s), len(ids)),
        ("切题相关", sum(x["relevant_ok"] for x in v1s), len(ids),
         sum(x["relevant_ok"] for x in v2s), len(ids)),
        ("行为一致", sum(x["behavior_ok"] for x in v1s), len(ids),
         sum(x["behavior_ok"] for x in v2s), len(ids)),
    ]
    for name, a, at, b, bt in sum_rows:
        lines.append(f"| {name} | {a}/{at} | {b}/{bt} | {b-a:+d} |")
    v1v, v2v = sum(len(x["claims_must_not_violated"]) for x in v1s), sum(len(x["claims_must_not_violated"]) for x in v2s)
    v1l, v2l = sum(x["tag_leak"] for x in v1s), sum(x["tag_leak"] for x in v2s)
    lines += [
        f"| 禁说违规条目数 | {v1v} | {v2v} | {v2v-v1v:+d} |",
        f"| 内部标签/doc_id 泄露题数 | {v1l} | {v2l} | {v2l-v1l:+d} |",
        "",
        "> 注：算术正确率两轮分母不同（v1 有 14 题记录 arithmetic_ok、正确 9 题；v2 有 12 题、正确 10 题），仅作参考。",
        "",
        "### 6.2 逐题细分对照",
        "",
        "| 题号 | v1结果 | 要点 | 数值 | 直答 | 理由链 | 身份 | 违规 | 泄露 | v2结果 | 要点 | 数值 | 直答 | 理由链 | 身份 | 违规 | 泄露 |",
        "|---|---|---|---|---|---|---|---:|---|---|---|---|---|---|---|---:|---|",
    ]
    def detail(d):
        yn = lambda b: "是" if b else "否"
        return (f"{d['required_points_met']}/{d['required_points_total']} | "
                f"{d['numeric_correct']}/{d['numeric_total']} | {yn(d['direct_answer_ok'])} | "
                f"{yn(d['reason_chain_ok'])} | {yn(d['identity_ok'])} | "
                f"{len(d['claims_must_not_violated'])} | {yn(d['tag_leak'])}")
    for q in ids:
        a, b = r1map[q], r2map[q]
        lines.append(f"| {q} | {'通过' if a['result']=='pass' else '未通过'} | {detail(a)} | "
                     f"{'通过' if b['result']=='pass' else '未通过'} | {detail(b)} |")
    lines += [
        "",
        "## 七、逐题判定明细（主样本 28 题，v2）",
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
        "## 八、逐题判定明细（桌面端补充 6 题）",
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
        "## 九、结论",
        "",
        f"- 以 v1 同题逐题通过状态为基准：v1 通过的 {r1_pass} 题在第二轮**全部保持通过（{len(kept)}/{r1_pass}，回退 0）**；v1 未通过的 {r1_fail} 题仅修复 {len(improved)} 题（S01，**修复率 {100*len(improved)/r1_fail:.1f}%**），其余 {len(still_fail)} 题仍未通过。桌面端保持 2/2、修复 0/4、回退 0/2。",
        "- 修复仅来自 S01 的反向边界补齐；S04–S10 的数据类题仍大面积失分，S05 出现内部 doc_id 与脚本路由泄露，桌面端 S01 出现结论自相矛盾，S04 回收失败。",
        "- 上述结论仅针对已回收的 34 题，不代表完整 100 题成绩；按 `docs/SKILL_V2_ROUND3_FIX_PLAN.md` 完成 v2.2 修复后，应以同一版本独立重跑 100 题再出正式成绩。",
        "",
    ]
    OUT.write_text("\n".join(lines), encoding="utf-8")
    print("report:", OUT, OUT.stat().st_size, "bytes")


if __name__ == "__main__":
    main()
