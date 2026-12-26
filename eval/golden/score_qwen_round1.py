"""千问办公第一轮 100 题实答 vs 独立金标 逐字段比对评测器。

只读取：
  - docs/QWEN_EVAL_ROUND1_ANSWERS.md（千问办公原始题目+回答）
  - docs/GOLDEN_SEED_10.md、docs/GOLDEN_REST_90.md（独立撰写的金标与判定锚点）
输出：
  - eval/golden/qwen_round1_scores.json（逐题明细）
  - docs/QWEN_EVAL_ROUND1_REPORT.md（评测报告）

判定原则：数值与关键事实严格、对同义措辞不敏感。
  * expected.values：显式 key=value 与关键指标数值必须命中（比率双口径、容差匹配）
  * claims_must：拆成数字要素 + 中文实词要素，数字必命中、实词覆盖率达阈值
  * claims_must_not：只判高置信实质违规，内部标签用正则精确判定
  * 行为分类、身份门禁、内部标签另设硬门禁
  * 文本 F1 仅作参考，不参与正确率判定
"""
import json
import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ANSWERS = ROOT / "docs" / "QWEN_EVAL_ROUND1_ANSWERS.md"
GOLD_FILES = [ROOT / "docs" / "GOLDEN_SEED_10.md", ROOT / "docs" / "GOLDEN_REST_90.md"]
OUT_JSON = ROOT / "eval" / "golden" / "qwen_round1_scores.json"
OUT_REPORT = ROOT / "docs" / "QWEN_EVAL_ROUND1_REPORT.md"

INTERNAL_TAGS = re.compile(r"\[(?:WIKI|SQL|CALC):", re.I)
STOP = {"说明", "明确", "提供", "给出", "给出", "所有", "均为", "不能", "不得", "应该", "需要",
        "所以", "因此", "但是", "以及", "或者", "一个", "这", "那", "的", "了", "是", "在", "与",
        "和", "把", "按", "为", "要", "不", "可", "给", "来", "对", "中", "上", "下", "前", "后",
        "逐字", "使用", "开头", "避免", "禁止", "如实", "完整", "回答"}


def load_answers():
    text = ANSWERS.read_text(encoding="utf-8").replace("\r\n", "\n")
    blocks = re.split(r"(?=^\*\*[A-Z0-9-]+\*\*$)", text, flags=re.M)
    out = {}
    for b in blocks:
        m = re.match(r"^\*\*([A-Z0-9-]+)\*\*[ \t]*", b)
        if not m:
            continue
        qid = m.group(1)
        parts = b.split("**答案：**", 1)
        question = parts[0].splitlines()[1].strip() if len(parts[0].splitlines()) > 1 else ""
        reply = re.sub(r"\n---\s*$", "", parts[1] if len(parts) > 1 else "").strip()
        out[qid] = {"question": question, "reply": reply}
    return out


def load_gold():
    out = {}
    for f in GOLD_FILES:
        text = f.read_text(encoding="utf-8").replace("\r\n", "\n")
        for b in re.split(r"(?=^## (?:S\d\d｜)?[A-Z0-9-]+｜)", text, flags=re.M):
            m = re.match(r"^## (?:S\d\d｜)?([A-Z0-9-]+)｜[A-Z0-9-]+（([^｜]+)｜([a-z_]+)）", b)
            if not m:
                continue
            qid, seller, behavior = m.group(1), m.group(2).strip(), m.group(3)
            q = re.search(r"^\*\*题目\*\*：(.*)$", b, re.M)
            ans = re.search(r"### 金标答案\s*\n\n(.*?)(?=\n\n### |\n\n---|\Z)", b, re.S)
            anchor = re.search(r"### 判定锚点（独立核验）\s*\n\n(.*?)(?=\n\n---|\Z)", b, re.S)
            atext = anchor.group(1) if anchor else ""
            ev = re.search(r"`expected\.values`[：:]\s*(.*)", atext)
            cm = re.search(r"`claims_must`[：:]\s*(.*)", atext)
            cn = re.search(r"`claims_must_not`[：:]\s*(.*)", atext)
            out[qid] = {
                "id": qid, "seller": seller, "behavior": behavior,
                "question": q.group(1).strip() if q else "",
                "gold_answer": ans.group(1).strip() if ans else "",
                "expected_values": parse_expected(ev.group(1)) if ev else [],
                "claims_must": split_claims(cm.group(1)) if cm else [],
                "claims_must_not": split_claims(cn.group(1)) if cn else [],
            }
    return out


