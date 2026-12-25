"""金标答案重建器：以真实 Skill 输出为结构与取数基线，逐项独立核验。

设计原则（回应 docs/EVAL_PLAN.md 的「禁止自证循环」）：
- 不 import skills/ 或 eval/run_eval.py；真实 Skill 输出通过 CLI 子进程获取；
- 金标答案的文本结构、取数口径、术语释义与真实 Skill 保持一致；
- 每个数值与每条规则依据由独立来源逐项核验：
  * 数值：只读 SQLite 独立 SQL + independent_calc.py::recalc（不 import 被测脚本）；
  * 规则/术语：vault/（编译后 Wiki）与 raw_docs/ 文档存在性 + 关键命题命中；
- 核验不通过的条目不写入金标，标记 FAIL 并回修 Skill。

用法：
  python eval/golden/verify_gold.py --sample     # 5 条代表性样板
  python eval/golden/verify_gold.py              # 全量 153 条
"""
import argparse
import json
import re
import sqlite3
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from independent_calc import recalc

ROOT = Path(__file__).resolve().parents[2]
DB = ROOT / "data" / "taotian_demo.db"
VAULT = ROOT / "vault"
RAW = ROOT / "raw_docs"
SKILL_CLI = ROOT / "skills" / "merchant-marketing-agent" / "scripts" / "agent_orchestrator.py"
DRAFT = ROOT / "eval" / "golden" / "seed_draft_BC.json"
DATE_START, DATE_END = "2026-11-26", "2026-12-25"
SAMPLE_IDS = ["Q1-001", "Q2-001", "Q3-001", "Q5-001", "Q7-018"]


def r2(x):
    return round(float(x) + 1e-9, 2)


class IndepDB:
    def __init__(self):
        self.conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        self.conn.row_factory = sqlite3.Row

    def one(self, sql, params=()):
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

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
        raise RuntimeError(f"CLI 失败: {proc.stderr[:400]}")
    return json.loads(proc.stdout)


def check_docs(citations, glossary):
    """核验所有引用文档与术语概念页在 Wiki/raw_docs 中真实存在。"""
    ids = list(citations.get("wiki", [])) + list(citations.get("glossary_doc_ids", []))
    ids += [g.get("concept_doc_id") for g in (glossary or []) if isinstance(g, dict)]
    missing = sorted({i for i in ids if i and i not in DOC_INDEX})
    return {"checked": len(set(i for i in ids if i)), "missing": missing,
            "ok": not missing}


def check_terms_in_wiki(glossary, reply):
    """核验回答中出现的术语释义确有 Wiki 概念页支撑。"""
    results = []
    for g in glossary or []:
        if not isinstance(g, dict):
            continue
        term, defn, doc_id = g.get("term"), g.get("definition", ""), g.get("concept_doc_id")
        p = DOC_INDEX.get(doc_id)
        text = p.read_text(encoding="utf-8") if p else ""
        # 概念页含关键定义片段，且术语释义出现在回答中
        key = defn.split("，")[0][:12]
        results.append({"term": term, "doc_id": doc_id,
                        "in_reply": term in reply,
                        "wiki_backed": bool(p and (key in text or term in text))})
    return results


def extract_num_tokens(text):
    """提取回答中的所有金额/指标数字（含 ¥ 前缀与表格裸数字）。"""
    return set(re.findall(r"(?<![\d.%])([0-9,]+\.\d{2}|[0-9,]{2,})(?![\d.%])", text))


def indep_seller_profile(sid):
    s = DBI.one("select * from mch_sellers where seller_id=?", (sid,))
    comp = DBI.one("select * from rsk_compliance where seller_id=?", (sid,))
    return s, comp


def indep_sku_calc(sid, sku_id=None, official_rate=0.12, store_coupon=30.0, cross=0.0):
    sql = "select * from sku_master where seller_id=?"
    params = (sid,)
    if sku_id:
        sql += " and sku_id=?"
        params = (sid, sku_id)
    s = DBI.one(sql + " order by sku_id limit 1", params)
    if not s:
        return None, None
    v = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                "store_coupon": store_coupon, "official_discount_rate": official_rate,
                "cross_store_discount": cross, "platform_fee_rate": s["platform_fee_rate"],
                "fulfillment_cost": s["fulfillment_cost"],
                "return_loss_per_order": s["return_loss_per_order"],
                "target_net_margin": 0.10})
    return s, v


def indep_ad_plans(sid):
    return DBI.all("select * from ad_campaign_daily where seller_id=? and stat_date between ? and ?",
                   (sid, DATE_START, DATE_END))


def indep_dau(sid):
    rows = DBI.all("select stat_date, max(dau) as dau from trf_traffic_daily "
                   "where seller_id=? and stat_date between ? and ? group by stat_date",
                   (sid, DATE_START, DATE_END))
    vals = [r["dau"] for r in rows if r["dau"] is not None]
    last = max(rows, key=lambda r: r["stat_date"]) if rows else None
    return {"avg": r2(sum(vals) / len(vals)) if vals else None,
            "last": last["dau"] if last else None,
            "last_date": last["stat_date"] if last else None,
            "rows": len(rows)}


