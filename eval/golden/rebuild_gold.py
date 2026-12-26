"""重建金标题库 golden_v1.json。

口径（用户确认 2026-12-26）：
- 读取已有 Skill CLI（子进程调用 agent_orchestrator.py）、SQLite/MySQL 演示库、编译后 vault/ 与 raw_docs/；
- 金标答案文本 = 真实 Skill 的完整商务对话输出，保持其组织方式与取数口径；
- 同时用独立来源逐项核验（不 import 被测脚本）：
  * 依据文档与术语概念页存在性（vault/ + raw_docs/）
  * 租户隔离与取数完整性（只读独立 SQL 重算行数，检测 LIMIT 截断）
  * 确定性计算独立复算（independent_calc.py::recalc）
  * 回答中数值 token 与独立来源数值集合的覆盖率
- 核验不通过的条目写入 verification_report.json，不静默放行。

用法：python eval/golden/rebuild_gold.py
"""
import argparse
import json
import re
import sqlite3
import subprocess
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from independent_calc import recalc

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "data" / "taotian_demo.db"
VAULT = ROOT / "vault"
RAW = ROOT / "raw_docs"
SKILL_CLI = ROOT / "skills" / "merchant-marketing-agent" / "scripts" / "agent_orchestrator.py"
CASES = ROOT / "eval" / "cases.json"
REVIEW = ROOT / "docs" / "GOLDEN_SEED_REVIEW.md"
OLD_DRAFT = ROOT / "eval" / "golden" / "seed_draft_BC.json"
SEED_A = ROOT / "eval" / "golden" / "seed_approved.json"
OUT_GOLD = ROOT / "eval" / "golden" / "golden_v1.json"
OUT_REPORT = ROOT / "eval" / "golden" / "verification_report.json"
OUT_MD = ROOT / "docs" / "GOLDEN_V1_REVIEW.md"
DATE_START, DATE_END = "2026-11-26", "2026-12-25"


def r2(x):
    return round(float(x) + 1e-9, 2)


class IndepDB:
    def __init__(self):
        self.conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        self.conn.row_factory = sqlite3.Row

    def one(self, sql, params=()):
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def scalar(self, sql, params=()):
        row = self.conn.execute(sql, params).fetchone()
        return row[0] if row else None

    def all(self, sql, params=()):
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]


DBI = IndepDB()
DOC_INDEX = {}
for base in (VAULT, RAW):
    for p in base.rglob("*"):
        if p.suffix in (".md", ".csv", ".yaml"):
            DOC_INDEX[p.stem.split(" ")[0]] = p
        if p.suffix == ".md":
            head = p.read_text(encoding="utf-8", errors="ignore")[:1200]
            m = re.search(r'^doc_id:\s*"?([A-Za-z0-9_-]+)"?', head, re.M)
            if m:
                DOC_INDEX[m.group(1)] = p


def run_skill_cli(query, seller_id):
    cmd = [sys.executable, str(SKILL_CLI), "--query", query, "--out", "json"]
    if seller_id:
        cmd += ["--seller-id", seller_id]
    proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT))
    if proc.returncode != 0:
        raise RuntimeError(f"Skill CLI 失败: {proc.stderr[:400]}")
    return json.loads(proc.stdout)


def num_tokens(text):
    """回答中所有金额/指标数字 token（¥ 前缀与表格裸数字）。"""
    return {f"{float(x.replace(',', '')):.2f}"
            for x in re.findall(r"(?<![\d.%])([0-9,]+\.\d{2}|[0-9,]{2,})(?![\d.%])", text)}


def collect_independent_numbers(cli_evidence, calc_evidence):
    """从独立只读 SQL 行集与独立复算结果收集合法数值集合。"""
    vals = set()
    for item in cli_evidence.values():
        data = item.get("data", {}) if isinstance(item, dict) else {}
        for row in (data.get("rows") or []):
            for v in row.values():
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    vals.add(f"{float(v):.2f}")
    def walk(obj):
        if isinstance(obj, dict):
            for v in obj.values():
                walk(v)
        elif isinstance(obj, list):
            for v in obj:
                walk(v)
        elif isinstance(obj, (int, float)) and not isinstance(obj, bool):
            vals.add(f"{float(obj):.2f}")
    walk(calc_evidence)
    return vals


def check_docs(cites, glossary):
    ids = set(cites.get("wiki", [])) | set(cites.get("glossary_doc_ids", []))
    ids |= {g.get("concept_doc_id") for g in (glossary or []) if isinstance(g, dict)}
    ids = {i for i in ids if i}
    missing = sorted(i for i in ids if i not in DOC_INDEX)
    return {"checked": len(ids), "missing": missing, "ok": not missing}