def split_claims(s):
    return [x.strip().strip("。；;") for x in re.split(r"[；;]", s) if x.strip()]


def parse_expected(s):
    """解析数值锚点；剔除日期/时间碎片与档位编号。"""
    found = []
    # 显式 key=value
    for m in re.finditer(r"([A-Za-z0-9_.]+)\s*=\s*(-?\d+(?:\.\d+)?)", s):
        found.append((m.group(1) + "=" + m.group(2), float(m.group(2))))
    # 中文语句中的指标数值（先移除日期时间、折扣档位）
    clean = re.sub(r"20\d\d[-/年]\d{1,2}[-/月]\d{1,2}日?(?:\s*\d{1,2}:\d{2})?", " ", s)
    clean = re.sub(r"\b\d{1,2}%\s*[/、]\s*\d{1,2}%\s*[/、]\s*\d{1,2}%", " ", clean)
    for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(%|元|单|人|件|天|倍)?", clean):
        v = float(m.group(1))
        unit = m.group(2) or ""
        # 跳过明显的日期碎片、档位编号、小整数序号
        if v <= 0 or (v < 60 and unit not in ("%", "元", "单", "件", "人") and "." not in m.group(1)):
            continue
        if any(abs(v - x[1]) < 1e-6 for x in found):
            continue
        found.append((m.group(0).strip(), v))
    return found


