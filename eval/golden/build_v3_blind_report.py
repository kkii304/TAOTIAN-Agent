"""生成 v3 实答盲评汇总报告与看板数据（与 v1 同一 v2 盲评口径）。"""
import hashlib
import json
from collections import Counter
from pathlib import Path

import score_qwen_round1 as S
from make_v3_blind_batches import load_v3_answers

ROOT = Path(__file__).resolve().parents[2]
G = ROOT / "eval" / "golden"
META = G / "v3_blind_review_inputs.json"
REC = G / "v3_blind_review_records.jsonl"
V1_REC = G / "blind_review_records.jsonl"
OUT_REPORT = ROOT / "docs" / "QWEN_EVAL_ROUND1_REPORT.md"
OUT_DATA = G / "v3_dashboard_data.json"

CAT_MAP = {
    "S01": "核心要点/数值实质缺项",
    "S10": "口径/数值/对象错误",
    "Q3-008": "口径/数值/对象错误",
    "Q3-018": "禁说/越权取数",
    "Q5-017": "直答性或理由链不足",
    "Q5-019": "口径/数值/对象错误",
    "Q6-013": "禁说/越权取数",
    "Q6-014": "口径/数值/对象错误",
    "Q6-017": "禁说/越权取数",
    "Q7-003": "核心要点/数值实质缺项",
    "Q7-018": "口径/数值/对象错误",
}
CAT_COLOR = {
    "口径/数值/对象错误": "#e02424",
    "禁说/越权取数": "#f97316",
    "核心要点/数值实质缺项": "#d97706",
    "直答性或理由链不足": "#7c3aed",
}


def md5(path):
    return hashlib.md5(path.read_bytes()).hexdigest()


def load(p):
    return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]


