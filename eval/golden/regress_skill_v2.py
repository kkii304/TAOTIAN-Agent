"""Skill v2 本地工程回归（只喂题面，不读金标答案，不作为最终成绩）。

用途：
  - 对 100 题逐题调用 agent_orchestrator.py，产出 skill_v2_local_outputs.jsonl；
  - 校验工程门禁（脚本异常、内部信息泄露、NO_SQL、身份门禁、口径守卫、全量枚举）；
  - 输出 docs/SKILL_V2_REGRESSION.md 供研发排查，最终成绩仍以千问办公隔离盲评为准。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "skills" / "merchant-marketing-agent" / "scripts"))
from context_resolver import resolve_seller_id  # noqa: E402
from reply_guard import INTERNAL_PATTERNS, SHOP_DATA_PATTERNS  # noqa: E402

QUESTIONS = ROOT / "eval" / "golden" / "qwen_eval_questions.jsonl"
ORCH = ROOT / "skills" / "merchant-marketing-agent" / "scripts" / "agent_orchestrator.py"
OUT_JSONL = ROOT / "eval" / "golden" / "skill_v2_local_outputs.jsonl"
OUT_MD = ROOT / "docs" / "SKILL_V2_REGRESSION.md"


def run_one(item: dict) -> dict:
    q = item["input"]
    ident = resolve_seller_id(q)
    cmd = [sys.executable, str(ORCH), "--query", q, "--out", "json"]
    if ident["seller_id"] and ident["status"] == "ok":
        cmd += ["--seller-id", ident["seller_id"]]
    try:
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=90)
        if r.returncode != 0:
            return {"question_id": item["id"], "error": (r.stderr or r.stdout).strip()[:400]}
        data = json.loads(r.stdout)
    except Exception as e:
        return {"question_id": item["id"], "error": f"{type(e).__name__}: {e}"}
    dev = data.get("developer") or {}
    slots = dev.get("slots") or {}
    plan = dev.get("plan") or {}
    calc = (dev.get("evidence") or {}).get("calc") or {}
    reply = data.get("reply") or ""
    return {
        "question_id": item["id"],
        "reply": reply,
        "identity": dev.get("identity") or ident,
        "slots": {"scenes": slots.get("scenes"), "sub_intents": slots.get("sub_intents"),
                  "pure_rule": slots.get("pure_rule"), "needs_seller_id": slots.get("needs_seller_id"),
                  "missing_slots": slots.get("missing_slots")},
        "plan": {"no_sql": plan.get("no_sql"), "param_calc": plan.get("param_calc"),
                 "metrics": plan.get("metrics"), "fallback_metrics": plan.get("fallback_metrics")},
        "guard_report": (dev.get("citations") or {}).get("guard_report"),
        "enumeration_guard": calc.get("enumeration_guard"),
        "cli_conflicts": len((dev.get("fusion") or {}).get("cli_conflicts") or []),
        "has_calc": bool(calc.get("pricing")),
    }


def diagnose(row: dict) -> list[str]:
    issues = []
    if row.get("error"):
        return [f"脚本异常：{row['error'][:120]}"]
    reply = row["reply"]
    for p, label in INTERNAL_PATTERNS:
        if re.search(p, reply, re.I):
            issues.append(f"内部信息泄露：{label}")
            break
    slots, plan = row["slots"], row["plan"]
    if plan.get("no_sql") and not slots.get("pure_rule") and not slots.get("sub_intents"):
        issues.append("NO_SQL 判定异常")
    pure_no_sql = bool(plan.get("no_sql") and not plan.get("param_calc") and not slots.get("param_case"))
    if pure_no_sql:
        for p, label in SHOP_DATA_PATTERNS:
            if re.search(p, reply, re.I):
                issues.append(f"纯规则题越权店铺数据：{label}")
                break
        if plan.get("metrics"):
            issues.append("纯规则题 plan.metrics 非空")
    # 身份门禁：题面已给唯一身份时不得追问 ID
    if row["identity"].get("seller_id") and "麻烦先提供一下您的商家 ID" in reply:
        issues.append("已给身份仍追问商家 ID")
    if row["identity"].get("status") in ("invalid", "ambiguous") and "S0001" in reply:
        issues.append("身份不确定时疑似默认 S0001")
    eg = row.get("enumeration_guard")
    if eg and eg.get("complete") is False:
        issues.append("全量枚举守卫报缺项")
    if (row.get("guard_report") or {}).get("blocked"):
        issues.append("reply_guard 触发拦截")
    return issues


def main():
    items = [json.loads(l) for l in QUESTIONS.read_text(encoding="utf-8").splitlines() if l.strip()]
    results = []
    with ThreadPoolExecutor(max_workers=6) as pool:
        futs = {pool.submit(run_one, it): it["id"] for it in items}
        for fut in as_completed(futs):
            results.append(fut.result())
    results.sort(key=lambda x: x["question_id"])
    with OUT_JSONL.open("w", encoding="utf-8") as f:
        for r in results:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    issues = {r["question_id"]: diagnose(r) for r in results}
    bad = {k: v for k, v in issues.items() if v}
    cats = Counter(x for vs in bad.values() for x in vs)
    no_sql_cnt = sum(1 for r in results if r.get("plan", {}).get("no_sql"))
    conflict_cnt = sum(1 for r in results if r.get("cli_conflicts", 0) > 0)
    enum_cnt = sum(1 for r in results if r.get("enumeration_guard"))
    lines = [
        "# Skill v2 本地工程回归结果",
        "",
        "> 只喂 100 题题面，不读金标答案；本结果仅用于工程门禁排查，**不是最终评测成绩**。",
        "> 最终成绩来自千问办公第二轮隔离盲评。",
        "",
        f"- 回归题数：{len(results)}",
        f"- 脚本异常：{sum(1 for r in results if r.get('error'))}",
        f"- NO_SQL 纯规则题数：{no_sql_cnt}",
        f"- 触发跨表冲突披露的题数：{conflict_cnt}",
        f"- 触发全量枚举守卫的题数：{enum_cnt}",
        f"- 工程门禁异常题数：{len(bad)}",
        "",
        "## 门禁问题分类",
        "",
        "| 类别 | 题数 |",
        "|---|---:|",
    ]
    for k, v in cats.most_common():
        lines.append(f"| {k} | {v} |")
    if not cats:
        lines.append("| 无 | 0 |")
    lines += ["", "## 逐题异常明细", ""]
    if bad:
        for qid, vs in sorted(bad.items()):
            lines.append(f"- `{qid}`：{'；'.join(vs)}")
    else:
        lines.append("- 全部 100 题通过工程门禁。")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"回归完成：{len(results)} 题，工程门禁异常 {len(bad)} 题 -> {OUT_MD}")
    for k, v in cats.most_common():
        print(f"  {k}: {v}")


if __name__ == "__main__":
    main()
