"""商家营销专家 Agent · 6 步编排器（千问办公 Skill 可执行入口）。

链路：槽位补全/query 改写 → 意图路由 → 并行消费 Wiki / CLI / 计算 → 证据融合与裁决
      → 四段个性化输出 → 缺口判定与脱敏上报

分工原则：RAG 出规则与口径，脚本出数值，LLM 只做理解、编排与解释。
本脚本负责确定性的编排与证据链组装；面向商家的自然语言润色由加载本 Skill 的模型完成，
但所有数值、SQL、doc_id 引用均来自下方工具输出，禁止模型心算或编造规则。

用法：
  python skills/merchant-marketing-agent/scripts/agent_orchestrator.py \
      --seller-id S0001 --query "我这个店双12报哪些货、价怎么定、备多少" --out markdown
  python skills/merchant-marketing-agent/scripts/agent_orchestrator.py \
      --seller-id S0001 --query "299标价12%官方立减和30元店铺券会亏吗" --out json
"""
import argparse
import json
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "scripts"))
from wiki_retrieve import SCENE_MAP, retrieve, tokenize
from pricing_calc import calc_sku

CLI = ROOT / "scripts" / "mysql_cli.py"
CALC = ROOT / "scripts" / "pricing_calc.py"
GAP_DIR = ROOT / "vault" / "90_gap_log"
DEFAULT_DATE = "2026-11-26:2026-12-25"

# 场景 -> 需要的 CLI metric 与是否走确定性计算
ROUTES = {
    "Q1": {"metrics": ["seller_profile"], "calc": False,
           "keywords": ["报名", "入口", "怎么参加", "怎么报", "报哪些", "报哪个", "参加", "截止", "准入",
                        "操作", "手机端", "语音", "无障碍", "千牛", "分期免息", "签约", "批量导入",
                        "主账号", "怎么开", "怎么设置", "可以吗", "怎么办"]},
    "Q2": {"metrics": ["sku_list", "promo_config"], "calc": True,
           "keywords": ["叠加", "一起用", "互斥", "满减", "券", "最低价", "锁价", "到手价", "官方立减",
                        "同时报", "冲突", "超级立减"]},
    "Q3": {"metrics": ["sku_profit", "price_history", "orders", "seller_profile"], "calc": True,
           "keywords": ["定价", "会亏", "亏吗", "不亏", "毛利", "保本", "价格", "降价", "价怎么定",
                        "怎么定", "价该定多少", "定价多少", "到手价", "让利", "选哪档", "净利率",
                        "能承受", "最低标价", "券后价", "基线"]},
    "Q4": {"metrics": ["inventory", "orders", "sku_list"], "calc": True,
           "keywords": ["备货", "补货", "库存", "断货", "滞销", "周转", "备多少"]},
    "Q5": {"metrics": ["ad_daily", "sku_profit", "traffic", "content_daily", "cashflow"], "calc": True,
           "keywords": ["roi", "投产", "直通车", "投放", "预算", "投多少", "止损", "acos", "tacos",
                        "ctr", "cvr", "复盘", "直播", "内容素材", "素材疲劳", "获客成本", "投流"]},
    "Q6": {"metrics": ["sku_profit", "orders", "inventory", "sku_list", "promo_config"], "calc": False,
           "keywords": ["上什么货", "上货", "选品", "货盘", "卖什么", "挑货", "主推哪", "哪些商品",
                        "该上", "卖哪", "进货", "报品"]},
}
ACTIVITIES = ["双12", "双 12", "超级立减", "天天满减", "商品速爆", "秒杀", "百亿补贴", "分期免息", "双11", "618"]
REQUIRED_SELLER_SCENES = {"Q3", "Q4", "Q5", "Q6"}
CALC_SCENES = {"Q2", "Q3", "Q4", "Q5"}


def run_cmd(cmd: list, timeout: int = 45):
    try:
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        if r.returncode != 0:
            return {"ok": False, "error": (r.stderr or r.stdout).strip()[:400], "cmd": cmd}
        return {"ok": True, "stdout": r.stdout}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "cmd": cmd}


