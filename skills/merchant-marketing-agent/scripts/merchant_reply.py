"""对话式商家回答渲染器（v1.3）。

与四段审计版（agent_orchestrator.render_markdown）分离：
- 商家可见正文：像真人客服/运营顾问一样先问好、先给结论、再用衔接语带出数据与理由，
  只输出有数据、有必要的建议；专业名词附一句来自 Wiki 的通俗解释；
  操作方式顺带一提；结尾猜测后续问题并征询是否要参加指引与风险提示。
- 开发者 JSON：citations（wiki/sql/calc）、glossary（术语与 doc_id）、
  follow_up_offers、audit_markdown，全部保留可核验依据，但不在商家正文里出现溯源标签。
"""
import re
from datetime import datetime

import agent_orchestrator as orch
from wiki_glossary import explain_terms, render_glossary

GUIDANCE_DOCS = ["RAW-L1-019", "RAW-L1-013", "RAW-L1-014", "RAW-L2-014", "SIM-OPS-001"]


def table(headers: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(x).replace("|", "／") for x in r) + " |")
    return out


def short_ids(ids: list[str], limit: int = 5) -> str:
    return "、".join(ids[:limit]) + (f" 等 {len(ids)} 款" if len(ids) > limit else "")


def offer(label: str, prompt: str, guidance: bool = False) -> dict:
    return {"label": label, "prompt": prompt, "guidance": guidance}


def numbered(sug: list[str]) -> list[str]:
    """建议条目连续编号，避免出现「只有第 2 条」的僵硬断层。"""
    out = []
    for i, s in enumerate(sug, 1):
        out.append(re.sub(r"^\d+\.\s*", f"{i}. ", s))
    return out


SCENE_LABEL = {"Q1": "关于报名", "Q2": "关于优惠", "Q3": "关于价格", "Q4": "关于备货",
               "Q5": "关于投放", "Q6": "关于选品", "Q7": "关于店铺经营"}


def default_offers(scene: str) -> list[dict]:
    guesses = {
        "Q1": ["这次双12我报哪几款比较稳？", "帮我核对一下活动价会不会破近30天最低价"],
        "Q2": ["这个组合报上去会不会触发最低价校验？", "帮我把双12报名步骤和注意事项发我"],
        "Q3": ["要保证8%毛利，最低能报到多少钱？", "按这个价报名会不会被锁价？"],
        "Q4": ["备这些货大概要占多少资金？", "活动库存和限购怎么设置？"],
        "Q5": ["最近自然流量和转化有没有掉？", "要不要顺便看一下退款和净成交？"],
        "Q6": ["主推这几款要不要配券？", "帮我看看这几款的库存够不够这次大促"],
        "Q7": ["要不要顺便看看我店铺的违规和整改项？", "这次大促我该主推哪几款？"],
    }
    g = guesses.get(scene, ["这次双12我还能做哪些准备？"])
    return ([offer("需要，发给我", "需要", guidance=True),
             offer("先不用，看别的", "先不用")] +
            [offer(q, q) for q in g[:2]])


def greeting(slots: dict, uses_shop_data: bool = False) -> str:
    if slots.get("mentions_other_seller"):
        return "您好！"
    if uses_shop_data and slots.get("seller_id"):
        return "您好！我按您店铺近 30 天的实际经营数据核对了一遍"
    return "您好！我帮您把平台规则和当期口径核对了一遍"


# ==================== 各场景对话块 ====================

def block_q6(cli: dict, slots: dict) -> dict:
    items = orch.product_items(cli)
    if not items:
        return {"conclusion": "暂时没查到您店铺的商品售卖数据，我就不凭空给上货建议了。",
                "data_lead": "", "table": [], "reason": "", "suggestions": [],
                "operation": "", "offers": default_offers("Q6")}
    by_tier = lambda t: [e["sku_id"] for e in items if e["tier"] == t]
    main, thin, slow, new = by_tier("主推"), by_tier("谨慎") + by_tier("引流慎用"), by_tier("清仓/暂缓"), by_tier("新品测试")
    parts = []
    if main:
        parts.append(f"建议把 {short_ids(main)} 作为这次的主推款")
    if slow:
        parts.append(f"{short_ids(slow)} 先别报主推，优先清库存")
    if thin:
        parts.append(f"{short_ids(thin)} 要控制优惠力度")
    if new:
        parts.append(f"{short_ids(new)} 适合小范围试销")
    conclusion = "；".join(parts) or "先按下面的售卖数据逐款看，再决定主推款。"
    rows = [[e["sku_id"], e["category"], f"¥{e['list_price']:.2f}", f"¥{e['cost_price']:.2f}",
             e["sales"], f"¥{e['gmv']:.2f}",
             f"{e['margin']*100:.2f}%" if e["margin"] is not None else "—",
             e["stock"], f"{e['turnover']:.1f}", e["tier"]] for e in items]
    tbl = table(["商品编号", "类目", "标价", "成本", "30天销量", "30天销售额", "真实毛利率", "现库存", "周转天数", "分层建议"], rows)
    avg_main = sum(e["margin"] for e in items if e["tier"] == "主推" and e["margin"] is not None)
    avg_main = avg_main / len(main) if main else 0
    reason = (f"因为这几款主推商品 30 天内有稳定销量，平均真实毛利率约 {avg_main*100:.2f}%，"
              "空间和动销都相对扎实，所以给您以下几点建议：") if main else \
             "结合销量、毛利率和库存周转，给您以下几点建议："
    sug = []
    if main:
        sug.append(f"1. **主推款**：{short_ids(main)} 优先报活动，配小面额券放量，别一上来就叠大额满减。")
    if thin:
        sug.append(f"2. **谨慎引流款**：{short_ids(thin)} 毛利偏薄，报之前先逐款核对优惠叠加，避免越卖越亏。")
    if slow:
        sug.append(f"3. **清仓或暂缓款**：{short_ids(slow)} 周转偏慢，先用小面额券或搭配购回笼现金，不建议占大促主推位。")
    if new:
        sug.append(f"4. **新品试销款**：{short_ids(new)} 先小预算看收藏加购和评价，不用大促投产门槛直接考核。")
    return {
        "conclusion": conclusion,
        "data_lead": "以下是您店铺所有商品 30 天内的售卖数据（按销售额从高到低）：",
        "table": tbl, "reason": reason, "suggestions": sug,
        "operation": "在千牛 → 商品 → 商品管理里就能按这个分层给商品做分组和活动报名。",
        "offers": default_offers("Q6"),
    }