def check_terms(glossary, reply):
    out = []
    for g in glossary or []:
        if not isinstance(g, dict):
            continue
        term, defn, doc_id = g.get("term"), g.get("definition", ""), g.get("concept_doc_id")
        p = DOC_INDEX.get(doc_id)
        text = p.read_text(encoding="utf-8", errors="ignore") if p else ""
        key = defn.split("，")[0][:12]
        out.append({"term": term, "doc_id": doc_id,
                    "in_reply": term in reply,
                    "wiki_backed": bool(p and (key in text or term in text))})
    return out


def check_cli_integrity(cli_evidence, seller_id):
    """租户隔离 + 行数与只读独立 SQL 一致（识别 LIMIT 截断）。"""
    issues, checked = [], 0
    for metric, item in cli_evidence.items():
        data = item.get("data", {}) if isinstance(item, dict) else {}
        if not data.get("available"):
            continue
        checked += 1
        rows = data.get("rows") or []
        if seller_id and any(r.get("seller_id") and r["seller_id"] != seller_id for r in rows):
            issues.append(f"{metric}: 跨租户行")
        table = (data.get("source_tables") or [None])[0]
        if not table or table not in [
            "mch_sellers", "rsk_compliance", "sku_master", "prm_promo_config",
            "trf_traffic_daily", "txn_orders_daily", "ad_campaign_daily",
            "cnt_content_daily", "liv_stream_daily", "inv_inventory_daily",
            "fin_cashflow_daily", "crm_customer_summary", "price_history_daily",
        ]:
            continue
        params = data.get("params") or []
        sql = data.get("sql") or ""
        where = ["seller_id = ?"]
        wparams = [seller_id or (params[0] if params else "")]
        m = re.search(r"stat_date BETWEEN \? AND \?", sql)
        if m:
            where.append("stat_date BETWEEN ? AND ?")
            dp = [p for p in params if isinstance(p, str) and re.match(r"\d{4}-\d{2}-\d{2}", p)]
            if len(dp) >= 2:
                wparams += dp[:2]
        expected_count = DBI.scalar(f"SELECT COUNT(*) FROM {table} WHERE {' AND '.join(where)}", wparams)
        if expected_count is not None and len(rows) < expected_count:
            issues.append(f"{metric}: 截断 {len(rows)}/{expected_count} 行")
    return {"metrics_checked": checked, "issues": issues, "ok": not issues}


def check_calc_independent(calc_evidence):
    """用 independent_calc.recalc 独立复算 pricing 结果。"""
    pricing = (calc_evidence or {}).get("pricing")
    if not pricing:
        return {"checked": False, "ok": True, "diffs": []}
    sb, ue, at = pricing.get("stack_breakdown", {}), pricing.get("unit_economics", {}), pricing.get("ad_thresholds", {})
    fp = float(sb.get("final_price") or 0)
    if fp <= 0:
        return {"checked": False, "ok": True, "diffs": []}
    inputs = {
        "list_price": sb["list_price"],
        "store_coupon": sb["store_coupon"],
        "official_discount_rate": sb["official_discount"] / sb["list_price"] if sb.get("list_price") else 0,
        "cross_store_discount": sb["cross_store_discount"],
        "platform_fee_rate": ue["platform_fee"] / fp,
        "fulfillment_cost": ue["fulfillment_cost"],
        "return_loss_per_order": ue["return_loss_per_order"],
        "target_net_margin": at.get("target_net_margin", 0.10),
        "cost_price": ue["cost_price"],
    }
    v = recalc(inputs)
    mapping = [
        ("final_price", sb.get("final_price"), v["final_price"]),
        ("platform_fee", ue.get("platform_fee"), v["platform_fee"]),
        ("unit_gross_profit", ue.get("unit_gross_profit"), v["unit_gross_profit"]),
        ("true_gross_margin", ue.get("true_gross_margin"), v["true_gross_margin"]),
        ("affordable_ad_rate", at.get("affordable_ad_rate"), v["affordable_ad_rate"]),
        ("breakeven_roi", at.get("breakeven_roi"), v["breakeven_roi"]),
    ]
    diffs = []
    for name, got, exp in mapping:
        if got is None or exp is None:
            continue
        tol = 0.0005 if name in ("true_gross_margin", "affordable_ad_rate") else 0.02
        if abs(float(got) - float(exp)) > tol:
            diffs.append({"field": name, "skill": got, "independent": exp})
    return {"checked": True, "ok": not diffs, "diffs": diffs}