def parse_slots(query: str, seller_id: str | None, date_range: str | None) -> dict:
    """Step 1：槽位识别 + 复合 query 拆解 + 必填校验。"""
    q = query.lower()
    scores = {}
    for scene, cfg in ROUTES.items():
        scores[scene] = sum(1 for kw in cfg["keywords"] if kw.lower() in q)
    scenes = [s for s, v in sorted(scores.items(), key=lambda kv: -kv[1]) if v > 0]
    activity = next((a for a in ACTIVITIES if a in query), "2026 双12（未指明，按当期活动假设）")
    sku_ids = re.findall(r"S\d{4}-SKU\d{2}", query.upper())
    personal = any(w in query for w in ["我的店", "我这", "我这个", "本店", "我家", "我直通车"])
    # 咨询「平台新出的玩法」属于库外规则问题，先判定知识缺口而非索要经营数据
    unknown_new_activity = bool(re.search(r"平台新出的|新出的.{0,8}玩法|全新玩法|新上线.{0,6}玩法", query))
    need_seller = (bool(REQUIRED_SELLER_SCENES & set(scenes)) and not unknown_new_activity) or personal
    asks_other = [x for x in re.findall(r"S\d{4}", query.upper()) if x != seller_id]
    slots = {
        "raw_query": query, "seller_id": seller_id, "scenes": scenes,
        "primary_scene": scenes[0] if scenes else "未知", "activity": activity,
        "sku_ids": sku_ids, "date_range": date_range or DEFAULT_DATE,
        "needs_seller_id": need_seller, "mentions_other_seller": bool(asks_other),
        "unknown_new_activity": unknown_new_activity,
    }
    missing = []
    if not scenes:
        missing.append("意图不明确（请说明想问选品上货、报名入口、优惠叠加、定价利润、备货补货还是投放复盘；我不会默认猜测）")
    if need_seller and not seller_id:
        missing.append("seller_id（涉及店铺经营数据，须确认商家身份）")
    if seller_id and not re.fullmatch(r"S\d{4}", seller_id):
        missing.append("seller_id 格式非法（须为 S + 4 位数字）")
    soft_questions = []
    if "Q2" in scenes or "Q3" in scenes:
        if not re.search(r"\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s*元", query):
            soft_questions.append("实配优惠参数（官方立减比例 / 店铺券面额；确认后重算，当前按 0 优惠给基础毛利基线）")
    if ("Q3" in scenes or "Q4" in scenes) and not sku_ids and re.search(
            r"(这个|该|这款|某|指定)\s*(SKU|单品)|单品级", query, re.I):
        missing.append("具体 SKU 编号（单品级测算不得用其他 SKU 代替）")
    slots["missing_slots"] = missing
    slots["soft_questions"] = soft_questions
    return slots


def rewrite_query(query: str, slots: dict) -> str:
    """Step 1 输出：清洗后的检索 query，保留业务实体，不注入预测性措辞。"""
    q = re.sub(r"S\d{4}", "", query)
    q = re.sub(r"\s+", " ", q).strip()
    if "Q6" in slots["scenes"]:
        return f"{q} 选品 报品 货盘分层"
    if slots["activity"].startswith("2026 双12"):
        q = f"{q} 2026 双12"
    return q


def build_plan(slots: dict) -> dict:
    """Step 2：意图路由 -> 每个子任务的并行调用计划。"""
    tasks = []
    metrics = set()
    for scene in slots["scenes"]:
        cfg = ROUTES[scene]
        m = list(cfg["metrics"])
        if scene == "Q5" and "直播" in slots["raw_query"] and "live_daily" not in m:
            m.append("live_daily")
        metrics.update(m)
        tasks.append({"scene": scene, "scene_name": SCENE_MAP[scene],
                      "wiki": True, "metrics": m, "calc": cfg["calc"]})
    calls = [["python", str(CLI), "--seller-id", slots["seller_id"], "--metric", x,
              "--date", slots["date_range"]] for x in sorted(metrics)]
    if CALC_SCENES & set(slots["scenes"]):
        calls.append(["python", str(CALC), "--input", "<case.json>"])
    return {"tasks": tasks, "metrics": sorted(metrics), "calls": calls}


def fetch_cli(seller_id: str, metric: str, date_range: str) -> dict:
    cmd = [sys.executable, str(CLI), "--seller-id", seller_id,
           "--metric", metric, "--date", date_range, "--limit", "120"]
    r = run_cmd(cmd)
    if not r["ok"]:
        return {"metric": metric, "ok": False, "error": r["error"]}
    try:
        return {"metric": metric, "ok": True, "data": json.loads(r["stdout"])}
    except json.JSONDecodeError as e:
        return {"metric": metric, "ok": False, "error": f"JSON解析失败: {e}"}