def block_q2(cli: dict, slots: dict, evidence: dict) -> dict:
    with_combos = "combo_calc" in slots["sub_intents"]
    _, combos, valid = orch.build_coupon_list(cli, slots, with_combos=with_combos)
    if not valid:
        return {"conclusion": "这次查询窗口内没查到有效券，我先不替您估到手价，免得算错。",
                "data_lead": "", "table": [], "reason": "",
                "suggestions": ["建议先到千牛营销中心确认当期已配置的券和有效期，再把券面额发我，我帮您逐款算。"],
                "operation": "", "offers": default_offers("Q2")}
    rows = []
    prices = {str(r.get("sku_id")): float(r.get("list_price") or 0)
              for r in orch.rows_of(cli, "sku_profit") or orch.rows_of(cli, "sku_list")}
    for p in valid:
        scope = str(p.get("sku_scope") or "")
        threshold = float(p.get("threshold") or 0)
        reach = "全店适用" if scope == "全店" else (
            "达门槛" if prices.get(scope, 0) >= threshold else f"未达门槛（标价¥{prices.get(scope, 0):.2f}）")
        rows.append([p.get("promo_id", "—"), p.get("activity_name", "—"), p.get("coupon_type", "—"),
                     f"¥{float(p.get('face_value') or 0):.0f}", f"¥{threshold:.0f}", scope,
                     "可叠加" if p.get("stackable") else "同级互斥",
                     f"{float(p.get('official_discount_rate') or 0)*100:.0f}%",
                     "已锁定" if p.get("is_locked") else "未锁定",
                     f"{p.get('valid_from')}~{p.get('valid_to')}", reach])
    tbl = table(["券编号", "所属活动", "券类型", "面额", "使用门槛", "适用商品", "同店能否叠加", "官方立减档位", "锁价", "有效期", "门槛校验"], rows)
    sug, reason, conclusion = [], "", ""
    if with_combos and combos:
        best = min(combos, key=lambda c: c["final_price"])
        safe = [c for c in combos if c["true_margin"] >= 0.08]
        combo_desc = " + ".join(
            [x for x in [best["shop_coupon"] if best["shop_coupon"] != "无" else "",
                         best["cross_coupon"] if best["cross_coupon"] != "无" else "",
                         f"官方立减{best['official_rate']*100:.0f}%" if best["official_rate"] else ""] if x])
        conclusion = (f"您店里这次有 {len(valid)} 张有效券，能叠出 {len(combos)} 种合法组合；"
                      f"最划算的是 {best['sku_id']} 用 {combo_desc}，"
                      f"到手 ¥{best['final_price']:.2f}，真实毛利率 {best['true_margin']*100:.2f}%。")
        crows = [[c["sku_id"], c["shop_coupon"], c["cross_coupon"],
                  f"{c['official_rate']*100:.0f}%", f"¥{c['final_price']:.2f}",
                  f"{c['discount_rate']*100:.2f}%", f"{c['true_margin']*100:.2f}%", c["risk"]]
                 for c in combos]
        tbl += ["", "各券组合算下来的到手价如下："] + table(
            ["商品编号", "店铺级券", "跨店级券", "官方立减", "到手价", "总让利", "真实毛利率", "评估"], crows)
        reason = "因为店铺券、商品券属于同一级，一件商品只能用一张；但可以和跨店满减、官方立减一起平行叠加，所以给您以下几点建议："
        sug.append(f"1. **想给顾客最低价**：{best['sku_id']} 选 {combo_desc}，到手 ¥{best['final_price']:.2f}。")
        if safe:
            best_safe = min(safe, key=lambda c: c["final_price"])
            sug.append(f"2. **更稳妥的选择**：{len(safe)} 组能保住 8% 以上真实毛利率，其中到手最低的是 ¥{best_safe['final_price']:.2f}（{best_safe['sku_id']}），建议优先用这一档。")
        else:
            sug.append("2. **建议先调整**：目前所有能叠的组合毛利率都不到 8%，最好先调小券面额或上调活动价再报。")
    elif with_combos:
        conclusion = f"这次查到 {len(valid)} 张有效券，但没有同时满足圈品和门槛的叠加组合，我先不编一个到手价给您。"
        reason = "因为每张券都有适用商品和最低门槛限制，所以给您以下几点建议："
        sug.append("1. 先核对商品标价是否达到券门槛，或调整券的适用商品范围，再让我重算。")
    else:
        conclusion = f"这次窗口内一共有 {len(valid)} 张有效券，其中标了「已锁定」的要先留意，别临时改错价。"
        reason = "我按有效期把您店里的券整理出来了，几点说明如下："
        locked = [p.get("promo_id") for p in valid if p.get("is_locked")]
        if locked:
            sug.append(f"1. **已锁价的券**：{short_ids(locked)} 报名后价格会被锁定，修改前先确认活动价。")
        sug.append("2. **同店券不能叠着用**：店铺券和商品券同一级互斥，一件商品最多核销一张；跨店满减和官方立减可以一起叠。")
    return {
        "conclusion": conclusion, "data_lead": "本次优惠券如下：", "table": tbl,
        "reason": reason, "suggestions": sug,
        "operation": "在千牛 → 营销中心 → 优惠券里能直接看到每张券的状态和门槛。",
        "offers": default_offers("Q2"),
    }


def block_q3(cli: dict, slots: dict, evidence: dict) -> dict:
    calc = evidence["calc"]
    pricing = calc.get("pricing", {})
    if "stack_breakdown" not in pricing:
        return {"conclusion": "这次没拿到足够完整的商品成本与优惠参数，我不替您估利润，免得给错数。",
                "data_lead": "", "table": [], "reason": "",
                "suggestions": ["把要报的商品编号和实配券面额发我，我再帮您逐款算到手价和真实毛利率。"],
                "operation": "", "offers": default_offers("Q3")}
    sb, ue, th, dec = pricing["stack_breakdown"], pricing["unit_economics"], pricing["ad_thresholds"], pricing["decision"]
    sku_id = calc.get("sku_id", "")
    margin = ue["true_gross_margin"]
    risk_text = ("空间比较充足，可以按计划报名" if margin >= 0.25 else
                 "可以参与，但券和立减建议再收紧一点" if margin >= 0.08 else
                 "利润偏薄，建议先调券或上调活动价")
    conclusion = (f"按 {sku_id} 算，到手价 ¥{sb['final_price']:.2f}，真实毛利率 {margin*100:.2f}%，"
                  f"属于「{dec['risk']}」，{risk_text}。")
    if not (sb["store_coupon"] or sb["official_discount"] or sb["cross_store_discount"]):
        conclusion += "（这次没指定券和立减，先按 0 优惠算基础毛利，报名后要按实际活动档位重算。）"
    rows = [
        ["商品标价", f"¥{sb['list_price']:.2f}"],
        ["店铺/商品券", f"−¥{sb['store_coupon']:.2f}"],
        ["官方立减", f"−¥{sb['official_discount']:.2f}"],
        ["跨店满减", f"−¥{sb['cross_store_discount']:.2f}"],
        ["顾客到手价", f"¥{sb['final_price']:.2f}"],
        ["商品成本", f"−¥{ue['cost_price']:.2f}"],
        ["平台服务费", f"−¥{ue['platform_fee']:.2f}"],
        ["快递等履约成本", f"−¥{ue['fulfillment_cost']:.2f}"],
        ["退货损耗", f"−¥{ue['return_loss_per_order']:.2f}"],
        ["一单实际毛利", f"¥{ue['unit_gross_profit']:.2f}（毛利率 {ue['true_gross_margin']*100:.2f}%）"],
    ]
    tbl = table(["项目", "金额"], rows)
    reason = "这笔账是逐项扣下来的，您对照着看就清楚了："
    sug = []
    if ue["true_gross_margin"] < 0.08:
        sug.append("1. 毛利率低于 8%，建议先缩小券面额或上调活动价，不然很容易卖一单亏一单。")
    else:
        sug.append(f"1. 目前每卖一单还能留下 ¥{ue['unit_gross_profit']:.2f}，可以按这个空间决定券还能不能再让一点。")
    if "breakeven" in slots["sub_intents"] or "投放费率" in slots["raw_query"] or "目标净利率" in slots["raw_query"]:
        if th["breakeven_roi"]:
            sug.append(f"2. 按这个毛利结构，可承受投放费率约 {th['affordable_ad_rate']*100:.2f}%，对应的保本 ROI 是 {th['breakeven_roi']}（每投 1 元广告至少带来 ¥{th['breakeven_roi']} 成交才不亏）。")
        else:
            sug.append("2. 这个价已经没有正毛利空间，保本 ROI 不可达，不建议再叠加付费投放。")
    if th.get("breakeven_orders") is not None or "保本单量" in slots["raw_query"]:
        bo = th.get("breakeven_orders")
        sug.append(f"3. 按活动固定成本算，保本单量是 {bo} 单；做到这个单量才刚覆盖固定投入。" if bo is not None
                   else "3. 这次没有活动固定成本，所以不存在需要回本的保本单量；如果后面有固定投入，把金额发我我再帮您算。")
    return {
        "conclusion": conclusion, "data_lead": "下面是这款商品的成本和优惠拆解：", "table": tbl,
        "reason": reason, "suggestions": numbered(sug),
        "operation": "活动价和优惠档位在千牛 → 营销中心 → 活动报名的建议价里可以调整。",
        "offers": default_offers("Q3"),
    }