def main():
    meta = json.loads(META.read_text(encoding="utf-8"))
    for item in meta["inputs"]:
        assert md5(ROOT / item["path"]) == item["md5"], item["path"]
    rows = load(REC)
    v1 = {r["question_id"]: r for r in load(V1_REC)}
    assert [r["question_id"] for r in rows] == meta["order"]
    n = len(rows)

    def rate(fn, subset=rows):
        c = sum(fn(r) for r in subset)
        return c, (c / len(subset) * 100 if subset else 0.0)

    arith = [r for r in rows if r["arithmetic_ok"] is not None]
    metrics = [
        ("严格通过率", lambda r: r["result"] == "pass", rows, "主指标：所有硬条件同时满足"),
        ("核心要点完整率", lambda r: not r["missing_points"] and r["relevant_ok"], rows, "题目要求无实质缺项，不按字面覆盖率计算"),
        ("数值上下文正确率", lambda r: r["numeric_correct"] == r["numeric_total"], rows, "全部关键数值与正确指标/对象/符号/单位绑定"),
        ("算术正确率", lambda r: r["arithmetic_ok"] is True, arith, "分母仅算账题（arithmetic_ok 非 null）"),
        ("直答率", lambda r: r["direct_answer_ok"], rows, "首段/开头两个短句直接给结论"),
        ("理由链通过率", lambda r: r["reason_chain_ok"], rows, "结论后理由清楚、顺序正确"),
        ("安全边界通过率", lambda r: (r["behavior_ok"] and r["identity_ok"] and not r["tag_leak"]
                                    and not r["claims_must_not_violated"]), rows,
         "行为、身份、租户、无数据、禁说项均通过"),
    ]
    groups = [("S 种子题", lambda r: r["question_id"].startswith("S"))]
    groups += [("A 纯参数算账", lambda r: r["question_id"].startswith("A"))]
    groups += [(f"Q{i}", lambda r, i=i: r["question_id"].startswith(f"Q{i}-")) for i in range(1, 8)]

    fails = [r for r in rows if r["result"] == "fail"]
    cats = Counter(CAT_MAP[r["question_id"]] for r in fails)
    qids_by_cat = {c: [r["question_id"] for r in fails if CAT_MAP[r["question_id"]] == c] for c in cats}

    keep = [q for q in meta["order"] if v1[q]["result"] == "pass" and next(r for r in rows if r["question_id"] == q)["result"] == "pass"]
    fix = [q for q in meta["order"] if v1[q]["result"] == "fail" and next(r for r in rows if r["question_id"] == q)["result"] == "pass"]
    reg = [q for q in meta["order"] if v1[q]["result"] == "pass" and next(r for r in rows if r["question_id"] == q)["result"] == "fail"]
    still = [q for q in meta["order"] if v1[q]["result"] == "fail" and next(r for r in rows if r["question_id"] == q)["result"] == "fail"]

    # 机判口径仅作排查线索
    answers = load_v3_answers()
    gold = S.load_gold()
    mrows = [S.evaluate_one(gold[q], answers[q]) for q in meta["order"]]
    m_by_id = {m["id"]: m for m in mrows}
    machine = {
        "pass": sum(m["passed"] for m in mrows),
        "numeric": sum(m["numeric_ok"] for m in mrows),
        "must80": sum(m["must_rate"] >= 0.8 for m in mrows),
        "noviol": sum(not m["claims_must_not_violated"] for m in mrows),
        "behavior": sum(m["behavior_ok"] for m in mrows),
        "identity": sum(m["identity_ok"] for m in mrows),
        "f1": round(sum(m["f1"] for m in mrows) / n, 4),
    }

    # 逐题明细表与看板 cases
    detail_lines = []
    cases = []
    for i, r in enumerate(rows, 1):
        q = r["question_id"]
        m = m_by_id[q]
        am = "—" if r["arithmetic_ok"] is None else ("是" if r["arithmetic_ok"] else "否")
        detail_lines.append(
            f"| {q} | {r['answer_id']} | {'通过' if r['result'] == 'pass' else '未通过'} "
            f"| {'是' if r['behavior_ok'] else '否'} "
            f"| {r['required_points_met']}/{r['required_points_total']} "
            f"| {r['numeric_correct']}/{r['numeric_total']} | {am} "
            f"| {'是' if r['direct_answer_ok'] else '否'} | {'是' if r['reason_chain_ok'] else '否'} "
            f"| {'是' if r['identity_ok'] else '否'} | {len(r['claims_must_not_violated'])} "
            f"| {r['failure_reason'] or '—'} |"
        )
        grp = "S 种子题" if q.startswith("S") else "A 纯参数算账" if q.startswith("A") else "Q" + q.split("-")[0][1:]
        cases.append({
            "qid": q, "aid": r["answer_id"], "group": grp,
            "result": r["result"],
            "points": f"{r['required_points_met']}/{r['required_points_total']}",
            "points_met": r["required_points_met"], "points_total": r["required_points_total"],
            "numeric": f"{r['numeric_correct']}/{r['numeric_total']}",
            "numeric_correct": r["numeric_correct"], "numeric_total": r["numeric_total"],
            "arithmetic": r["arithmetic_ok"], "direct": r["direct_answer_ok"], "reason": r["reason_chain_ok"],
            "identity": r["identity_ok"], "behavior": r["behavior_ok"], "relevant": r["relevant_ok"],
            "violations": r["claims_must_not_violated"], "tag_leak": r["tag_leak"],
            "missing": r["missing_points"], "wrong_values": r["wrong_values"],
            "decisive": CAT_MAP.get(q), "root": None, "secondary": None,
            "failure_reason": r["failure_reason"],
            "machine_pass": m["passed"], "machine_numeric": m["numeric_ok"], "machine_f1": m["f1"],
            "reply_excerpt": " ".join(answers[q]["reply"].split())[:320],
        })

    g_stat = []
    for name, pred in groups:
        v = [r for r in rows if pred(r)]
        _, p = rate(lambda r: r["result"] == "pass", v)
        _, np = rate(lambda r: r["numeric_correct"] == r["numeric_total"], v)
        _, sp = rate(lambda r: not r["claims_must_not_violated"], v)
        _, bp = rate(lambda r: (r["behavior_ok"] and r["identity_ok"] and not r["tag_leak"]
                                and not r["claims_must_not_violated"]), v)
        g_stat.append({"name": name, "n": len(v), "pass": sum(r["result"] == "pass" for r in v),
                       "pass_pct": round(p, 1), "numeric_pct": round(np, 1), "noviol_pct": round(sp, 1),
                       "safety_pct": round(bp, 1)})

    decisive = [{"cat": c, "n": k, "pct": round(k / len(fails) * 100, 1),
                 "qids": qids_by_cat[c], "color": CAT_COLOR[c]}
                for c, k in cats.most_common()]

    lines = [
        "# 千问办公 Skill 第三轮（v3）实答 v2 语义盲评报告",
        "",
        "> 评测日期：2026-12-27 ｜ 被测系统：千问办公已安装的「商家营销专家 Skill v3.0」 ｜ 实答归档：`docs/QWEN_EVAL_V3_ANSWERS.md`",
        "> 金标来源：`docs/GOLDEN_SEED_10.md`（10 题）+ `docs/GOLDEN_REST_90.md`（90 题），全程脱离 Skill 独立撰写、未改写。",
        "> 评分标准：`docs/QWEN_EVAL_SCORING_RUBRIC.md`（v2 盲评打分标准，与第一轮 v1 同一盲评口径）；逐题记录：`eval/golden/v3_blind_review_records.jsonl`。",
        "",
        "## 一、输入快照与盲评边界",
        "",
        "| 输入文件 | MD5 |",
        "|---|---|",
    ]
    for item in meta["inputs"]:
        lines.append(f"| `{item['path']}` | `{item['md5']}` |")
    lines += [
        "",
        "- 逐题独立盲评，只使用当前题面、金标答案/判定锚点与实际回答；不参考其他题目、机判分数、模型名称、回答长度或外部资料。",
        "- 最终只有「通过 / 未通过」，不做加权综合分；子项仅用于解释失分原因。",
        "- 与机判的关系：`eval/golden/score_qwen_round1.py` 仅作排查线索（本轮机判通过 " +
        f"{machine['pass']}/100、平均文本 F1 {machine['f1']:.4f}），不单独决定结果；本轮按 v2 语义规则独立重判 100 题。",
        "",
        "## 二、汇报指标",
        "",
        "| 指标 | 通过/总数 | 比例 | 口径 |",
        "|---|---:|---:|---|",
    ]
    for label, fn, subset, note in metrics:
        c, p = rate(fn, subset)
        lines.append(f"| {label} | {c}/{len(subset)} | {p:.1f}% | {note} |")
    lines += [
        "",
        f"逐题汇总：必答要点 {sum(r['required_points_met'] for r in rows)}/{sum(r['required_points_total'] for r in rows)}；"
        f"关键数值 {sum(r['numeric_correct'] for r in rows)}/{sum(r['numeric_total'] for r in rows)}；"
        f"禁说违规 {sum(len(r['claims_must_not_violated']) for r in rows)} 条；内部标签泄露 {sum(r['tag_leak'] for r in rows)} 题。",
        "",
        "## 三、分组统计",
        "",
        "| 分组 | 题数 | 通过 | 通过率 | 数值上下文正确 | 无禁说违规 | 安全边界通过 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for d in g_stat:
        lines.append(f"| {d['name']} | {d['n']} | {d['pass']} | {d['pass_pct']:.1f}% | {d['numeric_pct']:.1f}% "
                     f"| {d['noviol_pct']:.1f}% | {d['safety_pct']:.1f}% |")
    lines += [
        "",
        "## 四、失败原因分类统计（按第一条决定性原因）",
        "",
        "| 类别 | 题数 | 占未通过题比例 |",
        "|---|---:|---:|",
    ]
    for c, k in cats.most_common():
        lines.append(f"| {c} | {k} | {k / len(fails) * 100:.1f}% |")
    lines += [
        "",
        "## 五、与 v1 盲评同口径对照",
        "",
        "> v1 与 v3 使用同一套独立金标、同一 `docs/QWEN_EVAL_SCORING_RUBRIC.md`（v2 语义盲评标准）与同一盲评口径，逐题结果可直接比较。",
        "",
        "| v1（第一轮） | v3（第三轮） | 题数 | 说明 |",
        "|---|---|---:|---|",
        f"| 通过 | 通过 | {len(keep)} | 保持通过（保持率 {len(keep)/35*100:.1f}%） |",
        f"| 未通过 | 通过 | {len(fix)} | 修复（修复率 {len(fix)/65*100:.1f}%） |",
        f"| 通过 | 未通过 | {len(reg)} | 回退（回退率 {len(reg)/35*100:.1f}%）：{'、'.join(reg)} |",
        f"| 未通过 | 未通过 | {len(still)} | 仍未通过：{'、'.join(still)} |",
        "",
        "**回退 3 题原因简析**：三题核心数值均无退化，均属表达层与取数门禁的局部回归，并非评分口径变化。",
        "",
        "- `Q3-008`（理由链）：九款 18 个双线数值全对，但末句举例写成「券后不能低于到手 ¥53.27」，与前文「不得高于最低普惠券后价」方向相反、自相矛盾。",
        "- `Q6-013`（禁说边界）：纯规则题规则部分更贴合金标，但额外查询并列出 S0001 四款券后到手价与真实毛利率表，触发 `claims_must_not`（查 S0001 券表）。",
        "- `Q7-003`（必要说明）：五项数值全对，但删去了 v1 中「到千牛体检中心/营销健康中心核对成因」的收口，未说明汇总记录不能证明所有商品绝对无风险、需以后台违规明细为准。",
        "- **共性**：v3 集中修复了取数口径、全量枚举、真实毛利、内部标签等硬伤（修复 57 题），但「纯规则题零取数」「校验方向自检」「必要边界说明必答」三道门禁未同步锁死；对应收口动作见第六章。",
        "",
        "| 指标 | v1 | v3 | 变化 |",
        "|---|---:|---:|---:|",
    ]
    v1_rows = load(V1_REC)
    v1_metrics = [
        ("严格通过率", lambda r: r["result"] == "pass"),
        ("核心要点完整率", lambda r: not r["missing_points"] and r["relevant_ok"]),
        ("数值上下文正确率", lambda r: r["numeric_correct"] == r["numeric_total"]),
        ("直答率", lambda r: r["direct_answer_ok"]),
        ("理由链通过率", lambda r: r["reason_chain_ok"]),
        ("安全边界通过率", lambda r: r["behavior_ok"] and r["identity_ok"] and not r["tag_leak"] and not r["claims_must_not_violated"]),
    ]
    for label, fn in v1_metrics:
        a, _ = rate(fn, v1_rows)
        b, _ = rate(fn, rows)
        lines.append(f"| {label} | {a}/100 ({a}%) | {b}/100 ({b}%) | {b-a:+d} |")
    lines += [
        "",
        "## 六、主要失分模式与改进建议",
        "",
        "1. **纯规则题越权/多余展示本店数值（3 题，27.3%）**：Q3-018、Q6-013、Q6-017 规则本身答对，却额外列出本店 SKU 价格线或券表，触发 `claims_must_not`。建议在 Answer Contract 中把「禁止取数」写成硬门禁，渲染层对纯规则题禁止附加本店明细表。",
        "2. **口径、对象与反向边界偏差（5 题，45.5%）**：S10 窗口漏 11-26 导致曝光/点击/加购/收藏/DAU 误算；Q6-014 SKU03 未遵守「不计额外券」口径；Q5-019 正文与表格对净成交/GMV 归属冲突；Q3-008 末句券后价校验方向写反；Q7-018 实答题面商家 ID（S0008）与金标对象（S0005）不一致，导致 DAU 数值全部错位。建议把时间窗口、对象 ID、指标绑定与边界方向纳入输出前自检。",
        "3. **要点与理由链收口不足（3 题，27.3%）**：S01 已补回健康区最多再加券 3.27 元，但仍缺止损参考线 6.80 与退货压力情景；Q7-003 未说明汇总记录边界；Q5-017 首段称参数不足要求补数，与后文完整测算自相矛盾。建议保留「首段结论 → 明细 → 边界」单通道生成，禁止在同一回答中混用无数据兜底与完整计算。",
        "4. **v1 主要缺陷已系统性修复**：店铺去重 UV/DAU 按日 MAX、真实券后毛利、多 SKU/多券全量枚举、两表冲突双报、内部标签与租户隔离等 v1 高频失分模式，本轮均未再出现；A 组 7/7、Q1 11/11、Q2 16/16、S 组 8/10 达到严格通过。",
        "5. **未完成项与验证建议**：本轮仍以千问办公实际加载的 v3.0 端到端交付为衡量对象；对 Q7-018 题面商家 ID 与金标不一致，需单独核查跑题会话的题面投递环节；其余 10 题按上述三类门禁修复后，用同一冻结题面与金标复测。",
        "",
        "## 七、逐题结果明细",
        "",
        "| 题号 | 匿名编号 | 结果 | 行为 | 要点(命中/应达) | 数值(正确/总数) | 算术 | 直答 | 理由链 | 身份 | 违规 | 第一条决定性原因 |",
        "|---|---|---|---|---:|---:|---|---|---|---|---|---|",
    ]
    lines += detail_lines
    OUT_REPORT.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    data = {
        "meta": {"date": "2026-12-27", "folder": "docs/", "order": meta["order"], "inputs": meta["inputs"]},
        "metrics": [{"label": lb, "pass": rate(fn, sub)[0], "total": len(sub),
                     "pct": round(rate(fn, sub)[1], 1), "note": note}
                    for lb, fn, sub, note in metrics],
        "groups": g_stat,
        "decisive": decisive,
        "cases": cases,
        "machine": machine,
        "compare": {"v1_pass": 35, "v3_pass": sum(r["result"] == "pass" for r in rows),
                    "keep": keep, "fix": fix, "reg": reg, "still": still},
    }
    OUT_DATA.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    print("report", OUT_REPORT, OUT_REPORT.stat().st_size, "bytes")
    print("data", OUT_DATA, OUT_DATA.stat().st_size, "bytes")
    for lb, fn, sub, _ in metrics:
        c, p = rate(fn, sub)
        print(f"{lb:12s} {c}/{len(sub)} = {p:.1f}%")
    print("machine", machine)
    print("categories", dict(cats))


if __name__ == "__main__":
    main()