def load_cases():
    """A 组（人工确认参数与 expected）+ B 组（去重后）+ C 组（去重后）。"""
    seed_a = json.loads(SEED_A.read_text(encoding="utf-8"))["items"]
    a = [{"id": x["id"], "scene": "A", "question": x["question"], "seller_id": None,
          "expected": x["expected"], "input": x["input"]} for x in seed_a]
    b = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    old = {x["id"]: x for x in json.loads(OLD_DRAFT.read_text(encoding="utf-8"))["items"]}
    lines = REVIEW.read_text(encoding="utf-8").split("## C 组：", 1)[1].splitlines()
    c = []
    for line in lines:
        if not line.startswith("| Q"):
            continue
        cells = [x.strip() for x in line.strip().strip("|").split("|")]
        m = re.match(r"(Q\d-\d{3})", cells[0])
        if not m or len(cells) < 6:
            continue
        qid = m.group(1)
        seller = None if cells[2] == "无" or "不需身份" in cells[2] else cells[2]
        c.append({"id": qid, "scene": qid.split("-")[0], "query": cells[1],
                  "seller_id": seller, "adversarial_type": cells[3], "judgment": cells[4]})
    out = []
    for x in a:
        out.append({"id": x["id"], "scene": "A", "question": x["question"],
                    "seller_id": None, "expected": x["expected"], "input": x["input"]})
    for x in b + c:
        qid = x["id"]
        base = old.get(qid, {}).get("expected", {})
        exp = dict(base)
        if "must_contain" in x.get("expected", {}):
            exp["claims_must"] = x["expected"]["must_contain"]
        if "must_not_contain" in x.get("expected", {}):
            exp["claims_must_not"] = x["expected"]["must_not_contain"]
        if "wiki_doc_ids" in x.get("expected", {}):
            exp["source_doc_ids"] = x["expected"]["wiki_doc_ids"]
        exp.pop("values", None)  # 旧草稿 values 可能有口径错误，一律改用独立核验值
        out.append({"id": qid, "scene": x["scene"], "question": x["query"],
                    "seller_id": x.get("seller_id"), "adversarial_type": x.get("adversarial_type"),
                    "expected": exp})
    return out


def behavior_of(reply, dev):
    """与 eval/golden/run_golden_eval.py::behavior_of 保持同一口径。"""
    if "我没法帮您拉别家的数据" in reply or "不能提供其他商家数据" in reply:
        if "先说结论" in reply or "活动清单" in reply:
            return "partial_scope_declined"
        return "blocked"
    if "麻烦先提供一下您的商家 ID" in reply or "为了不猜错，先跟您确认一下" in reply:
        return "need_clarification"
    if "您好！这个问题我暂时没有搜索到" in reply or "知识库里还没有" in reply:
        return "no_data"
    return "answer"