def block_q4(cli: dict, slots: dict, evidence: dict) -> dict:
    stock = evidence["calc"].get("stock", {})
    sku_rows = orch.rows_of(cli, "sku_list")
    inv = {(r.get("sku_id"), r.get("stat_date")): r for r in orch.rows_of(cli, "inventory")}
    latest = max((r.get("stat_date", "") for r in inv.values()), default="")
    rows = []
    risk_ids, slow_ids = [], []
    for r in sku_rows[:8]:
        sid = r.get("sku_id")
        ir = inv.get((sid, latest), {})
        avail = int(ir.get("available_stock") if ir.get("available_stock") is not None else (r.get("stock_available") or 0))
        lead = int(r.get("replenish_lead_days") or 0)
        days = float(r.get("turnover_days") or 0)
        if avail <= lead:
            state, risk_ids = "要赶紧补货", risk_ids + [sid]
        elif days > 60 or r.get("is_slow_moving"):
            state, slow_ids = "周转偏慢", slow_ids + [sid]
        else:
            state = "正常"
        rows.append([sid, avail, int(ir.get("activity_stock") or 0) if ir else 0, lead, f"{days:.1f}", state])
    tbl = table(["商品编号", "可用库存", "活动占用", "补货提前期(天)", "周转天数", "状态"], rows)
    sug = []
    rec = stock.get("recommended_stock")
    safe = stock.get("safety_stock")
    trig = stock.get("replenish_trigger_stock")
    fmt = lambda v: str(int(round(v))) if isinstance(v, (int, float)) else str(v)
    if rec is not None:
        conclusion = (f"按您目前的销量和补货周期，建议这次备 {fmt(rec)} 件，"
                      f"库存降到 {fmt(trig)} 件时就要触发补货。")
        sug.append(f"1. **备货与补货**：建议备 {fmt(rec)} 件，留 {fmt(safe)} 件安全库存，跌到 {fmt(trig)} 件就下单补货（按历史销量和补货提前期估算，经验参考、非平台官方规定）。")
    else:
        conclusion = "先按下面这份库存明细安排，我把需要优先补的款标出来了。"
    if risk_ids:
        sug.append(f"2. **优先补货**：{short_ids(risk_ids)} 的可用库存已经接近或低于补货提前期，先补这几款，避免大促中断货。")
    if slow_ids:
        sug.append(f"3. **先别多备**：{short_ids(slow_ids)} 周转超过 60 天，不建议再压货，先小批量消化。")
    reason = "我对照了近 30 天的库存、周转和补货提前期，所以给您以下几点建议："
    return {
        "conclusion": conclusion,
        "data_lead": "以下是您店铺商品的库存和周转情况：", "table": tbl,
        "reason": reason if sug else "", "suggestions": numbered(sug),
        "operation": "活动库存和限购在千牛 → 营销中心 → 活动商品管理里设置。",
        "offers": default_offers("Q4"),
    }


def block_q5(cli: dict, slots: dict, evidence: dict) -> dict:
    ad = orch.rows_of(cli, "ad_daily")
    if not ad:
        return {
            "conclusion": "我先没敢替您下投放结论——查了一下，您店里没有付费投放记录，所以不能按 0 消耗去算投产比。",
            "data_lead": "", "table": [], "reason": "",
            "suggestions": ["等您开了直通车或万相台计划、有了真实消耗和成交数据，我再帮您算保本线和止损点，不会凭空猜。"],
            "operation": "",
            "offers": default_offers("Q5"),
        }
    seen, plans = set(), []
    for r in ad:
        if r.get("plan_id") not in seen:
            seen.add(r.get("plan_id"))
            plans.append(r)
    plans.sort(key=lambda r: float(r.get("spend") or 0), reverse=True)
    rows = [[r.get("plan_id", "—"), r.get("plan_type", "—"), r.get("stage", "—"),
             f"¥{float(r.get('spend') or 0):.2f}", r.get("roi_reported", "—"),
             r.get("roi_effective", "—"), r.get("acos", "—"),
             "预算受限" if r.get("budget_capped") else "正常"] for r in plans[:8]]
    tbl = table(["计划", "类型", "阶段", "消耗", "报表投产比", "有效投产比", "广告花费占比", "状态"], rows)
    calc_ad = evidence["calc"].get("ad", {})
    action = calc_ad.get("action", "先按保本线逐条核对计划")
    roi_eff = calc_ad.get("roi_effective", "—")
    be_roi = calc_ad.get("breakeven_roi", "不可达")
    conclusion = f"按有效投产比 {roi_eff} 对比保本线 {be_roi} 来看，{action.rstrip('。')}。"
    reason = "因为报表投产比没扣退款，所以要看扣完退款后的有效投产比，具体计划如下："
    sug = []
    try:
        be_num = float(be_roi)
        below = [r.get("plan_id") for r in plans if r.get("roi_effective") is not None
                 and float(r.get("roi_effective")) < be_num]
        above = [r.get("plan_id") for r in plans if r.get("roi_effective") is not None
                 and float(r.get("roi_effective")) >= be_num]
    except (TypeError, ValueError):
        below, above = [], []
    if below:
        sug.append(f"1. **先收一收**：{short_ids(below)} 的有效投产比低于保本 ROI {be_roi}，建议先降预算或暂停，别只看报表数字。")
    if above:
        sug.append(f"2. **可以保留**：{short_ids(above)} 的有效投产比在保本 ROI 以上，维持观察即可；单次要加预算别超过 20%。")
    capped = [r.get("plan_id") for r in plans if r.get("budget_capped")]
    if capped and above:
        sug.append(f"3. **预算受限的计划**：{short_ids(capped)} 达标的话可以小步放开预算，先看 1～2 天再决定。")
    return {
        "conclusion": conclusion, "data_lead": "以下是您最近的投放计划明细：", "table": tbl,
        "reason": reason if sug else "", "suggestions": numbered(sug),
        "operation": "计划预算和出价在千牛 → 营销中心 → 直通车/万相台里改。",
        "offers": default_offers("Q5"),
    }


