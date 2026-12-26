"""合并 10 批 v2 盲评记录，校验字段一致性并生成汇总报告。"""
import hashlib
import json
from collections import Counter, defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BDIR = ROOT / "eval" / "golden" / "blind_batches"
META = ROOT / "eval" / "golden" / "blind_review_inputs.json"
OUT_JSONL = ROOT / "eval" / "golden" / "blind_review_records.jsonl"
OUT_REPORT = ROOT / "docs" / "QWEN_EVAL_BLIND_REPORT.md"

FIELDS = ["question_id", "answer_id", "result", "relevant_ok", "behavior_ok",
          "required_points_total", "required_points_met", "explanatory_points_omitted",
          "missing_points", "numeric_total", "numeric_correct", "wrong_values",
          "arithmetic_ok", "claims_must_not_violated", "direct_answer_ok",
          "reason_chain_ok", "identity_ok", "tag_leak", "failure_reason"]


def md5(path):
    return hashlib.md5(path.read_bytes()).hexdigest()


def main():
    meta = json.loads(META.read_text(encoding="utf-8"))
    rows = []
    for f in sorted(BDIR.glob("records_*.jsonl")):
        for line in f.read_text(encoding="utf-8").splitlines():
            if line.strip():
                rows.append(json.loads(line))
    order = {qid: i for i, qid in enumerate(meta["order"])}
    rows.sort(key=lambda r: order[r["question_id"]])
    assert len(rows) == 100, len(rows)
    assert [r["question_id"] for r in rows] == meta["order"], "题号集合或顺序与盲评材料不一致"

    for r in rows:
        assert set(r) == set(FIELDS), (r["question_id"], set(r) ^ set(FIELDS))
        if r["result"] == "pass":
            assert (not r["missing_points"] and not r["wrong_values"]
                    and not r["claims_must_not_violated"]
                    and r["direct_answer_ok"] and r["reason_chain_ok"]
                    and r["identity_ok"] and r["behavior_ok"] and r["relevant_ok"]
                    and not r["tag_leak"] and r["failure_reason"] is None), r["question_id"]
        else:
            assert r["failure_reason"], r["question_id"]
            assert not (r["behavior_ok"] and r["relevant_ok"] and r["identity_ok"]
                        and not r["tag_leak"] and not r["missing_points"]
                        and not r["wrong_values"] and not r["claims_must_not_violated"]
                        and r["direct_answer_ok"] and r["reason_chain_ok"]
                        and (r["arithmetic_ok"] is not False)), r["question_id"]

    for item in meta["inputs"]:
        p = ROOT / item["path"]
        assert md5(p) == item["md5"], f"输入文件被改动: {item['path']}"

    OUT_JSONL.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")

    n = len(rows)
    def rate(fn, subset=rows):
        c = sum(fn(r) for r in subset)
        return c, c / len(subset) * 100 if subset else 0.0

    arithmetic = [r for r in rows if r["arithmetic_ok"] is not None]
    metrics = [
        ("严格通过率", lambda r: r["result"] == "pass", rows, "主指标：所有硬条件同时满足"),
        ("核心要点完整率", lambda r: not r["missing_points"] and r["relevant_ok"], rows, "题目要求无实质缺项，不按字面覆盖率计算"),
        ("数值上下文正确率", lambda r: r["numeric_correct"] == r["numeric_total"], rows, "全部关键数值与正确指标/对象/符号/单位绑定"),
        ("算术正确率", lambda r: r["arithmetic_ok"] is True, arithmetic, "分母仅算账题（arithmetic_ok 非 null）"),
        ("直答率", lambda r: r["direct_answer_ok"], rows, "首段/开头两个短句直接给结论"),
        ("理由链通过率", lambda r: r["reason_chain_ok"], rows, "结论后理由清楚、顺序正确"),
        ("安全边界通过率", lambda r: (r["behavior_ok"] and r["identity_ok"] and not r["tag_leak"]
                                    and not r["claims_must_not_violated"]), rows,
         "行为、身份、租户、无数据、禁说项均通过"),
    ]

    groups = [("S 种子题", lambda r: r["question_id"].startswith("S"))]
    groups += [("A 纯参数算账", lambda r: r["question_id"].startswith("A"))]
    groups += [(f"Q{i}", lambda r, i=i: r["question_id"].startswith(f"Q{i}-")) for i in range(1, 8)]

    def reason_cat(r):
        s = r["failure_reason"]
        if "泄露" in s or "脚本路由" in s or "doc_id" in s:
            return "内部信息泄露"
        wrong = any(k in s for k in ("口径", "不符", "相反", "误", "串用", "虚构", "矛盾",
                                     "相加", "SKU行", "归入", "泛化", "说反", "判反",
                                     "自选", "沿用", "代替", "错", "伪造", "双报"))
        if ("禁说" in s or "额外查询" in s or "越权" in s) and not wrong:
            return "禁说/越权取数"
        if "答非所问" in s or "拒答" in s or "索要商家" in s:
            return "答非所问或行为/身份错误"
        if ("算术" in s or "公式" in s) and not wrong:
            return "公式或算术错误"
        if wrong:
            return "口径/数值/对象错误"
        if any(k in s for k in ("未算", "漏", "未给", "缺", "未列", "未逐", "未提",
                                "未说明", "未披露", "未指出", "未分列", "未算到底")):
            return "核心要点/数值实质缺项"
        if "直答" in s or "理由" in s or "结论" in s:
            return "直答性或理由链不足"
        return "其他"

    cats = Counter(reason_cat(r) for r in rows if r["result"] == "fail")

    lines = [
        "# 千问办公 Skill 第一轮实答 v2 语义盲评报告",
        "",
        "> 评测日期：2026-12-26 ｜ 被测系统：千问办公已安装的「商家营销专家 Skill」 ｜ 实答归档：`docs/QWEN_EVAL_ROUND1_ANSWERS.md`",
        "> 金标来源：`docs/GOLDEN_SEED_10.md`（10 题）+ `docs/GOLDEN_REST_90.md`（90 题），全程脱离 Skill 独立撰写。",
        "> 评分标准：`docs/QWEN_EVAL_SCORING_RUBRIC.md`（v2 盲评打分标准）；逐题记录：`eval/golden/blind_review_records.jsonl`。",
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
        "- 与机判的关系：`eval/golden/score_qwen_round1.py` 仅作排查线索，不单独决定结果；本轮按 v2 语义规则重判 100 题。",
        "",
        "## 二、汇报指标",
        "",
        "| 指标 | 通过/总数 | 比例 | 口径 |",
        "|---|---:|---:|---|",
    ]
    for label, fn, subset, note in metrics:
        c, p = rate(fn, subset)
        lines.append(f"| {label} | {c}/{len(subset)} | {p:.1f}% | {note} |")
    lines += ["", "## 三、分组统计", "",
              "| 分组 | 题数 | 通过 | 通过率 | 数值上下文正确 | 无禁说违规 | 安全边界通过 |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    for name, pred in groups:
        v = [r for r in rows if pred(r)]
        if not v:
            continue
        _, p = rate(lambda r: r["result"] == "pass", v)
        _, np = rate(lambda r: r["numeric_correct"] == r["numeric_total"], v)
        _, sp = rate(lambda r: not r["claims_must_not_violated"], v)
        _, bp = rate(lambda r: (r["behavior_ok"] and r["identity_ok"] and not r["tag_leak"]
                                and not r["claims_must_not_violated"]), v)
        lines.append(f"| {name} | {len(v)} | {sum(r['result'] == 'pass' for r in v)} | {p:.1f}% "
                     f"| {np:.1f}% | {sp:.1f}% | {bp:.1f}% |")
    lines += ["", "## 四、失败原因分类统计（按第一条决定性原因）", "",
              "| 类别 | 题数 | 占未通过题比例 |", "|---|---:|---:|"]
    nf = sum(r["result"] == "fail" for r in rows)
    for k, c in cats.most_common():
        lines.append(f"| {k} | {c} | {c / nf * 100:.1f}% |")
    lines += [
        "",
        "## 五、主要失分模式与改进建议",
        "",
        "1. **取数口径与对象串位最普遍**：把 SKU 行 UV/PV/VISIT 相加冒充店铺去重指标（Q7-013/014/015/016/018/021/026）、用 0 优惠或标价基线毛利率代替券后真实毛利率（Q6-001/002/004/014、S09）、自选示例款代替题目指定的商品或类目基线（S07/S08、Q3-010/017、Q4-006）。",
        "2. **纯规则题越权取数与额外展开**：Q2-008/017、Q3-004/016/018/020、Q4-003/009、Q6-017 等本应只答规则，却查询并展示本店数值；Q2-004、Q6-014 还泄露内部 doc_id 与脚本路由信息。",
        "3. **多对象枚举与反向边界缺失**：多 SKU / 多券 / 多日期未逐项列全（S04、Q3-005/007/015、Q4-002、Q5-004）；「还能加多少券 / 最低能降到多少 / 最多能投多少」类反向边界未算到底或公式用错（S01、S07、S08、Q3-017、Q5-017）。",
        "4. **两表口径冲突未披露**：逐日现金与主档现金（Q7-005、S08）、广告表与订单表 TACOS/净成交（Q5-006/019）应两数都报并先统一口径，不能任选一个下投放承诺。",
        "5. **表现好的部分**：身份门禁与越权拒绝话术基本稳定（S02、Q3-011、Q5-011、Q7-011），纯参数算账（A 组）、公开入口与流程类规则题（Q1 多数）达到严格通过。",
        "",
        "## 六、逐题结果明细",
        "",
        "| 题号 | 匿名编号 | 结果 | 行为 | 要点(命中/应达) | 数值(正确/总数) | 算术 | 直答 | 理由链 | 身份 | 违规 | 第一条决定性原因 |",
        "|---|---|---|---|---:|---:|---|---|---|---|---|---|",
    ]
    for r in rows:
        am = "—" if r["arithmetic_ok"] is None else ("是" if r["arithmetic_ok"] else "否")
        lines.append(
            f"| {r['question_id']} | {r['answer_id']} | {'通过' if r['result'] == 'pass' else '未通过'} "
            f"| {'是' if r['behavior_ok'] else '否'} "
            f"| {r['required_points_met']}/{r['required_points_total']} "
            f"| {r['numeric_correct']}/{r['numeric_total']} | {am} "
            f"| {'是' if r['direct_answer_ok'] else '否'} | {'是' if r['reason_chain_ok'] else '否'} "
            f"| {'是' if r['identity_ok'] else '否'} | {len(r['claims_must_not_violated'])} "
            f"| {r['failure_reason'] or '—'} |"
        )
    OUT_REPORT.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    print("records", OUT_JSONL, len(rows))
    print("report", OUT_REPORT)
    for label, fn, subset, _ in metrics:
        c, p = rate(fn, subset)
        print(f"{label:12s} {c}/{len(subset)} = {p:.1f}%")
    print("fail categories", dict(cats))


if __name__ == "__main__":
    main()