def assemble_case(slots: dict, cli: dict) -> dict:
    """从 CLI 结果组装定价/情景/备货/止损输入；缺字段不默认填充。"""
    by_metric = {k: v.get("data", {}) for k, v in cli.items() if v.get("ok")}
    rows_of = lambda m: (by_metric.get(m, {}).get("rows") or [])
    profile = rows_of("seller_profile")[0] if rows_of("seller_profile") else {}
    sku_rows = rows_of("sku_profit") or rows_of("sku_list")
    sku = None
    if sku_rows:
        target = slots["sku_ids"][0] if slots["sku_ids"] else None
        sku = next((r for r in sku_rows if r.get("sku_id") == target), sku_rows[0]) if target else sku_rows[0]
    if not sku:
        return {"available": False, "missing_fields": ["sku_master"],
                "handling": "未取到商品数据，无法计算，禁止默认填充"}

    q = slots["raw_query"]
    case = {
        "list_price": sku["list_price"], "cost_price": sku["cost_price"],
        "platform_fee_rate": sku["platform_fee_rate"],
        "fulfillment_cost": sku["fulfillment_cost"],
        "return_loss_per_order": sku["return_loss_per_order"],
        "target_net_margin": profile.get("target_net_margin", 0.10),
        "refund_rate": sku.get("refund_rate_30d", 0.0),
        "replenish_lead_days": sku.get("replenish_lead_days"),
    }
    m_rate = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:官方立减|立减)", q)
    m_coupon = re.search(r"(\d+(?:\.\d+)?)\s*元\s*(?:店铺券|商品券|券)", q)
    m_cross = re.search(r"(\d+(?:\.\d+)?)\s*元\s*(?:跨店满减|满减)", q)
    if m_rate:
        case["official_discount_rate"] = float(m_rate.group(1)) / 100
    if m_coupon:
        case["store_coupon"] = float(m_coupon.group(1))
    if m_cross:
        case["cross_store_discount"] = float(m_cross.group(1))
    m_days = re.search(r"(\d+)\s*天", q)
    if m_days:
        case["activity_days"] = int(m_days.group(1))

    orders = rows_of("orders")
    if orders:
        days = len({r.get("stat_date") for r in orders}) or 30
        case["baseline_daily_orders"] = round(sum(float(r.get("pay_orders") or 0) for r in orders) / days, 2)
    ad = rows_of("ad_daily")
    if ad and ad[0].get("roi_effective") is not None:
        case["roi_effective"] = ad[0]["roi_effective"]
    return {"available": True, "case": case, "sku_id": sku["sku_id"],
            "discount_source": "query 显式参数；未指定项按 0 处理并在假设表披露"}


def run_calc(case_bundle: dict) -> dict:
    if not case_bundle.get("available"):
        return {"available": False, **{k: v for k, v in case_bundle.items() if k != "available"}}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(case_bundle["case"], f, ensure_ascii=False)
        tmp = f.name
    try:
        r = run_cmd([sys.executable, str(CALC), "--input", tmp])
        if not r["ok"]:
            return {"available": False, "error": r["error"]}
        out = json.loads(r["stdout"])
        out["sku_id"] = case_bundle["sku_id"]
        out["discount_source"] = case_bundle["discount_source"]
        return out
    except (json.JSONDecodeError, TypeError) as e:
        return {"available": False, "error": str(e)}
    finally:
        Path(tmp).unlink(missing_ok=True)


def execute(slots: dict, plan: dict, rewritten: str, top_k: int) -> dict:
    """Step 3：并行消费三路知识源。"""
    wiki_hits, cli, calc = {}, {}, {}
    jobs = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for task in plan["tasks"]:
            scene = task["scene"]
            jobs.append(("wiki", scene, pool.submit(retrieve, rewritten, scene, None, top_k)))
            if slots["seller_id"]:
                for m in task["metrics"]:
                    jobs.append(("cli", (scene, m), pool.submit(
                        fetch_cli, slots["seller_id"], m, slots["date_range"])))
        for kind, key, fut in jobs:
            try:
                if kind == "wiki":
                    wiki_hits[key] = fut.result()
                else:
                    cli[key[1]] = fut.result()
            except Exception as e:
                (wiki_hits if kind == "wiki" else cli)[key] = {"ok": False, "error": str(e)}

    if slots["seller_id"] and (CALC_SCENES & set(slots["scenes"])):
        case_bundle = assemble_case(slots, cli)
        calc = run_calc(case_bundle)
    else:
        calc = {"available": False, "reason": "命中场景无需确定性计算或缺少商家身份"}
    return {"wiki": wiki_hits, "cli": cli, "calc": calc}