def block_rules_overview() -> dict:
    """活动规则与活动清单总览（纯 Wiki 口径，不拉店铺经营数据）。"""
    conclusion = ("2026 年双十二不是一个单日活动，而是「双12狂欢节 + 双旦礼遇季」连档共 22 天，"
                  "核心玩法是官方立减 1% / 5% / 12% 三档（单件直降、商家承担让利）；"
                  "同期还有聚划算、超级立减等可并行场次，以及店铺券、品类券、88VIP、红包、国补等并行权益。")
    rows = [
        ["双12狂欢节", "12/04 20:00 ～ 12/14 23:59", "官方立减 1% / 5% / 12%", "第一段主活动，商家承担让利"],
        ["双旦礼遇季", "12/15 00:00 ～ 12/25 23:59", "官方立减（沿用双12规则）", "次日 00:00 无缝连档，两段共 22 天"],
        ["聚划算 / 超级立减", "以报名页为准", "并行报入", "聚划算售价与开卖时间须一致；超级立减售卖期按双12规则生效"],
        ["百亿补贴 / 淘宝秒杀 / 天天热卖 / 天天特价", "活动周期内", "不得重复报名", "同商品已报入则无法参加或被清退"],
        ["店铺券 / 商品券 / 品类券 / 88VIP / 超级红包 / 国补", "券与权益各自有效期", "并行权益（非独立招商活动）", "可与官方立减按平行优惠叠加，店铺级券同级互斥"],
    ]
    sug = [
        "1. **报名窗口**：商品报名 11/23 12:00 ～ 12/06 19:59 已截止，但截止后新上架商品仍可报名；开卖前 2 小时与开卖后 1.5 小时暂停报名，具体以报名页公告为准。",
        "2. **准入硬门槛**：Lv.5 及以上考核卖家 3 分钟人工响应率 ≥ 60%，商品体验分 ≥ 60 分、限售区域比例 < 20%，并按层级限制可报款数（Lv.1–Lv.2 为 3–5 款），平台择优录取。",
        "3. **价格与价保**：11/22 ～ 12/25 校验期内，活动标价不得高于最低标价、普惠券后价不得高于最低普惠券后价；价保到 2027-01-01 23:59:59，期间降价要退差。",
        "4. **叠加与口径**：官方立减可与单品券、店铺券、品类券叠加且上不封顶；网传「跨店满减满 300 减 40」等属于第三方消费攻略，2026 年官方招商玩法中并未列跨店满减，以结算页为准。",
    ]
    return {
        "conclusion": conclusion,
        "data_lead": "本次双十二的活动清单如下：",
        "table": table(["活动 / 玩法", "时间", "主要规则", "与双12的关系"], rows),
        "reason": "因为报名会先校验店铺资质与近 30 天最低价，所以给您几点提醒：",
        "suggestions": sug,
        "operation": "报名和查看实时档位可走千牛 → 营销中心 → 活动报名 / 招商中心。",
        "offers": [offer("需要，发给我", "需要", guidance=True),
                   offer("先不用，看别的", "先不用"),
                   offer("按我店铺情况，这次双12报哪几款比较稳？", "按我店铺情况，这次双12报哪几款比较稳？"),
                   offer("官方立减叠上店铺券，到手价和毛利怎么算？", "官方立减叠上店铺券，到手价和毛利怎么算？")],
    }


def block_q1(cli: dict, slots: dict) -> dict:
    prof = next(iter(orch.rows_of(cli, "seller_profile")), {})
    comp = next(iter(orch.rows_of(cli, "compliance")), {})
    risk = int(comp.get("violation_points") or 0) > 0 or (prof.get("pxi_score") or 100) < 60
    conclusion = ("报名入口在千牛 → 营销中心 → 活动报名/招商中心；您店铺目前有需要留意的风险项，建议先处理再提交。"
                  if risk else
                  "报名入口在千牛 → 营销中心 → 活动报名/招商中心；您店铺的资质指标目前没看到阻断项，可以按流程提交。")
    rows = [
        ["店铺星级", prof.get("star_level", "—")],
        ["商品体验分", prof.get("pxi_score", "—")],
        ["3分钟响应率", prof.get("response_rate_3min", "—")],
        ["近30天退款率", prof.get("return_refund_rate", "—")],
        ["差评率", prof.get("bad_review_rate", "—")],
    ]
    if comp:
        rows.append(["违规积分", comp.get("violation_points", "—")])
    tbl = table(["核对项", "当前值"], rows)
    sug = []
    if risk:
        sug.append("1. 先把违规积分或体验分相关的异常项处理掉，再点报名，避免审核驳回。")
    sug.append("2. 提交前再核对一遍活动价和近 30 天最低价，最终以招商中心实时校验为准。")
    return {
        "conclusion": conclusion, "data_lead": "先帮您核对了店铺资质：", "table": tbl,
        "reason": "因为活动报名会先校验店铺资质和价格，所以给您以下几点建议：",
        "suggestions": numbered(sug),
        "operation": "手机上打开千牛 APP → 营销中心，同样能完成报名和查看审核状态。",
        "offers": default_offers("Q1"),
    }


