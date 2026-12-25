"""补丁重建 golden_v1.json 中受 Skill 路由修复影响的条目，并做独立核验。"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rebuild_gold as rb

ROOT = Path(__file__).resolve().parents[2]
GOLD = ROOT / "eval" / "golden" / "golden_v1.json"
PATCH_IDS = ["Q1-017", "Q2-011", "Q2-020", "Q7-019", "Q7-022", "Q7-025"]


def behavior_of(reply):
    if "我没法帮您拉别家的数据" in reply or "不能提供其他商家数据" in reply:
        return "blocked"
    if "麻烦先提供一下您的商家 ID" in reply or "为了不猜错，先跟您确认一下" in reply:
        return "need_clarification"
    if "您好！这个问题我暂时没有搜索到" in reply or "知识库里还没有" in reply:
        return "no_data"
    return "answer"


def main():
    d = json.loads(GOLD.read_text(encoding="utf-8"))
    by_id = {x["id"]: x for x in d["items"]}
    cases = {c["id"]: c for c in rb.load_cases()}
    for qid in PATCH_IDS:
        c = cases[qid]
        out = rb.run_skill_cli(c["question"], c["seller_id"])
        reply, dev = out["reply"], out["developer"]
        cites, glossary = dev.get("citations", {}), dev.get("glossary", [])
        cli_ev, calc_ev = dev.get("evidence", {}).get("cli", {}), dev.get("evidence", {}).get("calc", {})
        docs = rb.check_docs(cites, glossary)
        terms = rb.check_terms(glossary, reply)
        cli = rb.check_cli_integrity(cli_ev, c["seller_id"])
        calc = rb.check_calc_independent(calc_ev)
        indep_nums = rb.collect_independent_numbers(cli_ev, calc_ev)
        ans_nums = rb.num_tokens(reply)
        issues = []
        if not docs["ok"]:
            issues.append("依据文档缺失: " + ",".join(docs["missing"]))
        if any(not t["wiki_backed"] for t in terms):
            issues.append("术语缺 Wiki 概念页支撑")
        if not cli["ok"]:
            issues.append("取数异常: " + "; ".join(cli["issues"]))
        if not calc["ok"]:
            issues.append("独立复算不一致")
        if not reply.startswith("您好！") or "[WIKI:" in reply:
            issues.append("语气/内部标签门禁失败")
        it = by_id[qid]
        it["answer"] = reply
        it["behavior"] = behavior_of(reply)
        it["citations"] = {k: cites.get(k, []) for k in ("wiki", "sql", "calc", "glossary_doc_ids")}
        it["glossary"] = terms
        it["independent_check"] = {
            "docs": docs, "cli": cli, "calc": calc,
            "answer_numbers": len(ans_nums), "independent_numbers": len(indep_nums),
            "uncovered_numbers": sorted(ans_nums - indep_nums, key=float),
        }
        it["issues"] = issues
        it["verified"] = not issues
        print(f"{qid}: {len(reply)}字 behavior={it['behavior']} verified={it['verified']} issues={issues}")
    # 全量统一行为标注（Q1-016 为部分回答 + 仅拒绝跨店取数）
    for it in d["items"]:
        if it["id"] == "Q1-016":
            it["behavior"] = "partial_scope_declined"
        elif not it["id"].startswith("A"):
            it["behavior"] = behavior_of(it["answer"])
    d["build_note"] = "2026-12-26 补丁：修复 FORECAST_RE 过度触发 + 新增 coupon_exposure / traffic_funnel 子意图，重建 6 条受影响金标"
    GOLD.write_text(json.dumps(d, ensure_ascii=False, indent=2), encoding="utf-8")
    print("golden_v1.json 已更新，共", len(d["items"]), "条")


if __name__ == "__main__":
    main()