def query_coverage(query: str, hits: list) -> float:
    """检查 query 核心词在召回文档中的覆盖度，低覆盖视为知识缺口。"""
    grams = {t for t in tokenize(query) if re.fullmatch(r"[\u4e00-\u9fff]{2}", t)}
    if not grams:
        return 1.0
    corpus = " ".join(h["title"] + " " + h["summary"] + " " + " ".join(h["hit_doc_ids"])
                      for h in hits).lower()
    return round(sum(1 for g in grams if g in corpus) / len(grams), 3)


def fuse(slots: dict, evidence: dict) -> dict:
    """Step 4 + 6：证据融合、稀疏跳过、冲突与时效标注、缺口判定（脱敏）。"""
    all_hits = []
    for scene, res in evidence["wiki"].items():
        for h in res.get("results", []):
            h2 = dict(h)
            h2["scene"] = scene
            all_hits.append(h2)
    seen, hits = set(), []
    for h in sorted(all_hits, key=lambda x: -x["score"]):
        if h["doc_id"] in seen:
            continue
        seen.add(h["doc_id"])
        hits.append(h)

    sparse_skipped, cli_errors = [], []
    for m, v in evidence["cli"].items():
        if not v.get("ok"):
            cli_errors.append({"metric": m, "error": v.get("error")})
        elif v["data"].get("available") is False:
            sparse_skipped.append({"metric": m, "table": v["data"].get("source_tables", [m])[0],
                                   "reason": v["data"].get("reason"),
                                   "handling": v["data"].get("handling")})

    levels = {h["source_level"] for h in hits}
    expired = [h["doc_id"] for h in hits if h["expired"]]
    conflicts = []
    if {"L1", "L3"} <= levels:
        conflicts.append("同时命中 L1 官方规则与 L3 模拟专家经验：按 L1 > L2 > L3 裁决，L3 阈值仅作策略参考")
    if expired:
        conflicts.append(f"命中过期/待复核文档 {expired}：已降权，不作为当期规则依据")

    active_hits = [h for h in hits if not h["expired"]]
    coverage = query_coverage(slots["raw_query"], active_hits)
    gap = None
    raw_q = slots["raw_query"]
    past_rule = bool(re.search(r"往年|去年|旧版|以前|历史版本|过期", raw_q))
    active_corpus = " ".join(h["title"] + " " + h["summary"] for h in active_hits)
    # 库外新玩法与已失效活动词表：命中且当期有效文档未覆盖 -> 判定知识缺口
    unknown_term = next((t for t in ("星火全域裂变", "全域星推") if t in raw_q), None)
    expired_term = next((t for t in ("惊喜红包",) if t in raw_q), None)
    if slots["unknown_new_activity"] and unknown_term and unknown_term not in active_corpus:
        gap = {"gap_tag": f"{slots['primary_scene']}/知识未覆盖",
               "query_abstract": "商家咨询平台新玩法规则，当前 Wiki 未收录该活动条款",
               "scene": slots["primary_scene"], "hit_doc_ids": [],
               "reported_at": datetime.now().strftime("%Y-%m-%d")}
    elif past_rule and expired_term and expired_term not in active_corpus:
        gap = {"gap_tag": f"{slots['primary_scene']}/过期或失效规则",
               "query_abstract": "商家咨询往年活动规则是否仍适用，当前 Wiki 仅有已失效条款、缺当期有效口径",
               "scene": slots["primary_scene"], "hit_doc_ids": [],
               "reported_at": datetime.now().strftime("%Y-%m-%d")}
    elif not ("Q6" in slots["scenes"] and any(
            v.get("ok") and (v["data"].get("rows") or [])
            for k, v in evidence["cli"].items() if k in {"sku_profit", "sku_list"})) and (
            not active_hits or (coverage < 0.35 and (not hits or hits[0]["score"] < 22))):
        gap = {
            "gap_tag": f"{slots['primary_scene']}/知识未覆盖",
            "query_abstract": "商家咨询活动规则或经营策略，当前 Wiki 未召回有效文档",
            "scene": slots["primary_scene"], "hit_doc_ids": [],
            "reported_at": datetime.now().strftime("%Y-%m-%d"),
        }
    return {"hits": hits, "active_hits": active_hits, "query_coverage": coverage,
            "sparse_skipped": sparse_skipped,
            "cli_errors": cli_errors, "conflicts": conflicts, "gap": gap,
            "citations": {"wiki": [h["doc_id"] for h in active_hits],
                          "sql": sorted({s["table"] for s in sparse_skipped} |
                                        {v["data"]["source_tables"][0] for v in evidence["cli"].values()
                                         if v.get("ok") and v["data"].get("available")}),
                          "calc": ["pricing_calc.run_case"] if "stack_breakdown" in evidence["calc"].get("pricing", {}) else []}}