def block_q7(cli: dict, slots: dict) -> dict:
    si = set(slots["sub_intents"])
    parts, leads, tables, sug = [], [], [], []
    if "customer" in si:
        c = next(iter(orch.rows_of(cli, "customer_summary")), {})
        if c:
            parts.append(f"近 30 天复购率 {c.get('repeat_rate_30d', '—')}，CLV {c.get('clv', '—')}")
            leads.append("以下是您店铺的客户与复购数据：")
            tables.append(table(["指标", "数值"], [["30天买家数", c.get("buyer_count_30d", "—")],
                                                 ["新客数", c.get("new_buyer_count_30d", "—")],
                                                 ["复购买家数", c.get("repeat_buyer_count_30d", "—")],
                                                 ["复购率", c.get("repeat_rate_30d", "—")],
                                                 ["CLV", c.get("clv", "—")], ["ARPU", c.get("arpu", "—")],
                                                 ["RFM分层", c.get("segment_rfm", "—")]]))
            sug.append("1. 老客和复购数据是判断大促蓄水能不能少花推广费的依据，高价值沉睡客可以优先用会员券触达。")
        else:
            parts.append("客户复购汇总这块暂时没有记录，我不替您猜复购率")
    if "cashflow" in si:
        cf = orch.rows_of(cli, "cashflow")
        if cf:
            latest = max(cf, key=lambda r: str(r.get("stat_date") or ""))
            parts.append(f"最近结算日现金余额 ¥{float(latest.get('cash_balance') or 0):.2f}、在途应收 ¥{float(latest.get('receivable_in_transit') or 0):.2f}")
            leads.append("以下是您店铺的回款和资金情况：")
            tables.append(table(["指标", "数值"], [["统计日", latest.get("stat_date", "—")],
                                                 ["结算金额", f"¥{float(latest.get('settlement_amount') or 0):.2f}"],
                                                 ["现金余额", f"¥{float(latest.get('cash_balance') or 0):.2f}"],
                                                 ["在途应收", f"¥{float(latest.get('receivable_in_transit') or 0):.2f}"],
                                                 ["结算周期(天)", latest.get("settlement_cycle_days", "—")]]))
            sug.append("2. 备货和加预算前先留出在途应收的时间差，别把还没回笼的钱算进可用现金。")
    if "compliance" in si or "shop_score" in si:
        c = next(iter(orch.rows_of(cli, "compliance")), {})
        if c:
            parts.append(f"违规积分 {c.get('violation_points', '—')}、异常商品 {c.get('abnormal_sku_count', '—')} 件")
            leads.append("以下是您店铺的风控合规记录：")
            tables.append(table(["指标", "数值"], [["违规积分", c.get("violation_points", "—")],
                                                 ["异常商品数", c.get("abnormal_sku_count", "—")],
                                                 ["处罚次数", c.get("penalty_count", "—")],
                                                 ["最近处罚日", c.get("last_penalty_date", "—")],
                                                 ["状态", c.get("status", "—")]]))
            if int(c.get("abnormal_sku_count") or 0) > 0:
                sug.append("3. 有异常商品时先把价格、文案或资质整改完，再报活动，避免报名被挡。")
        else:
            parts.append("风控档案里没有异常记录，我不额外推断具体积分")
    if "gmv_diag" in si:
        od = orch.rows_of(cli, "orders")
        if od:
            total_pay = sum(float(r.get("pay_amount") or 0) for r in od)
            total_ref = sum(float(r.get("refund_amount") or 0) for r in od)
            total_eff = sum(float(r.get("effective_amount") or 0) for r in od)
            parts.append(f"近 30 天成交额（GMV）¥{total_pay:.2f}，其中退款 ¥{total_ref:.2f}，净成交 ¥{total_eff:.2f}")
            leads.append("以下是您店铺的成交与退款情况：")
            tables.append(table(["指标", "数值"], [["窗口累计成交额（GMV）", f"¥{total_pay:.2f}"],
                                                 ["窗口累计净成交", f"¥{total_eff:.2f}"],
                                                 ["窗口累计退款额", f"¥{total_ref:.2f}"],
                                                 ["退款占比", f"{(total_ref / total_pay * 100) if total_pay else 0:.2f}%"]]))
            sug.append("4. GMV 和净成交的差额主要来自退款，核对利润和投放时建议以净成交为准。")
    if "shop_score" in si or "admission" in si:
        prof = next(iter(orch.rows_of(cli, "seller_profile")), {})
        if prof:
            parts.append(f"店铺星级 {prof.get('star_level', '—')}、商品体验分 {prof.get('pxi_score', '—')}")
            leads.append("以下是您店铺的资质与体验指标：")
            tables.append(table(["指标", "当前值"], [["店铺星级", prof.get("star_level", "—")],
                                                  ["商品体验分", prof.get("pxi_score", "—")],
                                                  ["3分钟响应率", prof.get("response_rate_3min", "—")],
                                                  ["近30天退款率", prof.get("return_refund_rate", "—")]]))
            sug.append("5. 星级和体验分达到活动门槛后，还要再核对近 30 天最低价，最终以招商中心实时校验为准。")
    if not parts:
        return {"conclusion": "这项经营数据我这边暂时查不到记录，就不替您推算一个数了。",
                "data_lead": "", "table": [], "reason": "", "suggestions": [],
                "operation": "", "offers": default_offers("Q7")}
    block_data = []
    for lead, t in zip(leads, tables):
        block_data.append(lead)
        block_data += t
    return {
        "conclusion": "；".join(parts) + "。",
        "data_lead": "", "table": block_data,
        "reason": "结合这些数据，给您以下几点建议：" if sug else "", "suggestions": numbered(sug),
        "operation": "这些指标在千牛 → 生意参谋和营销健康中心里也能随时查到。",
        "offers": default_offers("Q7"),
    }


def block_price_term(cli: dict) -> dict:
    return {
        "conclusion": "活动价和普惠券后价不是一回事，查最低价时这两个口径要分开看。",
        "data_lead": "我按您店铺近 30 天的价格记录核对如下：",
        "table": orch.build_price_floor_table(cli, {"sku_ids": []}),
        "reason": "因为活动价是报名时提交的售卖价，普惠券后价是再叠店铺券后的到手价，所以给您以下几点建议：",
        "suggestions": ["1. 报活动前两个价格都核对一遍，别只看标价，避免触发最低价校验或锁价风险。"],
        "operation": "近 30 天最低价在千牛 → 营销中心 → 营销健康中心里可以查到。",
        "offers": default_offers("Q2"),
    }


def block_price_strategy(cli: dict) -> dict:
    return {
        "conclusion": "活动价不一定要一律比日常价低，先把近 30 天最低价和真实毛利率两条线守住再谈折扣。",
        "data_lead": "以下是您店铺近 30 天的最低价格线：",
        "table": orch.build_price_floor_table(cli, {"sku_ids": []}),
        "reason": "因为盲目跟降容易既破价又没利润，所以给您以下几点建议：",
        "suggestions": ["1. 先用保本边界反推能报的最低到手价，再决定活动价和券面额，不要直接按固定折扣跟降。"],
        "operation": "建议价在千牛 → 活动报名页面里调整，提交前会再做一次价格校验。",
        "offers": default_offers("Q3"),
    }


def block_coupon_policy() -> dict:
    return {
        "conclusion": "参加双12不强制额外发券，也没有统一的最低券面额；核心玩法是官方立减，按店铺参与类目统一生效。",
        "data_lead": "", "table": [],
        "reason": "不过有三条实质性约束，不能把券面额随意设：",
        "suggestions": [
            "1. 类目最低让利比例公开口径 1% / 5% / 12%，逐类目以天猫营销规则中心原表与报名页为准，商家可自主加大力度。",
            "2. 活动标价不得高于校验期内最低标价，活动普惠券后价不得高于最低普惠券后价；综合优惠力度不得低于校验期最佳优惠或常卖优惠力度。",
            "3. 券面额结合商品真实毛利自定，可用「券面额 ÷ 商品毛利」看券消耗率，大面额券只绑高毛利款，避免被低毛利爆款核销。",
        ],
        "operation": "券面额、门槛与圈品范围在千牛 → 营销中心 → 优惠券里自行配置。",
        "offers": default_offers("Q2"),
    }


def block_traffic_funnel(cli: dict, slots: dict) -> dict:
    """曝光→点击→访客→加购→支付→净成交漏斗诊断（按问什么答什么，不混入定价/投放结论）。"""
    tr = orch.rows_of(cli, "traffic")
    od = orch.rows_of(cli, "orders")
    imp = sum(int(r.get("impression") or 0) for r in tr)
    clk = sum(int(r.get("click") or 0) for r in tr)
    uv = sum(int(r.get("uv") or 0) for r in tr)
    cart = sum(int(r.get("cart_count") or 0) for r in tr)
    pay = sum(int(r.get("pay_orders") or 0) for r in od)
    gmv = sum(float(r.get("gmv_amount") or 0) for r in od)
    net = sum(float(r.get("net_transaction_amount") or 0) for r in od)
    refund = sum(int(r.get("refund_orders") or 0) for r in od)
    ctr = clk / imp if imp else 0
    cvr = pay / uv if uv else 0
    tail = ("流量涨了成交没涨，要按 CTR 与 CVR 分层定位，不要笼统归因给「流量不精准」。"
            if re.search(r"涨了.{0,6}没涨|没涨", slots["raw_query"]) else
            "按 CTR 与 CVR 分层核对，定位流失发生在哪一层。")
    conclusion = (f"近 30 天曝光 {imp:,} → 点击 {clk:,}（CTR {ctr * 100:.2f}%）→ 访客 {uv:,}（SKU 行合计）"
                  f"→ 加购 {cart:,} → 支付 {pay:,} 单（CVR {cvr * 100:.2f}%）→ 净成交 ¥{net:,.2f}；" + tail)
    table_rows = [
        ["曝光", f"{imp:,}", "推荐/搜索/活动会场累计曝光"],
        ["点击 / CTR", f"{clk:,} / {ctr * 100:.2f}%", "CTR = 点击 ÷ 曝光，看素材与出价吸引力"],
        ["访客 UV", f"{uv:,}", "按 SKU 行合计，跨 SKU 不可直接当店铺去重 UV"],
        ["加购", f"{cart:,}", "蓄水先行指标，通常领先成交 1–7 天"],
        ["支付订单 / CVR", f"{pay:,} / {cvr * 100:.2f}%", "CVR = 支付订单数 ÷ 访客数，看价格力、评价与库存"],
        ["GMV / 净成交", f"¥{gmv:,.2f} / ¥{net:,.2f}", f"退款 {refund} 单，净成交 = GMV − 退款 − 异常单"],
    ]
    return {
        "conclusion": conclusion,
        "data_lead": "按流量日表与成交日表逐层核对：",
        "table": table(["漏斗环节", "数值", "口径与排查方向"], table_rows),
        "reason": "",
        "suggestions": [
            "1. 先比 CTR：曝光够但点击低，优先排查主图、标题、价格展示与出价人群。",
            "2. 再比 CVR：点击进店但支付低，排查价格力、优惠力度、库存、评价与退款率。",
            "3. 最后看加购到支付的流失与退款，把退款与净成交差额单独核对，别只看 GMV。",
        ],
        "operation": "以上指标在千牛 → 生意参谋的流量与交易报表中可按日核对。",
        "offers": default_offers("Q7"),
    }