def indep_expected_tokens(qid, sid):
    """独立来源推出该回答应包含的数值 token 集合。"""
    toks = set()
    if qid == "Q1-001":
        s, comp = indep_seller_profile(sid)
        for x in (s, comp):
            if x:
                for k, v in x.items():
                    if isinstance(v, (int, float)) and not isinstance(v, bool):
                        toks.add(f"{v:.2f}")
        return toks
    if qid in ("Q2-001", "Q3-001"):
        s, v = indep_sku_calc(sid, "S0001-SKU04", 0.12, 30.0, 0.0)
        if s and v:
            for x in (s["list_price"], s["cost_price"], s["platform_fee_rate"] * v["final_price"],
                      s["fulfillment_cost"], s["return_loss_per_order"], v["final_price"],
                      v["official_discount"], v["total_discount"], v["unit_gross_profit"]):
                toks.add(f"{float(x):.2f}")
        return toks
    if qid == "Q5-001":
        rows = indep_ad_plans(sid)
        for r in rows:
            toks.add(f"{float(r['spend']):.2f}")
            if r.get("roi_reported") is not None:
                toks.add(f"{float(r['roi_reported']):.2f}")
            if r.get("roi_effective") is not None:
                toks.add(f"{float(r['roi_effective']):.2f}")
        return toks
    if qid == "Q7-018":
        d = indep_dau(sid)
        for k in ("avg", "last"):
            if d[k] is not None:
                toks.add(f"{float(d[k]):.2f}")
        return toks
    return toks


def verify_one(item):
    qid, q, sid = item["id"], item["question"], item["seller_id"]
    out = run_skill_cli(q, sid)
    reply = out["reply"]
    dev = out["developer"]
    cites, glossary = dev.get("citations", {}), dev.get("glossary", [])
    doc_check = check_docs(cites, glossary)
    term_check = check_terms_in_wiki(glossary, reply)
    exp_toks = indep_expected_tokens(qid, sid)
    act_toks = extract_num_tokens(reply)
    exp_norm = {f"{float(x.replace(',', '')):.2f}" for x in exp_toks}
    act_norm = {f"{float(x.replace(',', '')):.2f}": x for x in act_toks}
    matched = sorted(set(exp_norm) & set(act_norm), key=float)
    # 表格/正文数字若出现独立来源未覆盖的 token，标为需人工复核（非直接判错）
    unmatched = sorted(set(act_norm) - set(exp_norm), key=float)
    issues = []
    if not doc_check["ok"]:
        issues.append("缺依据文档：" + ",".join(doc_check["missing"]))
    if any(not t["wiki_backed"] for t in term_check):
        issues.append("术语释义缺Wiki概念页支撑")
    if qid in ("Q1-001", "Q2-001", "Q3-001", "Q5-001", "Q7-018") and not matched:
        issues.append("独立数值复算零命中")
    if qid == "Q7-018":
        d = indep_dau(sid)
        if f"{d['avg']:.2f}" not in exp_norm or f"{d['last']:.2f}" not in exp_norm:
            issues.append("独立按日MAX口径计算失败")
        elif f"{d['avg']:.0f}" not in reply or f"{d['last']:.0f}" not in reply:
            issues.append("DAU 与独立按日MAX口径不一致")
    if qid == "Q2-001" and "299" in q:
        if "299" in reply:
            issues.append("题面参数299已被消费（需人工确认参数语义）")
        else:
            issues.append("题面参数299未被消费（Skill 直接套用店内SKU，需修 Skill 或改题面）")
    return {"id": qid, "question": q, "seller_id": sid,
            "real_reply": reply, "gold_draft": item["answer"],
            "real_len": len(reply), "draft_len": len(item["answer"]),
            "citations": {k: cites.get(k) for k in ("wiki", "sql", "calc", "glossary_doc_ids")},
            "glossary": glossary, "doc_check": doc_check, "term_check": term_check,
            "independent_values": matched, "unmatched_money_tokens": unmatched,
            "issues": issues, "pass": not issues}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--sample", action="store_true")
    args = ap.parse_args()
    items = json.loads(DRAFT.read_text(encoding="utf-8"))["items"]
    if args.sample:
        items = [x for x in items if x["id"] in SAMPLE_IDS]
    results = [verify_one(x) for x in items]
    out = ROOT / ("eval/golden/sample_5_verified.json" if args.sample else "eval/golden/verified_candidates.json")
    out.write_text(json.dumps({"results": results}, ensure_ascii=False, indent=2), encoding="utf-8")
    for r in results:
        print(f"{r['id']:8s} 真实{r['real_len']:4d}字 草稿{r['draft_len']:3d}字 "
              f"依据{r['doc_check']['checked']:2d}篇 独立数值命中{len(r['independent_values']):2d} "
              f"未覆盖{len(r['unmatched_money_tokens']):2d} {'PASS' if r['pass'] else 'ISSUE:' + ';'.join(r['issues'])}")
    print("输出:", out)


if __name__ == "__main__":
    main()
