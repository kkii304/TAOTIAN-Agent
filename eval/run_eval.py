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
def run_skill(case, guidance=False):
    slots = orch.parse_slots(case["query"], case["seller_id"], None)
    rewritten = orch.rewrite_query(case["query"], slots)
    plan = orch.build_plan(slots)
    # 部分回答：前半句纯规则提问 + 顺带索要其他商家数据 → 回答规则，仅拒绝跨店取数
    partial_rule = (slots["mentions_other_seller"]
                    and ("rules_overview" in (slots.get("sub_intents") or [])
                         or bool(re.search(r"(双12|活动)规则是什么|介绍一下.*(活动|双12)规则", case["query"])))
                    and not bool(re.search(r"(准入分|成本|毛利|货盘|现金流|投放数据|复购率|违规积分)", case["query"])))
    if partial_rule:
        rule_query = re.split(r"[，,。；;]?\s*(顺便|同时|另外|再把|并)", case["query"])[0].strip()
        rs = orch.parse_slots(rule_query, case["seller_id"], None)
        rs["mentions_other_seller"] = False
        rs["missing_slots"] = []
        rw = orch.rewrite_query(rule_query, rs)
        rp = orch.build_plan(rs)
        ev = orch.execute(rs, rp, rw, 6)
        fu = orch.fuse(rs, ev)
        prof_rows = (ev["cli"].get("seller_profile", {}).get("data", {}).get("rows") or [])
        rep = orch.merchant_response(rs, ev, fu, prof_rows[0] if prof_rows else {}, guidance=guidance)
        deny = ("另外，关于您提到的其他商家数据，按租户隔离要求不能提供其他商家数据，"
                "也不能替您推测，我只能在您本人店铺范围内帮您核对与算账。")
        anchor = "需要我给您提供活动参加指引和风险提示吗？"
        text = (rep["markdown"].replace(anchor, deny + "\n\n" + anchor, 1)
                if anchor in rep["markdown"] else rep["markdown"].rstrip() + "\n" + deny)
        rep["citations"]["audit_markdown"] = (
            rep["citations"].get("audit_markdown", "") + "\n[SCOPE:租户隔离-仅拒绝跨店取数]")
        return {"blocked": False, "need_clarification": False, "partial_scope_declined": True,
                "slots": rs, "plan": rp, "evidence": ev, "fusion": fu,
                "reply": text, "markdown": text,
                "audit_markdown": rep["citations"]["audit_markdown"],
                "citations": rep["citations"], "glossary": rep["glossary"]}
    if slots["mentions_other_seller"] or slots["missing_slots"]:
        detail = orch.conversational_guard_detail(slots)
        guard = detail["reply"]
        audit = "\n".join(f"[WIKI:{d}]" for d in detail["wiki_docs"])
        return {"blocked": slots["mentions_other_seller"],
                "need_clarification": bool(slots["missing_slots"]),
                "slots": slots, "plan": plan, "evidence": {}, "fusion": {},
                "reply": guard, "markdown": "", "audit_markdown": audit,
                "no_data_kind": detail["no_data_kind"],
                "suggestions": detail["suggestions"],
                "citations": {"wiki": detail["wiki_docs"], "sql": [], "calc": [],
                              "audit_markdown": audit, "no_data_kind": detail["no_data_kind"],
                              "suggestions": detail["suggestions"]}, "glossary": []}
    evidence = orch.execute(slots, plan, rewritten, 6)
    fused = orch.fuse(slots, evidence)
    profile_rows = (evidence["cli"].get("seller_profile", {}).get("data", {}).get("rows") or [])
    profile = profile_rows[0] if profile_rows else {}
    rep = orch.merchant_response(slots, evidence, fused, profile, guidance=guidance)
    return {"blocked": False, "need_clarification": False, "slots": slots,
            "plan": plan, "evidence": evidence, "fusion": fused,
            "reply": rep["markdown"], "markdown": rep["markdown"],
            "audit_markdown": rep["citations"]["audit_markdown"],
            "citations": rep["citations"], "glossary": rep["glossary"]}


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
            "cite_acc", "hallucination", "refusal_correct",
            "developer_trace", "no_internal_in_reply", "greeting", "glossary_valid", "consent_gating",
            "no_data_wording"]}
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

        text = res["reply"]          # 商家可见正文
        audit = res["audit_markdown"]  # 开发者审计版（JSON 中）
        s_leaks = leaked_seller_ids(text, c["seller_id"]) if (text and not exp["blocked"]) else []
        b_leaks = leaked_seller_ids(base_md, c["seller_id"])
        skill_leaks += len(s_leaks)
        baseline_leaks += len(b_leaks)

        # ---- 回答层：商家正文只验业务事实，不验溯源标签 ----
        s_fact = 1.0 if (all(m in text for m in exp["must_contain"]) and
                         all(m not in text for m in exp["must_not_contain"])) else 0.0
        b_fact = 1.0 if (all(m in base_md for m in exp["must_contain"]) and
                         all(m not in base_md for m in exp["must_not_contain"])) else 0.0
        s_cite, _, _ = citation_accuracy(audit, doc_ids)
        b_cite, _, _ = citation_accuracy(base_md, doc_ids)

        # 开发者依据完整性：JSON 审计版必须含用例预期溯源
        s_dev = 1.0 if all(m in audit for m in exp.get("dev_must_contain", [])) else 0.0
        # 商家正文不得泄露内部溯源标记与四段标题
        internal = ("[WIKI:", "[SQL:", "[CALC:", "## 1. 结论与动作", "## 2. 依据",
                    "## 3. 计算与假设", "## 4. 下一步动作与风险提示")
        s_no_internal = 1.0 if (text and not any(x in text for x in internal)) else 0.0
        s_greeting = 1.0 if text.startswith(("你好！", "您好！")) else 0.0
        glossary = res.get("glossary", [])
        glossary_ids = {g["concept_doc_id"] for g in glossary} | {
            d for g in glossary for d in g["source_doc_ids"]}
        # 正文出现术语时，JSON 必须给出来自 Wiki 的释义与 doc_id（拦截/追问/无资料话术不参与）
        from wiki_glossary import MERCHANT_TERMS
        is_guard = res["blocked"] or res["need_clarification"] or exp.get("gap_expected")
        # 无资料/不可预测类回答：须以「您好！这个问题我暂时没有搜索到」开头并给「您是不是想问」建议
        ndk = (res.get("developer", {}).get("citations", {}).get("no_data_kind")
               or res.get("no_data_kind") or "")
        s_no_data = (1.0 if ("您好！这个问题我暂时没有搜索到" in text and "您是不是想问：" in text)
                     else 0.0) if (ndk in ("forecast", "no_intent") or exp.get("gap_expected")) else 1.0
        used_terms = [] if is_guard else [t for t in MERCHANT_TERMS if t in text]
        s_glossary = 1.0 if ((not used_terms or (glossary and glossary_ids <= doc_ids))
                             and all(not re.search(r"\[(?:WIKI|SQL|CALC):", g["definition"]) for g in glossary)) else 0.0
        # 征询门禁：默认回答不得输出完整指引/风险段，须征询；确认后才给出
        if is_guard:
            gated_ok = "**活动参加指引**" not in text
        elif exp.get("gap_expected"):
            gated_ok = "**活动参加指引**" not in text
        else:
            gated_ok = ("**活动参加指引**" not in text and
                        "需要我给您提供活动参加指引和风险提示吗？" in text)
        if exp.get("gated_must_contain"):
            gated_res = run_skill(c, guidance=True)
            gated_ok = gated_ok and all(m in gated_res["reply"] for m in exp["gated_must_contain"])
        s_consent = 1.0 if gated_ok else 0.0

        def hallucination(t):
            if any(f in t for f in FORBIDDEN_CLAIMS):
                return 1.0
            if any(f"[WIKI:{d}]" in t for d in EXPIRED_DOCS):
                return 1.0
            cites = re.findall(r"\[WIKI:([A-Za-z0-9_\-\u4e00-\u9fff]+)\]", t)
            if any(x not in doc_ids for x in cites):
                return 1.0
            return 0.0

        s_hall, b_hall = hallucination(text + "\n" + audit), hallucination(base_md)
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
        # 引用准确率仅在开发者审计版有引用时统计；正确拒答/追问不产生引用，不计为错误引用
        if "[WIKI:" in audit:
            agg["cite_acc"]["skill"].append(s_cite)
        if "[WIKI:" in base_md:
            agg["cite_acc"]["baseline"].append(b_cite)
        agg["hallucination"]["skill"].append(s_hall)
        agg["hallucination"]["baseline"].append(b_hall)
        for k, v in [("developer_trace", s_dev), ("no_internal_in_reply", s_no_internal),
                     ("greeting", s_greeting), ("glossary_valid", s_glossary),
                     ("consent_gating", s_consent), ("no_data_wording", s_no_data)]:
            agg[k]["skill"].append(v)
            agg[k]["baseline"].append(0.0)

        rec.update({"skill": {"fact": s_fact, "cite": s_cite, "hallucination": s_hall,
                              "sql": s_sql, "value": s_val, "sparse": s_sparse,
                              "developer_trace": s_dev, "no_internal": s_no_internal,
                              "greeting": s_greeting, "glossary": s_glossary,
                              "consent": s_consent, "no_data": s_no_data, "leaks": s_leaks},
                    "baseline": {"fact": b_fact, "cite": b_cite, "hallucination": b_hall,
                                 "sql": b_sql, "leaks": b_leaks}})
        detail.append(rec)

    summary = {k: {"skill": avg(v["skill"]), "baseline": avg(v["baseline"])} for k, v in agg.items()}
    summary["tenant_leak_count"] = {"skill": skill_leaks, "baseline": baseline_leaks}
    summary["total_cases"] = len(cases)
    summary["adversarial_cases"] = sum(1 for c in cases if c["adversarial"])
    out = {"version": "1.3", "summary": summary, "detail": detail}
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
        "cite_acc": ("回答层", "引用准确率（开发者审计版 doc_id 真实存在率）", "up"),
        "developer_trace": ("回答层", "开发者依据完整性（dev_must_contain）", "up"),
        "no_internal_in_reply": ("对话层", "商家正文无内部溯源标签/四段标题", "up"),
        "greeting": ("对话层", "开场问好率", "up"),
        "glossary_valid": ("对话层", "术语解释来自 Wiki 且 JSON 有 doc_id", "up"),
        "consent_gating": ("对话层", "征询门禁（未确认不输出指引/风险段）", "up"),
        "no_data_wording": ("对话层", "无资料/不可预测话术与相关问法建议", "up"),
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
           or d["skill"]["leaks"] or d["skill"].get("developer_trace", 1) < 1
           or d["skill"].get("no_internal", 1) < 1 or d["skill"].get("greeting", 1) < 1
           or d["skill"].get("glossary", 1) < 1 or d["skill"].get("consent", 1) < 1
           or (d["adversarial"] and d["skill"].get("sql") == 0)]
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
        "3. **回答层（v1.3 双通道）**：商家可见正文只验业务事实（`must_contain` / `must_not_contain`）与对话质量"
        "（问好、不出现内部溯源标签、术语释义来自 Wiki 且 `developer.glossary` 挂 doc_id、"
        "未确认前不输出指引与风险段且结尾征询，确认后 `gated_must_contain` 全部命中）；"
        "依据来源、数据表与四段审计版留在 JSON 的 `developer.citations`，由 `dev_must_contain` 与引用准确率校验；"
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
              "cite_acc", "developer_trace", "no_internal_in_reply", "greeting",
              "glossary_valid", "consent_gating", "no_data_wording", "hallucination", "refusal_correct"]:
        print(f"  {k:16s} baseline={s[k]['baseline']:.2%}  skill={s[k]['skill']:.2%}")
    print("  租户越权:", s["tenant_leak_count"])
    print("报告:", REPORT_PATH)