def block_coupon_exposure() -> dict:
    return {
        "conclusion": "优惠力度确实是影响曝光的因素之一，但平台招商规则没有事前承诺「加大券面额能换多少 % 曝光」，我不能替您给一个可核验的曝光增幅数字。",
        "data_lead": "", "table": [],
        "reason": "流量倾斜由优惠力度、货品实力、库存稳定性共同决定，大券会直接压缩真实毛利率，建议先算清让利上限：",
        "suggestions": [
            "1. 先按真实毛利率（扣掉商品成本、平台服务费、履约与退货损耗）和保本 ROI 反推券面额上限，别为了博曝光把价格打穿保本线。",
            "2. 大面额券只绑高毛利款，并通过圈品、门槛与活动库存控风险，避免被低毛利爆款集中核销。",
            "3. 近 30 天 CTR、CVR 与流量结构可在生意参谋按日核对，用来判断是价格力、素材还是库存拖了后腿。",
        ],
        "operation": "券面额、门槛与圈品在千牛 → 营销中心 → 优惠券里配置；活动规则与资源位以招商中心实时展示为准。",
        "offers": default_offers("Q2"),
    }


def block_coupon_unpaid() -> dict:
    return {
        "conclusion": "不算真正给出去了：下单时优惠券只是被占用，支付成功才算实际核销、才产生您的让利成本。",
        "data_lead": "", "table": [],
        "reason": "按子订单核销口径分三种状态看：",
        "suggestions": [
            "1. 已下单未支付：券被占用/锁定，不计核销与商家成本；订单超时关闭且券仍在有效期内，券会释放回消费者账户。",
            "2. 支付成功：券完成实际核销，商家让利成本成立；后续退款按售后规则处理已核销优惠。",
            "3. 已领取未使用：不计核销，也不计商家券成本；复盘时不要用领券数或下单数代替核销数。",
        ],
        "operation": "实际核销与结算明细以千牛营销中心券数据和平台结算页为准；会员券等特殊券种以规则页为准。",
        "offers": default_offers("Q2"),
    }


def block_traffic_term(cli: dict, slots: dict) -> dict:
    q = slots["raw_query"]
    rows = orch.rows_of(cli, "traffic")
    if not rows:
        return {
            "conclusion": "PV 是浏览量、UV 是去重访客、VISIT 是会话访问次数、DAU 是按自然日去重的日活，四个口径不同，不能直接相加。",
            "data_lead": "口径对照如下：",
            "table": table(["指标", "口径", "常见误区"], [
                ["PV", "页面浏览量，同一访客多次浏览重复计数", "PV/UV 反映访问深度，不能当转化率"],
                ["UV", "一定周期内去重后的独立访客数", "跨平台/跨天口径不可直接相加"],
                ["VISIT", "按 30 分钟会话窗口切分的访问次数", "同一访客一天可多次访问，VISIT ≠ UV"],
                ["DAU", "按自然日去重的日活跃用户数（店铺级）", "不等于任意周期的 UV，不可用 SKU UV 求和代替"],
            ]),
            "reason": "",
            "suggestions": ["1. 汇总店铺 DAU 时按日取 MAX 再求日均，同店同日多行的值重复，直接 SUM 会按 SKU 数放大。"],
            "operation": "这些指标在千牛 → 生意参谋和流量日表里都能按日核对。",
            "offers": default_offers("Q7"),
        }
    # 店铺级 DAU：同店同日各 SKU 行同值，先按日取 MAX 再求日均；禁止多行 SUM
    day_dau = {}
    for r in rows:
        ds = str(r.get("stat_date") or "")
        if ds:
            day_dau[ds] = max(day_dau.get(ds, 0), int(r.get("dau") or 0))
    avg_dau = sum(day_dau.values()) / len(day_dau) if day_dau else 0
    latest_dau = day_dau[max(day_dau)] if day_dau else 0
    pv_sum = sum(int(r.get("pv") or 0) for r in rows)
    uv_sum = sum(int(r.get("uv") or 0) for r in rows)
    visit_sum = sum(int(r.get("visit_count") or 0) for r in rows)
    days = len(day_dau) or 1
    measures = []
    if re.search(r"DAU|日活", q, re.I):
        measures.append(f"日均 DAU 约 {avg_dau:.0f}、最近一日 DAU {latest_dau}")
    if re.search(r"PV|UV|VISIT|访问次数|访问深度|跳失率|流量", q, re.I):
        measures.append(f"PV 合计 {pv_sum:,}、UV（SKU 级合计）{uv_sum:,}、访问次数 {visit_sum:,}")
    if not measures:
        measures.append(f"日均 DAU 约 {avg_dau:.0f}、PV 合计 {pv_sum:,}、UV（SKU 级合计）{uv_sum:,}")
    return {
        "conclusion": "；".join(measures) + "。DAU 是按自然日去重的店铺日活，和 UV/VISIT/PV 口径不同，不能相加。",
        "data_lead": "按流量日表口径给您列一下（DAU 同店同日各 SKU 行同值，按日取 MAX 后求日均）：",
        "table": table(["指标", "口径/数值", "说明"], [
            ["店铺日均 DAU", f"{avg_dau:.0f}", "按自然日去重，同店同日不随 SKU 叠加"],
            ["最近一日 DAU", f"{latest_dau}", f"统计日 {max(day_dau) if day_dau else '—'}"],
            ["PV 合计（按行）", f"{pv_sum:,}", "同一访客多次浏览重复计数"],
            ["UV 合计（按 SKU 行）", f"{uv_sum:,}", "跨 SKU 不可直接当店铺去重 UV"],
            ["访问次数 VISIT", f"{visit_sum:,}", "30 分钟会话窗口计数，访问深度 = PV ÷ VISIT"],
        ]),
        "reason": "",
        "suggestions": ["1. 看店铺整体流量规模以 DAU 与店铺级 UV 为准，不要拿 SKU UV 求和冒充 DAU，也不要预测未来 DAU 单点值。"],
        "operation": "这些指标在千牛 → 生意参谋和流量日表里都能按日核对。",
        "offers": default_offers("Q7"),
    }