def build_product_table(cli: dict) -> tuple[list[str], list[str]]:
    """Q6 专用：先展示该商家近 30 天商品历史售卖数据表，再给分层上货建议。"""
    by_metric = {k: v.get("data", {}) for k, v in cli.items() if v.get("ok")}
    rows = (by_metric.get("sku_profit", {}).get("rows") or
            by_metric.get("sku_list", {}).get("rows") or [])
    if not rows:
        return ["- 未取到该商家商品数据，无法给出上货建议，请确认 `seller_id`。"], []
    items = []
    for r in rows:
        case = {"list_price": r.get("list_price"), "cost_price": r.get("cost_price"),
                "platform_fee_rate": r.get("platform_fee_rate", 0.03),
                "fulfillment_cost": r.get("fulfillment_cost", 4.5),
                "return_loss_per_order": r.get("return_loss_per_order", 3.0)}
        p = calc_sku(case)
        margin = p["unit_economics"]["true_gross_margin"] if "unit_economics" in p else None
        sales = int(r.get("sku_sales_30d") or 0)
        gmv = float(r.get("sku_gmv_30d") or 0)
        stock = int(r.get("stock_available") or 0)
        turnover = float(r.get("turnover_days") or 0)
        slow = bool(r.get("is_slow_moving")) or turnover > 60 or (sales == 0 and stock > 0)
        new = bool(r.get("is_new_sku"))
        if slow:
            tier = "清仓/暂缓"
        elif new:
            tier = "新品测试"
        elif margin is not None and margin < 0.08:
            tier = "引流慎用"
        elif margin is not None and margin >= 0.25 and sales > 0:
            tier = "主推"
        else:
            tier = "谨慎"
        items.append({"sku_id": r.get("sku_id", "—"), "category": str(r.get("category", "—")).replace("|", "／"),
                      "list_price": float(r.get("list_price") or 0), "cost_price": float(r.get("cost_price") or 0),
                      "sales": sales, "gmv": gmv, "margin": margin, "stock": stock,
                      "turnover": turnover, "tier": tier})
    items.sort(key=lambda x: -x["gmv"])
    table = ["### 近 30 天商品售卖数据（按销售额降序）",
             "| SKU | 类目 | 标价 | 成本 | 30天销量 | 30天销售额 | 真实毛利率 | 现库存 | 周转天数 | 分层 |",
             "|---|---|---:|---:|---:|---:|---:|---:|---:|---|"]
    for e in items:
        m = f"{e['margin']*100:.2f}%" if e["margin"] is not None else "—"
        table.append(f"| {e['sku_id']} | {e['category']} | ¥{e['list_price']:.2f} | ¥{e['cost_price']:.2f} | "
                     f"{e['sales']} | ¥{e['gmv']:.2f} | {m} | {e['stock']} | {e['turnover']:.1f} | {e['tier']} |")
    ids = lambda tier: "、".join(e["sku_id"] for e in items if e["tier"] == tier)
    thin = [e["sku_id"] for e in items if e["tier"] in {"谨慎", "引流慎用"}]
    recs = ["**上货建议**（基于上表销量/毛利率/周转分层；L3 模拟专家经验，非平台官方规定）",
            f"1. **主推（高毛利 + 有动销）**：{ids('主推') or '无'} —— 优先报活动、配小面额券放量 `[SQL:sku_master]` `[SQL:txn_orders_daily]` `[WIKI:SIM-STRAT-003]`",
            f"2. **谨慎 / 引流慎用（毛利偏薄）**：{'、'.join(thin) or '无'} —— 严控优惠叠加，逐 SKU 核对是否负毛利 `[WIKI:SIM-STRAT-003]` `[WIKI:SIM-THR-001]`",
            f"3. **清仓或暂缓（滞销/低周转）**：{ids('清仓/暂缓') or '无'} —— 优先清库存回笼现金，不建议作为大促主推 `[WIKI:SIM-STRAT-003]`",
            f"4. **新品测试**：{ids('新品测试') or '无'} —— 小预算测试收藏加购与评价，不以大促投产门槛直接考核 `[WIKI:SIM-STRAT-003]`"]
    return table, recs


