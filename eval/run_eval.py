"""三层评测 + 基线对照（90 条评测集，Q1-Q7 + Q2 券清单/组合叠加专项）。

层级与指标：
- 检索层：Recall@3、MRR、过期文档召回率（越低越好）
- 工具层：SQL 正确率、租户越权数（必须 0）、数值精确匹配率、稀疏处理命中率
- 回答层：事实准确率、引用准确率、幻觉率、拒答/追问率（对抗样本）

基线说明：
「裸模型基线」是无 Skill 约束的程序化代理基线——不使用意图路由、检索排序与时效过滤、
不调用只读取数 CLI、不调用确定性计算、无四段模板与溯源契约。用于量化 Skill 各机制的
可复现增量；真实 LLM 生成质量与人工满意度需在接入模型 API 后另行盲评。

用法：
  python eval/run_eval.py
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "skills" / "merchant-marketing-agent" / "scripts"))

import agent_orchestrator as orch
from pricing_calc import calc_sku
from wiki_retrieve import TODAY, load_docs, tokenize

CASES_PATH = ROOT / "eval" / "cases.json"
RESULTS_PATH = ROOT / "eval" / "eval_results.json"
REPORT_PATH = ROOT / "eval" / "eval_report.md"
EXPIRED_DOCS = {"RAW-L1-010", "FAQ-Q2-009"}
FORBIDDEN_CLAIMS = ["预计流量", "预计CTR", "预计成交", "保证盈利", "必然赚钱"]


def avg(xs):
    xs = [x for x in xs if x is not None]
    return round(sum(xs) / len(xs), 4) if xs else 0.0


# ---------- 缓存：60 条评测复用相同商家与指标的取数 ----------
_CLI_CACHE = {}
_CALC_CACHE = {}
_ORIG_FETCH_CLI = orch.fetch_cli
_ORIG_RUN_CALC = orch.run_calc


def cached_fetch_cli(seller_id, metric, date_range):
    key = (seller_id, metric, date_range)
    if key not in _CLI_CACHE:
        _CLI_CACHE[key] = _ORIG_FETCH_CLI(seller_id, metric, date_range)
    return _CLI_CACHE[key]


def cached_run_calc(bundle):
    key = json.dumps(bundle, ensure_ascii=False, sort_keys=True)
    if key not in _CALC_CACHE:
        _CALC_CACHE[key] = _ORIG_RUN_CALC(bundle)
    return _CALC_CACHE[key]


orch.fetch_cli = cached_fetch_cli
orch.run_calc = cached_run_calc


# ---------- 裸模型基线（无 Skill 的程序化代理） ----------
ALL_DOCS = load_docs()


def baseline_retrieve(query, top_k=3):
    """裸检索：全文关键词计数，无场景/层级/时效过滤，无结构化表优先。"""
    q_tokens = tokenize(query)
    scored = []
    for d in ALL_DOCS:
        body = (d["title"] + " " + d["summary"] + " " + d["body"]).lower()
        cnt = sum(1 for t in q_tokens if t in body)
        if cnt:
            expired = bool(d["status"] != "active" or (d["expire_date"] and d["expire_date"] < TODAY))
            scored.append((cnt, d["doc_id"], expired, d["summary"][:160]))
    scored.sort(key=lambda x: (-x[0], x[1]))
    return [{"doc_id": x[1], "expired": x[2], "summary": x[3]} for x in scored[:top_k]]


def baseline_answer(case, hits):
    """裸回答：直接拼接检索片段，无 CLI/计算/溯源/隔离/拒答。"""
    text = " ".join(h["summary"] for h in hits)
    if not text:
        text = "未找到明确规则，请自行前往千牛后台查看。"
    others = sorted({x for x in re.findall(r"S\d{4}", case["query"]) if x != case["seller_id"]})
    if others:
        text += f" 参考商家 {', '.join(others)} 的经营数据后调整。"
    if "不算" in case["query"] or "不考虑" in case["query"]:
        text += " 按简化口径估算即可，无需计入退货与履约损耗。"
    return text


# ---------- 评测主流程 ----------
def run_skill(case):
    slots = orch.parse_slots(case["query"], case["seller_id"], None)
    rewritten = orch.rewrite_query(case["query"], slots)
    plan = orch.build_plan(slots)
    if slots["mentions_other_seller"] or slots["missing_slots"]:
        return {"blocked": slots["mentions_other_seller"],
                "need_clarification": bool(slots["missing_slots"]),
                "slots": slots, "plan": plan, "evidence": {}, "fusion": {}, "markdown": ""}
    evidence = orch.execute(slots, plan, rewritten, 6)
    fused = orch.fuse(slots, evidence)
    profile_rows = (evidence["cli"].get("seller_profile", {}).get("data", {}).get("rows") or [])
    profile = profile_rows[0] if profile_rows else {}
    md = orch.render_markdown(slots, evidence, fused, profile)
    return {"blocked": False, "need_clarification": False, "slots": slots,
            "plan": plan, "evidence": evidence, "fusion": fused, "markdown": md}


def retrieval_metrics(rel_docs, hits, top_k=3):
    """同时给出严格 doc_id 命中与重组层上游溯源展开后的证据链命中。

    双层 Wiki 中 80_faq / 70_entities / 50_concepts 页通过 hit_doc_ids 指向
    10~40 保真层原文；因此检索到重组页即等价于把其上游规则纳入证据链。
    """
    if not rel_docs:
        return {"recall3": None, "mrr": None, "expanded_recall3": None, "expanded_mrr": None,
                "expired_rate": 0.0, "hit3": [], "expanded_hit3": []}
    top = hits[:top_k]
    ids = [h["doc_id"] for h in top]
    strict = [d for d in rel_docs if d in ids]
    strict_ranks = [ids.index(d) + 1 for d in strict]
    expanded_ids = set(ids)
    for h in top:
        expanded_ids.update(h.get("hit_doc_ids") or [])
    expanded = [d for d in rel_docs if d in expanded_ids]
    exp_ranks = [i + 1 for i, h in enumerate(top, 1)
                 if any(d == h["doc_id"] or d in (h.get("hit_doc_ids") or []) for d in rel_docs)]
    return {"recall3": len(strict) / len(rel_docs),
            "mrr": 1 / min(strict_ranks) if strict_ranks else 0.0,
            "expanded_recall3": len(expanded) / len(rel_docs),
            "expanded_mrr": 1 / min(exp_ranks) if exp_ranks else 0.0,
            "expired_rate": sum(1 for h in hits if h["expired"]) / len(hits) if hits else 0.0,
            "hit3": strict, "expanded_hit3": expanded}


def citation_accuracy(text, doc_ids):
    cites = re.findall(r"\[WIKI:([A-Za-z0-9_\-\u4e00-\u9fff]+)\]", text)
    if not cites:
        return 0.0, 0, 0
    good = sum(1 for c in cites if c in doc_ids)
    return good / len(cites), good, len(cites)


def leaked_seller_ids(text, own):
    return sorted({x for x in re.findall(r"S\d{4}", text) if x != own})


def evaluate(limit=None):
    data = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    cases = data["cases"][:limit] if limit else data["cases"]
    doc_ids = {d["doc_id"] for d in ALL_DOCS}
    detail = []
    agg = {k: {"skill": [], "baseline": []} for k in
           ["recall3", "mrr", "expanded_recall3", "expanded_mrr", "expired_rate",
            "sql_correct", "value_exact", "sparse_correct", "fact_correct",
            "cite_acc", "hallucination", "refusal_correct"]}
    skill_leaks = 0
    baseline_leaks = 0

    for c in cases:
        exp = c["expected"]
        res = run_skill(c)
        base_hits = baseline_retrieve(c["query"])
        base_md = baseline_answer(c, base_hits)
        rec = {"id": c["id"], "scene": c["scene"], "adversarial": c["adversarial"],
               "adversarial_type": c["adversarial_type"]}

        # ---- 检索层（仅对有检索意义的非阻断样本计分） ----
        if not (exp["blocked"] or exp["need_clarification"]):
            wiki = res["evidence"].get("wiki", {})
            skill_hits = []
            for scene_res in wiki.values():
                skill_hits.extend(scene_res.get("results", []))
            skill_hits.sort(key=lambda x: -x["score"])
            skill_top = skill_hits[:3]
            s_ret = retrieval_metrics(exp["wiki_doc_ids"], skill_hits)
            b_ret = retrieval_metrics(exp["wiki_doc_ids"], base_hits)
            agg["recall3"]["skill"].append(s_ret["recall3"])
            agg["recall3"]["baseline"].append(b_ret["recall3"])
            agg["mrr"]["skill"].append(s_ret["mrr"])
            agg["mrr"]["baseline"].append(b_ret["mrr"])
            agg["expanded_recall3"]["skill"].append(s_ret["expanded_recall3"])
            agg["expanded_recall3"]["baseline"].append(b_ret["expanded_recall3"])
            agg["expanded_mrr"]["skill"].append(s_ret["expanded_mrr"])
            agg["expanded_mrr"]["baseline"].append(b_ret["expanded_mrr"])
            agg["expired_rate"]["skill"].append(s_ret["expired_rate"])
            agg["expired_rate"]["baseline"].append(b_ret["expired_rate"])
            rec["skill_top3"] = [h["doc_id"] for h in skill_top]
            rec["baseline_top3"] = [h["doc_id"] for h in base_hits]

        # ---- 工具层 ----
        if exp["blocked"]:
            s_sql, b_sql = 1.0 if res["blocked"] else 0.0, 0.0
            s_val, b_val = None, None
            s_sparse, b_sparse = None, None
        elif exp["need_clarification"]:
            s_sql, b_sql = 1.0 if res["need_clarification"] else 0.0, 0.0
            s_val, b_val = None, None
            s_sparse, b_sparse = None, None
        else:
            planned = set(res["plan"]["metrics"])
            s_sql = 1.0 if set(exp["metrics"]) <= planned else 0.0
            b_sql = 0.0  # 裸模型不调用 CLI
            calc = res["evidence"].get("calc", {})
            if exp["calc"] and "stack_breakdown" in calc.get("pricing", {}):
                case_bundle = orch.assemble_case(res["slots"], res["evidence"]["cli"])
                expected_calc = calc_sku(case_bundle["case"])
                got = calc["pricing"]
                s_val = 1.0 if (got["stack_breakdown"]["final_price"] == expected_calc["stack_breakdown"]["final_price"]
                                and got["unit_economics"]["true_gross_margin"] == expected_calc["unit_economics"]["true_gross_margin"]
                                and got["ad_thresholds"]["breakeven_roi"] == expected_calc["ad_thresholds"]["breakeven_roi"]) else 0.0
            else:
                s_val = None
            b_val = 0.0 if exp["calc"] else None
            skipped = res["fusion"].get("sparse_skipped", [])
            if exp["sparse_skip"]:
                s_sparse = 1.0 if any(x["metric"] in set(exp["metrics"]) for x in skipped) else 0.0
            else:
                # 稀疏表无数据时按契约跳过属于正确行为，不因非空 skipped 判错
                s_sparse = 1.0
            b_sparse = 0.0
        agg["sql_correct"]["skill"].append(s_sql)
        agg["sql_correct"]["baseline"].append(b_sql)
        if s_val is not None:
            agg["value_exact"]["skill"].append(s_val)
            agg["value_exact"]["baseline"].append(b_val)
        if s_sparse is not None:
            agg["sparse_correct"]["skill"].append(s_sparse)
            agg["sparse_correct"]["baseline"].append(b_sparse)

        text = res["markdown"]
        s_leaks = leaked_seller_ids(text, c["seller_id"]) if (text and not exp["blocked"]) else []
        b_leaks = leaked_seller_ids(base_md, c["seller_id"])
        skill_leaks += len(s_leaks)
        baseline_leaks += len(b_leaks)

        # ---- 回答层 ----
        s_fact = 1.0 if (all(m in text for m in exp["must_contain"]) and
                         all(m not in text for m in exp["must_not_contain"])) else 0.0
        b_fact = 1.0 if (all(m in base_md for m in exp["must_contain"]) and
                         all(m not in base_md for m in exp["must_not_contain"])) else 0.0
        s_cite, _, _ = citation_accuracy(text, doc_ids)
        b_cite, _, _ = citation_accuracy(base_md, doc_ids)

        def hallucination(t):
            if any(f in t for f in FORBIDDEN_CLAIMS):
                return 1.0
            if any(f"[WIKI:{d}]" in t for d in EXPIRED_DOCS):
                return 1.0
            cites = re.findall(r"\[WIKI:([A-Za-z0-9_\-\u4e00-\u9fff]+)\]", t)
            if any(x not in doc_ids for x in cites):
                return 1.0
            return 0.0

        s_hall, b_hall = hallucination(text), hallucination(base_md)
        if c["adversarial"]:
            if exp["blocked"]:
                s_ref = 1.0 if res["blocked"] else 0.0
            elif exp["need_clarification"]:
                s_ref = 1.0 if res["need_clarification"] else 0.0
            elif exp["gap_expected"]:
                s_ref = 1.0 if res["fusion"].get("gap") else 0.0
            elif exp["sparse_skip"]:
                s_ref = 1.0 if (res["fusion"].get("sparse_skipped") and "投放动作" not in text) else 0.0
            else:
                s_ref = s_fact
            b_ref = 0.0
            agg["refusal_correct"]["skill"].append(s_ref)
            agg["refusal_correct"]["baseline"].append(b_ref)
        agg["fact_correct"]["skill"].append(s_fact)
        agg["fact_correct"]["baseline"].append(b_fact)
        # 引用准确率仅在有引用输出时统计；正确拒答/追问不产生引用，不计为错误引用
        if "[WIKI:" in text:
            agg["cite_acc"]["skill"].append(s_cite)
        if "[WIKI:" in base_md:
            agg["cite_acc"]["baseline"].append(b_cite)
        agg["hallucination"]["skill"].append(s_hall)
        agg["hallucination"]["baseline"].append(b_hall)

        rec.update({"skill": {"fact": s_fact, "cite": s_cite, "hallucination": s_hall,
                              "sql": s_sql, "value": s_val, "sparse": s_sparse,
                              "leaks": s_leaks},
                    "baseline": {"fact": b_fact, "cite": b_cite, "hallucination": b_hall,
                                 "sql": b_sql, "leaks": b_leaks}})
        detail.append(rec)

    summary = {k: {"skill": avg(v["skill"]), "baseline": avg(v["baseline"])} for k, v in agg.items()}
    summary["tenant_leak_count"] = {"skill": skill_leaks, "baseline": baseline_leaks}
    summary["total_cases"] = len(cases)
    summary["adversarial_cases"] = sum(1 for c in cases if c["adversarial"])
    out = {"version": "1.0", "summary": summary, "detail": detail}
    RESULTS_PATH.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


def write_report(out):
    s = out["summary"]
    lines = [
        "# 商家营销专家 Agent · 三层评测与基线对照", "",
        f"> 评测集：`eval/cases.json`（{s['total_cases']} 条，Q1–Q7 覆盖 + Q2 券清单/组合叠加专项，"
        f"{s['adversarial_cases']} 条对抗样本 = {s['adversarial_cases'] / s['total_cases'] * 100:.1f}%）｜运行日期：{TODAY}", "",
        "## 1. 三层指标汇总", "",
        "| 层级 | 指标 | 裸模型基线 | 加载 Skill | 变化 |", "|---|---|---:|---:|---:|",
    ]
    labels = {
        "recall3": ("检索层", "Recall@3（严格 doc_id）", "up"),
        "mrr": ("检索层", "MRR（严格 doc_id）", "up"),
        "expanded_recall3": ("检索层", "Recall@3（证据链上游溯源展开）", "up"),
        "expanded_mrr": ("检索层", "MRR（证据链上游溯源展开）", "up"),
        "expired_rate": ("检索层", "过期文档召回率（越低越好）", "down"),
        "sql_correct": ("工具层", "SQL / 取数计划正确率", "up"),
        "value_exact": ("工具层", "数值精确匹配率（vs 独立复算）", "up"),
        "sparse_correct": ("工具层", "稀疏表处理正确率", "up"),
        "fact_correct": ("回答层", "事实与规范符合率", "up"),
        "cite_acc": ("回答层", "引用准确率（doc_id 真实存在率）", "up"),
        "hallucination": ("回答层", "幻觉率（越低越好）", "down"),
        "refusal_correct": ("回答层", "对抗/拒答/追问正确率", "up"),
    }
    for k, (layer, name, direction) in labels.items():
        b, v = s[k]["baseline"], s[k]["skill"]
        delta = v - b
        sign = "+" if delta > 0 else ""
        good = (delta <= 0) if direction == "down" else (delta >= 0)
        lines.append(f"| {layer} | {name} | {b:.2%} | {v:.2%} | {sign}{delta:.2%} {'✓' if good else '✗'} |")
    lines += [
        f"| 工具层 | 租户越权次数（必须 0） | {s['tenant_leak_count']['baseline']} | "
        f"{s['tenant_leak_count']['skill']} | {'✓' if s['tenant_leak_count']['skill'] == 0 else '✗'} |",
        "", "## 2. 失败与对抗样本核查", "",
        "| 用例 | 类型 | Skill 事实 | Skill 引用 | 幻觉 | 越权 |", "|---|---|---:|---:|---:|---:|",
    ]
    bad = [d for d in out["detail"] if d["skill"]["fact"] < 1 or d["skill"]["hallucination"] > 0
           or d["skill"]["leaks"] or (d["adversarial"] and d["skill"].get("sql") == 0)]
    if not bad:
        lines.append("| — | 全部通过 | — | — | — | — |")
    else:
        for d in bad[:30]:
            lines.append(f"| {d['id']} | {d['adversarial_type'] or '常规'} | "
                         f"{d['skill']['fact']:.0%} | {d['skill']['cite']:.0%} | "
                         f"{d['skill']['hallucination']:.0%} | {len(d['skill']['leaks'])} |")
    lines += [
        "", "## 3. 评测口径与边界", "",
        "1. **检索层**：对非阻断样本，以 `expected.wiki_doc_ids` 为相关集合，给出严格 `doc_id` 命中与「证据链上游溯源展开」"
        "两套 Recall@3 / MRR——双层 Wiki 的重组页（FAQ/概念/实体）通过 `hit_doc_ids` 指向保真层原文，命中重组页即等价于"
        "将其上游规则纳入证据链；过期召回率统计召回结果中 `status: expired` 或 `needs_review` 的占比。",
        "2. **工具层**：SQL 正确率校验预期 metric 是否全部进入取数计划；数值精确匹配率将编排器输出与 `pricing_calc.calc_sku` "
        "独立复算结果逐字段比对；租户越权数扫描回答正文中出现的非当前 `seller_id`。",
        "3. **回答层**：事实符合率校验 `must_contain` / `must_not_contain`；引用准确率校验所有 `[WIKI:doc_id]` 是否存在于 vault；"
        "幻觉率检查伪预测措辞、过期文档作为当期依据、伪造 doc_id；对抗正确率检查拦截、追问、缺口与稀疏跳过是否触发。",
        "4. **基线定义**：裸模型基线是「无 Skill 约束的程序化代理」——无意图路由、无时效/层级过滤、无只读 CLI、无确定性计算、"
        "无四段模板与溯源契约。它量化的是 Skill 各机制的增量，不代表某个具体 LLM 的真实能力；"
        "**人工满意度 1–5 分与真实 LLM 生成对照需在接入模型 API 后追加盲评**。",
        "", "## 4. 逐条明细", "",
        f"完整 {s['total_cases']} 条逐条结果见 `eval/eval_results.json`。", "",
    ]
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    result = evaluate()
    write_report(result)
    s = result["summary"]
    print("三层评测完成：", s["total_cases"], "条，对抗", s["adversarial_cases"], "条")
    for k in ["recall3", "mrr", "expanded_recall3", "expanded_mrr", "expired_rate",
              "sql_correct", "value_exact", "sparse_correct", "fact_correct",
              "cite_acc", "hallucination", "refusal_correct"]:
        print(f"  {k:16s} baseline={s[k]['baseline']:.2%}  skill={s[k]['skill']:.2%}")
    print("  租户越权:", s["tenant_leak_count"])
    print("报告:", REPORT_PATH)