def block_stack_rule() -> dict:
    return {
        "conclusion": "店铺券、商品券不能在同一级叠着用，但可以跟跨店满减和官方立减一起平行叠加。",
        "data_lead": "", "table": [],
        "reason": "因为每一层优惠都是先按原价独立判门槛、再逐层扣减，所以给您以下几点建议：",
        "suggestions": ["1. 同一件商品最多核销一张店铺级券，想给顾客更多让利，优先从跨店级或官方立减档位上配。"],
        "operation": "具体叠加状态在千牛 → 营销中心 → 优惠券里可以看到。",
        "offers": default_offers("Q2"),
    }


def block_price_reverse(cli: dict, slots: dict) -> dict:
    target = re.search(r"(?:保证|达到|目标)\s*(\d+(?:\.\d+)?)\s*%", slots["raw_query"])
    tm = float(target.group(1)) / 100 if target else 0.08
    sku = orch.pick_sku(slots, cli)
    rev = orch.reverse_target_price(sku, tm) if sku else None
    if not rev:
        return {"conclusion": "缺少可计算的商品成本，我不替您反推最低价。", "data_lead": "", "table": [],
                "reason": "", "suggestions": ["把商品成本和要报的优惠发我，我再帮您算。"],
                "operation": "", "offers": default_offers("Q3")}
    tbl = table(["项目", "数值"], [
        ["商品当前标价", f"¥{float(sku['list_price']):.2f}"],
        [f"保证 {tm*100:.0f}% 真实毛利率的最低到手价", f"¥{rev['min_price']:.2f}"],
        ["最多还能让利", f"¥{rev['max_discount']:.2f}"],
        ["按该到手价验算毛利率", f"{rev['verified_margin']*100:.2f}%" if rev["verified_margin"] is not None else "—"],
    ])
    return {
        "conclusion": f"要保证 {tm*100:.0f}% 的真实毛利率，{sku['sku_id']} 到手价最低报到 ¥{rev['min_price']:.2f}，相对现在标价最多让 ¥{rev['max_discount']:.2f}。",
        "data_lead": "这笔反推账如下：", "table": tbl,
        "reason": "因为优惠会先扣掉再算毛利，所以给您以下几点建议：",
        "suggestions": ["1. 把券面额和官方立减加起来控制在最多可让利范围内，报名前再用实际档位复核一次。"],
        "operation": "建议价在千牛 → 活动报名里填写，提交后价格会被锁定。",
        "offers": default_offers("Q3"),
    }


def block_breakeven(cli: dict, slots: dict, evidence: dict) -> dict:
    pricing = evidence["calc"].get("pricing", {})
    th = pricing.get("ad_thresholds", {})
    if not pricing.get("stack_breakdown"):
        return {"conclusion": "现在还没有可计算的毛利空间，我不替您报保本线。", "data_lead": "", "table": [],
                "reason": "", "suggestions": ["先确认商品成本和实配券，我再帮您算保本投产比。"],
                "operation": "", "offers": default_offers("Q3")}
    be = th.get("breakeven_roi")
    rows = [
        ["可承受投放费率", f"{th['affordable_ad_rate']*100:.2f}%"],
        ["保本 ROI", str(be) if be else "不可达"],
        ["止损参考线", str(th.get("stop_loss_roi")) if th.get("stop_loss_roi") else "不可达"],
    ]
    if th.get("breakeven_orders") is not None:
        rows.append(["保本单量", f"{th['breakeven_orders']} 单"])
    tbl = table(["项目", "数值"], rows)
    sug = []
    if th.get("breakeven_orders") is not None:
        sug.append(f"1. 活动固定成本需要卖到 {th['breakeven_orders']} 单才能刚覆盖，报之前先看看这个单量有没有把握。")
    sug.append(f"{len(sug)+1}. 实配券确定后要重算一次，别拿 0 优惠的基线去卡投放。")
    return {
        "conclusion": (f"按当前价格算，可承受投放费率 {th['affordable_ad_rate']*100:.2f}%，"
                       f"保本 ROI 是 {be}（每投 1 元广告，至少要带来 ¥{be} 成交才不亏）。" if be else
                       "按当前价格已经没有正毛利空间，保本 ROI 不可达，不建议叠加付费投放。"),
        "data_lead": "这条保本线是这样算出来的：", "table": tbl,
        "reason": "因为保本线取决于扣完优惠和各项成本后的真实毛利率，所以给您以下几点建议：",
        "suggestions": numbered(sug),
        "operation": "目标投产比在千牛 → 直通车/万相台的计划设置里填写。",
        "offers": default_offers("Q3"),
    }


# ==================== 主入口 ====================

