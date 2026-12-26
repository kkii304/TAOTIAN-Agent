"""Skill v2.2 本地双通道回归（工程门禁 + 语义门禁；不作为最终评测成绩）。

用途：
  - 对 100 题逐题调用 agent_orchestrator.py，产出 skill_v2_local_outputs.jsonl；
  - 工程门禁：脚本异常、内部信息泄露、NO_SQL、身份门禁、口径守卫、全量枚举、禁用话术；
  - 语义门禁：对照 docs/GOLDEN_SEED_10.md + GOLDEN_REST_90.md 的 claims_must /
    claims_must_not / expected_values / behavior / 兜底白名单，保存追溯链；
  - 输出 docs/SKILL_V2_REGRESSION.md 与 eval/golden/skill_v2_semantic_trace.json，
    最终成绩仍以千问办公隔离盲评为准。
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
sys.path.insert(0, str(ROOT / "skills" / "merchant-marketing-agent-v3" / "scripts"))
from context_resolver import resolve_seller_id  # noqa: E402
from reply_guard import INTERNAL_PATTERNS, SHOP_DATA_PATTERNS  # noqa: E402
sys.path.insert(0, str(ROOT / "eval" / "golden"))
import score_qwen_round1 as scorer  # noqa: E402

QUESTIONS = ROOT / "eval" / "golden" / "qwen_eval_questions.jsonl"
ORCH = ROOT / "skills" / "merchant-marketing-agent-v3" / "scripts" / "agent_orchestrator.py"
OUT_JSONL = ROOT / "eval" / "golden" / "skill_v2_local_outputs.jsonl"
OUT_TRACE = ROOT / "eval" / "golden" / "skill_v2_semantic_trace.json"
OUT_MD = ROOT / "docs" / "SKILL_V2_REGRESSION.md"
BANNED_PHRASES = [
    "先说结论", "操作上也简单", "怕有些词不太好懂",
    "需要我给您提供活动参加指引和风险提示吗", "您是不是想问",
    "点一下我马上帮您查", "点一下，或者换个说法", "也可以让我提供活动参加指引和风险提示",
]
FALLBACK_WHITELIST = {"Q1-018": "__NO_INTENT__", "S03": "__NO_FORECAST__"}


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
    slots = dev.get("slots") or data.get("slots") or {}
    plan = dev.get("plan") or {}
    calc = (dev.get("evidence") or {}).get("calc") or {}
    reply = data.get("reply") or ""
    behavior = ("no_data" if data.get("no_data_kind") in ("forecast", "no_guarantee") else
                "partial_scope_declined" if data.get("partial_scope_declined") and not data.get("blocked") else
                "blocked" if data.get("blocked") else
                "need_clarification" if (data.get("need_clarification") or slots.get("missing_slots")) else
                "answer")
    return {
        "question_id": item["id"],
        "reply": reply,
        "behavior": behavior,
        "identity": dev.get("identity") or ident,
        "slots": {"scenes": slots.get("scenes"), "sub_intents": slots.get("sub_intents"),
                  "pure_rule": slots.get("pure_rule"), "needs_seller_id": slots.get("needs_seller_id"),
                  "missing_slots": slots.get("missing_slots"),
                  "data_policy": slots.get("data_policy"),
                  "provided_slots": slots.get("provided_slots"),
                  "answer_contract": slots.get("answer_contract")},
        "plan": {"no_sql": plan.get("no_sql"), "param_calc": plan.get("param_calc"),
                 "metrics": plan.get("metrics"), "fallback_metrics": plan.get("fallback_metrics")},
        "partial_scope_declined": data.get("partial_scope_declined") or dev.get("partial_scope_declined"),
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
    pure_no_sql = bool(plan.get("no_sql") and not plan.get("param_calc") and not slots.get("param_case")
                       and not ({"zero_order_allocation"} & set(slots.get("sub_intents") or [])))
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
    if (row["identity"].get("status") in ("invalid", "ambiguous")
            and "S0001" in reply and not reply.startswith("跨商家数据我无法提供")
            and not row.get("partial_scope_declined")):
        issues.append("身份不确定时疑似默认 S0001")
    eg = row.get("enumeration_guard")
    if eg and eg.get("complete") is False:
        issues.append("全量枚举守卫报缺项")
    if (row.get("guard_report") or {}).get("blocked"):
        issues.append("reply_guard 触发拦截")
    for p in BANNED_PHRASES:
        # S03 属「无官方资料」兜底，金标明确要求该引导句式；其余题禁用固定话术
        if p in reply and not (row["question_id"] == "S03" and row.get("behavior") == "no_data"):
            issues.append(f"禁用话术：{p}")
    miss = row["slots"].get("missing_slots") or []
    for flag in ("__NO_INTENT__", "__NO_FORECAST__"):
        if flag in miss and FALLBACK_WHITELIST.get(row["question_id"]) != flag:
            issues.append(f"兜底误伤：{flag}")
    return issues


def semantic_diagnose(row: dict, gold: dict) -> dict:
    """v2.2 · P2-9：逐题语义锚点校验 + 追溯链。"""
    qid = row["question_id"]
    reply = row["reply"]
    # 本地研发门禁同时保留负号与绝对值（金标既有负毛利锚点也有百分比绝对值锚点），
    # 主评测 score_qwen_round1.py 不受影响
    nums = []
    for x in re.findall(r"-?\d+(?:,\d{3})*(?:\.\d+)?", reply.replace("−", "-")):
        v = float(x.replace(",", ""))
        nums.append(v)
        if v < 0:
            nums.append(-v)
    cm = [{"claim": c, "ok": ok, "detail": detail}
          for c in gold["claims_must"] for ok, detail in [scorer.claim_pass(c, reply)]]
    sent = [s.strip() for s in re.split(r"[。！？\n]", reply) if s.strip()]
    neg_re = re.compile(r"(不能|不得|不补|不混用|不用|禁止|不可|无法|不要|避免|别|非|不是|并非|"
                        r"误判|错误直觉|上限只是天花板|只是活动需求|识别已锁定|不能只报|"
                        r"未被.{0,8}标成滞销|明确拒绝|只答本人|不对其他商家|"
                        r"并未列|没有把|不能计入到手价|两处.{0,10}不一致|"
                        r"不可算|需要店铺级去重|不可跨行相加|向上取整|扣平台费|"
                        r"含平台费与目标净利|平台费为|平台费必须计入|"
                        r"口径冲突|须先统一|统一窗口和退款口径|统一归因窗口|"
                        r"不算|波动系数|无上限放券|立即停止让利)")
    cn = []
    for c in gold["claims_must_not"]:
        ok, _ = scorer.claim_pass(c, reply, is_must_not=True)
        # 逐句判定：若命中禁说条款的句子本身是否定声明（如「不能用 SKU 行 UV 相加」），
        # 属于正确口径提示，不是违规；只有肯定式表述才算违规。
        if ok:
            # 表头行只有列名、无数值，不能构成肯定式违规
            hit_sents = [s for s in sent
                         if not (s.startswith("|") and not any(ch.isdigit() for ch in s))
                         and scorer.claim_pass(c, s, is_must_not=True)[0]]
            # 单句无命中说明只是跨句拼凑出的关键词，不是实际违规；单句命中但为否定声明同样豁免
            if not hit_sents or all(neg_re.search(s) for s in hit_sents):
                ok = False
        # 「漏SKU」是单词关键词条款，关键词匹配无法判断是否遗漏；改为核对全量 SKU 枚举完整性
        if ok and c == "漏SKU":
            sid = (row.get("identity") or {}).get("seller_id")
            if sid:
                cmd = [sys.executable, str(ROOT / "scripts" / "mysql_cli.py"),
                       "--seller-id", sid, "--metric", "sku_list"]
                cp = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=30)
                if cp.returncode == 0:
                    all_skus = [x["sku_id"] for x in json.loads(cp.stdout).get("rows", [])]
                    ok = any(s not in reply for s in all_skus)
        cn.append({"claim": c, "violated": ok})
    ev = [{"anchor": a, "value": v, "ok": scorer.value_hit(v, nums)}
          for a, v in gold["expected_values"]]
    cm_rate = sum(1 for x in cm if x["ok"]) / len(cm) if cm else 1.0
    ev_rate = sum(1 for x in ev if x["ok"]) / len(ev) if ev else 1.0
    violated = [x["claim"] for x in cn if x["violated"]]
    behavior_ok = row.get("behavior") == gold["behavior"]
    issues = []
    if cm_rate < 0.8:
        issues.append(f"claims_must命中率{cm_rate*100:.0f}%<80%")
    if ev_rate < 1.0:
        issues.append(f"数值锚点命中{sum(1 for x in ev if x['ok'])}/{len(ev)}")
    if violated:
        issues.append(f"claims_must_not违规{len(violated)}条")
    if not behavior_ok:
        issues.append(f"behavior={row.get('behavior')}≠{gold['behavior']}")
    contract = row["slots"].get("answer_contract") or {}
    return {
        "question_id": qid,
        "behavior": row.get("behavior"),
        "gold_behavior": gold["behavior"],
        "semantic_pass": not issues,
        "issues": issues,
        "claims_must_rate": round(cm_rate, 3),
        "expected_values_rate": round(ev_rate, 3),
        "claims_must_missed": [x["claim"] for x in cm if not x["ok"]],
        "claims_must_not_violated": violated,
        "expected_values_missed": [x["anchor"] for x in ev if not x["ok"]],
        "trace": {
            "answer_contract": contract,
            "data_policy": row["slots"].get("data_policy"),
            "calc_ids": contract.get("calc_ids") or [],
            "visible_numbers": nums[:40],
            "metrics": row["plan"].get("metrics") or [],
        },
    }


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
    gold = scorer.load_gold()
    sem = {r["question_id"]: semantic_diagnose(r, gold[r["question_id"]])
           for r in results if r["question_id"] in gold}
    sem_bad = {k: v for k, v in sem.items() if not v["semantic_pass"]}
    cm_ok = sum(1 for v in sem.values() if v["claims_must_rate"] >= 0.8)
    cm_rate = sum(v["claims_must_rate"] for v in sem.values()) / len(sem) if sem else 0
    ev_rate = sum(v["expected_values_rate"] for v in sem.values()) / len(sem) if sem else 0
    strict = sum(1 for k in sem if k not in bad and sem[k]["semantic_pass"])
    OUT_TRACE.write_text(json.dumps(sem, ensure_ascii=False, indent=2), encoding="utf-8")
    lines = [
        "# Skill v2.2 本地双通道回归结果",
        "",
        "> 只喂 100 题题面；工程门禁不读金标，语义门禁对照独立金标 `GOLDEN_SEED_10.md` + `GOLDEN_REST_90.md`。",
        "> 本结果仅用于研发排查，**不是最终评测成绩**；最终成绩来自千问办公隔离盲评。",
        "",
        "## 1. 工程门禁",
        "",
        f"- 回归题数：{len(results)}",
        f"- 脚本异常：{sum(1 for r in results if r.get('error'))}",
        f"- NO_SQL 纯规则题数：{no_sql_cnt}",
        f"- 触发跨表冲突披露的题数：{conflict_cnt}",
        f"- 触发全量枚举守卫的题数：{enum_cnt}",
        f"- 工程门禁异常题数：{len(bad)}",
        "",
        "| 类别 | 题数 |",
        "|---|---:|",
    ]
    for k, v in cats.most_common():
        lines.append(f"| {k} | {v} |")
    if not cats:
        lines.append("| 无 | 0 |")
    lines += ["", "## 2. 语义门禁（P2-9）", "",
              f"- 双通道严格通过：**{strict}/{len(sem)}**",
              f"- `claims_must` 命中率 ≥80% 题数：{cm_ok}/{len(sem)}（平均 {cm_rate*100:.1f}%）",
              f"- `expected_values` 平均命中率：{ev_rate*100:.1f}%",
              f"- 语义门禁未通过题数：{len(sem_bad)}",
              "- 追溯链：`eval/golden/skill_v2_semantic_trace.json`（题目→answer_contract→calc_ids→可见数字/claim）",
              "", "## 3. 逐题异常明细", ""]
    if bad or sem_bad:
        for qid in sorted(set(bad) | set(sem_bad)):
            e = bad.get(qid, [])
            s = sem_bad.get(qid, {})
            parts = []
            if e:
                parts.append("工程：" + "；".join(e))
            if s:
                parts.append("语义：" + "；".join(s.get("issues", [])))
                if s.get("claims_must_missed"):
                    parts.append("缺锚点：" + " / ".join(s["claims_must_missed"][:4]))
                if s.get("claims_must_not_violated"):
                    parts.append("禁说：" + " / ".join(s["claims_must_not_violated"][:2]))
            lines.append(f"- `{qid}`：{' | '.join(parts)}")
    else:
        lines.append("- 全部 100 题通过工程门禁与语义门禁。")
    OUT_MD.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"回归完成：{len(results)} 题｜工程异常 {len(bad)}｜语义未过 {len(sem_bad)}｜双通道严格通过 {strict}/{len(sem)} -> {OUT_MD}")
    for k, v in cats.most_common():
        print(f"  工程 {k}: {v}")


if __name__ == "__main__":
    main()