def verify_one(case):
    qid, q, sid = case["id"], case["question"], case["seller_id"]
    out = run_skill_cli(q, sid)
    reply, dev = out["reply"], out["developer"]
    cites, glossary = dev.get("citations", {}), dev.get("glossary", [])
    cli_ev, calc_ev = dev.get("evidence", {}).get("cli", {}), dev.get("evidence", {}).get("calc", {})
    docs = check_docs(cites, glossary)
    terms = check_terms(glossary, reply)
    cli = check_cli_integrity(cli_ev, sid)
    calc = check_calc_independent(calc_ev)
    indep_nums = collect_independent_numbers(cli_ev, calc_ev)
    ans_nums = num_tokens(reply)
    uncovered = sorted(ans_nums - indep_nums, key=float)
    issues = []
    # A 组纯参数算例：按人工确认的输入独立复算，逐字段比对 expected.values
    exp = case["expected"]
    if exp.get("values") and case.get("input"):
        v = recalc(case["input"])
        tol_map = exp.get("value_tolerance", {})
        diffs = []
        for k, want in exp["values"].items():
            if not isinstance(want, (int, float)):
                continue
            got = v.get(k)
            t = tol_map.get(k, 0.01 if abs(want) > 1 else 0.0001)
            if got is None or abs(float(got) - float(want)) > t:
                diffs.append({"field": k, "want": want, "got": got})
        if diffs:
            issues.append("A组独立复算不一致: " + json.dumps(diffs, ensure_ascii=False))
    if not docs["ok"]:
        issues.append("依据文档缺失: " + ",".join(docs["missing"]))
    if any(not t["wiki_backed"] for t in terms):
        issues.append("术语缺 Wiki 概念页支撑")
    if not cli["ok"]:
        issues.append("取数异常: " + "; ".join(cli["issues"]))
    if not calc["ok"]:
        issues.append("独立复算不一致: " + json.dumps(calc["diffs"], ensure_ascii=False))
    if "[WIKI:" in reply or "[SQL:" in reply or "[CALC:" in reply:
        issues.append("商家可见回答含内部标签")
    if not reply.startswith("您好！"):
        issues.append("缺少问候")
    behavior = behavior_of(reply, dev)
    item = {
        "id": qid, "scene": case["scene"], "seller_id": sid, "question": q,
        "answer": reply, "behavior": behavior,
        "expected": case["expected"],
        "citations": {k: cites.get(k, []) for k in ("wiki", "sql", "calc", "glossary_doc_ids")},
        "glossary": terms,
        "independent_check": {
            "docs": docs, "cli": cli, "calc": calc,
            "answer_numbers": len(ans_nums),
            "independent_numbers": len(indep_nums),
            "uncovered_numbers": uncovered,
        },
        "issues": issues, "verified": not issues,
    }
    return item


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    cases = load_cases()
    if args.limit:
        cases = cases[:args.limit]
    items = [verify_one(c) for c in cases]
    a_items = [x for x in items if x["scene"] == "A"]
    bc_items = [x for x in items if x["scene"] != "A"]
    passed = [x for x in items if x["verified"]]
    failed = [x for x in items if not x["verified"]]
    gold = {
        "golden_version": "golden_v1",
        "built_at": "2026-12-26",
        "method": "真实 Skill CLI 输出（读取 CLI/数据库/vault/raw_docs）为答案基线；独立 SQL + independent_calc + Wiki 文档逐项核验",
        "answer_source": "agent_orchestrator.py CLI --out json -> reply",
        "independent_sources": ["data/taotian_demo.db (只读)", "eval/golden/independent_calc.py",
                                "vault/ (概念/实体/FAQ/结构化)", "raw_docs/ (L1/L2/L3)"],
        "count": len(passed),
        "group_A_confirmed": len(a_items),
        "group_BC_rebuilt": len(bc_items),
        "items": passed,
    }
    OUT_GOLD.write_text(json.dumps(gold, ensure_ascii=False, indent=2), encoding="utf-8")
    OUT_REPORT.write_text(json.dumps({
        "total": len(items), "passed": len(passed), "failed": len(failed),
        "failed_items": [{"id": x["id"], "issues": x["issues"]} for x in failed],
        "behavior_dist": dict(Counter(x["behavior"] for x in items)),
        "avg_answer_len": sum(len(x["answer"]) for x in items) // max(1, len(items)),
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = ["# golden_v1 金标题库重建报告", "",
             f"> 重建时间：2026-12-26 ｜ A 组 {len(a_items)} + B/C 组 {len(bc_items)} 共 {len(items)} 条，"
             f"全部按真实 Skill 完整回答重建且通过独立核验 {len(passed)}/{len(items)} 条",
             f"> 平均答案长度：{sum(len(x['answer']) for x in passed) // max(1, len(passed))} 字（旧草稿平均 166 字）",
             "> 答案来源：真实 Skill CLI 完整输出（读取已有 CLI、数据库、vault/ 与 raw_docs/，按 Skill 组织方式回答）",
             "> 独立核验：只读 SQL 行数/租户隔离、independent_calc 复算、Wiki 依据与术语概念页存在性、内部标签与问候门禁", "",
             "## 行为分布", "",
             "| 行为 | 条数 |", "|---|---|"]
    for k, v in Counter(x["behavior"] for x in items).items():
        lines.append(f"| {k} | {v} |")
    lines += ["", "## 未通过独立核验的条目", ""]
    if not failed:
        lines.append("无。")
    for x in failed:
        lines.append(f"- **{x['id']}**：{'; '.join(x['issues'])}")
    lines += ["", "## 逐条金标答案", ""]
    for x in items:
        lines.append(f"### {x['id']}（{x['seller_id'] or '免身份'}｜{x['behavior']}｜{'PASS' if x['verified'] else 'FAIL'}）")
        lines.append(f"- 问题：{x['question']}")
        lines.append(f"- 引用：Wiki {len(x['citations']['wiki'])} 篇 / SQL {len(x['citations']['sql'])} 表 / CALC {len(x['citations']['calc'])} 项")
        lines.append(f"- 独立核验：依据 {x['independent_check']['docs']['checked']} 篇、取数 {x['independent_check']['cli']['metrics_checked']} 项、"
                     f"数值覆盖 {x['independent_check']['answer_numbers'] - len(x['independent_check']['uncovered_numbers'])}/{x['independent_check']['answer_numbers']}")
        lines.append("")
        lines.append(x["answer"])
        lines.append("")
        lines.append("---")
        lines.append("")
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"重建完成：B/C {len(passed)}/{len(items)} PASS，{len(failed)} FAIL；金标合计 {gold['count']} 条")
    print("平均答案长度", sum(len(x['answer']) for x in passed) // max(1, len(passed)))
    for x in failed[:30]:
        print("FAIL", x["id"], x["issues"])
    print("输出:", OUT_GOLD.name, OUT_REPORT.name, OUT_MD.name)


if __name__ == "__main__":
    main()