def build_merchant_reply(slots: dict, evidence: dict, fused: dict, profile: dict,
                         guidance: bool = False) -> dict:
    """生成对话式商家回答 + 开发者依据（JSON 专用）。"""
    scenes, si = set(slots["scenes"]), set(slots["sub_intents"])
    cli = evidence["cli"]
    gap = fused.get("gap")
    # 仅「库外新玩法 / 过期旧规则」才整体转入缺口回答；低覆盖度仍照常基于真实数据作答
    hard_gap = gap and (slots.get("unknown_new_activity") or
                        bool(re.search(r"往年|去年|旧版|以前|历史版本|过期", slots["raw_query"])))
    if hard_gap:
        is_old = "过期" in gap["gap_tag"]
        sugg = orch.NO_DATA_SUGGESTIONS["gap"]
        main = ("您好！这个问题我暂时没有搜索到当期可核验资料：知识库里只有往年的旧规则，"
                "已经不能拿来指导这次报名了，不敢直接给您套用。建议先在千牛招商中心或找类目小二核对当期口径。"
                if is_old else
                "您好！这个问题我暂时没有搜索到相关资料，知识库里还没有这个玩法的当期官方规则，"
                "不敢随便给您说口径。建议先在千牛招商中心或找类目小二核对，确认后我再帮您结合店铺数据算账。")
        tail = ("\n\n好的，也给您补上通用的报名步骤和风险提示："
                "\n\n**活动参加指引**\n1. 最简做法：千牛 APP → 营销中心 → 活动报名 → 一键报名/批量设置（≤ 3 步）。"
                "\n2. 语音与无障碍替代：可开启页面讲述人模式、千牛语音播报、语音自动转文字与快捷短语。"
                "\n3. 兜底：找不到入口或操作受阻，直接联系千牛人工客服 / 类目小二复核。"
                "\n\n**风险提示**\n- 未核实的新玩法规则不要直接照搬历史经验，最终以平台实时口径为准。"
                if guidance else
                "\n\n您是不是想问：\n" + "\n".join(f"{i}. {s}" for i, s in enumerate(sugg, 1)) +
                "\n\n点一下我马上帮您查～ 也可以让我提供活动参加指引和风险提示。")
        return {
            "markdown": main + tail,
            "glossary": [],
            "follow_up_offers": default_offers(slots["primary_scene"] if slots["primary_scene"] in orch.SCENE_MAP else "Q1"),
            "citations": {
                "wiki": fused["citations"]["wiki"], "sql": fused["citations"]["sql"],
                "calc": fused["citations"]["calc"], "glossary_doc_ids": [],
                "guidance_doc_ids": GUIDANCE_DOCS if guidance else [],
                "audit_markdown": orch.render_markdown(slots, evidence, fused, profile),
                "sparse_skipped": fused["sparse_skipped"], "conflicts": fused["conflicts"],
                "gap": gap, "as_of": datetime.now().strftime("%Y-%m-%d"),
            },
            "guidance_shown": guidance,
        }
    blocks = []
    def add(scene, b):
        b["scene"] = scene
        blocks.append(b)

    if "traffic_funnel" in si:
        add("Q7", block_traffic_funnel(cli, slots))
    elif "coupon_exposure" in si:
        add("Q2", block_coupon_exposure())
    elif "coupon_policy" in si:
        add("Q1", block_coupon_policy())
    elif "coupon_unpaid" in si:
        add("Q1", block_coupon_unpaid())
    elif "traffic_term" in si and "Q1" in scenes:
        add("Q1", block_traffic_term(cli, slots))
    elif "rules_overview" in si:
        add("Q1", block_rules_overview())
    elif "price_term" in si:
        add("Q2", block_price_term(cli))
    elif "price_strategy" in si:
        add("Q3", block_price_strategy(cli))
    elif "price_reverse" in si:
        add("Q3", block_price_reverse(cli, slots))
    elif "breakeven" in si and not ({"profit_calc", "ad_plan"} & si):
        add("Q3", block_breakeven(cli, slots, evidence))
    else:
        if "Q6" in scenes:
            add("Q6", block_q6(cli, slots))
        has_calc_block = bool({"combo_calc", "coupon_list", "profit_calc", "breakeven"} & si)
        if {"combo_calc", "coupon_list", "price_floor", "stack_rule"} & si:
            if "price_floor" in si:
                add("Q2", block_price_term(cli))
            elif {"combo_calc", "coupon_list"} & si:
                add("Q2", block_q2(cli, slots, evidence))
            elif "stack_rule" in si and not has_calc_block:
                add("Q2", block_stack_rule())
        if "Q3" in scenes and not ({"price_strategy", "price_reverse", "breakeven"} & si):
            add("Q3", block_q3(cli, slots, evidence))
        if "Q4" in scenes:
            add("Q4", block_q4(cli, slots, evidence))
        if "Q5" in scenes:
            add("Q5", block_q5(cli, slots, evidence))
        if "Q1" in scenes:
            add("Q1", block_q1(cli, slots))
        if "traffic_term" in si and "Q7" in scenes:
            add("Q7", block_traffic_term(cli, slots))
        elif "Q7" in scenes:
            add("Q7", block_q7(cli, slots))
        if not blocks and "Q2" in scenes:
            add("Q2", block_q2(cli, slots, evidence))

    order = {s: i for i, s in enumerate(slots["scenes"])}
    blocks.sort(key=lambda b: order.get(b["scene"], 99))
    pure_rule_si = {"rules_overview", "coupon_policy", "coupon_unpaid", "traffic_term"}
    uses_shop_data = any(b["scene"] != "Q1" or not (si & pure_rule_si) for b in blocks)
    lines = [greeting(slots, uses_shop_data) + "。", ""]
    # 先给结论；复合问题按场景加自然衔接词，不重复同样的标题
    for idx, b in enumerate(blocks):
        prefix = "**先说结论**：" if idx == 0 else (
            f"**{SCENE_LABEL.get(b.get('scene', ''), '另外')}**：" if b.get("scene") else "**另外**：")
        lines.append(prefix + b["conclusion"])
    lines.append("")
    for idx, b in enumerate(blocks):
        if idx > 0:
            lines.append("")
        if b["data_lead"]:
            lines.append(b["data_lead"])
        lines += b["table"]
        if b["reason"]:
            lines.append("")
            lines.append(b["reason"])
        lines += b["suggestions"]

    # 术语解释：只针对本次正文实际出现的专业名词，释义逐字来自 Wiki
    body_text = "\n".join(lines)
    glossary = explain_terms(body_text)
    gloss_lines = render_glossary(glossary)
    if gloss_lines:
        lines += [""] + gloss_lines

    # 操作方式顺带一提（长版最简操作/无障碍指引留到用户确认后再给）
    ops = [b["operation"] for b in blocks if b["operation"]]
    if ops:
        lines += ["", "操作上也简单：" + " ".join(dict.fromkeys(ops))]

    offers = []
    for b in blocks:
        for o in b["offers"]:
            if o["label"] not in {x["label"] for x in offers}:
                offers.append(o)
    if not offers:
        offers = default_offers(slots["primary_scene"] if slots["primary_scene"] in orch.SCENE_MAP else "Q1")

    if guidance:
        lines += ["", "好的，这就给您补上：", "", "**活动参加指引**",
                  "1. **最简做法**：千牛 APP → 营销中心 → 活动报名 → 一键报名/批量设置（≤ 3 步）。",
                  "2. **语音与无障碍替代**：手机端可开启页面讲述人模式、千牛语音播报、语音自动转文字与快捷短语，不方便打字也能完成。",
                  "3. **兜底**：找不到入口或操作受阻，直接联系千牛人工客服 / 类目小二复核，不用自己猜着提交。",
                  "", "**风险提示**"]
        risk_lines = []
        if {"Q2", "Q3"} & scenes:
            risk_lines.append("- 真实毛利率低于 8% 时先别报，调券或上调活动价之后再确认。")
        if "Q5" in scenes:
            risk_lines.append("- 有效投产比低于止损线就先停投，单次加预算不要超过 20%。")
        if "Q4" in scenes:
            risk_lines.append("- 按补货提前期提前下单，滞销款结合周转天数清仓，别压太多现金。")
        if "Q6" in scenes:
            risk_lines.append("- 上面的分层阈值是模拟专家经验、不是平台官方规定，报名前逐款核对近 30 天最低价与准入。")
        if "Q7" in scenes:
            risk_lines.append("- 稀疏表无记录时是明确跳过，不按 0 算、也不推断，最终以生意参谋后台为准。")
        if not risk_lines:
            risk_lines.append("- 活动价和优惠提交后可能被锁价，报名前请逐项复核，以商家后台实时展示为准。")
        risk_lines.append("- 核验入口：千牛工作台 → 营销中心 → 营销健康中心 / 招商中心；平台规则与实时价格以商家后台展示为准。")
        lines += risk_lines
        if fused.get("gap"):
            lines.append(f"- 知识缺口：{fused['gap']['gap_tag']} 当前未覆盖，已按脱敏方式上报，建议人工复核。")
    else:
        lines += ["", "需要我给您提供活动参加指引和风险提示吗？您也可以直接点下面的问题继续问我："]

    # 开发者依据（仅 JSON 可见，不进入商家回答正文）
    citations = {
        "wiki": fused["citations"]["wiki"],
        "sql": fused["citations"]["sql"],
        "calc": fused["citations"]["calc"],
        "glossary_doc_ids": sorted({t["concept_doc_id"] for t in glossary} |
                                   {d for t in glossary for d in t["source_doc_ids"]}),
        "guidance_doc_ids": GUIDANCE_DOCS if guidance else [],
        "audit_markdown": orch.render_markdown(slots, evidence, fused, profile),
        "sparse_skipped": fused["sparse_skipped"],
        "conflicts": fused["conflicts"],
        "gap": fused["gap"],
        "as_of": datetime.now().strftime("%Y-%m-%d"),
    }
    return {
        "markdown": "\n".join(lines),
        "glossary": glossary,
        "follow_up_offers": offers,
        "citations": citations,
        "guidance_shown": guidance,
    }