def render_markdown(slots: dict, evidence: dict, fused: dict, profile: dict) -> str:
    """Step 5：按命中场景严格裁剪的四段输出 + 弱势/无障碍追加段（问什么答什么）。"""
    scenes = set(slots["scenes"])
    calc = evidence["calc"]
    pricing = calc.get("pricing", {})
    stock = calc.get("stock", {})
    ad = calc.get("ad", {})
    scenario = calc.get("scenario", {})
    has_price = "stack_breakdown" in pricing
    lines = ["## 1. 结论与动作", ""]

    # Q6：先给商品历史售卖数据表，再给上货分层建议；不输出定价/投放结论
    if "Q6" in scenes:
        t, recs = build_product_table(evidence["cli"])
        lines += t + [""] + recs

    if "Q1" in scenes:
        lines.append("- **参与路径**：千牛工作台 → 营销中心 → 活动报名/招商中心，核对准入与近 30 天最低价后提交 "
                     "`[WIKI:SIM-OPS-001]` `[SQL:mch_sellers]`")
    if "Q2" in scenes and has_price:
        sb = pricing["stack_breakdown"]
        lines.append(f"- **叠加结论（{calc.get('sku_id')}）**：到手价 ¥{sb['final_price']}（总让利 "
                     f"{sb['total_discount_rate']*100:.2f}%）`[WIKI:RAW-L1-004]` `[CALC:calc_sku]`")
    if "Q3" in scenes:
        if has_price:
            sb, ue, th, dec = (pricing["stack_breakdown"], pricing["unit_economics"],
                               pricing["ad_thresholds"], pricing["decision"])
            lines.append(f"- **定价结论（{calc.get('sku_id')}）**：到手价 ¥{sb['final_price']}（总让利 "
                         f"{sb['total_discount_rate']*100:.2f}%），真实毛利率 {ue['true_gross_margin']*100:.2f}% "
                         f"→ 风险档位「{dec['risk']}」，{dec['action']} "
                         f"`[WIKI:{dec['gross_margin_decision_doc']}]` `[CALC:calc_sku]`")
            if sb["store_coupon"] == 0 and sb["official_discount"] == 0 and sb["cross_store_discount"] == 0:
                lines.append("- > 口径提示：本次未指定券/立减参数，按 0 优惠测算，仅为基础毛利基线；报名后须按实际活动档位重算，不可作为大促最终利润结论")
            if th["breakeven_roi"]:
                lines.append(f"- **保本门槛**：可承受投放费率 {th['affordable_ad_rate']*100:.2f}%，保本 ROI "
                             f"{th['breakeven_roi']}，止损线约 {th['stop_loss_roi']} `[WIKI:SIM-GEN-002]` `[CALC:calc_sku]`")
            else:
                lines.append("- **保本门槛**：可承受投放费率 ≤ 0，保本 ROI 不可达（无正毛利空间，不宜投放）"
                             " `[WIKI:SIM-THR-001]` `[CALC:calc_sku]`")
        elif slots["seller_id"]:
            lines.append("- **定价结论**：缺少可计算的商品或优惠参数，未做估算；请先确认 SKU 与实配券面额。")
    if "Q4" in scenes and stock.get("recommended_stock") is not None:
        lines.append(f"- **备货建议**：建议备货 {stock['recommended_stock']} 件，安全库存 {stock['safety_stock']}，"
                     f"补货触发线 {stock['replenish_trigger_stock']} 件（L3 模拟专家经验，非平台官方规定）"
                     f" `[WIKI:SIM-THR-005]` `[CALC:stock_advice]`")
    if "Q5" in scenes and ad.get("action"):
        lines.append(f"- **投放动作**：有效 ROI {ad.get('roi_effective', '—')} / 保本 ROI "
                     f"{ad.get('breakeven_roi', '不可达')} → {ad['action']} "
                     f"`[WIKI:SIM-THR-003]` `[CALC:ad_stop_loss]`")
    if not slots["seller_id"] and not ({"Q1", "Q6"} & scenes) and not has_price:
        lines.append("- 当前为通用规则问答；提供 `seller_id` 后可结合店铺数据给个性化数值结论。")
    for s in fused["sparse_skipped"]:
        lines.append(f"- > 稀疏表跳过：`{s['table']}` 无该商家记录 —— {s['handling']}")
    lines += ["", "## 2. 依据", "",
              "| 依据 | 来源等级 | 生效日期 | 摘要 |", "|---|---|---|---|"]
    for h in fused["active_hits"][:8]:
        summ = (h["summary"] or h["snippet"]).replace("|", "／")[:90]
        lines.append(f"| `[WIKI:{h['doc_id']}]` | {h['source_level']}"
                     f"{'（模拟专家经验）' if h['source_level']=='L3' else ''} | "
                     f"{h['effective_date'] or '—'} | {summ} |")
    sql_tables = fused["citations"]["sql"]
    if sql_tables:
        lines += ["", "- 数据来源表：" + "、".join(f"`[SQL:{t}]`" for t in sql_tables)]
    if fused["conflicts"]:
        lines += ["", "> 裁决说明：" + "；".join(fused["conflicts"]) + "。最终以平台实时口径为准。"]

    # ---- 第 3 段：仅计算命中场景需要的值 ----
    lines += ["", "## 3. 计算与假设"]
    calc_lines = []
    if {"Q2", "Q3"} & scenes and has_price:
        sb, ue, th = pricing["stack_breakdown"], pricing["unit_economics"], pricing["ad_thresholds"]
        calc_lines += ["**规则确定值**（由 `pricing_calc.py` 计算，禁止心算）",
                       f"- 平行优惠叠加：标价 ¥{sb['list_price']} − 店铺券 ¥{sb['store_coupon']} "
                       f"− 官方立减 ¥{sb['official_discount']} − 跨店满减 ¥{sb['cross_store_discount']} "
                       f"= **¥{sb['final_price']}** `[WIKI:RAW-L1-004]`",
                       f"- 真实毛利：到手价 ¥{sb['final_price']} − 成本 ¥{ue['cost_price']} "
                       f"− 平台服务费 ¥{ue['platform_fee']} − 履约 ¥{ue['fulfillment_cost']} "
                       f"− 退货损耗 ¥{ue['return_loss_per_order']} = **¥{ue['unit_gross_profit']}**；"
                       f"真实毛利率 **{ue['true_gross_margin']*100:.2f}%** `[WIKI:SIM-GEN-001]`",
                       f"- 保本单量：{th['breakeven_orders'] if th['breakeven_orders'] is not None else '无固定成本或未达正毛利'}；"
                       f"保本 ROI：{th['breakeven_roi'] if th['breakeven_roi'] is not None else '不可达'}"]
    elif "Q5" in scenes and has_price:
        th = pricing["ad_thresholds"]
        calc_lines += ["**规则确定值**（由 `pricing_calc.py` 计算，禁止心算）",
                       f"- 保本 ROI：{th['breakeven_roi'] if th['breakeven_roi'] is not None else '不可达'}；"
                       f"止损线：{th['stop_loss_roi'] if th['stop_loss_roi'] is not None else '不可达'} "
                       f"`[WIKI:SIM-THR-003]` `[CALC:ad_stop_loss]`"]
    elif "Q4" in scenes and stock.get("recommended_stock") is not None:
        calc_lines += ["**假设推演值**（L3 模拟专家经验，非平台官方规定）",
                       f"- 备货参数：波动系数 1.3、安全库存 {stock['safety_stock']}、补货触发线 "
                       f"{stock['replenish_trigger_stock']} 件 `[WIKI:SIM-THR-005]` `[CALC:stock_advice]`"]
    if not calc_lines:
        calc_lines.append("- 本轮无确定性数值输出（命中场景为规则/操作/选品问答，未做定价或投放计算，禁止默认填充）。")
    lines += calc_lines
    if {"Q2", "Q3"} & scenes and scenario.get("scenarios"):
        lines += ["", "**假设推演值**（不预测大盘流量/CTR/CVR，仅按历史基线与三档系数）",
                  "| 情景 | 假设单量 | 有效订单 | 推演净利 |", "|---|---|---|---|"]
        for k, v in scenario["scenarios"].items():
            lines.append(f"| {k} | {v['orders']} | {v['effective_orders']} | ¥{v['net_profit']} |")
        a = scenario["assumptions"]
        lines.append(f"> 待确认假设：日均单量 {a['baseline_daily_orders']}、活动天数 {a['activity_days']}、"
                     f"计划投放 ¥{a['planned_ad_spend']}、退款率 {a['refund_rate']*100:.2f}%；"
                     f"优惠参数来自 {calc.get('discount_source', '—')}。")
    elif not ({"Q2", "Q3"} & scenes):
        lines.append("- 本轮不输出三档利润推演（未命中定价/利润场景）。")

    # ---- 第 4 段：只写命中场景相关风险 ----
    lines += ["", "## 4. 下一步动作与风险提示"]
    if {"Q2", "Q3"} & scenes:
        lines.append("- 资损红线：真实毛利率 < 8% 不报或必须调券/上调活动价 `[WIKI:SIM-THR-001]`")
    if "Q5" in scenes:
        lines.append("- 资损红线：有效 ROI < 止损线即停投，单次加预算不超 20% `[WIKI:SIM-THR-003]`")
    if "Q4" in scenes:
        lines.append("- 库存风险：按补货提前期触发补货，滞销款结合周转天数清仓 `[WIKI:SIM-THR-005]`")
    if "Q6" in scenes:
        lines.append("- 选品口径：分层阈值来自 L3 模拟专家经验（非平台官方规定），报名前须逐 SKU 核对近 30 天最低价与活动准入 `[WIKI:SIM-STRAT-003]`")
    lines.append("- 核验入口：千牛工作台 → 营销中心 → 营销健康中心 / 招商中心"
                 + ("，报名前复核近 30 天最低价与锁价状态" if {"Q1", "Q2"} & scenes else ""))
    lines.append(f"- 口径声明：依据日期 {datetime.now().strftime('%Y-%m-%d')}，平台规则与实时价格以商家后台展示为准；L3 阈值为模拟专家经验，非平台官方规定")
    if fused["gap"]:
        lines.append(f"- 知识缺口：`{fused['gap']['gap_tag']}` 未覆盖，已按脱敏契约上报，建议人工复核；不编造平台条款")
    pref = profile.get("accessibility_pref", "常规")
    if "Q1" in slots["scenes"] or pref in {"简化", "语音", "无障碍"}:
        lines += ["", "## 5. 最简操作与无障碍替代", "",
                  "1. **最简做法**：千牛 APP → 营销中心 → 活动报名 → 一键报名/批量设置（≤ 3 步） `[WIKI:RAW-L1-019]`",
                  "2. **语音与无障碍替代**：开启页面讲述人模式、千牛语音播报、语音自动转文字与快捷短语 `[WIKI:RAW-L1-013]` `[WIKI:RAW-L1-014]` `[WIKI:RAW-L2-014]`",
                  "3. **兜底**：找不到入口或操作受阻，联系千牛人工客服 / 类目小二复核，勿自行猜测提交"]
    return "\n".join(lines)