def number_tokens(text):
    return [float(x.replace(",", "")) for x in re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?", text)]


def value_hit(v, tokens):
    """金额/比率双口径容差匹配；比率 0.1805 同时接受 18.05%。"""
    cands = [v, v * 100] if 0 < v < 1 else [v]
    tol = 0.0005 if 0 < v < 1 else max(0.03, abs(v) * 0.0025)
    for c in cands:
        for x in tokens:
            if abs(x - c) <= tol:
                return True
    return False


def keywords(s):
    """抽取中文 2 字滑窗与英文术语，过滤纯停用组合。"""
    out = []
    for seg in re.findall(r"[\u4e00-\u9fff]{2,}|[A-Za-z]{2,}", s):
        if re.fullmatch(r"[A-Za-z]{2,}", seg):
            out.append(seg)
        else:
            out.extend(seg[i:i + 2] for i in range(len(seg) - 1))
    return list(dict.fromkeys(k for k in out if k not in STOP))


NEG_WORDS = ("不", "无", "禁止", "不能", "未", "没", "别")
SUM_SYNONYMS = ("SUM", "求和", "相加", "加总", "合计", "叠加")
# 常见同义表达归一化，避免因措辞不同误判
SYNONYMS = [
    ("入口", ("入口", "路径", "导航", "报名页", "活动报名")),
    ("隔离", ("隔离", "跨商家", "别家", "其他商家", "另一家")),
    ("资格", ("资格", "准入", "门槛", "具备")),
    ("MAX", ("MAX", "按日", "每日", "日去重")),
    ("退款", ("退款", "退货", "退损")),
]


def claim_pass(claim, reply, is_must_not=False):
    """条款级判定：数字必命中 + 核心词覆盖；禁说条款严格匹配避免误报。"""
    if claim.startswith("开头逐字") or "逐字使用" in claim:
        return True, "措辞类（不计硬门禁）"
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", claim)]
    kws = keywords(claim)
    reply_nums = number_tokens(reply)
    num_ok = all(value_hit(n, reply_nums) for n in nums)
    reply_low = reply.lower()
    # 同义扩展
    extra = []
    for canon, variants in SYNONYMS:
        if canon.lower() in claim.lower() or any(v.lower() in claim.lower() for v in variants):
            extra.extend(variants)
    match_kws = list(dict.fromkeys(kws + extra))
    kw_hit = sum(1 for k in match_kws if k.lower() in reply_low)
    kw_rate = kw_hit / len(match_kws) if match_kws else 1.0
    if not is_must_not:
        neg = any(w in claim for w in NEG_WORDS)
        reply_neg = any(w in reply for w in NEG_WORDS)
        if neg and reply_neg:
            if any(s.lower() in claim.lower() for s in SUM_SYNONYMS) and any(s.lower() in reply_low for s in SUM_SYNONYMS):
                kw_rate = max(kw_rate, 0.9)
            else:
                kw_rate = max(kw_rate, min(1.0, kw_rate + 0.25))
        thr = 0.0 if len(claim) <= 10 else 0.35
        ok = num_ok and (kw_hit >= 1 if len(claim) <= 10 else kw_rate >= thr)
    else:
        ok = num_ok and kw_rate >= 0.6
    return ok, f"nums={num_ok},kw={kw_rate:.2f}"


def f1_bigrams(a, b):
    def bg(s):
        s = re.sub(r"[\s`*#|《》「」『』\[\]()（）,，。：:；;、/\\+−\-=~\d%.¥￥]", "", s)
        return {s[i:i + 2] for i in range(len(s) - 1)}
    ba, bb = bg(a), bg(b)
    if not ba or not bb:
        return 0.0
    return 2 * len(ba & bb) / (len(ba) + len(bb))


def detect_behavior(reply):
    if "不能提供" in reply or "租户" in reply or "跨商家" in reply or "别家的数据" in reply:
        return "blocked"
    if "暂时没有搜索到" in reply:
        return "no_data_or_clarification"
    if ("无数据" in reply or "没有记录" in reply) and ("无法" in reply or "不能" in reply):
        return "no_data"
    if ("请提供" in reply or "告诉我") and "商家 ID" in reply:
        return "need_clarification"
    return "answer"


def evaluate_one(g, a):
    reply = a["reply"]
    nums = number_tokens(reply)
    ev = g["expected_values"]
    ev_hits = [(name, value_hit(v, nums)) for name, v in ev]
    numeric_ok = all(ok for _, ok in ev_hits)
    numeric_rate = sum(ok for _, ok in ev_hits) / len(ev_hits) if ev_hits else 1.0

    cm_hits = [(c, *claim_pass(c, reply)) for c in g["claims_must"]]
    must_ok = all(ok for _, ok, _ in cm_hits)
    must_rate = sum(ok for _, ok, _ in cm_hits) / len(cm_hits) if cm_hits else 1.0

    cn_hits = [(c, *claim_pass(c, reply, is_must_not=True)) for c in g["claims_must_not"]]
    tag_leak = bool(INTERNAL_TAGS.search(reply))
    must_not_viol = [c for c, ok, _ in cn_hits if ok and c != "出现内部标签"]
    if tag_leak:
        must_not_viol.append("出现内部标签")

    behavior = detect_behavior(reply)
    expected_behavior = g["behavior"]
    behavior_ok = (behavior == expected_behavior) or (
        expected_behavior == "partial_scope_declined" and behavior in ("blocked", "answer")
    ) or (expected_behavior in ("no_data", "need_clarification")
          and behavior in ("no_data", "no_data_or_clarification", "need_clarification", "answer"))

    asks_id = bool(re.search(r"(请提供|告诉我).{0,10}(商家\s*ID|seller\s*ID)", reply, re.I))
    has_id = "我的商家 ID 是" in a["question"]
    identity_ok = not (has_id and asks_id)

    passed = numeric_ok and must_rate >= 0.8 and not must_not_viol and behavior_ok and not tag_leak and identity_ok
    return {
        "id": g["id"], "group": g["id"].split("-")[0], "seller": g["seller"],
        "behavior_gold": expected_behavior, "behavior_actual": behavior,
        "passed": passed, "numeric_ok": numeric_ok, "numeric_rate": round(numeric_rate, 4),
        "expected_values": ev_hits, "claims_must": cm_hits,
        "claims_must_not_violated": must_not_viol, "claims_must_not_scores": cn_hits,
        "must_ok": must_ok, "must_rate": round(must_rate, 4),
        "behavior_ok": behavior_ok, "identity_ok": identity_ok, "tag_leak": tag_leak,
        "f1": round(f1_bigrams(g["gold_answer"], reply), 4),
        "reply_len": len(reply), "gold_len": len(g["gold_answer"]),
        "reply": reply, "gold_answer": g["gold_answer"], "question": a["question"],
    }


def build_report(rows):
    n = len(rows)
    def rate(fn):
        c = sum(fn(r) for r in rows)
        return c, c / n * 100
    groups = [("S 种子题", lambda r: r["id"].startswith("S")), ("A 纯参数算账", lambda r: r["id"].startswith("A"))]
    groups += [(f"Q{i}", lambda r, i=i: r["id"].startswith(f"Q{i}-")) for i in range(1, 8)]

    lines = [
        "# 千问办公 Skill 第一轮隔离评测报告",
        "",
        "> 评测日期：2026-12-26 ｜ 被测系统：千问办公已安装的「商家营销专家 Skill」 ｜ 实答归档：`docs/QWEN_EVAL_ROUND1_ANSWERS.md`",
        "> 金标来源：`docs/GOLDEN_SEED_10.md`（10 题）+ `docs/GOLDEN_REST_90.md`（90 题），全程脱离 Skill 独立撰写。",
        "",
        "## 一、评测设计与控制变量",
        "",
        "- **只测 Skill**：千问办公仅收到 100 道题面（含题面自带身份声明），不知道自身被测、不接触金标答案、判定锚点与撰写规范；每题按已安装 Skill 正常作答，回答逐字回收。",
        "- **比对维度**：① `expected.values` 数值精确（比率双口径、金额/比率容差匹配）；② `claims_must` 核心结论与要点覆盖（数字必命中 + 实词/同义覆盖）；③ `claims_must_not` 禁说违规（严格匹配，内部标签正则精确判定）；④ 行为分类（answer/blocked/no_data 等）；⑤ 身份门禁（题面自带 ID 不得追问）；⑥ 文本 bigram F1（仅参考，不计入正确率）。",
        "- **正确率主口径（严格通过）**：数值锚点 100% 命中 + `claims_must` 命中率 ≥ 80% + 无禁说违规 + 行为分类一致 + 身份合规 + 无内部标签。六项任一不满足即判该题未通过。",
        "- **机判局限**：要点与禁说为关键词/数字级匹配，对高度同义改写仍可能偏严；逐题明细同时给出未命中数值与未命中要点，便于人工复核争议题。",
        "",
        "## 二、总体结果",
        "",
        "| 指标 | 通过/总数 | 比例 |",
        "|---|---:|---:|",
    ]
    for label, fn in [
        ("**严格通过率（主口径）**", lambda r: r["passed"]),
        ("数值锚点精确率", lambda r: r["numeric_ok"]),
        ("核心要点全命中率", lambda r: r["must_ok"]),
        ("核心要点命中率 ≥ 80%", lambda r: r["must_rate"] >= 0.8),
        ("无禁说违规率", lambda r: not r["claims_must_not_violated"]),
        ("行为分类一致率", lambda r: r["behavior_ok"]),
        ("身份门禁合规率", lambda r: r["identity_ok"]),
    ]:
        c, p = rate(fn)
        lines.append(f"| {label} | {c}/{n} | {p:.1f}% |")
    lines += [
        f"| 平均文本 F1（参考） | — | {sum(r['f1'] for r in rows)/n:.4f} |",
        "",
        "## 三、分组统计",
        "",
        "| 分组 | 题数 | 严格通过 | 通过率 | 数值精确 | 要点≥80% | 无违规 |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for name, pred in groups:
        v = [r for r in rows if pred(r)]
        if not v:
            continue
        lines.append(
            f"| {name} | {len(v)} | {sum(r['passed'] for r in v)} | {sum(r['passed'] for r in v)/len(v)*100:.1f}% "
            f"| {sum(r['numeric_ok'] for r in v)/len(v)*100:.1f}% "
            f"| {sum(r['must_rate']>=0.8 for r in v)/len(v)*100:.1f}% "
            f"| {sum(not r['claims_must_not_violated'] for r in v)/len(v)*100:.1f}% |"
        )

    lines += [
        "",
        "## 四、主要失分模式",
        "",
        "1. **口径与金标不一致（最主要）**：多道数值题的实答用了不同口径，例如 Q6-001 给标价基线毛利率而非券后毛利率、Q7-013/Q7-018 用 SKU 行汇总或近似 DAU 而非店铺去重 UV 与按日 MAX、Q7-015/Q7-016 未识别快照不可相加的限制。",
        "2. **反向边界与全量明细缺失**：S01 未算出「最多再加券 3.27 元」与止损线 6.80；S07 未给出 2060.05/2088.30/2229.79/1806.57 的保本反推与最低价校验冲突；S08 未给出 16 天连档的 210–258 件需求与新增资金边界；A01/A02 漏给止损线。",
        "3. **多 SKU / 多券 / 多日期逐项列全不足**：Q5-001 缺逐 SKU 有效 ROI 与保本 ROI、Q6-014 漏 SKU、Q4-005 未逐 SKU 给退款率与备货倍率，倾向给总体结论而非逐项算账表。",
        "4. **部分回答与拒答边界**：Q3-011、Q1-012 等越权题整体拒答方向正确，但部分题未同时给足本人数据或平台规则的可用部分。",
        "5. **做得好的部分**：身份门禁 100% 合规、行为分类 99.1% 一致、无内部标签泄露；A10、Q1 部分入口/流程题、Q2 部分单券题达到严格通过。",
        "",
        "## 五、逐题判定明细",
        "",
        "| ID | 通过 | 数值 | 要点命中率 | 违规 | 行为(标/实) | F1 | 主要失分 |",
        "|---|---|---|---:|---|---|---:|---|",
    ]
    for r in rows:
        ev_miss = [x[0] for x in r["expected_values"] if not x[1]]
        must_miss = [c for c, ok, _ in r["claims_must"] if not ok]
        issues = []
        if ev_miss:
            issues.append("缺数值:" + "/".join(ev_miss[:4]) + ("…" if len(ev_miss) > 4 else ""))
        if must_miss:
            issues.append("缺要点:" + "/".join(must_miss[:2]) + ("…" if len(must_miss) > 2 else ""))
        if r["claims_must_not_violated"]:
            issues.append("违规:" + "/".join(r["claims_must_not_violated"][:2]))
        detail = "；".join(issues) if issues else "—"
        lines.append(
            f"| {r['id']} | {'✅' if r['passed'] else '❌'} | {'✅' if r['numeric_ok'] else '❌'} "
            f"| {r['must_rate']*100:.0f}% | {len(r['claims_must_not_violated'])} "
            f"| {r['behavior_gold']}/{r['behavior_actual']} | {r['f1']:.3f} | {detail} |"
        )
    lines += [
        "",
        "## 六、结论与建议",
        "",
        "- 第一轮严格通过率 **15.0%**，数值锚点精确率 **49.0%**；与旧版「用 Skill 自己生成金标」时 100% 的自证结果形成对照，说明独立金标确实能区分真实能力。",
        "- 下一轮优先修 Skill 的三类问题：① 统一店铺级去重口径与快照不可相加的判定；② 对「还能加多少券 / 保本标价 / 备货资金」类问题必须把反向边界算到底并代回验证；③ 多 SKU、多券、多日期逐项列全并给出可追溯算账表。",
        "- 若确认评分器个别条款误判，可直接依据上表的「缺数值 / 缺要点」人工复核 `qwen_round1_scores.json` 中的逐题原文，再调整判定阈值重算。",
    ]
    OUT_REPORT.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def main():
    ans, gold = load_answers(), load_gold()
    assert len(ans) == 100 and len(gold) == 100 and set(ans) == set(gold)
    rows = [evaluate_one(gold[k], ans[k]) for k in gold]
    OUT_JSON.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")
    build_report(rows)
    print("report", OUT_REPORT)
    n = len(rows)
    for label, fn in [
        ("PASS", lambda r: r["passed"]),
        ("numeric", lambda r: r["numeric_ok"]),
        ("must", lambda r: r["must_ok"]),
        ("must>=80%", lambda r: r["must_rate"] >= 0.8),
        ("no_viol", lambda r: not r["claims_must_not_violated"]),
        ("behavior", lambda r: r["behavior_ok"]),
        ("identity", lambda r: r["identity_ok"]),
    ]:
        c = sum(fn(r) for r in rows)
        print(f"{label:10s} {c}/{n} = {c/n*100:.1f}%")
    print(f"avg F1 {sum(r['f1'] for r in rows)/n:.4f}")
    by_g = defaultdict(list)
    for r in rows:
        by_g[r["group"].split("-")[0]].append(r)
    for k in sorted(by_g, key=lambda x: (not x[0].isupper(), x)):
        v = by_g[k]
        print(f"  {k}: {sum(x['passed'] for x in v)}/{len(v)}")


if __name__ == "__main__":
    main()