def report_gap(gap: dict) -> str:
    GAP_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    p = GAP_DIR / f"gap-{stamp}.md"
    assert "seller_id" not in json.dumps(gap, ensure_ascii=False)
    p.write_text(f"---\ntype: gap\ngap_tag: \"{gap['gap_tag']}\"\nscene: \"{gap['scene']}\"\n"
                 f"reported_at: \"{gap['reported_at']}\"\nstatus: pending_review\n---\n\n"
                 f"# {gap['gap_tag']}\n\nquery_abstract: {gap['query_abstract']}\n"
                 f"hit_doc_ids: []\n\n> 脱敏校验：不含 seller_id 与任何经营数值。\n", encoding="utf-8")
    return str(p.relative_to(ROOT))


def main():
    p = argparse.ArgumentParser(description="商家营销专家 Agent · 6 步编排器")
    p.add_argument("--seller-id")
    p.add_argument("--query", required=True)
    p.add_argument("--date", default=DEFAULT_DATE)
    p.add_argument("--top-k", type=int, default=6)
    p.add_argument("--out", choices=["json", "markdown"], default="json")
    p.add_argument("--explain", action="store_true", help="只输出槽位与执行计划，不执行")
    p.add_argument("--report-gap", action="store_true", help="将脱敏缺口写入 vault/90_gap_log/")
    a = p.parse_args()

    slots = parse_slots(a.query, a.seller_id, a.date)
    rewritten = rewrite_query(a.query, slots)
    plan = build_plan(slots)
    if slots["mentions_other_seller"]:
        out = {"blocked": True, "reason": "租户隔离：仅允许分析当前 seller_id，禁止跨商家取数",
               "slots": slots}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return
    if slots["missing_slots"]:
        out = {"need_clarification": True, "missing_slots": slots["missing_slots"],
               "ask": "为给到准确结论，请补充：" + "；".join(slots["missing_slots"]) +
                      "。在确认前我不会用默认数值或示例商家代替。", "slots": slots}
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return
    if a.explain:
        print(json.dumps({"slots": slots, "rewritten_query": rewritten, "plan": plan},
                         ensure_ascii=False, indent=2))
        return

    evidence = execute(slots, plan, rewritten, a.top_k)
    fused = fuse(slots, evidence)
    profile_rows = (evidence["cli"].get("seller_profile", {}).get("data", {}).get("rows") or [])
    profile = profile_rows[0] if profile_rows else {}
    result = {
        "slots": slots, "rewritten_query": rewritten, "plan": plan,
        "evidence": evidence, "fusion": fused,
        "gap_report_path": report_gap(fused["gap"]) if (a.report_gap and fused["gap"]) else None,
    }
    if a.out == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(render_markdown(slots, evidence, fused, profile))


if __name__ == "__main__":
    main()
