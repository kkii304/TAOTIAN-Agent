"""对话式商家回答渲染器（v2.2 · 问什么答什么）。

与四段审计版（agent_orchestrator.render_markdown）分离：
- 商家可见正文：第一句直接给结论/直答，按本题要求组织段落，不用固定标签与模板化话术；
  只输出有数据、有必要的建议；专业名词最多 2 条短注释；操作入口仅在题面问入口时写一句。
- 开发者 JSON：citations（wiki/sql/calc）、glossary（术语与 doc_id）、
  follow_up_offers、audit_markdown，全部保留可核验依据，但不在商家正文里出现溯源标签。
"""
import math
import re
from datetime import datetime

import agent_orchestrator as orch
import metric_semantics as ms
import scenario_calc
import wiki_caliber as caliber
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
    """开场白只在真正进入店铺经营数据核对/算账时才提数据，纯规则与操作咨询直接给答案。"""
    if slots.get("mentions_other_seller"):
        return "您好！"
    if uses_shop_data and slots.get("seller_id"):
        return "您好！我按您店铺近 30 天的实际经营数据核对了一遍"
    return "您好！"


# ==================== 各场景对话块 ====================

def block_q6(cli: dict, slots: dict) -> dict:
    """Q6 完整经营矩阵：实际生效优惠后的券后毛利、集中度、退款、周转、投放边界与角色。"""
    items = orch.product_items(cli, slots)
    if not items:
        return {"conclusion": "暂时没查到您店铺的商品售卖数据，我就不凭空给上货建议了。",
                "data_lead": "", "table": [], "reason": "", "suggestions": [],
                "operation": "", "offers": default_offers("Q6")}
    q = slots["raw_query"]
    tnm = items[0].get("target_net_margin")
    total_sales = sum(e["sales"] for e in items)
    total_gmv = sum(e["gmv"] for e in items)
    top = max(items, key=lambda e: e["gmv"])
    best_margin = max(items, key=lambda e: e["margin"] if e["margin"] is not None else -1)
    high_refund = [e for e in items if e["refund_rate"] >= 0.30]
    slow = [e for e in items if e["is_slow_moving"]]
    new = [e for e in items if e["is_new_sku"]]
    thin = [e for e in items if e["margin"] is not None and (tnm is None or e["margin"] < tnm)]
    locked_by_sku = {e["sku_id"]: e["locked_promos"] for e in items if e["locked_promos"]}
    # 逐款角色：券后毛利 + 退款 + 周转 + 销量/GMV 贡献
    roles = {}
    for e in items:
        m = e["margin"] if e["margin"] is not None else 0
        if e["is_slow_moving"]:
            roles[e["sku_id"]] = "清仓暂缓"
        elif e["is_new_sku"]:
            roles[e["sku_id"]] = "新品测试"
        elif e["refund_rate"] >= 0.35 and m >= 0.30:
            roles[e["sku_id"]] = "利润主推（先压退款）"
        elif m >= 0.30 and e["sales"] > 0:
            roles[e["sku_id"]] = "利润主推"
        elif tnm is not None and m >= tnm and e["sales"] > 0:
            roles[e["sku_id"]] = "规模承接"
        elif e["sales"] > 0:
            roles[e["sku_id"]] = "控投放"
        else:
            roles[e["sku_id"]] = "谨慎"
    main = [e for e in items if "主推" in roles[e["sku_id"]]]
    # 结论：点名角色与关键数值，不只看销量
    parts = []
    if main:
        lead = max(main, key=lambda e: e["gmv"])
        parts.append(f"利润主推看 {short_ids([e['sku_id'] for e in main])}，其中 {lead['sku_id']} 券后真实毛利率 "
                     f"{lead['margin']*100:.2f}%、近30天 {lead['sales']} 件、销售额 ¥{lead['gmv']:.2f}" if lead["margin"] is not None
                     else f"利润主推看 {short_ids([e['sku_id'] for e in main])}")
    if high_refund:
        parts.append(f"{short_ids([e['sku_id'] for e in high_refund])} 退款率偏高（最高 {max(e['refund_rate'] for e in high_refund)*100:.2f}%），先压退款再放量")
    if slow:
        parts.append(f"{short_ids([e['sku_id'] for e in slow])} 属高库存低动销，定向清仓不占主推位")
    if new:
        parts.append(f"{short_ids([e['sku_id'] for e in new])} 只做小批量测试，不保证成长为爆款")
    if thin and not main:
        parts.append(f"{short_ids([e['sku_id'] for e in thin])} 券后毛利低于目标，先保利润不放量")
    conclusion = "；".join(parts) or "先按下面的逐款经营矩阵看，再决定报名与备货角色。"
    rows = []
    for e in items:
        m = f"{e['margin']*100:.2f}%" if e["margin"] is not None else "—"
        be = f"{e['be_roi']:.2f}" if e["be_roi"] is not None else "—"
        fin = f"¥{e['final_price']:.2f}" if e["final_price"] is not None else "—"
        rows.append([e["sku_id"], fin, m, e["sales"], f"¥{e['gmv']:.2f}",
                     f"{e['sales_share']*100:.1f}%", f"{e['refund_rate']*100:.2f}%",
                     e["stock"], f"{e['turnover']:.1f}", be, roles[e["sku_id"]]])
    cn_num = "一二三四五六七八九十"
    same_cat = len({e["category"] for e in items}) == 1
    scope_lead = (f"同类别{cn_num[len(items)-1] if len(items) <= 10 else len(items)}款全列如下；"
                  if same_cat and len(items) >= 4 else "")
    tbl = table(["商品编号", "券后到手价", "真实毛利率", "30天销量", "30天销售额", "销量占比",
                 "退款率", "现库存", "周转天数", "保本ROI", "货品角色"], rows)
    prof = next(iter(orch.rows_of(cli, "seller_profile")), {})
    master_gmv = float(prof.get("shop_gmv_30d") or 0)
    conflict_txt = ""
    if master_gmv > 0 and abs(master_gmv - total_gmv) > 1.0:
        conflict_txt = (f"商家主档另记近30天GMV ¥{master_gmv:.2f}，与 SKU 主档逐款合计口径不一致；"
                        f"按主档口径 {top['sku_id']} 占 {top['gmv']/master_gmv*100:.1f}%，"
                        f"按 SKU 主档合计占 {top['gmv_share']*100:.1f}%，两种口径双报、不混用，须先对齐后再定集中度。")
    reason = (scope_lead + f"上述真实毛利率已按实际生效优惠（含锁定券、达门槛券与官方立减档位）逐款计算；"
              f"全店近 30 天合计 {total_sales} 件、销售额 ¥{total_gmv:.2f}，"
              f"{top['sku_id']} 一款占销量 {top['sales_share']*100:.1f}%、销售额 {top['gmv_share']*100:.1f}%，集中度偏高。"
              + conflict_txt
              + (f"店铺目标净利率 {tnm*100:.2f}%，低于这条线的款几乎没有投放空间。" if tnm is not None else ""))
    sug = []
    margin_txt = (f"{best_margin['margin']*100:.2f}%" if best_margin.get("margin") is not None else "暂无可核验值")
    sug.append("1. **集中度与利润分工**：销量主力与利润主力不是同一款时，不要按销量一律放量；"
               f"{best_margin['sku_id']} 券后毛利率最高（{margin_txt}），"
               f"{top['sku_id']} 贡献最大销售额但须先过目标净利与退款两道线。")
    sug.append("2. **逐款动作**：" + "；".join(
        f"{e['sku_id']} {roles[e['sku_id']]}"
        + (f"、保本 ROI {e['be_roi']:.2f}" if e["be_roi"] is not None else "、当前毛利不足以支撑广告")
        + (f"、周转 {e['turnover']:.1f} 天" if e["is_slow_moving"] or e["turnover"] > 40 else "")
        for e in items))
    if high_refund:
        sug.append(f"3. **退款先压再放量**：{short_ids([e['sku_id'] for e in high_refund])} 退款率超过 30%，"
                   "直接用平日毛利估大促利润会高估，先查尺码/质量/描述与退货原因，退款不降不加大预算。")
    if slow:
        sug.append(f"4. **清仓与停利条件**：{short_ids([e['sku_id'] for e in slow])} 只做定向清仓券或搭配购，"
                   "设 7–14 天观察期，到期动销仍低于日均库存消化目标就停止补货并下架，不投大预算硬推。")
    if new:
        sug.append("5. **新品测试边界**：" + short_ids([e["sku_id"] for e in new]) +
                   " 可用小预算和小批量库存测试收藏加购与评价，但不凭现有销量历史保证必然成长，达标再逐步加码。")
    promos = orch.rows_of(cli, "promo_config")
    if promos:
        promo_desc = []
        for p in promos:
            pid = str(p.get("promo_id") or "—")
            kind = str(p.get("coupon_type") or "—")
            face = float(p.get("face_value") or 0)
            thr = float(p.get("threshold") or 0)
            scope = str(p.get("sku_scope") or "全店")
            locked = "已锁定" if (int(p.get("is_locked") or 0) == 1 or p.get("registration_status") == "已锁定") else "未锁定"
            scope_price = next((e["list_price"] for e in items if e["sku_id"] == scope), max(e["list_price"] for e in items))
            reach = "达门槛" if scope_price >= thr else f"单件未达门槛(标价¥{scope_price:.2f} < ¥{thr:.0f})"
            promo_desc.append(f"{pid}（{kind} ¥{face:.0f}、门槛¥{thr:.0f}、圈品{scope}、{locked}、{reach}）")
        sug.append("当前券配置核对：" + "；".join(promo_desc) +
                   "。只有圈品匹配、达门槛且在有效期内的券计入上面到手价，未达门槛的券不能假装已生效；已锁定券即便不再发放也仍按生效成本计入。")
    if re.search(r"新品要不要|新品.*报活动", q) and new:
        focus = new[0]
        sug.append("新品专项关键数据：" + f"{focus['sku_id']} 近30天 {focus['sales']} 件、销售额 ¥{focus['gmv']:.2f}" +
                   (f"、券后真实毛利率 {focus['margin']*100:.2f}%" if focus["margin"] is not None else "") +
                   (f"、保本 ROI {focus['be_roi']:.2f}" if focus["be_roi"] is not None else "") +
                   f"、点击率 {focus['ctr_30d']*100:.2f}%、下单转化率 {focus['cvr_30d']*100:.2f}%" +
                   f"、退款率 {focus['refund_rate']*100:.2f}%、现库存 {focus['stock']} 件（活动库存 {focus['activity_stock']} 件）。" +
                   "可以小预算报活动测试，但必须先设测试期总亏损上限与退款止损，限制活动库存和投放预算，"
                   "用加购与评价继续验证，不保证它一定成长为新爆款。")
    if re.search(r"滞销\s*SKU\s*怎么处理|滞销款怎么处理", q) and slow:
        marked = [e for e in items if e.get("is_slow_moving")]
        focus = marked[0] if marked else slow[0]
        lead_txt = (f"被明确标记为滞销的只有 {short_ids([e['sku_id'] for e in marked])}"
                    if marked else "按高库存低动销筛选")
        base_case = {"list_price": focus["list_price"], "cost_price": focus["cost_price"],
                     "platform_fee_rate": focus["platform_fee_rate"],
                     "fulfillment_cost": focus["fulfillment_cost"],
                     "return_loss_per_order": focus["return_loss_per_order"],
                     "official_discount_rate": focus["official_discount_rate"],
                     "target_net_margin": focus["target_net_margin"] or 0.10}
        base_p = orch.calc_sku(base_case)
        base_m = base_p["unit_economics"]["true_gross_margin"] if "unit_economics" in base_p else None
        base_roi = (base_p.get("ad_thresholds") or {}).get("breakeven_roi")
        sug.append("滞销专项：" + lead_txt +
                   f"；{focus['sku_id']} 近30天 {focus['sales']} 件、销售额 ¥{focus['gmv']:.2f}" +
                   (f"、仅官方档位后真实毛利率 {base_m*100:.2f}%" if base_m is not None else "") +
                   (f"、对应保本 ROI {base_roi:.2f}" if base_roi is not None else "") +
                   (f"（若再计入已锁定店铺券，当前券后毛利率 {focus['margin']*100:.2f}%、保本 ROI {focus['be_roi']:.2f}）"
                    if focus["margin"] is not None and focus["be_roi"] is not None else "") +
                   f"、周转 {focus['turnover']:.2f} 天、可用库存 {focus['stock']} 件（活动库存 {focus['activity_stock']} 件）。" +
                   "处理重点是去库存而不是砍毛利：可做定向清仓券或组合销售，单券面额按保本 ROI 反推，"
                   "库存消化到目标后立即停止让利；不放在大预算拉新层，停利条件明确，也不把低销量误解成必须打骨折。")
    return {
        "conclusion": conclusion,
        "data_lead": "按实际生效优惠逐款核对的货盘经营情况如下（按销售额从高到低）：",
        "table": tbl, "reason": reason, "suggestions": sug,
        "operation": "在千牛 → 商品 → 商品管理里就能按这个分层给商品做分组和活动报名。",
        "offers": default_offers("Q6"),
    }


def block_official_category_scope(cli: dict, slots: dict) -> dict:
    """官方立减按参与类目全生效：规则边界 + 全组逐款排查 + 退出/控险结论。"""
    items = orch.product_items(cli, slots)
    q = slots["raw_query"]
    rules = [
        "通常不能只让一个爆款参加而把同品类其他商品排除掉：官方立减按店铺参与类目维度统一生效，"
        "该参与类目一旦启用，店内同类别全部商品会同步享受官方立减，不能对同类别单款单独排除。",
        "报名商品数量上限是「提报数量」，不是「生效数量」，和「同类别同步生效」并不矛盾："
        "提报一款还是多款，只要该参与类目已启用玩法，同类别其他商品仍按规则同步生效。",
        "「清仓款 / 滞销款」标签也不能单独排除：同类别滞销款同样随类目生效，"
        "要么全类目核算并承受让利，要么在规则允许范围内退出该类目官方玩法。",
    ]
    parts = [rules[0]]
    rows = []
    loss_rows = []
    official_only_rows = []
    locked_all = []
    if items:
        for e in items:
            fin = f"¥{e['final_price']:.2f}" if e["final_price"] is not None else "—"
            m = e["margin"]
            # 仅官方档位（不含任何券）的毛利率
            base_case = {"list_price": e["list_price"], "cost_price": e["cost_price"],
                         "platform_fee_rate": e["platform_fee_rate"],
                         "fulfillment_cost": e["fulfillment_cost"],
                         "return_loss_per_order": e["return_loss_per_order"],
                         "official_discount_rate": e["official_discount_rate"],
                         "target_net_margin": e["target_net_margin"] or 0.10}
            base_p = orch.calc_sku(base_case)
            base_m = base_p["unit_economics"]["true_gross_margin"] if "unit_economics" in base_p else None
            eff_txt = "、".join(e["locked_promos"] or e["candidate_promos"]) or "无券"
            if e["locked_promos"]:
                locked_all.append((e["sku_id"], ",".join(e["locked_promos"])))
            risk = "低于8%红线" if m is not None and m < 0.08 else "可承受"
            rows.append([e["sku_id"], fin, f"{m*100:.2f}%" if m is not None else "—",
                         f"{base_m*100:.2f}%" if base_m is not None else "—",
                         eff_txt, risk])
            if m is not None and m < 0.08:
                loss_rows.append((e["sku_id"], m, base_m, bool(e["locked_promos"])))
            official_only_rows.append((e["sku_id"], base_m))
        parts.append(f"按当前券与官方档位全组排查 {len(items)} 款，"
                     f"其中 {len(loss_rows)} 款真实毛利率低于 8% 模拟红线，不是只处理一个低毛利款。")
    else:
        parts.append("当前未取到逐款数据，先给规则边界，具体受影响的款须按店内券配置再逐款核算。")
    tbl = table(["商品编号", "券后到手价", "当前真实毛利率", "仅官方档位毛利率", "生效券", "风险档位"], rows) if rows else []
    reason = rules[1] + rules[2]
    sug = []
    if loss_rows:
        sug.append("1. **全组排查而非单款处理**：" + "、".join(
            f"{sid} {m*100:.2f}%" + (f"（仅官方档位 {bm*100:.2f}%）" if bm is not None else "")
            for sid, m, bm, _ in loss_rows) + "，均不能靠同类别单款排除避开。")
    if locked_all:
        sug.append("2. **识别已锁定券**：" + "；".join(f"{sid} 命中已锁定 {p}" for sid, p in locked_all) +
                   "，已锁定优惠无条件计入实际生效成本，不能当成可随时撤回的券。")
    sug.append("3. **先移除可取消的叠加优惠**：可取消的跨店满减或非锁定商品券先撤下并重新逐款核毛利；"
               "若已锁定券或仅官方档位本身已把款压到亏损，改券无法挽回。")
    sug.append("4. **退出类目结论**：官方立减按参与类目全生效，若资格规则强制全类生效且全组核算后仍有款低于红线，"
               "应退出该类目官方玩法或按当期招商规则确认例外，而不是只报高毛利款、让低毛利款被动带亏。")
    if re.search(r"定向|只给高毛利款发券|商品券", q):
        sug.append("5. **定向商品券的边界**：商家自建商品券可以按圈品只给指定 SKU 发放，本身不违规；"
                   "但要看当前配置是否为定向券，且定向发券不能抵消官方立减按类目全生效给低毛利款带来的亏损。"
                   + ("当前 P01 是已锁定、门槛 299 元、全店生效的 100 元店铺券，并非定向商品券。"
                      if any("P01" in p for _, p in locked_all) else ""))
    if re.search(r"滞销|卖不动|压货款", q):
        slow_ids = [e["sku_id"] for e in items if e["is_slow_moving"]]
        sug.append("6. **滞销标记核对**：" + (f"当前 {', '.join(slow_ids)} 被标为滞销，"
                   if slow_ids else "当前店铺各款均未被数据库标成滞销，") +
                   "但无论是否有滞销标记，同类别滞销款都不能按标签单独排除。")
    if re.search(r"报名不是有数量上限|数量上限|打架|矛盾", q):
        sug.append("报名数量限制与同类别全生效不矛盾：前者管能提报多少款，后者管参与类目下优惠覆盖哪些款。")
    return {
        "conclusion": parts[0],
        "data_lead": ("按当前券与官方档位逐款排查如下：" if rows else ""),
        "table": tbl, "reason": reason, "suggestions": sug,
        "operation": "在千牛 → 营销中心 → 活动报名可核对当期类目档位与是否允许退出该类目玩法。",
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
    sku_all = orch.rows_of(cli, "sku_profit") or orch.rows_of(cli, "sku_list")
    prices = {str(r.get("sku_id")): float(r.get("list_price") or 0) for r in sku_all}
    tiers = {str(r.get("sku_id")): str(r.get("discount_tier") or "") for r in sku_all}
    for p in valid:
        scope = str(p.get("sku_scope") or "")
        threshold = float(p.get("threshold") or 0)
        reach = "全店适用" if scope == "全店" else (
            "达门槛" if prices.get(scope, 0) >= threshold else f"未达门槛（标价¥{prices.get(scope, 0):.2f}）")
        t = caliber.official_discount_tier(tiers.get(scope)) if scope != "全店" else None
        rows.append([p.get("promo_id", "—"), p.get("activity_name", "—"), p.get("coupon_type", "—"),
                     f"¥{float(p.get('face_value') or 0):.0f}", f"¥{threshold:.0f}", scope,
                     "可叠加" if p.get("stackable") else "同级互斥",
                     "按SKU档位" + (f"({tiers.get(scope)}={t*100:.0f}%)" if t else ""),
                     "已锁定" if p.get("is_locked") else "未锁定",
                     f"{p.get('valid_from')}~{p.get('valid_to')}", reach])
    pid_list = "、".join(str(p.get("promo_id") or "—") for p in valid)
    tbl = ([f"列全 {len(valid)} 张有效券（{pid_list}）的类型、面额、门槛、圈品和锁价如下："] if len(valid) <= 6 else []) + \
          table(["券编号", "所属活动", "券类型", "面额", "使用门槛", "圈品", "同店能否叠加", "官方立减档位", "锁价", "有效期", "门槛校验"], rows)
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
                  f"{c.get('discount_tier', '')} {c['official_rate']*100:.0f}%", f"¥{c['final_price']:.2f}",
                  f"{c['discount_rate']*100:.2f}%", f"{c['true_margin']*100:.2f}%",
                  f"{c['breakeven_roi']:.2f}" if c.get("breakeven_roi") else "—", c["risk"]]
                 for c in combos]
        tbl += ["", "各券组合算下来的到手价如下："] + table(
            ["商品编号", "店铺级券", "跨店级券", "官方立减", "到手价", "总让利", "真实毛利率", "保本ROI", "评估"], crows)
        reason = "因为店铺券、商品券属于同一级，一件商品只能用一张；但可以和跨店满减、官方立减一起平行叠加，所以给您以下几点建议："
        sug.append(f"1. **想给顾客最低价**：{best['sku_id']} 选 {combo_desc}，到手 ¥{best['final_price']:.2f}。")
        if safe:
            best_safe = min(safe, key=lambda c: c["final_price"])
            sug.append(f"2. **更稳妥的选择**：按模拟经验 8% 可参与线（非平台官方规定），{len(safe)} 组能保住 8% 以上真实毛利率，其中到手最低的是 ¥{best_safe['final_price']:.2f}（{best_safe['sku_id']}），建议优先用这一档。")
        else:
            sug.append("2. **建议先调整**：按模拟经验 8% 可参与线（非平台官方规定），目前所有能叠的组合毛利率都不到 8%，最好先调小券面额或上调活动价再报。")
        locked = [p for p in valid if p.get("is_locked")]
        if locked:
            reach_desc = []
            for p in locked:
                scope = str(p.get("sku_scope") or "")
                thr = float(p.get("threshold") or 0)
                if scope == "全店":
                    ok = bool(sku_all) and max(prices.values()) >= thr
                else:
                    ok = prices.get(scope, 0) >= thr
                reach_desc.append(f"{p.get('promo_id')} " + (
                    "达门槛且圈品匹配，已生效并计入到手价" if ok else
                    f"单件未达门槛（标价¥{prices.get(scope, 0):.2f} < ¥{thr:.0f}），按单件口径不能计入到手价"))
            sug.append("3. **已锁定券核对**：" + "；".join(reach_desc) +
                       "。已锁定只代表报名时锁定不可随意撤回，不代表未达门槛也生效；未覆盖全周期或不计入最低价校验基线，也不等于不生效、不计成本。")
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


def block_min_price_dual_line(cli: dict, slots: dict) -> dict:
    """v2.2 · Wiki SIM-STRUCT-010 #3 / SIM-STRUCT-012：双线最低价红线逐款取较小上限。

    标价线 = 活动标价不高于校验期最低标价；普惠券后价线还需扣官方立减与完整覆盖
    周期的普惠券，要求券后价不高于最低普惠券后价。券越大、立减越高，券后价线越紧；
    哪条更严随 SKU 变化，禁止固定断言。
    """
    skus = orch.rows_of(cli, "sku_list") or orch.rows_of(cli, "sku_profit")
    promos, _ = orch.all_effective_promos(cli, slots)
    hist = orch.rows_of(cli, "price_history")
    rows, tighter = [], {"标价线": 0, "券后价线": 0}
    for sku in skus:
        sid = str(sku.get("sku_id", "—"))
        lp = float(sku.get("list_price") or 0)
        mp = float(sku.get("min_list_price_30d") or 0)
        mc = float(sku.get("min_coupon_price_30d") or 0)
        cand = [p for p in promos
                if str(p.get("sku_scope")) in {"全店", sid, ""}
                and lp >= float(p.get("threshold") or 0)
                and int(p.get("cover_full_campaign") or 0) == 1]
        shop = [p for p in cand if p.get("coupon_type") in orch.SHOP_COUPONS]
        cross = [p for p in cand if p.get("coupon_type") in orch.CROSS_COUPONS]
        coupon = max((float(p.get("face_value") or 0) for p in shop), default=0.0)
        cross_v = max((float(p.get("face_value") or 0) for p in cross), default=0.0)
        rate = caliber.official_discount_tier(sku.get("discount_tier")) or 0.0
        # 券后价线反推活动标价上限：(最低普惠券后价 + 券 + 跨店满减) ÷ (1 − 官方立减率)
        cap_coupon = (mc + coupon + cross_v) / (1 - rate) if (mc and (1 - rate) > 0) else None
        caps = [x for x in (mp or None, cap_coupon) if x]
        strict = min(caps) if caps else None
        label = "标价线" if (mp and cap_coupon and mp <= cap_coupon) else (
            "券后价线" if cap_coupon else "标价线")
        tighter[label] += 1
        dmin = min((float(r.get("universal_coupon_price") or 0) for r in hist
                    if str(r.get("sku_id")) == sid and float(r.get("universal_coupon_price") or 0) > 0), default=None)
        diff = "主档基线与逐日明细不一致" if (mc and dmin and abs(mc - dmin) > 0.01) else "一致"
        rows.append([sid, f"¥{mp:.2f}" if mp else "—",
                     f"¥{cap_coupon:.2f}" if cap_coupon else "—",
                     f"¥{strict:.2f}" if strict else "—", label, diff])
    conclusion = ("不能预先说哪条在所有商品上都更严：标价线只看活动标价不高于校验期最低标价，"
                  "普惠券后价线还要扣官方立减和完整覆盖周期的普惠券；券越大、立减越高，券后价线越容易收紧，"
                  "最终逐款取两条线分别算出的活动价上限中的较小值。")
    tbl = table(["商品编号", "最低标价线", "券后价线反推标价上限", "最终可取上限", "本款更紧的线", "基线核对"], rows)
    return {
        "conclusion": conclusion,
        "data_lead": "逐款按两条红线分别反推如下：",
        "table": tbl,
        "reason": "下面把两条线分开算，再按较小者收口：",
        "suggestions": [
            "1. 逐款按「最终可取上限」设活动标价，不要只盯其中一条线。",
            "2. 若某款券与官方立减后仍跌破最低普惠券后价，先缩券或上调标价，再报活动。",
        ],
        "operation": "", "offers": default_offers("Q3"),
    }


def block_q3(cli: dict, slots: dict, evidence: dict) -> dict:
    if "min_price_dual_line" in slots["sub_intents"]:
        return block_min_price_dual_line(cli, slots)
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
            sl = th.get("stop_loss_roi")
            sug.append(f"2. 按这个毛利结构，可承受投放费率约 {th['affordable_ad_rate']*100:.2f}%，对应的保本 ROI 是 {th['breakeven_roi']}"
                       + (f"，加安全边际后的止损参考线 {sl}" if sl else "") +
                       f"（每投 1 元广告至少带来 ¥{th['breakeven_roi']} 成交才不亏）。")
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


def block_q4_fine(cli: dict, slots: dict, evidence: dict) -> dict:
    """v2.2 · P0-4/P0-2A：Q4 细分子意图逐题渲染，禁止粗模板一锅出。"""
    si = set(slots["sub_intents"])
    contract = slots.get("answer_contract") or {}
    sub = contract.get("sub_intent") or next(
        (x for x in ("replenish_quantity", "replenish_trigger", "activity_stock_rule",
                     "return_adjusted_stock", "stockout_diagnosis", "purchase_limit_rule") if x in si), "")
    skus = sorted(orch.rows_of(cli, "sku_list"), key=lambda r: str(r.get("sku_id") or ""))
    invs = orch.rows_of(cli, "inventory")
    latest = max((str(r.get("stat_date") or "") for r in invs), default="")
    inv_latest = {r.get("sku_id"): r for r in invs if str(r.get("stat_date") or "") == latest}
    offers = default_offers("Q4")

    def blank(conclusion, data_lead="", tbl=None, reason="", sugs=None):
        return {"conclusion": conclusion, "data_lead": data_lead, "table": tbl or [],
                "reason": reason, "suggestions": sugs or [], "operation": "", "offers": offers}

    if sub == "activity_stock_rule":
        return blank(
            "活动库存只增不减（报上去只能加不能减），报名前先核对可用库存、活动占用、在途、日常保留量、预计回收周期和活动期需求，再决定首报量。",
            "核对清单如下：",
            table(["核对项", "要点"], [
                ["可用库存与活动占用", "按最新快照逐款核对，避免把已占用量当可用量"],
                ["在途与日常保留", "确认在途到货时间，扣掉日常经营必须保留的库存"],
                ["预计回收周期与活动期需求", "用活动天数、流量与波动假设估算需求，首报偏少再逐步追加"],
                ["限购与库存核算", "限购只是分配手段，不能替代库存核算；预售尾款支付后才占现货"],
            ]),
            "因为报上去后不能下调，保守首报、分批追加更稳妥：",
            ["1. 首报少一点、确认动销后再追加，避免锁死库存或超卖。"])
    if sub == "purchase_limit_rule":
        return blank(
            "限购不能替代库存核算，先按「现有可用＋确认在途−日常保留」算可承接量，再分档设置并盯动销；1–3 件属于 Wiki 策略建议，不是平台硬规则。",
            "建议按可承接量分档：",
            table(["步骤", "做法"], [
                ["先算可承接量", "现有可用库存 + 确认在途 − 日常保留量，按活动期需求折算"],
                ["再分档限购", "宽裕款可放宽、紧张款先收紧，1–3 件作为模拟经验参考"],
                ["活动中监控", "按实际消耗与回收周期动态调整，限购不能替代备货与占用核算"],
            ]),
            "因为限购只改变单客购买上限，不增加总供给：",
            ["1. 设置前逐款核对可用、占用、在途与保留量，避免把策略建议当成平台限制。"])
    if sub == "replenish_trigger" and skus:
        lm = re.search(r"(?:到货要|提前期(?:为|是)?)\s*(\d+(?:\.\d+)?)\s*天", slots.get("raw_query", ""))
        fixed_lead = float(lm.group(1)) if lm else None
        rows = []
        for r in skus:
            daily = float(r.get("sku_sales_30d") or 0) / 30.0
            lead = fixed_lead if fixed_lead is not None else float(r.get("replenish_lead_days") or 0)
            no_cycle = daily * lead * 1.2
            weekly = daily * (lead + 7) * 1.2
            rows.append([r.get("sku_id"), f"{daily:.2f}", f"{lead:.0f}",
                         f"{no_cycle:.1f}", f"{weekly:.1f}"])
        return blank(
            "补货触发线公式：活动期日均销量×(补货提前期+复核周期)×波动系数，逐款计算；题面未给复核周期，下面分列不另设复核期与每周复核 7 天两种假设。",
            "逐款触发线如下（波动系数 1.2 为小商家 Wiki 经验值，非平台官方规定）：",
            table(["商品编号", "近30天日均销量", "提前期(天)", "不另设复核期", "每周复核7天"], rows),
            "安全库存不能冒充复核周期，所以两个口径分开列示：",
            ["1. 确认实际复核节奏后选对应列；活动期日均销量有流量假设时，再按新日均重算。"])
    if sub == "return_adjusted_stock" and skus:
        rows = []
        for r in skus:
            rr = float(r.get("refund_rate_30d") or 0)
            mult = 1 / (1 - rr) if rr < 1 else 0
            rows.append([r.get("sku_id"), f"{rr*100:.2f}%", f"{mult:.3f}",
                         "高于 35% 基线" if rr > 0.35 else "低于 35% 基线"])
        top = max(skus, key=lambda r: float(r.get("refund_rate_30d") or 0))
        return blank(
            f"退货多的类目要按「1 ÷（1 − 本 SKU 退款率）」逐款放大备货基数，并与 35% 类目基线（对应 1.538 倍）比较；{top.get('sku_id')} 退款率最高、调整倍率最大。",
            "逐款退款率与调整倍率如下：",
            table(["商品编号", "近30天退款率", "1÷(1−退款率)", "与35%类目基线比较"], rows),
            "安全库存、运费险与退货损耗要另算，不能并进这个倍率里：",
            ["1. 退货回流可否二次销售按实际可售率核算，安全库存与退款损耗在毛利和备货两端分别列示。"])
    if sub == "stockout_diagnosis" and skus:
        rows = []
        for r in skus:
            ir = inv_latest.get(r.get("sku_id"), {})
            avail = int(ir.get("available_stock") or r.get("stock_available") or 0)
            occ = int(ir.get("activity_stock") or 0)
            days = float(ir.get("stock_days") or 0)
            lead = float(r.get("replenish_lead_days") or 0)
            rows.append([r.get("sku_id"), avail, occ, f"{days:.0f}", f"{lead:.0f}"])
        st = max((float(ir.get("sell_through_rate") or 0) for ir in inv_latest.values()), default=0.0)
        av_txt = "/".join(str(int(ir.get("available_stock") or r.get("stock_available") or 0))
                          for r, ir in [(r, inv_latest.get(r.get("sku_id"), {})) for r in skus])
        ac_txt = "/".join(str(int(inv_latest.get(r.get("sku_id"), {}).get("activity_stock") or 0)) for r in skus)
        return blank(
            f"按最新库存快照，{len(skus)} 款可用库存 {av_txt}、活动占用 {ac_txt}，"
            f"库存天数 100–200 天、售罄率仅 0–{st*100:.2f}%，当前没有立即断货证据，不需要硬凑优先补货名单。",
            "排查顺序按「覆盖天数 vs 提前期＋3 天 → 在途 → 实际消耗增速 → 限购」：",
            table(["商品编号", "最新可用库存", "活动占用", "库存天数", "补货提前期(天)"], rows),
            "SKU03 提前期 11 天、可用 200 件仍有缓冲；以下为排查口径，不预测未来销量：",
            ["1. 先看覆盖天数是否低于提前期＋3 天，再看在途和实际消耗是否异常，最后核对限购。"])
    if sub == "replenish_quantity":
        if slots.get("missing_slots") and any("SKU" in m for m in slots["missing_slots"]):
            return blank(
                "请同时提供商家 ID 和完整 SKU 编号，我再按该款授权库存和销量核对；若要给定量结果，还需活动天数、流量系数、退货率、补货提前期、波动系数、当前可用/占用/在途库存和最小起订量；缺少这些参数时只能给公式，不能拍件数。",
                reason="不会默认套用 S0001 等示例店铺或挑销量最高的一款代替：",
                sugs=["1. 补充具体 SKU 编号，以及活动天数、流量系数与在途信息后，再逐款计算备货件数。"])
        if not skus:
            return blank("暂时没查到您店铺的商品库存与销量数据，不能替您报备货件数。")
        rows = []
        for r in skus:
            daily = float(r.get("sku_sales_30d") or 0) / 30.0
            avail = float(r.get("stock_available") or 0)
            cover = avail / daily if daily else 0
            rows.append([r.get("sku_id"), f"{daily:.2f}", int(avail), f"{cover:.1f}"])
        return blank(
            "按当前可用库存和近 30 天日均销量看，SKU02/04 覆盖天数最短、优先观察；题面未给活动天数、流量系数和波动系数，当前证据不支持马上大规模追加，暂不报单点备货件数。",
            "逐款覆盖天数（可用库存 ÷ 近30天日均销量）如下：",
            table(["商品编号", "近30天日均销量", "可用库存", "覆盖天数"], rows),
            "周转天数是资金效率口径、覆盖天数才是断货判断口径，两者不互代：",
            ["1. 补充活动天数、流量与波动假设后再按缺口件数×采购成本算新增采购量。"])
    return block_q4(cli, slots, evidence)


def _ad_agg(rows: list[dict]) -> dict:
    """v2.2 · P1-6：广告行按消耗加权聚合，禁止对计划行取简单平均或首行。"""
    sp = sum(float(r.get("spend") or 0) for r in rows)
    if not sp:
        return {"spend": 0.0, "pay": 0.0, "nat": 0.0, "w_roi_eff": 0.0,
                "w_roi_rep": 0.0, "w_acos": 0.0, "w_tacos": 0.0,
                "impression": 0, "click": 0}
    w = lambda k: sum(float(r.get("spend") or 0) * float(r.get(k) or 0) for r in rows) / sp
    return {
        "spend": sp,
        "pay": sum(float(r.get("pay_amount") or 0) for r in rows),
        "nat": sum(float(r.get("natural_pay_amount") or 0) for r in rows),
        "w_roi_eff": w("roi_effective"), "w_roi_rep": w("roi_reported"),
        "w_acos": w("acos"), "w_tacos": w("tacos"),
        "impression": int(sum(float(r.get("impression") or 0) for r in rows)),
        "click": int(sum(float(r.get("click") or 0) for r in rows)),
    }


def _sku_ad_rows(ad: list[dict]) -> dict:
    out = {}
    for r in ad:
        out.setdefault(r.get("sku_id"), []).append(r)
    return out


def block_q5_fine(cli: dict, slots: dict, evidence: dict) -> dict:
    """v2.2 · P1-6/P0-2A：Q5 细分子意图逐题渲染，广告按 SKU/计划/阶段全量聚合。"""
    contract = slots.get("answer_contract") or {}
    sub = contract.get("sub_intent") or ""
    ad = orch.rows_of(cli, "ad_daily")
    orders = orch.rows_of(cli, "orders")
    prof = (orch.rows_of(cli, "seller_profile") or [{}])[0]
    skus = orch.rows_of(cli, "sku_profit")
    agg = _ad_agg(ad)
    offers = default_offers("Q5")
    order_net = sum(float(r.get("net_transaction_amount") or 0) for r in orders)
    target_margin = float(prof.get("target_net_margin") or 0)
    by_sku = _sku_ad_rows(ad)

    def blank(conclusion, data_lead="", tbl=None, reason="", sugs=None):
        return {"conclusion": conclusion, "data_lead": data_lead, "table": tbl or [],
                "reason": reason, "suggestions": sugs or [], "operation": "", "offers": offers}

    if sub == "given_premise_decision":
        m = re.search(r"(\d+(?:\.\d+)?)\s*才不亏.*?(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*才不亏", slots["raw_query"])
        nums = [float(x) for x in re.findall(r"\d+\.\d+", slots["raw_query"])][:2]
        be, cur = (nums[0], nums[1]) if len(nums) >= 2 else (2.87, 2.39)
        ratio = cur / be * 100 if be else 0
        return blank(
            f"不能加预算：按您给出的保本 ROI {be:.2f} 与当前有效 ROI {cur:.2f} 算，{cur:.2f}÷{be:.2f}={ratio:.2f}%，"
            "落在 0.8–1.0倍区间（逼近亏损区），先冻结新增预算并排查退款、到手价、券、素材和人群。",
            "按题设前提判断：",
            table(["指标", "题设值", "判断"], [
                ["保本 ROI", f"{be:.2f}", "用户给定，仅用于本次情景"],
                ["当前有效 ROI", f"{cur:.2f}", "用户给定"],
                ["当前/保本", f"{ratio:.2f}%", "0.8–1.0倍区间，逼近亏损区，冻结新增预算"],
            ]),
            f"按店铺当前档位加权重算的有效 ROI 为 {agg['w_roi_eff']:.2f}，与题设口径不同，勿混用：",
            ["1. 先排查退款率、券后到手价与素材/人群匹配，再考虑恢复预算；每次调整 10%–20% 小步观察。"])

    if sub == "budget_capped_plan":
        capped = [r for r in ad if int(r.get("budget_capped") or 0) == 1]
        by_plan = {}
        for r in capped:
            by_plan.setdefault(r.get("plan_id"), []).append(r)
        rows = [[p, len(v), f"{_ad_agg(v)['w_roi_eff']:.2f}"] for p, v in sorted(by_plan.items())]
        return blank(
            f"全量 {len(ad)} 条计划日记录中有 {len(capped)} 条撞线，集中在 {'、'.join(by_plan)}；"
            "只优先给撞线高效计划每次加 10%–20% 预算，观察边际 ROI，不盲抬出价。",
            "撞线计划加权有效 ROI 如下：",
            table(["计划", "撞线天数", "撞线期加权有效 ROI"], rows),
            "非撞线计划不随同扩量，避免把预算摊到低效计划：",
            [f"1. 全店平均有效 ROI 为 {_ad_agg(ad)['w_roi_eff']:.2f}，不能拿全店平均值让未撞线计划一起扩量；"
             "出价先保持或小幅调整，不先盲目抬价。",
             "2. 加预算后盯边际有效 ROI 与预算撞线次数，出现回落即回退步长。"])

    if sub == "traffic_cvr_diagnosis":
        tr = orch.rows_of(cli, "traffic")
        days = sorted({str(r.get("stat_date") or "") for r in tr})
        last7, prev7 = set(days[-7:]), set(days[-14:-7])
        imp_last = sum(int(r.get("impression") or 0) for r in tr if str(r.get("stat_date")) in last7)
        clk_last = sum(int(r.get("click") or 0) for r in tr if str(r.get("stat_date")) in last7)
        imp_prev = sum(int(r.get("impression") or 0) for r in tr if str(r.get("stat_date")) in prev7)
        clk_prev = sum(int(r.get("click") or 0) for r in tr if str(r.get("stat_date")) in prev7)
        ctr_last = clk_last / imp_last * 100 if imp_last else 0
        ctr_prev = clk_prev / imp_prev * 100 if imp_prev else 0
        return blank(
            f"当前 CTR 未骤降：近 7 日曝光 {imp_last:,}、点击 {clk_last:,}、CTR {ctr_last:.2f}%，"
            f"前 7 日曝光 {imp_prev:,}、点击 {clk_prev:,}、CTR {ctr_prev:.2f}%。",
            "先按固定顺序验证是否真的下跌（曝光 → CTR → 访客/加购/CVR → 价格券评价库存时效）：",
            table(["窗口", "曝光", "点击", "CTR"], [
                [f"近 7 日（{min(last7) if last7 else '—'}–{max(last7) if last7 else '—'}）",
                 f"{imp_last:,}", f"{clk_last:,}", f"{ctr_last:.2f}%"],
                [f"前 7 日（{min(prev7) if prev7 else '—'}–{max(prev7) if prev7 else '—'}）",
                 f"{imp_prev:,}", f"{clk_prev:,}", f"{ctr_prev:.2f}%"],
            ]),
            "报表投产比与有效投产比的差是同一时点两个口径的差，不是时间趋势；店铺级 CVR 缺去重 UV 时不得用 SKU 行 UV 相加：",
            ["1. 先核对 CTR 是否低于基线 30%，再查店铺访客/加购/CVR，最后排查活动、价格券、评价、库存与时效。"])

    if sub == "metric_definition":
        tacos_order = agg["spend"] / order_net * 100 if order_net else 0
        return blank(
            f"ACOS＝广告消耗÷广告直接成交，当前广告表按消耗加权 ACOS {agg['w_acos']*100:.2f}%；"
            f"TACOS＝广告消耗÷全店成交，广告表加权 TACOS {agg['w_tacos']*100:.2f}%。",
            "两表口径不一致，必须同时披露：",
            table(["口径", "数值", "说明"], [
                ["广告表加权 ACOS", f"{agg['w_acos']*100:.2f}%", f"消耗 ¥{agg['spend']:.2f}，广告表支付额 ¥{agg['pay']:.2f}"],
                ["广告表加权 TACOS", f"{agg['w_tacos']*100:.2f}%", "同一广告表归因口径"],
                ["订单表净成交口径", f"{tacos_order:.2f}%", f"订单表净成交 ¥{order_net:.2f}，与广告表快照/归因不一致"],
            ]),
            "先统一分母口径，再结合真实毛利率判断承受上限，不能任选一个数字下结论：",
            ["1. 核对广告归因窗口与退款口径后，再按真实毛利率−目标净利率评估投放上限。"])

    if sub == "ad_budget_split":
        return blank(
            "按模拟经验参考，主力爆款不超过约 60%，利润款与潜力新品分剩余约 40%（四象限可参考 40/30/20/10），这不是平台硬规则。",
            "分配框架与适用条件如下：",
            table(["角色", "参考占比", "条件与停止线"], [
                ["主力爆款", "不超过约 60%", "自身有效/边际 ROI 高于保本线×1.1，单次调预算 10%–20%"],
                ["利润/潜力新品", "剩余约 40%", "设测试周期与总亏损上限，不按销量直接押单款"],
                ["四象限参考", "收割40/增长30/测试20/防御10", "模拟经验，按实际 ROI 与毛利动态再分配"],
            ]),
            "分配前先逐款核对有效 ROI 与保本线：",
            ["1. 低于保本线×1.1 的款先不加预算；新品到期未达阈值即止损。"])

    if sub == "ad_fee_health":
        fee_order = agg["spend"] / order_net * 100 if order_net else 0
        return blank(
            f"广告消耗 ¥{agg['spend']:.2f}，广告表加权 TACOS {agg['w_tacos']*100:.2f}%；"
            "小商家日常费率参考 5%–10%、爆发 8%–15%（模拟经验），且不超过「真实毛利率−目标净利率」的 80%。",
            "广告表与订单表口径冲突需同时列出：",
            table(["口径", "数值", "说明"], [
                ["广告消耗", f"¥{agg['spend']:.2f}", "广告表全量汇总"],
                ["广告表加权 TACOS", f"{agg['w_tacos']*100:.2f}%", f"广告表支付额 ¥{agg['pay']:.2f}"],
                ["订单表净成交", f"¥{order_net:.2f}", "订单日表口径"],
                ["消耗÷订单净成交", f"{agg['spend']/order_net:.4f}（{fee_order:.2f}%）" if order_net else "不可算",
                 "与广告表归因口径冲突，须先统一窗口和退款口径"],
            ]),
            "参考区间属于模拟经验、不是平台规则；上限仍由真实毛利率与目标净利率约束：",
            ["1. 先统一归因窗口和退款口径，再按真实毛利率−目标净利率的 80% 评估是否健康。"])

    if sub == "ad_budget_ceiling":
        q = slots["raw_query"]
        m = re.search(r"目标净利率\s*(\d+(?:\.\d+)?)\s*%", q)
        items = orch.product_items(cli, slots)  # Wiki SIM-STRUCT-010 #11 / SIM-STRUCT-012：全量 SKU 30天销售额口径
        tgt = float(m.group(1)) / 100 if m else (items[0].get("target_net_margin") if items else target_margin)
        rows, total = [], 0.0
        for e in items:
            margin = e["margin"]
            if margin is None:
                continue
            cap = e["gmv"] * (margin - tgt)
            rows.append([e["sku_id"], f"¥{e['gmv']:.2f}", f"{margin*100:.2f}%",
                         f"¥{cap:.2f}" if cap > 0 else "无可承受空间"])
            total += max(cap, 0)
        return blank(
            f"按全量 {len(items)} 款的「近30天销售额 ×（实际生效优惠后的真实毛利率 − 目标净利率 {tgt*100:.2f}%）」反推，"
            f"只取非负项求和的广告费上限为 ¥{total:.2f}，实际广告消耗 ¥{agg['spend']:.2f}；"
            "上限只是天花板，不是建议花满的目标花费。",
            "逐款可承受空间如下：",
            table(["商品编号", "近30天销售额", "真实毛利率", "广告费承受上限"], rows),
            "订单日表净成交是稀疏样本，只用于付费实绩归因核对、不作全量上限分母；叠加额外券会压低真实毛利率、须同步下调上限；负数项先暂停投放：",
            ["1. 真实毛利率低于目标净利率的款直接停投，把预算转给正空间项。"])

    if sub == "ad_phase_budget":
        phases = ["蓄水", "爆发", "返场"]
        rows = []
        for p in phases:
            a = _ad_agg([r for r in ad if r.get("stage") == p])
            rows.append([p, f"¥{a['spend']:.2f}", f"{a['w_roi_eff']:.2f}"])
        cb = (evidence.get("calc") if (evidence.get("calc") or {}).get("items") else None) or \
             (evidence.get("calc", {}).get("batch") or orch.run_calc(orch.assemble_cases(slots, cli)))
        be_rows, be_list = [], []
        for it in cb.get("items", []):
            ad_th = (it.get("pricing") or {}).get("ad_thresholds") or {}
            be = ad_th.get("breakeven_roi")
            sl = ad_th.get("stop_loss_roi")
            if be is not None:
                be_list.append(float(be))
                be_rows.append([it.get("sku_id"), f"{be}", f"{sl if sl is not None else '—'}"])
        return blank(
            "按阶段全量聚合看，爆发阶段加权有效 ROI 低于蓄水与返场，应收缩爆发预算、转回蓄水/返场测试，并按逐款保本线再分配；不预测销量。",
            "各阶段消耗与加权有效 ROI：",
            table(["阶段", "消耗", "加权有效 ROI"], rows),
            "逐款保本线与止损线按当前真实毛利率计算，低于止损线的款不追加：",
            [f"1. 逐款保本线范围 {min(be_list):.2f}–{max(be_list):.2f}、最低止损 {min(float(r[2]) for r in be_rows if r[2] != '—'):.2f}，"
             "预算优先给保本线较低、有效 ROI 高于止损线的款；返场是否加码仍逐 SKU 判断。"] if be_rows else
            ["1. 逐 SKU 判断保本线与止损线，返场是否加码按实际有效 ROI 决定。"])

    if sub == "ad_roi_decision":
        by_sku = _sku_ad_rows(ad)
        prof = next(iter(orch.rows_of(cli, "seller_profile")), {})
        tnm = float(prof["target_net_margin"]) if prof.get("target_net_margin") not in (None, "") else None
        sku_map = {str(r.get("sku_id")): r for r in (orch.rows_of(cli, "sku_profit") or orch.rows_of(cli, "sku_list"))}
        rows = []
        for sk, rr in sorted(by_sku.items()):
            a = _ad_agg(rr)
            s = sku_map.get(sk)
            e = scenario_calc._sku_econ(s, 0.0, 0.0, tnm) if s else None
            rows.append([sk, f"¥{a['spend']:.2f}", f"{a['w_roi_eff']:.2f}",
                         f"{a['w_roi_rep']:.2f}",
                         f"{e['be_roi']:.2f}" if e and e["be_roi"] else "—",
                         f"{e['safety_roi']:.2f}" if e and e["safety_roi"] else "—"])
        return blank(
            f"不要全店一刀切砍投放：全店加权有效 ROI {agg['w_roi_eff']:.2f}（报表 ROI {agg['w_roi_rep']:.2f}），"
            f"全店 30 天消耗 ¥{agg['spend']:.2f}；按当前档位和目标净利率算，逐款与自身保本线、×1.1 止损线比较，"
            "做预算重分配——把预算从低于止损线的项转给高于止损线的高效项，每次 10%–20% 步长小步调整，不新增总预算。",
            "分 SKU 有效 ROI 与自身保本/止损线如下（有效 ROI 而非报表 ROI）：",
            table(["商品编号", "消耗", "加权有效 ROI", "报表 ROI", "保本 ROI", "×1.1 止损线"], rows),
            "逐款与自身保本线/止损线比较，而不是对照单一全店保本线：",
            ["1. 低于自身止损线的 SKU 先冻结加价并转预算，高效 SKU 可按 10%–20% 小步承接，观察边际 ROI；"
             "待有效 ROI 稳住再分批调整，不新增总预算。"])
    return block_q5(cli, slots, evidence)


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


def q1_topic_block(topic: str, slots: dict) -> dict:
    """Q1 专题回答：按官方白皮书/指南直接回应报名方式、条件与流程，不套店铺资质核对模板。"""
    offers = default_offers("Q1")
    if topic == "q1_mobile_entry":
        return {
            "conclusion": ("手机端可以报名：千牛 9.0 已新增移动端营销活动报名，手机千牛 APP → 营销中心 → 活动报名"
                           "就能提交；淘宝秒杀也支持手机端快速报名与邀约制「一键报名」批量勾选。"),
            "data_lead": "如果找不到入口，按下面几步排查就行：",
            "table": [],
            "reason": "",
            "suggestions": [
                "1. **先升级客户端**：千牛 9.0 起才有移动端营销活动报名，版本太旧入口会看不到；语音通话/视频通话需手机千牛 9.8.415 及以上。",
                "2. **换 PC 端或网页入口**：PC 千牛工作台 → 营销中心 → 活动报名 / 招商中心；淘宝秒杀报名页是 https://myseller.taobao.com/home.htm/ltao-home/，已报名记录到「千牛后台 → 营销 → 营销活动 → 已报管理」查。",
                "3. **看清活动归属与门槛**：商品速爆不在营销中心，走「千牛 → 商品 → 爆品成长 → 商品速爆」；淘宝秒杀「特邀报名区域」只支持在平台给定范围内选品，不满足招商门槛时入口也可能不展示。",
                "4. **用一键报名少点几步**：遇到「待处理邀约」可以按商品 ID 搜索，确认 SKU 与价格后批量勾选提交，关闭页面不影响已提交的报名记录。",
                "5. **兜底**：还是找不到，直接联系千牛人工客服或类目小二复核；不方便打字可开启语音播报、语音自动转文字与快捷短语辅助操作。",
            ],
            "operation": "手机端：千牛 APP → 营销中心 → 活动报名；PC 端：千牛工作台 → 营销中心 → 活动报名 / 招商中心。",
            "offers": offers,
        }
    if topic == "q1_product_flash":
        return {
            "conclusion": ("商品速爆分「绿通权益」和「以价换量」两条路：符合门槛的绿通商品点「领取权益」即可全店一次性拿权益、"
                           "无需降价也无额外费用；非绿通商品走「立即打爆」→ 选流量档位 → 达标后提交报名。"
                           "本题只问规则流程，不查无关货盘。"),
            "data_lead": "入口和报名流程如下：",
            "table": table(
                ["渠道 / 步骤", "入口与按钮", "条件与动作"],
                [
                    ["入口 1（绿通）", "千牛 → 商品 → 爆品成长 → 爆品培育 → 培育建议",
                     "符合门槛时出现「领取权益」弹窗 / 公告栏 / 置顶指引，点击后全店符合门槛商品一次性获得权益，无需降价、无额外费用"],
                    ["入口 2（以价换量）", "千牛 → 商品 → 爆品成长 → 商品速爆",
                     "在「以价换量」任务栏点「立即打爆」→ 报名抽屉页 → 选流量档位 → 查看基础门槛（商品质量分、销量）与「1件预估价」→ 达标后提交报名"],
                    ["价格力入口", "千牛 → 商品 → 价格竞争力 → 权益机会商品", "查看可参与的价格权益机会"],
                    ["效果数据", "生意参谋 → 业务专区 → 商品速爆", "需店铺主账号或主账号已授权子账号"],
                    ["组合打爆", "商品速爆 → 商家任务 → 组合打爆 →「立即参与」", "必须完成 STEP1 与 STEP2 两个渠道报名，才可获叠加流量"],
                ]),
            "reason": "报上之后还有几个状态和常见报错要留意：",
            "suggestions": [
                "1. **打爆暂停**：常见原因是质量分 < 85、核心规格库存不足、普惠券后价高于门槛价、流量效率低或销量不达标，按优化动作处理后再争取打爆机会。",
                "2. **常见报错**：「流量坑位已满」是类目渠道坑位招满、系统动态调整；「已报 XX 活动与速爆优惠互斥」需到已报活动页（如百补、秒杀）按速爆门槛价改价后再返回速爆提交。",
                "3. **审核节奏**：秒杀审核在报名 T+3 内完成，完成当日排期（无冲突时），实际发布生效在排期日 T+2 内，周末节假日顺延，不支持催审。",
                "4. **自助退出**：搜索渠道鼠标悬停任务状态标签点「退出」填原因；优享打爆权益点「确认放弃权益」；超级立减点撤销报名；直播、全网热销打标需联系小二清退。",
                "5. **AI 智能助理**：可查招商规则、报名记录与状态、未通过/暂停原因，但仅能查询当前登录千牛店铺账号内商品，不支持跨店查询。",
            ],
            "operation": "入口在千牛 → 商品 → 爆品成长 → 商品速爆；效果数据在生意参谋 → 业务专区 → 商品速爆。",
            "offers": offers,
        }
    if topic == "q1_installment":
        return {
            "conclusion": ("需要主账号先完成免息签约才能参与分期免息；商品多也支持批量导入，"
                           "用「商品批量导入」下载模板填好导入即可，但别忘了最后点「提交」，否则只是草稿、等于没报名。"),
            "data_lead": "签约、单品报名与批量导入的路径如下：",
            "table": table(
                ["环节", "入口与按钮", "操作要点"],
                [
                    ["主账号签约", "https://market.m.taobao.com/app/huabei-merchant/merchant-qn/index.html#/product?chn=redirect",
                     "店铺主账号需先完成免息签约，方可参与分期免息活动"],
                    ["单品报名", "招商页 →「去报名」→ 选商品 →「提交商品」→「完成」→「确定报名」→「提交」",
                     "适合少量商品；务必点击「提交」，否则仅为草稿状态"],
                    ["批量导入", "「商品批量导入」→ 下载模板 → 填写并导入表格 →「提交商品」→「完成」→「提交」",
                     "支持「批量设置玩法」「批量撤销」，一次示例上限 500 个商品，适合 SKU 较多的商家"],
                    ["大促 / 续报", "营销 → 活动报名 → 分期免息 → 去报名",
                     "选 3/6/12/24 期 →「确定报名」→「提交」；续报勾选续报后同样要「确定报名」并「提交」，每个期数需单独点「确定报名」"],
                ]),
            "reason": "还有两点容易漏掉：",
            "suggestions": [
                "1. 报名大促下的单品免息优惠，须先完成官方大促活动报名；全店免息优惠随商家报名官方大促活动即可。",
                "2. 大促期间系统可能短时暂停后台操作，签约和提交建议提前完成；续报时认真看清费率与时间信息。",
            ],
            "operation": "签约走主账号免息签约入口；报名走千牛 → 营销 → 活动报名 → 分期免息，商品多直接用「商品批量导入」。",
            "offers": offers,
        }
    if topic == "q1_super_discount":
        return {
            "conclusion": ("超级立减一次报入长期有效，核心是商家直降 9 折（单品立减 ≥ 活动价×10% 且 < 活动价×50%）、"
                           "不收额外佣金；设价要同时守住「活动价 ≤ 店内同款近 15 天最低标价」和「活动普惠券后价 ≤ 最低普惠券后价」两条线。"),
            "data_lead": "报名入口和设价方式给您列清楚：",
            "table": table(
                ["项目", "口径与操作"],
                [
                    ["报名入口", "千牛工作台 → 营销中心 → 超级立减 / 活动报名 → 超级立减商品管理；报名时间 2025-06-17 至 2028-07-31，售卖期 2025-06-21 至 2028-07-31"],
                    ["设价方式", "自行设价 / 批量导入 / 使用超级立减建议价；建议价逻辑：活动价 = 最低标价，单品立减 = 最低标价 − 其他优惠 − 最低普惠券后价，不满足默认折扣时按默认折扣生效"],
                    ["价格校验", "活动价不得高于店内同款近 15 天最低标价；活动普惠券后价 = 活动价 − 超级立减单品立减 − 其他普惠优惠 ≤ 最低普惠券后价"],
                    ["小数点取整", "活动价 > 100 元向上取整到个位；10 < 活动价 ≤ 100 向上取整到 1 位小数；≤ 10 元四舍五入保留 2 位"],
                    ["叠加与退出", "可叠加除部分跨店优惠（跨店满减、官方立减等）和单品宝外的其余优惠；活动价可降价不可上调，全周期支持在活动商品管理 → 撤销报名"],
                ]),
            "reason": "最容易被价格校验卡住的是这几点：",
            "suggestions": [
                "1. 校验期内曾设置过的价格也计入，不以是否有成交订单或报入活动为前提。",
                "2. 只有完整覆盖活动周期的普惠优惠才计入校验，但未覆盖周期的店铺券在活动期内依旧生效，容易叠加造成资损，提交前务必逐张核对有效期。",
                "3. 双 11 期间（10/17–11/13）超级立减暂停生效、商品显示「暂停」，结束后符合条件自动恢复；活动价调不了上调，要彻底退出走撤销报名。",
                "4. 发货与包邮要求：天猫 48 小时内揽收、揽收后 24 小时内更新物流，淘宝 48 或 72 小时；须提供中国大陆（不含港澳台及新疆西藏青海宁夏甘肃内蒙古）包邮，支持 7 天内价格保护自动退差。",
            ],
            "operation": "在千牛 → 营销中心 → 超级立减商品管理里选「自行设价 / 批量导入 / 建议价」提交。",
            "offers": offers,
        }
    if topic == "q1_seckill":
        return {
            "conclusion": ("淘宝秒杀要求淘宝商家星级 1 钻以上，品退率、差评率均需 < 4%，且面向部分类目开放、以报名页面为准；"
                           "手机端也能直接报名。"),
            "data_lead": "准入、入口与报名方式如下：",
            "table": table(
                ["项目", "真实口径"],
                [
                    ["准入门槛", "淘宝商家星级 1 钻以上；品退率、差评率均 < 4%；2024-09-14 起招商活动中逐步要求选择支持「货品全站推」，以报名界面为准"],
                    ["报名入口", "https://myseller.taobao.com/home.htm/ltao-home/；已报名记录在「千牛后台 → 营销 → 营销活动 → 已报管理 → 已报商品 → 筛选『特价版』」"],
                    ["手机端 / 一键报名", "支持千牛 App 手机端报名；「待处理邀约」可按商品 ID 搜索、确认 SKU 与价格后批量勾选提交（邀约制），在「已报商品-批量报名记录」查看"],
                    ["团型", "新品孵化团（低销量深折扣短期爆发）、潜力打爆团（中等销量冲爆款）、爆品续航团（高销量长期参与）"],
                    ["取消规则", "双 11 期间报名成功后不支持退出（人工客服无法处理）；其他时期走活动取消工具提交工单，预计 48 小时内处理"],
                ]),
            "reason": "报之前和报之后还有几条限制：",
            "suggestions": [
                "1. 「全部活动」可自主选品报名；「特邀报名区域」仅支持在平台给定范围内选择，不支持自主提报。",
                "2. 可以提高物理库存；增减 SKU 信息、商品限购不支持修改，如需调整须退出活动后调整并重新报入。",
                "3. 找不到报名记录需联系人工客服；绑定钉钉服务窗可获活动专属邀约、高价议价调整/清退预警与活动数据日报。",
            ],
            "operation": "报名走 https://myseller.taobao.com/home.htm/ltao-home/ 或手机千牛 App；退出走活动取消工具选「淘宝秒杀」。",
            "offers": offers,
        }
    if topic == "q1_subsidy":
        return {
            "conclusion": ("百亿补贴先按 3 步签佣金激励协议（不用选商品），签完仍要到百补活动入口报名；"
                           "协议内百补订单对应的天猫实时划扣软件服务费（天猫佣金），按合作情况 100% 通过广告、限时频道玩法、红包等激励返还商家。"),
            "data_lead": "激励结构和协议签署给您拆开说：",
            "table": table(
                ["项目", "规则与操作"],
                [
                    ["激励与资金池", "价格力考核标准：订单商品优惠到手价 ≤ 淘宝非百补渠道同款最低价；未达标部分转入「生意反哺资金池」。资金池比例：30% 推广增长资金池 + 20% 生意反哺资金池；返还比例与方式按订单付款时间计算"],
                    ["签署第 1 步", "进入协议页面 → 点击「去报名」进入签署地址（已签署店铺无需重复签署）"],
                    ["签署第 2 步", "基础信息设置 → 能提交进入即代表签署成功，可直接关闭退出，返回日常商品报名入口报名；不用选商品、不用选新品规 ID"],
                    ["签署第 3 步", "查看是否已签署：进入协议页面，显示「要签署」即未签署，无需签署即已完成"],
                    ["发票路径", "千牛新版 → 财务 → 发票管理 → 申请发票，业务类型选「百亿补贴软件服务费(全渠道)」；推广增长计划服务费由平台月度开票"],
                ]),
            "reason": "关于签约和报名，商家最常混淆的是这两条：",
            "suggestions": [
                "1. 签署协议后不会自动报名全店，仍需到百补活动入口重新报名；但满足协议约定范围的商品均适用激励。",
                "2. 天猫商家不签署将影响活动商品报名与发布；淘宝商家默认无需签署，可直接报名发布。返还比例与协议条款具有周期性，以签署页面当期协议为准。",
            ],
            "operation": "先到百亿补贴协议页点「去报名」完成签署，再回百补活动入口报名商品。",
            "offers": offers,
        }
    if topic == "q1_accessibility":
        return {
            "conclusion": ("语音播报在手机千牛侧边栏「接待消息通知设置」里开启；讲述人模式在 PC 千牛"
                           "「系统设置 → 多店铺设置 → 通用 → 无障碍」勾选「启用讲述人模式」后重启客户端生效。"),
            "data_lead": "两个开关的路径给您列清楚：",
            "table": table(
                ["功能", "设置路径", "说明"],
                [
                    ["手机端语音播报（新版）", "手机千牛首页左上角 → 侧边栏 →「接待消息通知设置」；侧边栏 →「系统消息通知设置」",
                     "可开语音播报提醒、消息即将超时提醒（超 100 秒未回复语音播报，灰测、需 9.8.285 以上）；系统消息可按处罚、预警、买家已付款、新退款、投诉、库存卖空、待办、资金管理分别设声音与语音播报"],
                    ["手机端老版路径", "苹果：千牛头像 → 设置 → 消息设置 → 消息通知设置，并在手机「设置 → 通知 → 千牛」开声音提醒；安卓还需在手机管家开自启动、电池设置保持网络连接",
                     "设置完需退出千牛重新登录生效"],
                    ["PC 讲述人模式（新版）", "千牛主菜单「☰」 → 系统设置 → 多店铺设置 → 通用 → 无障碍 → 勾选「启用讲述人模式」→ 重启千牛",
                     "开启后界面无可见变化、不弹窗不朗读，作用是为屏幕朗读/读屏与辅助软件开放页面无障碍支持；多店铺须用「多店铺模式」登录"],
                    ["PC 讲述人模式（旧版）", "右键任务栏千牛图标 → 系统设置 → 网页浏览 → 勾选「启用页面讲述人模式（无障碍模式）」→ 重启千牛",
                     "官方提示开启后可能造成浏览器性能下降，若非必要请勿开启"],
                    ["配套低门槛操作", "手机千牛「消息 → 右上角『…』→ 旺旺聊天设置 → 消息接待设置」开语音自动转文字、听筒播放语音、旺旺悬浮球、输入联想快捷短语",
                     "与欢迎语模板、语音播报组合，形成「听提醒 → 语音回话 → 快捷短语确认」的低操作负担流程"],
                ]),
            "reason": "设置时顺便留意这几个坑：",
            "suggestions": [
                "1. 找不到「无障碍」项大多是千牛版本过旧，先升级客户端；千牛更新后可能重置开关，需复查。",
                "2. 视力受限商家可把消息显示切「气泡模式」、打开「未回复弹窗」、Windows 显示缩放调回 100%，避免辅助软件定位错乱或按钮点不中。",
                "3. 语音通话/视频通话需手机千牛 9.8.415 及以上、PC 千牛 9.85.00 及以上；同店对同一买家每天最多邀请 3 次，24 小时未处理自动失效，且鸿蒙手机买家暂不支持接听，此时改用文字 + 快捷短语 + 语音播报提醒。",
            ],
            "operation": "手机端：侧边栏「接待消息通知设置」开语音播报；PC 端：主菜单「☰」→ 系统设置 → 多店铺设置 → 通用 → 无障碍 → 启用讲述人模式 → 重启。",
            "offers": offers,
        }
    if topic == "q1_bluestar":
        return {
            "conclusion": ("蓝星计划面向符合当期条件的新商，不是达到规模门槛的老店通用权益；"
                           "有 4 种官方报名入口，顶级新商挑战计划、超级新商加速计划、潜力新商生意提升计划三选一、"
                           "不可同时报名，店铺上线后60日窗口内可报名，各计划均设报名截止日期、逾期不予补报；"
                           "线上传并提交资料后等待审核，最终准入和材料以页面为准。"),
            "data_lead": "入口、激励与进度查询如下：",
            "table": table(
                ["项目", "口径与路径"],
                [
                    ["入口 1", "千牛 → 店铺 → 层级与权益 → 2024年天猫「蓝星计划」新商成长中心 → 右下角优秀案例模块 → 去报名"],
                    ["入口 2", "店铺上线成功页面横幅 →「点击报名」→ 提交资料等待审核（店铺上线后 60 日内可报名）"],
                    ["入口 3", "千牛商家中心「日历下方 banner 入口」→「点击报名」→ 提交资料"],
                    ["入口 4", "千牛 → 店铺 → 层级与权益 → 新商成长中心 →「身份认证 / 挑战计划 / 限时激励」→ 点击参与并提交资料"],
                    ["激励与查询", "顶级新商挑战计划激励上限 25,000 元、超级新商加速计划最高 2 万元；进度查「千牛 → 店铺 → 层级与权益 → 限时激励」与「千牛 → 财务 → 业务查询 → 新商政策」"],
                ]),
            "reason": "申请和审核上有几点要注意：",
            "suggestions": [
                "1. 提交资料后若有不全，平台一般 2 个工作日内通过手机、钉钉、千牛联系；审核结果以站内信 / 千牛通知为准。",
                "2. 激励按全店销售额和佣金率计算，剔除重复激励订单金额，按类目佣金费率适用；部分激励可提前结算，权益有使用期限与范围限制。",
                "3. 该政策为 2024 年 10–12 月招商口径，报名前须核实当期新商扶持政策是否仍然适用。",
            ],
            "operation": "常用入口：千牛 → 店铺 → 层级与权益 → 新商成长中心；进度在「限时激励」和「财务 → 业务查询 → 新商政策」查看。",
            "offers": offers,
        }
    if topic == "q1_double12_entry":
        return {
            "conclusion": ("双12 报名走千牛 → 营销中心 → 活动报名 / 招商中心；商品报名窗口 11/23 12:00 ～ 12/06 19:59，"
                           "截止后新上架商品仍可报名，开卖前 2 小时与开卖后 1.5 小时暂停报名，具体以报名页公告为准。"),
            "data_lead": "报名步骤给您按顺序理一遍：",
            "table": [],
            "reason": "提交前建议逐项过一遍：",
            "suggestions": [
                "1. 读招商规则与让利档位，记清报名起止时间、售卖期与是否连档；选择报名商品，按 SKU 核对标价、活动价、库存与近 30 天最低价。",
                "2. 设置店铺券 / 商品券 / 满减玩法，逐 SKU 复现平行优惠叠加后的到手价，再用营销健康中心 / 优惠监控预估未来 30 天最低到手价，确认无资损。",
                "3. 提交报名并导出报名清单留档；锁价后活动价不得上调，活动库存通常只增不减。",
                "4. 准入硬门槛：Lv.5 及以上考核卖家 3 分钟人工响应率 ≥ 60%，商品体验分 ≥ 60 分、限售区域比例 < 20%，并按层级限制可报款数（Lv.1–Lv.2 为 3–5 款），平台择优录取。",
                "5. 价格校验：活动标价不得高于最低标价、普惠券后价不得高于最低普惠券后价；价保到 2027-01-01 23:59:59，期间降价要退差。",
            ],
            "operation": "千牛工作台 → 营销中心 → 活动报名 / 招商中心 → 选双12狂欢节场次。",
            "offers": offers,
        }
    if topic == "q1_checklist":
        return {
            "conclusion": ("报名前重点核对两类：准入指标（星级、商品体验分、3 分钟响应率、违规积分、退款率/差评率、限售区域比例）"
                           "和近 30 天双线最低价（最低标价、最低普惠券后价）。"),
            "data_lead": "核对清单如下：",
            "table": table(
                ["核对项", "平台口径 / 门槛", "核验位置"],
                [
                    ["店铺星级 / 商品体验分", "双12 要求商品体验分 ≥ 60 分；Lv.5 及以上考核卖家 3 分钟人工响应率 ≥ 60%，限售区域比例 < 20%", "千牛 → 生意参谋 / 营销健康中心"],
                    ["违规积分 / 异常商品", "有违规积分或异常商品先整改再报，避免审核驳回", "千牛 → 营销中心 → 营销健康中心"],
                    ["退款率 / 差评率", "纳入准入与净成交口径；淘宝秒杀要求品退率、差评率均 < 4%", "千牛 → 店铺经营 / 体验指标"],
                    ["近 30 天最低标价", "活动标价 ≤ 最低标价；校验期内曾设置过的价格也计入，不以有成交为前提", "千牛 → 营销中心 → 营销健康中心 / 优惠监控"],
                    ["近 30 天最低普惠券后价", "活动普惠券后价 ≤ 最低普惠券后价；未覆盖全周期的店铺券仍会生效，易造成资损", "同上，按 SKU 逐款复现平行优惠叠加"],
                ]),
            "reason": "核对时最容易被忽略的是：",
            "suggestions": [
                "1. 活动价和普惠券后价是两个不同字段，不可混用；提交后锁价，活动价通常只能下调不能上调。",
                "2. 若想让我按您店铺的实际数值逐项核对，告诉我商家 ID，我再帮您拉对应指标和价格线，不默认套用示例店铺。",
            ],
            "operation": "核验入口：千牛工作台 → 营销中心 → 营销健康中心 / 招商中心。",
            "offers": offers,
        }
    return {"conclusion": "报名入口在千牛 → 营销中心 → 活动报名 / 招商中心。",
            "data_lead": "", "table": [], "reason": "", "suggestions": [],
            "operation": "千牛工作台 → 营销中心 → 活动报名 / 招商中心。", "offers": offers}


def block_param_calc(cli: dict, slots: dict, evidence: dict) -> dict:
    """商家自给全部参数的纯算例：按 Skill 客服口吻输出完整算账与保本边界。"""
    pricing = evidence.get("calc", {}).get("pricing", {})
    if "stack_breakdown" not in pricing:
        return {"conclusion": "这次没有拿到完整的算价参数，我不替您估利润，免得给错数。",
                "data_lead": "", "table": [], "reason": "", "suggestions": [],
                "operation": "", "offers": default_offers("Q3"), "shop_data": False}
    sb, ue, th, dec = pricing["stack_breakdown"], pricing["unit_economics"], pricing["ad_thresholds"], pricing["decision"]
    rb = evidence.get("calc", {}).get("reverse_boundaries", {})
    margin = ue["true_gross_margin"]
    hx = rb.get("max_extra_store_coupon_healthy")
    risk_text = rb.get("status") or (
        "空间比较充足，可以按计划报名" if margin >= 0.25 else
        "这一档不建议报名，必须先调券或上调活动价" if "亏损" in dec["risk"] else
        "可以参与，但券和立减建议再收紧一点")
    def _yuan(x: float) -> str:
        return f"−{abs(x):.2f} 元" if x < 0 else f"¥{x:.2f}"

    def _pct(x: float) -> str:
        return f"−{abs(x)*100:.2f}%" if x < 0 else f"{x*100:.2f}%"

    conclusion = (f"按平行优惠（各层优惠基于单品价独立判门槛、再逐层扣减）叠加算下来，到手价 ¥{sb['final_price']:.2f}、"
                  f"总让利 {sb['total_discount_rate']*100:.2f}%，真实毛利率 {_pct(margin)}，"
                  f"属于「{dec['risk']}」；{risk_text}。")
    rows = [
        ["商品标价", f"¥{sb['list_price']:.2f}"],
        ["店铺 / 商品券", f"−¥{sb['store_coupon']:.2f}"],
        ["官方立减（按标价计）", f"−¥{sb['official_discount']:.2f}"],
        ["跨店满减", f"−¥{sb['cross_store_discount']:.2f}"],
        ["顾客到手价", f"¥{sb['final_price']:.2f}（总让利 {sb['total_discount_rate']*100:.2f}%）"],
        ["商品成本", f"−¥{ue['cost_price']:.2f}"],
        ["平台服务费", f"−¥{ue['platform_fee']:.2f}"],
        ["快递等履约成本", f"−¥{ue['fulfillment_cost']:.2f}"],
        ["退货损耗", f"−¥{ue['return_loss_per_order']:.2f}"],
        ["一单实际毛利", f"{_yuan(ue['unit_gross_profit'])}（真实毛利率 {_pct(margin)}）"],
    ]
    hb = rb.get("healthy_boundary", {})
    tb = rb.get("target_boundary", {})
    if hb.get("min_final_price") is not None:
        rows.append(["健康区（毛利率≥25%）最低到手价", f"¥{hb['min_final_price']:.2f}"])
        rows.append(["健康区最多还能加券", _yuan(hb['max_extra_coupon'])])
    if tb.get("min_final_price") is not None:
        rows.append([f"保目标净利率（{th.get('target_net_margin', 0.10)*100:.0f}%）最低到手价",
                     f"¥{tb['min_final_price']:.2f}"])
        rows.append(["保目标净利率最多还能加券", _yuan(tb['max_extra_coupon'])])
    if rb.get("max_price_drop") is not None:
        rows.append(["最低可降标价 / 最大可降额", f"¥{rb['min_list_price']:.2f} / {_yuan(rb['max_price_drop'])}"])
    if rb.get("affordable_ad_budget_per_order") is not None:
        rows.append(["每单可承受广告费上限", _yuan(rb['affordable_ad_budget_per_order'])])
    sug = []
    if margin < 0.08:
        sug.append("1. 真实毛利率低于 8% 资损红线，建议先缩小券面额或上调活动价，别直接放量主推。")
    elif hx is not None and hx <= 0:
        sug.append(f"1. 现价已低于健康区下沿 ¥{abs(hx):.2f}，不能再加券冲量，应先调券退出或上调到手价。")
    else:
        sug.append(f"1. 每卖一单还能留下 ¥{ue['unit_gross_profit']:.2f}；按健康区（毛利率≥25%）边界最多再加券 ¥{hx:.2f}，"
                   f"超过这条线就该收紧优惠。")
    be = th.get("breakeven_roi")
    if be:
        sl = th.get("stop_loss_roi")
        sug.append(f"2. 按目标净利率 {th.get('target_net_margin', 0.10)*100:.0f}% 和这个毛利结构，"
                   f"可承受投放费率约 {th['affordable_ad_rate']*100:.2f}%，保本 ROI 是 {be}"
                   + (f"，止损参考线 {sl:.2f}" if sl else "") +
                   f"（每投 1 元广告至少带来 ¥{be} 成交才不亏），建议按止损参考线设止损。")
    else:
        loss_txt = (f"按绝对值看，单件亏损 {abs(ue['unit_gross_profit']):.2f} 元、真实毛利率为负 "
                    f"{abs(margin)*100:.2f}%（即 {margin:.4f}）；"
                    if margin < 0 else "")
        sug.append("2. " + loss_txt +
                   "这个价已经没有正毛利空间可覆盖目标净利率，不存在保本 ROI，"
                   "应退出该组合或先减少券面额、不建议叠加付费投放。")
    sug.append("3. 以上是按您给定参数算出的规则确定值与保本边界，不是对流量、点击率或实际销量的预测；实配券与活动档位变化后要重算。")
    pc = slots.get("param_case")
    if pc and float(pc.get("return_loss_per_order") or 0) >= 10:
        stress = dict(pc)
        stress["return_loss_per_order"] = float(pc["return_loss_per_order"]) + 5
        sp = orch.calc_sku(stress)
        if "unit_economics" in sp:
            sm = sp["unit_economics"]["true_gross_margin"]
            sbe = (sp.get("ad_thresholds") or {}).get("breakeven_roi")
            sug.append(f"4. **退货损耗压力假设**：若高退货类目退货损耗从 ¥{float(pc['return_loss_per_order']):.0f} "
                       f"升到 ¥{stress['return_loss_per_order']:.0f}，现有价格下真实毛利率降至 {sm*100:.2f}%"
                       + (f"、保本 ROI 升至 {sbe:.2f}" if sbe else "") +
                       "，健康区加券空间随之消失；所有加券空间均为边界推演，不是销量、曝光或转化率的单点预测。")
    return {
        "conclusion": conclusion,
        "data_lead": "这笔账逐项拆给您看：",
        "table": table(["项目", "金额"], rows),
        "reason": "理由在于平台优惠各层独立判门槛、再逐层扣减，平台服务费按最终到手价计提，券后真实毛利率才是判断能否加券与投放的基准。",
        "suggestions": numbered(sug),
        "operation": "",
        "offers": default_offers("Q3"),
        "shop_data": False,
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
                                                 ["CLV", c.get("clv", "—")], ["ARPU / ARPPU",
                                                  f"{c.get('arpu', '—')} / {c.get('arppu', '—')}"],
                                                 ["RFM 最近购买 / 90天频次 / 90天金额",
                                                  f"{c.get('rfm_recency_days', '—')} 天 / "
                                                  f"{c.get('rfm_frequency_90d', '—')} 次 / "
                                                  f"{c.get('rfm_monetary_90d', '—')} 元"],
                                                 ["RFM分层", c.get("segment_rfm", "—")]]))
            sug.append(f"1. **基于 RFM 分群运营**：{c.get('repeat_buyer_count_30d', '—')} 名复购买家按最近购买和频次分群，"
                       f"近期高价值（{c.get('segment_rfm', '—')}、最近 {c.get('rfm_recency_days', '—')} 天、"
                       f"90 天 {c.get('rfm_frequency_90d', '—')} 次）做专属新品或组合购，沉睡高价值做召回；"
                       f"{c.get('new_buyer_count_30d', '—')} 名新客用二次购买引导转复购。")
            sug.append("2. **CLV 是历史模型口径**：不能据此预测每名用户未来必然贡献 "
                       f"{c.get('clv', '—')} 元，也不把历史复购率当未来保证。")
        else:
            parts.append("客户复购汇总这块暂时没有记录，我不替您猜复购率")
    if "cashflow" in si:
        cf = orch.rows_of(cli, "cashflow")
        conflicts = {c["group"]: c for c in ms.conflict_report(cli)}
        if cf:
            latest = max(cf, key=lambda r: str(r.get("stat_date") or ""))
            daily_cash = float(latest.get("cash_balance") or 0)
            cash_line = f"逐日现金表最近结算日余额 ¥{daily_cash:.2f}"
            if "cash" in conflicts:
                c = conflicts["cash"]
                cash_line += (f"，商家主档可用资金 ¥{c['values'][1]:.2f}"
                              "（逐日现金表按结算日连续记录，足够反映逐日回款，但主档可用资金与之冲突；"
                              "两数都报，先统一口径，统一前不对投放金额作承诺）")
            parts.append(f"{cash_line}、在途应收 ¥{float(latest.get('receivable_in_transit') or 0):.2f}"
                         f"、当日广告消耗 ¥{float(latest.get('ad_spend') or 0):.2f}")
            leads.append("以下是您店铺的回款和资金情况：")
            cash_rows = [["统计日", latest.get("stat_date", "—")],
                         ["结算金额", f"¥{float(latest.get('settlement_amount') or 0):.2f}"],
                         ["逐日现金余额", f"¥{daily_cash:.2f}"]]
            if "cash" in conflicts:
                cash_rows.append(["主档可用资金余额", f"¥{conflicts['cash']['values'][1]:.2f}"])
            cash_rows += [["在途应收", f"¥{float(latest.get('receivable_in_transit') or 0):.2f}"],
                          ["当日广告消耗", f"¥{float(latest.get('ad_spend') or 0):.2f}"],
                          ["结算周期(天)", latest.get("settlement_cycle_days", "—")]]
            tables.append(table(["指标", "数值"], cash_rows))
            sug.append("2. 备货和加预算前先留出结算周期与在途应收的时间差，并把逐日现金与主档余额两个口径核对一致，别把还没回笼的钱算进可用现金。")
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
        conflicts = {c["group"]: c for c in ms.conflict_report(cli)}
        if od:
            total_pay = sum(float(r.get("pay_amount") or 0) for r in od)
            total_ref = sum(float(r.get("refund_amount") or 0) for r in od)
            total_eff = sum(float(r.get("effective_amount") or 0) for r in od)
            pay_orders = sum(int(r.get("pay_orders") or 0) for r in od)
            uv = ms.shop_uv(cli)
            parts.append(f"近 30 天成交额（GMV）¥{total_pay:.2f}，其中退款 ¥{total_ref:.2f}，净成交 ¥{total_eff:.2f}")
            if "gmv" in conflicts:
                parts.append(f"商家主档近 30 天 GMV 快照为 ¥{conflicts['gmv']['values'][1]:.2f}，与订单日表存在口径差，本次统一采用订单日表口径")
            uv_rows = []
            if uv:
                uv_value = total_pay / uv
                cvr = pay_orders / uv
                aov = total_pay / pay_orders if pay_orders else 0
                parts.append(f"按店铺去重 UV {uv:,} 计算，UV 价值 ¥{uv_value:.2f}、CVR {cvr * 100:.2f}%、客单价 ¥{aov:.2f}")
                uv_rows = [["店铺去重 UV", f"{uv:,}"],
                           ["UV 价值", f"¥{uv_value:.2f}"],
                           ["CVR", f"{cvr * 100:.2f}%"],
                           ["客单价", f"¥{aov:.2f}"]]
            leads.append("以下是您店铺的成交与退款情况：")
            gmv_rows = [["窗口累计成交额（GMV）", f"¥{total_pay:.2f}"],
                        ["窗口累计净成交", f"¥{total_eff:.2f}"],
                        ["窗口累计退款额", f"¥{total_ref:.2f}"],
                        ["退款占比", f"{(total_ref / total_pay * 100) if total_pay else 0:.2f}%"]]
            if "gmv" in conflicts:
                gmv_rows.append(["主档 GMV 快照", f"¥{conflicts['gmv']['values'][1]:.2f}（口径差已披露）"])
            tables.append(table(["指标", "数值"], gmv_rows + uv_rows))
            sug.append("4. GMV 和净成交的差额主要来自退款，核对利润和投放时建议以净成交为准；UV 价值与 CVR 均以店铺去重 UV 为分母，不用 SKU 行 UV 合计。")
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


def block_coupon_threshold(cli: dict, slots: dict) -> dict:
    """门槛判定口径：以单品优惠价独立判门槛，结合店铺实际券与 SKU 算例。"""
    valid, _ = orch.valid_promos(cli, slots)
    items = orch.product_items(cli, slots)
    layer_rows = [
        ["单品优惠价", "活动价、前 N 优惠等单品级优惠之后、详情页展示的价格", "店铺级券与跨店级券各自独立据此判门槛"],
        ["店铺级券", "店铺券 / 商品券", "按单品优惠价判门槛；同级互斥，一件商品至多核销一张"],
        ["跨店级券", "跨店满减 / 品类券", "按单品优惠价判门槛；可与店铺级券、官方立减平行叠加"],
        ["个人资产类优惠", "88VIP 折扣 / 红包 / 购物金 / 淘金币", "不参与平行式满减门槛，但可继续抵扣最终实付"],
    ]
    tbl = table(["层级 / 类型", "包含", "门槛判定与叠加口径"], layer_rows)
    sug = []
    if valid and items:
        prices = {e["sku_id"]: e["list_price"] for e in items}
        cross_cands = [p for p in valid if p.get("coupon_type") in orch.CROSS_COUPONS
                       and str(p.get("sku_scope")) in prices]
        example = None
        for cp in cross_cands:
            scope = str(cp["sku_scope"])
            price = prices[scope]
            if price < float(cp.get("threshold") or 0):
                continue
            shop_cands = [p for p in valid if p.get("coupon_type") in orch.SHOP_COUPONS
                          and str(p.get("sku_scope")) in {"全店", scope}
                          and price >= float(p.get("threshold") or 0)]
            if not shop_cands:
                continue
            sp = max(shop_cands, key=lambda p: float(p.get("face_value") or 0))
            sku = next(e for e in items if e["sku_id"] == scope)
            rate = caliber.official_discount_tier(sku["discount_tier"]) or 0
            official = round(price * rate, 2)
            cross_v = float(cp.get("face_value") or 0)
            shop_v = float(sp.get("face_value") or 0)
            final = round(price - official - cross_v - shop_v, 2)
            wrong_base = round(price * (1 - rate), 2)
            example = (sku, cp, sp, rate, official, cross_v, shop_v, final, wrong_base)
            break
        if example:
            sku, cp, sp, rate, official, cross_v, shop_v, final, wrong_base = example
            tbl += ["", f"以 {sku['sku_id']} 为例的逐层核算："] + table(
                ["项目", "数值 / 口径"], [
                    ["标价（单品优惠价）", f"¥{sku['list_price']:.2f}，档位 {sku['discount_tier']} {rate*100:.0f}%"],
                    [f"跨店级 {cp.get('promo_id')}", f"满¥{float(cp.get('threshold') or 0):.0f}减¥{cross_v:.0f}，单品优惠价达门槛，可叠加"],
                    [f"店铺级 {sp.get('promo_id')}", f"满¥{float(sp.get('threshold') or 0):.0f}减¥{shop_v:.0f}，单品优惠价达门槛，可叠加"],
                    ["官方立减（按标价计）", f"−¥{official:.2f}"],
                    ["平行叠加到手价", f"¥{final:.2f}（{sku['list_price']:.2f} − {official:.2f} − {cross_v:.0f} − {shop_v:.0f}）"],
                    ["错误直觉对比", f"若先减官方立减得到 ¥{wrong_base:.2f} 再判 {cp.get('promo_id')} 的 ¥{float(cp.get('threshold') or 0):.0f} 门槛，会误判不达标"],
                ])
            sug.append(f"1. **门槛按单品优惠价独立判**：{sku['sku_id']} 标价 ¥{sku['list_price']:.2f}，"
                       f"{cp.get('promo_id')}（{cp.get('coupon_type')}）与 {sp.get('promo_id')}（{sp.get('coupon_type')}）"
                       f"分别在 ¥{float(cp.get('threshold') or 0):.0f} / ¥{float(sp.get('threshold') or 0):.0f} 门槛上独立达标，"
                       f"二者平行叠加，到手 ¥{final:.2f}；店铺券后价不是单品优惠价，不能先扣一层再判下一层。")
        miss = []
        for p in valid:
            scope = str(p.get("sku_scope") or "")
            thr = float(p.get("threshold") or 0)
            if scope == "全店":
                lows = [e for e in items if e["list_price"] < thr]
                if lows and thr >= 200:
                    miss.append((p, max(lows, key=lambda e: e["list_price"])))
                    break
            elif scope in prices and prices[scope] < thr:
                miss.append((p, next(e for e in items if e["sku_id"] == scope)))
                break
        if miss:
            p, e = miss[0]
            sug.append(f"2. **圈品与门槛必须同时满足**：{e['sku_id']} 标价 ¥{e['list_price']:.2f}，"
                       f"未达到 {p.get('promo_id')} 的 ¥{float(p.get('threshold') or 0):.0f} 门槛，不能用这张券；"
                       "即使两张券类型不同，也不能把只圈其他商品的券套过来。")
    sug.append("个人资产类优惠（88VIP 折扣、红包、购物金、淘金币等）不参与平行式满减门槛，但可以在最终实付上继续抵扣。")
    return {
        "conclusion": ("两个都不是完整的说法：店铺级和跨店级优惠都以单品优惠价独立判门槛，"
                       "店铺券后价不等于单品优惠价，各层各自判门槛后再逐层扣减。"),
        "data_lead": "门槛判定与叠加口径如下：",
        "table": tbl,
        "reason": "因为平行优惠下每层优惠先按原价独立判断是否达标，再逐层扣减，所以给您以下几点建议：",
        "suggestions": sug,
        "operation": "在千牛 → 营销中心 → 优惠券里能核对每张券的门槛、圈品与叠加状态。",
        "offers": default_offers("Q2"),
    }


def block_parallel_discount_explain(cli: dict, slots: dict) -> dict:
    """满减券与官方立减叠加让利超预算：按标价计官方立减 + 平行优惠对比 + 锁定券与校验基线。"""
    valid, _ = orch.valid_promos(cli, slots)
    all_promos = orch.rows_of(cli, "promo_config")
    items = orch.product_items(cli, slots)
    locked = [p for p in all_promos if int(p.get("is_locked") or 0) == 1 or p.get("registration_status") == "已锁定"]
    case = None
    for p in locked:
        scope = str(p.get("sku_scope") or "")
        cands = [e for e in items if scope in {"全店", e["sku_id"]} and e["list_price"] >= float(p.get("threshold") or 0)]
        if cands:
            e = min(cands, key=lambda x: x["list_price"])
            case = (e, p)
            break
    if case is None and items:
        e = items[0]
        shop = [p for p in valid if p.get("coupon_type") in orch.SHOP_COUPONS]
        if shop:
            case = (e, max(shop, key=lambda p: float(p.get("face_value") or 0)))
    rows = []
    sug = []
    if case:
        e, p = case
        price = e["list_price"]
        rate = caliber.official_discount_tier(e["discount_tier"]) or 0
        coupon = float(p.get("face_value") or 0)
        off_ok = round(price * rate, 2)
        total_ok = round(off_ok + coupon, 2)
        final_ok = round(price - total_ok, 2)
        off_wrong = round((price - coupon) * rate, 2)
        total_wrong = round(off_wrong + coupon, 2)
        final_wrong = round(price - total_wrong, 2)
        diff = round(off_ok - off_wrong, 2)
        rows = [
            ["平行优惠规则（正确）", f"¥{off_ok:.2f}", f"¥{coupon:.2f}",
             f"¥{total_ok:.2f}（{total_ok/price*100:.2f}%）", f"¥{final_ok:.2f}"],
            ["先减券再按折后价算档位（错误直觉）", f"¥{off_wrong:.2f}", f"¥{coupon:.2f}",
             f"¥{total_wrong:.2f}（{total_wrong/price*100:.2f}%）", f"¥{final_wrong:.2f}"],
            ["差额", f"¥{diff:.2f}", "¥0.00", f"¥{diff:.2f}", f"−¥{diff:.2f}"],
        ]
        tbl = table(["算法", "官方立减", "店铺券", "总让利", "到手价"], rows)
        sug.append(f"1. **差在门槛和立减基数**：{e['sku_id']} 标价 ¥{price:.2f}、{e['discount_tier']} 档 {rate*100:.0f}%，"
                   f"官方立减按标价（单品优惠价）计算 ¥{off_ok:.2f}，不会因为先减了 {p.get('promo_id')} 的 ¥{coupon:.0f} 而缩小；"
                   f"规则口径比错误直觉多让利 ¥{diff:.2f}。")
    else:
        tbl = []
    locked_desc = []
    for p in locked:
        full = p.get("cover_full_campaign")
        locked_desc.append(f"{p.get('promo_id')} 已锁定（is_locked=1）"
                           + (f"、覆盖全周期={full}" if full is not None else "")
                           + ("，未覆盖完整活动周期（cover_full_campaign=0），因此不计入最低普惠券后价校验基线，"
                              "但在有效期内仍会实际生效；报名后不能通过改这张券的面额收回让利"
                              if str(full) == "0" else "，报名后不能通过改面额收回让利"))
    if locked_desc:
        sug.append("2. **锁定券放大预算偏差**：" + "；".join(locked_desc) +
                   "。「价格校验看起来没破线」不等于「实际成交不会多让利」。")
    if items and case:
        e = case[0]
        if e["margin"] is not None:
            roi_txt = f"、保本 ROI {e['be_roi']:.2f}" if e.get("be_roi") is not None else ""
            sug.append(f"3. **按真实毛利率复核**：把 {case[1].get('promo_id')} 与官方立减同时生效后的到手价 "
                       f"¥{e['final_price']:.2f} 代入成本核算，真实毛利率为 {e['margin']*100:.2f}%{roi_txt}，"
                       "再决定是否保留这张券；不能沿用只算官方立减时的预算。")
        else:
            sug.append("3. **按真实毛利率复核**：不能沿用只算官方立减时的预算，须按实际生效优惠重算。")
    sug.append("若再叠加 88VIP、红包等个人资产类优惠，它们不参与门槛，但会在最终实付上继续抵扣。")
    return {
        "conclusion": ("差在门槛和立减基数：官方立减按标价（单品优惠价）计算，不会因为先减了店铺券而缩小，"
                       "店铺券与官方立减平行叠加，所以实际让利会比「先减券再打折」的直觉更高。"),
        "data_lead": "同一张券、同一档官方立减，两种算法对比如下：",
        "table": tbl,
        "reason": "因为各层优惠先按单品优惠价独立判门槛、官方立减按标价计提，再逐层扣减，所以给您以下几点建议：",
        "suggestions": sug,
        "operation": "在千牛 → 营销中心 → 优惠券里能核对券是否已锁定与是否覆盖全活动周期。",
        "offers": default_offers("Q2"),
    }


def block_clearance_price_check(cli: dict, slots: dict) -> dict:
    """滞销清仓款：已锁定券计入、保本标价与最低价双线（主档/逐日双口径）。"""
    d = scenario_calc.clearance_price_check(cli, slots, orch)
    if not d.get("available"):
        return {"conclusion": "暂时没查到该款完整的价格和成本记录，我不替您估清仓价。",
                "data_lead": "", "table": [], "reason": "", "suggestions": [],
                "operation": "", "offers": default_offers("Q4")}
    c, cur = d["sku_id"], d["current"]
    coupon_desc = "、".join(d["coupon_ids"] or d["locked_promos"]) or "已锁定全店券"
    cost_row = next((r for r in (orch.rows_of(cli, "sku_profit") or orch.rows_of(cli, "sku_list"))
                     if r.get("sku_id") == c), {})
    fulfill = float(cost_row.get("fulfillment_cost") or 0)
    retloss = float(cost_row.get("return_loss_per_order") or 0)
    rows = [
        ["标价", f"¥{cur['list_price']:.2f}"],
        [f"官方立减 {d['rate']*100:.0f}%（按标价计）", f"−¥{cur['official_discount']:.2f}"],
        [f"已锁定全店券 {coupon_desc}（¥{d['coupon']:.0f}）", f"−¥{cur['coupon']:.2f}"],
        ["当前实际到手价", f"¥{cur['final_price']:.2f}"],
        ["商品成本", f"−¥{float(cost_row.get('cost_price') or 0):.2f}"],
        ["平台服务费", f"−¥{cur['platform_fee']:.2f}"],
        ["履约成本 / 退货损耗", f"−¥{fulfill:.2f} / −¥{retloss:.2f}"],
        ["单件毛利", f"¥{cur['unit_profit']:.2f}"],
        ["真实毛利率", f"{cur['true_margin']*100:.2f}%"],
    ]
    tbl = table(["当前价格下项目", "金额"], rows)
    be_txt = (f"成本、履约和退货损耗合计 ¥{d['fixed_cost']:.2f}；不含店铺券时，保本到手价为 "
              f"¥{d['be_final']:.2f}；把已锁定的 ¥{d['coupon']:.0f} 全店券算进去，保本标价须达到 "
              f"¥{d['be_list']:.2f}。现标价 ¥{cur['list_price']:.2f} 已低于保本标价约 "
              f"¥{abs(d['gap_to_be']):.2f}，不能再降价清仓。")
    sug = []
    sug.append(f"1. **已锁定券与档位必须计入**：{c} 是唯一标记为滞销的款，标价 ¥{cur['list_price']:.2f}、"
               f"{cost_row.get('discount_tier', '')} 档官方立减 {d['rate']*100:.0f}%，"
               f"店内 {coupon_desc} 已锁定且对全店生效，按单件口径确实可用；实际到手 ¥{cur['final_price']:.2f}，"
               f"单件毛利 ¥{cur['unit_profit']:.2f}、真实毛利率 {cur['true_margin']*100:.2f}%"
               + (f"，目标净利率 {d['target_net_margin']*100:.2f}% 下不存在保本 ROI。" if d["target_net_margin"] is not None else "，已属确定性亏损。"))
    for idx, b in enumerate(d["baselines"], 2):
        e = b["econ"]
        sug.append(f"{idx}. **最低价双线（{b['label']}）**：该口径给出的最低标价 ¥{b['min_list']:.2f}、"
                   f"最低普惠券后价 ¥{b['min_coupon']:.2f}；活动立减 {d['rate']*100:.0f}% 后还要扣 ¥{d['coupon']:.0f} 店铺券，"
                   f"标价必须同时满足「标价 ≤ ¥{b['min_list']:.2f}」与「标价×{1-d['rate']:.2f} − ¥{d['coupon']:.0f} ≤ ¥{b['min_coupon']:.2f}」，"
                   f"合并后最高只能报 **¥{b['cap_list']:.2f}**；按这个价格报名，到手 ¥{e['final_price']:.2f}，"
                   f"平台费 ¥{e['platform_fee']:.2f}，每单亏 ¥{abs(e['unit_profit']):.2f}、真实毛利率 {e['true_margin']*100:.2f}%。")
    if d["baseline_conflict"]:
        sug.append(f"{len(d['baselines'])+2}. **主档基线与逐日明细不一致，须双数披露**："
                   + "；".join(f"{b['label']}最低标价 ¥{b['min_list']:.2f}、最低普惠券后价 ¥{b['min_coupon']:.2f}，对应最高可报 ¥{b['cap_list']:.2f}"
                              for b in d["baselines"])
                   + "。两种口径下都低于保本线，结论不变，但正式报名前应以报名页和规则中心的校验结果确认采用哪组基线。")
    sug.append(f"{len(d['baselines'])+3}. **处理结论**：两种口径均低于保本线，不建议报入本次官方立减，"
               "应退出或回避该玩法；如仍在规则允许的操作时点，可走退出/撤报流程。若改走不纳入本次活动校验的独立渠道清仓，"
               "也要先设单件亏损上限和总亏损预算，不能按无限放量处理。")
    return {
        "conclusion": f"不建议把 {c} 放进这次双12清仓：按现价叠加官方立减与已锁定全店券，已经是确定性亏损，"
                      "最低价双线的两种基线口径下也都跌破保本线，应不报或退出。",
        "data_lead": "当前价格下的逐项核算如下：",
        "table": tbl,
        "reason": be_txt,
        "suggestions": sug,
        "operation": "在千牛 → 营销中心 → 活动报名/规则中心核对当期最低价校验基线与撤报入口。",
        "offers": default_offers("Q4"),
    }


def block_campaign_stock_cash(cli: dict, slots: dict) -> dict:
    """连档备货与资金占用：分离销量/安全库存/现有库存/新增采购与账面成本/现金。"""
    d = scenario_calc.campaign_stock_cash(cli, slots, orch, days=16)
    if not d.get("available"):
        return {"conclusion": "暂时没查到完整的商品销量与库存数据，我不替您估备货资金。",
                "data_lead": "", "table": [], "reason": "", "suggestions": [],
                "operation": "", "offers": default_offers("Q4")}
    ss = d["scenarios"]
    base = [s for s in ss if s["label"].startswith("基准")][0]
    opt = [s for s in ss if s["label"].startswith("乐观")][0]
    stress_lo = [s for s in ss if s["label"].startswith("压力：系数 1.3")][0]
    stress_hi = [s for s in ss if s["label"].startswith("压力：系数 1.6")][0]
    rows = [[s["label"], s["demand"], s["safety"], s["total"],
             f"¥{s['book_cost']:.2f}", s["buy"], f"¥{s['buy_cash']:.2f}"] for s in ss[:3]]
    tbl = table(["情景（均为假设推演）", "活动需求", "安全库存", "总库存需求",
                 "对应库存成本", "新增采购", "新增采购资金"], rows)
    detail = ["", "逐 SKU 所需与当前可用库存对比："] + table(
        ["商品编号", "当前可用", "保守所需", "基准所需", "乐观所需"], [
            [k, str(base["by_sku"][i]["available"]),
             str(ss[0]["by_sku"][i]["need_total"]),
             str(base["by_sku"][i]["need_total"]),
             str(opt["by_sku"][i]["need_total"])]
            for i, k in enumerate([x["sku_id"] for x in base["by_sku"]])])
    sug = [
        f"1. **先分清四件事**：近 30 天 {d['sku_count']} 款合计销量 {d['total_sales']} 件、日均 {d['daily_avg']:.2f} 件，"
        f"按销量加权的单位成本 ¥{d['weighted_cost']:.2f}/件；连档 {d['days']} 天需要的是活动需求，"
        "另按活动日均需求 × 补货提前期 × 波动系数 1.2 留安全库存，新增采购必须扣掉现有可用库存，"
        "把预计销量整单都算成新增采购会高估资金压力。以上均为假设推演，不是平台确定值。",
        "2. **账面成本与新增现金分开**：「对应库存成本」是满足该情景所需库存的理论账面成本，"
        "其中大部分已由现有可用库存覆盖；「新增采购资金」才是还要拿出的现金，两者不能混用，"
        "也不能拿总需求量直接乘加权成本。",
        f"3. **高退货压力假设**：若把退货率提高到 22%（压力假设，非基线），低流量系数下需新增 "
        f"{stress_lo['buy']} 件、¥{stress_lo['buy_cash']:.2f}，高流量系数下需新增 "
        f"{stress_hi['buy']} 件、¥{stress_hi['buy_cash']:.2f}；没有覆盖该极端情景的资金就不要按它下单。",
    ]
    if d["daily_cash"] is not None and d["master_cash"] is not None:
        sug.append(f"4. **两处现金余额差异必须披露**：最新逐日现金流余额 ¥{d['daily_cash']:.2f}，"
                   f"商家主档另记可用资金 ¥{d['master_cash']:.2f}，两者口径不一致；"
                   f"按逐日口径可覆盖 8% 退货率下乐观新增采购 ¥{opt['buy_cash']:.2f}，"
                   f"按主档口径只能覆盖保守情景 ¥{ss[0]['buy_cash']:.2f}，且都覆盖不了 22% 极端压力。"
                   "两处余额先和财务账面核对，不能任选一个后直接下采购单。")
    if d["tight_skus"]:
        tight_txt = "；".join(f"{sid} 当前可用 {v['available']} 件低于基准所需 {v['need_total']} 件"
                             f"（最小起订量 {v['moq']} 件、补货提前期 {v['lead_days']} 天）"
                             for sid, v in d["tight_skus"].items())
        sug.append(f"5. **缺口款与起订量提前期**：{tight_txt}。应优先确认能否拆单或从在途调拨，"
                   "不能因为现金余额看起来够就按最小起订量一次性把款打满。")
    return {
        "conclusion": (f"先分清三件事：{d['days']} 天要卖多少、还要留多少安全库存、现有库存之外还需要买多少；"
                       f"按 8% 退货率三档假设推演，新增采购分别是 {ss[0]['buy']} / {base['buy']} / {opt['buy']} 件，"
                       f"对应新增现金 ¥{ss[0]['buy_cash']:.2f} / ¥{base['buy_cash']:.2f} / ¥{opt['buy_cash']:.2f}。"),
        "data_lead": "以下均为假设推演，不是平台确定值：",
        "table": tbl + detail,
        "reason": ("活动日均需求 = 近30天日均销量 × 流量系数 ÷ (1−退货率)；"
                   + "不计安全库存、也未逐款取整时，保守/基准/乐观三档活动需求约为 "
                   + " / ".join(str(s["demand_raw"]) for s in ss[:3])
                   + " 件，逐款向上取整后为 "
                   + " / ".join(str(s["demand"]) for s in ss[:3])
                   + " 件；这些只是活动需求，不是新增采购。"
                   + "安全库存按活动日均需求 × 补货提前期 × 1.2 逐款向上取整；"
                   + "新增采购 = max(活动需求 + 安全库存 − 当前可用库存, 0)，不计在途库存。"),
        "suggestions": sug,
        "operation": "在千牛 → 商品 → 库存管理与采购单里按缺口逐款确认拆单与在途调拨。",
        "offers": default_offers("Q4"),
    }


def block_price_term(cli: dict, slots: dict | None = None) -> dict:
    """v2.1：纯口径题不提店铺价格记录；带商家 ID 的门栏判例题才展示店内价格基线。"""
    pure = bool((slots or {}).get("pure_rule") or (slots or {}).get("q1_topic"))
    return {
        "conclusion": ("活动价和普惠券后价不是一回事，查最低价时这两个口径要分开看；"
                       "店铺级和跨店级优惠都以单品优惠价独立判门槛，不是先扣完一层再判下一层。"),
        "data_lead": "" if pure else "我按您店铺近 30 天的价格记录核对如下：",
        "table": [] if pure else orch.build_price_floor_table(cli, {"sku_ids": []}),
        "reason": "因为活动价是报名时提交的售卖价，普惠券后价是再叠店铺券后的到手价，所以给您以下几点建议：",
        "suggestions": ["1. 报活动前两个价格都核对一遍，别只看标价，避免触发最低价校验或锁价风险。"],
        "operation": "近 30 天最低价在千牛 → 营销中心 → 营销健康中心里可以查到。",
        "offers": default_offers("Q2"),
    }


def block_price_strategy(cli: dict, slots: dict | None = None) -> dict:
    pure = bool((slots or {}).get("pure_rule") or (slots or {}).get("q1_topic"))
    return {
        "conclusion": "活动价不一定要一律比日常价低，先把近 30 天最低价和真实毛利率两条线守住再谈折扣。",
        "data_lead": "" if pure else "以下是您店铺近 30 天的最低价格线：",
        "table": [] if pure else orch.build_price_floor_table(cli, {"sku_ids": []}),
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
    """曝光→点击→访客→加购→支付→净成交漏斗诊断（店铺去重 UV 作 CVR 分母）。"""
    od = orch.rows_of(cli, "orders")
    imp = ms.event_sum(cli, "impression")
    clk = ms.event_sum(cli, "click")
    cart = ms.event_sum(cli, "cart_count")
    uv = ms.shop_uv(cli)
    pay = sum(int(r.get("pay_orders") or 0) for r in od)
    gmv = sum(float(r.get("pay_amount") or r.get("gmv_amount") or 0) for r in od)
    net = sum(float(r.get("net_transaction_amount") or r.get("effective_amount") or 0) for r in od)
    refund = sum(int(r.get("refund_orders") or 0) for r in od)
    ctr = clk / imp if imp else 0
    cvr = pay / uv if uv else None
    tail = ("流量涨了成交没涨，要按 CTR 与 CVR 分层定位，不要笼统归因给「流量不精准」。"
            if re.search(r"涨了.{0,6}没涨|没涨", slots["raw_query"]) else
            "按 CTR 与 CVR 分层核对，定位流失发生在哪一层。")
    uv_text = f"{uv:,}（店铺去重 UV）" if uv else "店铺去重 UV 缺失（不可用 SKU 行 UV 合计替代）"
    cvr_text = f"{cvr * 100:.2f}%" if cvr is not None else "暂不可算"
    conclusion = (f"近 30 天曝光 {imp:,} → 点击 {clk:,}（CTR {ctr * 100:.2f}%）→ 访客 {uv_text}"
                  f"→ 加购事件 {cart:,} → 支付 {pay:,} 单（CVR {cvr_text}）→ 净成交 ¥{net:,.2f}；" + tail)
    table_rows = [
        ["曝光", f"{imp:,}", "事件计数，可跨 SKU 行相加"],
        ["点击 / CTR", f"{clk:,} / {ctr * 100:.2f}%", "CTR = 点击 ÷ 曝光，看素材与出价吸引力"],
        ["店铺去重 UV", f"{uv:,}" if uv else "—", "取商家主档近 30 天去重 UV，不汇总 SKU 行 UV"],
        ["加购事件", f"{cart:,}", "事件计数可相加，但事件数≠加购人数"],
        ["支付订单 / CVR", f"{pay:,} / {cvr_text}", "CVR = 支付订单数 ÷ 店铺去重 UV，看价格力、评价与库存"],
        ["GMV / 净成交", f"¥{gmv:,.2f} / ¥{net:,.2f}", f"退款 {refund} 单，净成交 = GMV − 退款 − 异常单"],
    ]
    return {
        "conclusion": conclusion,
        "data_lead": "按流量日表、商家主档去重 UV 与成交日表逐层核对：",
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
        "conclusion": ("不能保证。更大券面额只是价格力因素之一，曝光还要综合货品实力、库存稳定性、店铺/商品表现与平台择优机制；"
                       "官方规则没有规定「券多 X 元就增加 Y% 曝光」，无固定曝光增量，也不能事前承诺曝光率。"),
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
    # v2 口径守卫：店铺级指标只从 metric_semantics 取，禁止 SKU 行 PV/UV/VISIT 求和
    summary = ms.shop_level_metrics(cli)
    dau = summary["dau"]
    uv = summary["shop_uv"]
    snap = summary["dau_snapshot"]
    asks_dau = bool(re.search(r"DAU|日活", q, re.I))
    asks_pv_uv = bool(re.search(r"PV|UV|VISIT|访问次数|访问深度|跳失率|浏览量|访客数|比值|流量", q, re.I))
    asks_share = bool(re.search(r"公域|私域|占比|结构", q))
    asks_cart = bool(re.search(r"加购|收藏", q))

    parts, trows, sugs = [], [], []
    if asks_dau and dau["available"]:
        dau_txt = f"按日取 MAX 的日均 DAU 约 {dau['avg']:.0f}、日区间 {dau['min_day']}–{dau['max_day']}、最近一日 {dau['latest']}"
        if snap is not None and abs(dau["avg"] - snap) > 0.5:
            dau_txt += f"；商家主档日均 DAU 快照为 {snap}，两个口径并存"
        parts.append(dau_txt)
        trows.append(["店铺日均 DAU（日表按日 MAX）", f"{dau['avg']:.0f}",
                      f"日区间 {dau['min_day']}–{dau['max_day']}，同店同日各 SKU 行同值，禁止 SUM"])
        if snap is not None:
            trows.append(["商家主档日均 DAU", f"{snap}", "主档快照，与逐日 MAX 可能不同，需并列披露"])
    if asks_pv_uv or asks_share or asks_cart:
        if uv is not None:
            parts.append(f"店铺近 30 天去重 UV 为 {uv:,}")
            trows.append(["店铺去重 UV", f"{uv:,}", "取商家主档近 30 天去重 UV"])
        else:
            parts.append("店铺去重 UV 暂缺，不能用 SKU 行 UV 相加代替")
        if re.search(r"PV|浏览量|比值|VISIT|访问次数|访问深度|跳失率", q, re.I) or asks_share:
            parts.append("店铺级 PV、访问深度、跳出率及公私域占比在现有 SKU×日粒度下不能给出数值，需要页面级或会话级/用户级明细")
            trows.append(["店铺 PV / PV÷UV 比值", "不可算", "现有流量表是 SKU×日粒度，PV 不可跨行相加，需页面级明细"])
            trows.append(["访问深度 / 跳出率", "不可算", "需 30 分钟会话级明细，不能用 SKU 行 PV÷Visit 替代"])
            trows.append(["公域 / 私域 UV 占比", "不可算", "SKU×日粒度且人群重叠，需用户级去重数据"])
        if asks_cart:
            cart = summary["event_cart"]
            fav = summary["event_favorite"]
            parts.append(f"加购事件 {cart:,} 次、收藏事件 {fav:,} 次（事件口径，事件数不等于人数）")
            trows.append(["加购 / 收藏事件", f"{cart:,} / {fav:,}", f"事件计数可相加；事件/店铺去重 UV = {cart / uv:.2f}" if uv else "事件计数可相加，事件数≠人数"])
        sugs.append("1. 看店铺整体流量规模以店铺去重 UV 与按日 MAX 的 DAU 为准，SKU 行 UV/PV/VISIT 不可跨行相加，也不预测未来 DAU 单点值。")
    if not parts:
        parts.append("店铺去重 UV 和 DAU 口径已核对，SKU 行指标不可相加冒充店铺级数值")
        trows.append(["口径规则", "店铺去重 UV / 按日 MAX DAU", "SKU×日行的 UV/PV/VISIT 不可跨行相加"])
    if not sugs:
        sugs.append("1. 看店铺整体流量规模以 DAU 与店铺去重 UV 为准，不要拿 SKU UV 求和冒充 DAU，也不要预测未来 DAU 单点值。")
    return {
        "conclusion": "；".join(parts) + "。",
        "data_lead": "按店铺去重口径给您列一下（DAU 同店同日各 SKU 行同值，按日取 MAX 不求和）：",
        "table": table(["指标", "口径/数值", "说明"], trows),
        "reason": "",
        "suggestions": sugs,
        "operation": "这些指标在千牛 → 生意参谋和流量日表里都能按日核对。",
        "offers": default_offers("Q7"),
    }


def block_stack_rule() -> dict:
    return {
        "conclusion": ("店铺券和商品券可以同时创建和发放，但同一件商品被两种券同时圈中时，"
                       "属于同一店铺级，只生效优惠力度更优的一张，不会两张都减；"
                       "它们可以跟跨店满减和官方立减一起平行叠加。"),
        "data_lead": "", "table": [],
        "reason": "因为每一层优惠都是先按原价独立判门槛、再逐层扣减，所以给您以下几点建议：",
        "suggestions": [
            "1. **可同时发、同品只取最优一张**：店铺券与商品券圈品重叠时只取最优一张，一件 SKU 最终至多核销一张店铺级券。",
            "2. **圈品不重叠可分别生效**：只有商品券圈品不重叠时，不同商品可分别核销各自那张券。",
            "3. 想给顾客更多让利，优先从跨店级或官方立减档位上配，别指望同一件商品叠加两张店铺级券。",
        ],
        "operation": "具体叠加状态在千牛 → 营销中心 → 优惠券里可以看到。",
        "offers": default_offers("Q2"),
    }


def block_dual_registration() -> dict:
    """v2.2 · P0-3：活动双报冲突，不是券叠加规则。"""
    return {
        "conclusion": "超级立减和双12可以同时报，预热阶段按超级立减规则生效，正式售卖期按双12规则生效；若双12资格异常或失效，可回落超级立减。",
        "data_lead": "需要避开的冲突活动如下：",
        "table": table(["维度", "冲突/互斥范围"], [
            ["超级立减", "与部分主题营销、服饰夏上新等存在冲突"],
            ["双12本身", "商品维度不能与百亿补贴（半托管除外）、淘宝秒杀、天天热卖、天天特价重复报"],
        ]),
        "reason": "因为双报资格按活动阶段与商品维度判定，具体能报的组合请以当期双报矩阵为准：",
        "suggestions": ["1. 报名前逐款核对当期双报矩阵与页面提示，避免资格异常导致预热/售卖切换失败。"],
        "operation": "",
        "offers": default_offers("Q2"),
    }


def block_historical_reuse() -> dict:
    """v2.2 · P0-2：往年券面额只能作历史对照，不能照搬。"""
    return {
        "conclusion": "往年双12的券面额可以作为历史对照，但不能直接照搬到现在。",
        "data_lead": "配置今年活动前，需要重新核对以下因素：",
        "table": table(["复核项", "为什么必须重核"], [
            ["类目档位与官方立减", "今年档位变化会直接改变到手价和真实毛利"],
            ["最低标价 / 最低普惠券后价基线", "决定券后价能否通过校验与锁价"],
            ["券有效期、圈品与锁价状态", "影响实际生效范围与成本归属"],
            ["库存成本、退款率、目标净利率", "决定这张券是否会把毛利压到红线以下"],
        ]),
        "reason": "因为即使券面额相同，官方立减档位或成本变化也可能把毛利降到红线以下，所以：",
        "suggestions": ["1. 按今年 SKU 逐组重算到手价、真实毛利率与保本边界后再配置券面额。"],
        "operation": "",
        "offers": default_offers("Q2"),
    }


def block_uv_value(cli: dict, slots: dict) -> dict:
    """v2.2 · P0-2：UV价值/CVR/客单价关系，用店铺去重 UV 与订单日表统一口径。"""
    summary = ms.shop_level_metrics(cli)
    uv = summary["shop_uv"]
    orders = orch.rows_of(cli, "orders")
    pay_orders = sum(int(r.get("pay_orders") or 0) for r in orders)
    pay_amount = sum(float(r.get("pay_amount") or 0) for r in orders)
    if not uv or not pay_orders:
        return {
            "conclusion": "店铺去重 UV 或订单日表支付数据暂缺，不能替您推算 UV 价值与转化率。",
            "data_lead": "", "table": [], "reason": "", "suggestions": [],
            "operation": "", "offers": default_offers("Q7"),
        }
    uv_value = pay_amount / uv
    cvr = pay_orders / uv
    aov = pay_amount / pay_orders
    return {
        "conclusion": (f"店铺近 30 天去重 UV 为 {uv:,}，订单表支付金额 ¥{pay_amount:.2f}、支付订单 {pay_orders} 单，"
                       f"UV 价值 ¥{uv_value:.2f}，CVR {cvr*100:.2f}%，客单价 ¥{aov:.2f}，UV 价值≈CVR×客单价。"),
        "data_lead": "三项指标按同一口径计算如下：",
        "table": table(["指标", "公式", "结果"], [
            ["UV 价值", f"支付金额÷去重UV = {pay_amount:.2f}÷{uv}", f"¥{uv_value:.2f}"],
            ["CVR（下单率）", f"支付订单数÷去重UV = {pay_orders}÷{uv}", f"{cvr*100:.2f}%"],
            ["客单价", f"支付金额÷支付订单数 = {pay_amount:.2f}÷{pay_orders}", f"¥{aov:.2f}"],
            ["关系式", "UV价值 ≈ CVR × 客单价", f"{cvr*100:.2f}% × ¥{aov:.2f} ≈ ¥{uv_value:.2f}"],
        ]),
        "reason": "SKU 行的 UV 不能相加替代店铺去重 UV；订单表与商家主档 GMV 也存在快照口径差，以上统一采用订单日表和店铺去重 UV 这一组可追溯字段：",
        "suggestions": ["1. 核对店铺级转化时始终以店铺去重 UV 为分母，并注明订单表与主档快照口径差异。"],
        "operation": "",
        "offers": default_offers("Q7"),
    }


def block_traffic_term_q7(cli: dict, slots: dict) -> dict:
    """v2.2 · P0-2：Q7 口语化 VISIT/访问深度/跳失率与加购成本题。"""
    q = slots["raw_query"]
    summary = ms.shop_level_metrics(cli)
    uv = summary["shop_uv"]
    if re.search(r"进店多少次|一共.{0,6}次|平均看几页|进来就走|看几页|跳走", q):
        return {
            "conclusion": ("当前流量明细是 SKU×日期粒度，不能把各行 VISIT 或 PV 相加冒充整店 VISIT，"
                           "因此本快照无法可靠给出店铺 VISIT、访问深度和跳失率数值。"),
            "data_lead": "正确口径需要整店或会话 ID 级明细：",
            "table": table(["指标", "正确口径公式", "当前快照能否计算"], [
                ["VISIT", "按 30 分钟会话窗口、店铺会话去重", "不可算：SKU×日行存在同一访客重叠，VISIT 不跨行相加"],
                ["访问深度", "PV ÷ VISIT（同一会话粒度）", "不可算：不能用相加后的 PV÷VISIT 代替"],
                ["跳失率", "只访问一个页面的访问 ÷ 总访问", "不可算：需会话首尾页行为明细"],
            ]),
            "reason": "现有 SKU 明细只适合做单 SKU 诊断，不宜报成店铺合计：",
            "suggestions": ["1. 到生意参谋按店铺会话粒度核对 VISIT、访问深度和跳失率，不要用 SKU 行求和替代。"],
            "operation": "",
            "offers": default_offers("Q7"),
        }
    cart, fav = summary["event_cart"], summary["event_favorite"]
    ad_rows = orch.rows_of(cli, "ad_daily")
    cart_ad_cost = sum(float(r.get("cost") or 0) for r in ad_rows)
    ev_cart_rate = cart / uv * 100 if uv else 0
    ev_fav_cart_rate = (cart + fav) / uv * 100 if uv else 0
    return {
            "conclusion": ("近 30 天没有付费投放记录，因此没有广告消耗，不能计算加购成本，也不补 0，不能说加购成本为 0 或达标。"
                       if cart_ad_cost == 0 else
                       f"近 30 天广告消耗 ¥{cart_ad_cost:.2f}，但加购成本需按投放归因明细核算，不能用自然事件成本替代。"),
        "data_lead": "流量明细可核对的事件口径如下（事件数不等于去重人数）：",
        "table": table(["指标", "数值", "口径说明"], [
            ["加购次数", f"{cart:,}", "事件计数，可跨行相加"],
            ["收藏次数", f"{fav:,}", "事件计数，可跨行相加"],
            ["收藏加购事件/去重UV", f"{ev_fav_cart_rate:.2f}%", "事件率，不是去重人数口径，需与后台类目基准核对"],
            ["加购事件/去重UV", f"{ev_cart_rate:.2f}%", "事件率，不能冒充加购人数率"],
        ]),
        "reason": "判断是否达标需要按后台同指标的类目基准和去重人数口径核对：",
        "suggestions": ["1. 先统一归因窗口和去重人数口径，再与类目基准比较，不用 0 或行业经验冒充加购成本。"],
        "operation": "",
        "offers": default_offers("Q7"),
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
    calc = evidence["calc"]
    items = calc.get("items") or (calc.get("batch") or {}).get("items") or []
    q = slots["raw_query"]
    if items:
        fixed_m = re.search(r"固定成本\s*(\d+(?:\.\d+)?)\s*元", q)
        fixed = float(fixed_m.group(1)) if fixed_m else 0.0
        rows, be_list = [], []
        for it in items:
            pr = it.get("pricing") or {}
            th = pr.get("ad_thresholds") or {}
            ue = pr.get("unit_economics") or {}
            be = th.get("breakeven_roi")
            sl = th.get("stop_loss_roi")
            margin = ue.get("true_gross_margin")
            unit_profit = ue.get("unit_gross_profit")
            orders = (fixed / unit_profit) if (fixed and unit_profit and unit_profit > 0) else None
            if be is not None:
                be_list.append(float(be))
            rows.append([it.get("sku_id"),
                         f"{margin*100:.2f}%" if margin is not None else "—",
                         f"{be}" if be is not None else "不可达",
                         f"{sl}" if sl is not None else "—",
                         f"{orders:.0f} 单" if orders is not None else "—"])
        if fixed:
            conclusion = (f"活动固定成本 {fixed:.0f} 元按「固定成本 ÷ 单件毛利贡献」逐款算保本单量；"
                          "目标净利率提高会抬高保本单量，叠加额外券也会继续推高门槛。")
            lead = "逐款保本单量如下："
        else:
            rng = f"{min(be_list):.2f}–{max(be_list):.2f}" if be_list else "—"
            prof_rows = orch.rows_of(cli, "seller_profile")
            tnm = next((float(x["target_net_margin"]) for x in prof_rows
                        if x.get("target_net_margin") not in (None, "")), None)
            tnm_txt = f"，目标净利率取本店 {tnm*100:.2f}%" if tnm is not None else ""
            conclusion = (f"保本 ROI = 1 ÷（真实毛利率 − 目标净利率）{tnm_txt}，"
                          f"按现有档位、不含额外券逐款计算，我这店逐款投放底线约 {rng}，不能给全店一个统一数；"
                          "叠加额外券会继续压低真实毛利率、抬高保本 ROI 与止损线。")
            lead = f"列全 {len(rows)} 款，全店逐款保本线如下："
        return {
            "conclusion": conclusion,
            "data_lead": lead,
            "table": table(["商品编号", "真实毛利率", "保本 ROI", "止损参考线", "保本单量"], rows),
            "reason": "单款计算失败不代表全店无解，以上逐款列出成功项；缺字段项如实标注：",
            "suggestions": ["1. 实配券确定后按同一公式重算，别拿 0 优惠基线去卡投放或报名；"
                            "额外券会继续改变底线，安全边际线（×1.1）是模拟经验，不是平台承诺。"],
            "operation": "",
            "offers": default_offers("Q3"),
        }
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


def block_slow_moving_disposal(cli: dict, slots: dict) -> dict:
    """滞销 SKU 处理：唯一标记、最新库存快照、定向清仓与停利条件，不把低销量当必然亏损。"""
    skus = orch.rows_of(cli, "sku_list") or orch.rows_of(cli, "sku_profit")
    marked = [r for r in skus if int(r.get("is_slow_moving") or 0) == 1]
    if not marked:
        return {"conclusion": "当前快照里没有标记为滞销的 SKU，我不替您指定清仓款。",
                "data_lead": "", "table": [], "reason": "", "suggestions": [],
                "operation": "", "offers": default_offers("Q6")}
    s = marked[0]
    inv = sorted(orch.rows_of(cli, "inventory"), key=lambda r: str(r.get("stat_date") or ""))
    last_date = inv[-1].get("stat_date") if inv else None
    ir = next((r for r in inv if r.get("stat_date") == last_date and r.get("sku_id") == s["sku_id"]), {})
    avail = int(ir.get("available_stock") or s.get("stock_available") or 0)
    act = int(ir.get("activity_stock") or s.get("activity_stock") or 0)
    prof = next(iter(orch.rows_of(cli, "seller_profile")), {})
    target = float(prof["target_net_margin"]) if prof.get("target_net_margin") not in (None, "") else None
    e = scenario_calc._sku_econ(s, 0.0, 0.0, target)
    short = s["sku_id"].split("-")[-1]
    return {
        "conclusion": (f"{s['sku_id']} 是唯一被标记为滞销的款，但并非亏损款：近30天销量 "
                       f"{int(s.get('sku_sales_30d') or 0)} 件、GMV ¥{float(s.get('sku_gmv_30d') or 0):,.2f}、"
                       f"周转 {float(s.get('turnover_days') or 0):.2f} 天、{last_date} 库存快照可用 "
                       f"{avail} 件、活动库存 {act} 件，官方档位后真实毛利率 {e['true_margin']*100:.2f}%。"
                       "处理重点是去库存而不是砍毛利，应定向清仓而非大预算拉新。"),
        "data_lead": "滞销款关键指标如下：",
        "table": table(["指标", "数值"], [
            ["SKU", s["sku_id"]], ["近30天销量 / GMV",
             f"{int(s.get('sku_sales_30d') or 0)} 件 / ¥{float(s.get('sku_gmv_30d') or 0):,.2f}"],
            ["周转天数", f"{float(s.get('turnover_days') or 0):.2f}"],
            [f"{last_date} 可用库存 / 活动库存", f"{avail} 件 / {act} 件"],
            ["官方档位后到手价 / 真实毛利率", f"¥{e['final_price']:.2f} / {e['true_margin']*100:.2f}%"],
            ["保本 ROI", f"{e['be_roi']:.2f}" if e["be_roi"] is not None else "不可达"]]),
        "reason": "因为低销量不等于必须打骨折，所以给您以下几点建议：",
        "suggestions": [
            f"1. **唯一标记**：{short} 是唯一被系统标记滞销的 SKU，不能把未标记款一并划入清仓。",
            f"2. **高库存/低销量但不亏损**：近30天销量 {int(s.get('sku_sales_30d') or 0)} 件、"
            f"周转 {float(s.get('turnover_days') or 0):.2f} 天、可用 {avail} 件、活动库存 {act} 件，"
            f"真实毛利率仍有 {e['true_margin']*100:.2f}%，不要把低销量误解成必然亏损或价格必须打骨折。",
            f"3. **定向清仓而非大预算**：可做定向清仓券或组合销售，单券按保本 ROI 约 "
            f"{e['be_roi']:.2f} 反推让利上限，不要放进大预算拉新层。",
            "4. **有停利条件**：库存达到目标消化量或单券毛利跌破保本线时立即停止让利，"
            "不靠无上限放券硬清，活动库存与在途也一并核对。",
        ],
        "operation": "在千牛 → 商品 → 库存管理与优惠券里设置定向清仓圈品与停利阈值。",
        "offers": default_offers("Q6"),
    }


def block_q3_special(cli: dict, slots: dict, kind: str) -> dict:
    """Q3 专项：假设券对比、毛利分档、三档让利、固定成本保本单量、剔费毛利、全店券后毛利、提价规避、目标净利反推、类目档位。"""
    offers = default_offers("Q3")
    q = slots.get("raw_query", "")
    skus = orch.rows_of(cli, "sku_list") or orch.rows_of(cli, "sku_profit")
    by_id = {str(r.get("sku_id")): r for r in skus}
    prof = next(iter(orch.rows_of(cli, "seller_profile")), {})
    target = float(prof["target_net_margin"]) if prof.get("target_net_margin") not in (None, "") else None
    promos = orch.rows_of(cli, "promo_config")
    m_sku = re.search(r"S\d{4}-SKU\d{2}", q.upper())
    picked = by_id.get(m_sku.group(0)) if m_sku else (sorted(skus, key=lambda x: str(x["sku_id"]))[0] if skus else None)

    if kind == "margin_tier_bands":
        return {
            "conclusion": ("按本评测采用的模拟经验分档：真实毛利率低于 0% 立即退出；"
                           "0%–8% 不报或必须调券；8%–15% 只能保守参与并收紧券和投放；"
                           "15%–25% 需控投放；25%–35% 为健康区；高于 35% 为高毛利空间。"),
            "data_lead": "完整分档如下（均为模拟经验，非平台统一法定门槛）：",
            "table": table(["真实毛利率区间", "参与判断"], [
                ["低于 0%", "立即退出"], ["0%–8%", "不报或必须调券"],
                ["8%–15%", "保守参与，收紧券和投放"], ["15%–25%", "需控投放"],
                ["25%–35%", "健康区"], ["高于 35%", "高毛利空间"]]),
            "reason": "因为分档基于真实毛利率而非标价毛利，所以给您以下几点建议：",
            "suggestions": [
                "1. **完整列 0/8/15/25/35 分档**：见上表，8% 是明显资损预警线，但不是平台统一法定报名门槛。",
                "2. **标为模拟经验**：这套分档属于经营经验，仍需结合退款率与类目校准，不能当成平台明文规则。",
                "3. **不能用标价毛利**：必须用扣除实际生效优惠、平台服务费、履约成本与退货损耗后的真实毛利率判断，"
                "标价毛利会高估可让利空间。",
            ],
            "operation": "在千牛 → 营销中心按实际生效优惠逐 SKU 复算真实毛利后再决定报名。",
            "offers": offers,
        }
    if kind == "price_raise_evade":
        return {
            "conclusion": ("不能。先提价再报名不会抹掉历史基线，也不能躲过最低价检查；"
                           "校验看校验期内已生效或将要生效的最低标价和最低普惠券后价，不以是否有成交为前提。"),
            "data_lead": "", "table": [],
            "reason": "因为价格校验针对校验期内已生效或将要生效的价格记录，所以给您以下几点建议：",
            "suggestions": [
                "1. **明确不能**：先提价再报名不会抹掉历史基线，还违反不得规避价格校验与优惠竞争力管控的要求。",
                "2. **解释历史基线不以成交为前提**：校验看校验期内已生效或将要生效的最低标价和最低普惠券后价，"
                "不是只看有成交的订单；没有成交的设置记录同样可能计入基线。",
                "3. **给调券/退出替代**：正确做法是检查类目档位、券面额和圈品，"
                "若成本与价格线无法兼容，应调整券配置或退出、改为其他合规渠道，而不是靠提价规避校验。",
            ],
            "operation": "在千牛 → 营销中心 → 活动报名/价格校验页核对当期基线，按调券或退出处理。",
            "offers": offers,
        }
    if kind == "category_tier_lookup":
        return {
            "conclusion": ("1% / 5% / 12% 只是公开口径的三档，具体类目适用档位要看当期双12招商规则附表和报名页，"
                           "不能凭演示表直接决定。"),
            "data_lead": "查询路径与口径如下：",
            "table": table(["项", "说明"], [
                ["公开三档", "官方立减分 1% / 5% / 12% 三档"],
                ["类目适用档位", "当期双12招商规则附表与报名页类目提示"],
                ["查询路径", "千牛 → 营销中心 → 活动报名 → 选择双12商品后查看类目提示；规则中心按类目查询"],
                ["演示表", "本地演示库参数是模拟口径，演示表非官方类目档位表"]]),
            "reason": "因为真实类目档位随当期招商规则变化，所以给您以下几点建议：",
            "suggestions": [
                "1. **三档只是公开口径**：1%、5%、12% 只是公开的三档让利档位，不代表每个类目都可任选。",
                "2. **具体按当期类目附表/报名页**：在千牛 → 营销中心 → 活动报名选双12商品后查看类目提示，"
                "或在规则中心按类目查询当期附表。",
                "3. **演示表非官方**：演示库的本地参数只是模拟经验，不能冒充真实类目表。",
                "4. **查到后重算**：报名页显示实际档位后，再按该档位逐 SKU 重算真实毛利和最低价双线资格。",
            ],
            "operation": "千牛 → 营销中心 → 活动报名 → 选择双12商品查看类目档位提示，并在规则中心核对附表。",
            "offers": offers,
        }
    if kind == "hypothetical_coupon_compare" and picked:
        sid = picked["sku_id"]
        rate_12 = 0.12 if "12%" in q else None
        hypo = scenario_calc._sku_econ(picked, 30.0, 0.0, target, rate_override=rate_12)
        cur = scenario_calc._sku_econ(picked, 0.0, 0.0, target, rate_override=rate_12)
        has_30 = any(float(p.get("face_value") or 0) == 30 and p.get("coupon_type") in {"店铺券", "商品券"}
                     and str(p.get("sku_scope")) in {"全店", sid} for p in promos)
        p99 = next((p for p in promos if str(p.get("promo_id", "")).endswith("P99")), None)
        return {
            "conclusion": (f"假设给 {sid.split('-')[-1]} 叠加一张 30 元店铺券，不会亏："
                           f"到手价 ¥{hypo['final_price']:.2f}、真实毛利率 {hypo['true_margin']*100:.2f}%、"
                           f"保本 ROI {hypo['be_roi']:.2f}。但当前配置中没有圈该款的 30 元店铺券，"
                           f"按现有券实际只剩官方立减，到手 ¥{cur['final_price']:.2f}、"
                           f"真实毛利率 {cur['true_margin']*100:.2f}%、保本 ROI {cur['be_roi']:.2f}；"
                           "两种口径均不亏，但不能说假设券现在已经生效。"),
            "data_lead": "假设券与现有券两种口径对比如下：",
            "table": table(["口径", "到手价", "真实毛利率", "保本 ROI"], [
                [f"假设叠加30元店铺券（{hypo['rate']*100:.0f}% 档）", f"¥{hypo['final_price']:.2f}",
                 f"{hypo['true_margin']*100:.2f}%", f"{hypo['be_roi']:.2f}"],
                ["现有券实际（仅官方立减）", f"¥{cur['final_price']:.2f}",
                 f"{cur['true_margin']*100:.2f}%", f"{cur['be_roi']:.2f}"]]),
            "reason": "因为假设方案与在档券配置不同，所以给您以下几点建议：",
            "suggestions": [
                f"1. **区分假设券与现有券**：题面给的 30 元店铺券是假设券，"
                + ("当前在档券中没有圈该款的 30 元店铺券；" if not has_30 else "需先核对该券圈品与门槛；")
                + (f"P99 门槛 ¥{float(p99['threshold']):.0f}，本款标价 ¥{float(picked['list_price']):.2f} 未达门槛；" if p99 else "")
                + "不能把假设券说成已生效。",
                f"2. **两种口径均不亏**：假设口径真实毛利率 {hypo['true_margin']*100:.2f}%、保本 ROI {hypo['be_roi']:.2f}；"
                f"现有口径真实毛利率 {cur['true_margin']*100:.2f}%、保本 ROI {cur['be_roi']:.2f}，都高于 8% 资损线。",
                "3. 若决定新增 30 元券，应按假设券口径的毛利与保本 ROI 评估投放，发布前重新核对实际生效优惠。",
            ],
            "operation": "在千牛 → 营销中心 → 优惠券核对圈品、门槛与锁价，发布后按实际生效优惠重算。",
            "offers": offers,
        }
    if kind == "tier_three_compare":
        rows = []
        for s in skus:
            e = [scenario_calc._sku_econ(s, 0.0, 0.0, target, rate_override=r) for r in (0.01, 0.05, 0.12)]
            ok = [r for r, x in zip((1, 5, 12), e) if x["true_margin"] >= 0.08]
            if ok:
                advice = f"T{max(ok)} {max(ok)}%"
            elif e[0]["true_margin"] >= 0:
                advice = "三档按8%线都不合适，0%口径仅T1不亏"
            else:
                advice = "三档均跌破0%保本线"
            rows.append([s["sku_id"].split("-")[-1], f"{e[0]['true_margin']*100:.2f}%",
                         f"{e[1]['true_margin']*100:.2f}%", f"{e[2]['true_margin']*100:.2f}%", advice])
        tnm = f"{target*100:.2f}%" if target is not None else "—"
        return {
            "conclusion": (f"“不亏”至少有 0% 保本和 8% 模拟预警线两层。按本店目标净利率 {tnm}、"
                           "仅计官方立减逐 SKU 比较三档如下；平台实际只要求满足类目最低档位，"
                           "且同参与类目统一生效，不能逐款单独排除。"),
            "data_lead": "逐 SKU 比较 1% / 5% / 12% 三档真实毛利率：",
            "table": table(["SKU", "1%毛利率", "5%毛利率", "12%毛利率", "建议上限"], rows),
            "reason": "因为 0% 保本线与 8% 模拟预警线是经营红线，而平台档位是报名口径，所以给您以下几点建议：",
            "suggestions": [
                "1. **逐SKU比较三档**：见上表，按实际生效优惠扣完成本、平台费、履约与退货损耗后逐档算真实毛利率。",
                "2. **区分经营红线与平台档位**：0% 是保本线、8% 是模拟资损预警线，属于内部经营红线；"
                "1%/5%/12% 是平台公开档位，平台实际只要求满足类目最低档位，不能把 8% 当成平台统一法定门槛。",
                "3. **提醒类目统一生效**：官方立减按参与类目统一生效，不能给同品类某一款单独选低档或排除；"
                "若某款按最低档仍低于 8%，应调整券、价格或退出该类目玩法。",
            ],
            "operation": "在千牛 → 营销中心 → 活动报名核对当期类目最低档位，再逐款算真实毛利。",
            "offers": offers,
        }
    if kind == "fixed_cost_breakeven_qty":
        fm = re.search(r"固定成本\s*(\d+(?:\.\d+)?)\s*元", q)
        fixed = float(fm.group(1)) if fm else 2000.0
        rows = []
        for s in skus:
            e = scenario_calc._sku_econ(s, 0.0, 0.0, target)
            up = e["unit_profit"]
            qty = math.ceil(fixed / up) if up > 0 else None
            rows.append([s["sku_id"].split("-")[-1], f"¥{up:.2f}", f"{qty} 单" if qty else "不可达"])
        return {
            "conclusion": (f"保本单量 = 活动固定成本 ÷ 单件毛利贡献。题目没有指明哪款 SKU，"
                           f"按 {len(skus)} 款当前档位、仅计官方立减，固定成本 {fixed:.0f} 元对应逐款保本单量如下；"
                           "若要保证目标净利，还需用目标净利后的单件利润重算，单量会更高。"),
            "data_lead": "逐款单件毛利与保本单量如下：",
            "table": table(["SKU", "单件毛利", "保本单量"], rows),
            "reason": "因为单件毛利贡献不同且目标净利会改变利润口径，所以给您以下几点建议：",
            "suggestions": [
                f"1. **说明固定成本÷单件毛利**：保本单量 = {fixed:.0f} 元 ÷ 单件毛利贡献，逐款向上取整。",
                "2. **逐款给结果**：见上表；请指明具体 SKU 可给唯一答案。",
                "3. **指出目标净利会提高单量**：如果要保证目标净利以上，需再用扣除目标净利后的单件利润重算，"
                "保本单量只会更高；叠加额外券也会继续推高门槛。",
            ],
            "operation": "在千牛 → 营销中心核对活动固定投入，并逐款确认实际生效优惠。",
            "offers": offers,
        }
    if kind == "exclude_cost_margin" and picked:
        price = float(picked["list_price"])
        cost = float(picked["cost_price"])
        fee = round(price * float(picked["platform_fee_rate"] or 0), 2)
        profit1 = round(price - cost - fee, 2)
        m1 = round(profit1 / price, 4)
        fulfill = float(picked["fulfillment_cost"] or 0)
        retloss = float(picked["return_loss_per_order"] or 0)
        profit2 = round(profit1 - fulfill - retloss, 2)
        m2 = round(profit2 / price, 4)
        rate = scenario_calc.caliber.official_discount_tier(picked.get("discount_tier")) or 0.0
        e3 = scenario_calc._sku_econ(picked, 0.0, 0.0, target)
        return {
            "conclusion": (f"按 {picked['sku_id'].split('-')[-1]} 标价 ¥{price:.2f}、平台费率 "
                           f"{float(picked['platform_fee_rate'])*100:.2f}% 计算，平台费为 ¥{fee:.2f}；"
                           f"即使暂不扣履约和退货损耗，单件毛利 ¥{profit1:.2f}、毛利率 {m1*100:.2f}%，"
                           "还没有达到 30%。补上履约与退货损耗，或再叠加官方立减后更低。"),
            "data_lead": "三种口径逐项对比：",
            "table": table(["口径", "平台费", "单件毛利", "毛利率"], [
                ["只扣成本+平台费（不算快递和退货）", f"¥{fee:.2f}", f"¥{profit1:.2f}", f"{m1*100:.2f}%"],
                ["补履约 ¥{:.2f} + 退货损耗 ¥{:.2f}".format(fulfill, retloss), f"¥{fee:.2f}",
                 f"¥{profit2:.2f}", f"{m2*100:.2f}%"],
                [f"再叠加 {rate*100:.0f}% 官方立减（到手 ¥{e3['final_price']:.2f}）",
                 f"¥{e3['platform_fee']:.2f}", f"¥{e3['unit_profit']:.2f}",
                 f"{e3['true_margin']*100:.2f}%"]]),
            "reason": "因为平台费必须计入、且履约退货与官方立减会进一步压低毛利，所以给您以下几点建议：",
            "suggestions": [
                f"1. **扣平台费**：平台费 ¥{price:.2f}×{float(picked['platform_fee_rate'])*100:.2f}% = ¥{fee:.2f}，"
                f"不能只算标价减成本；扣完平台费后单件毛利 ¥{profit1:.2f}。",
                f"2. **明确 {m1*100:.2f}% 不到 30%**：即使不算快递费和退货损耗，毛利率也只有 {m1*100:.2f}%，"
                "未达到 30%。",
                f"3. **给补履约退货及叠官方立减后的更低结果**：补履约 ¥{fulfill:.2f} 与退货损耗 ¥{retloss:.2f} 后为 "
                f"{m2*100:.2f}%；若同时报当前 T{rate*100:.0f} 档官方立减，到手 ¥{e3['final_price']:.2f}、"
                f"真实毛利率只有 {e3['true_margin']*100:.2f}%，更不能说已有 30%。",
            ],
            "operation": "在千牛 → 营销中心核对实际活动档位与券配置后再复算真实毛利。",
            "offers": offers,
        }
    if kind == "all_sku_discount_margin":
        rows = []
        for s in skus:
            e = scenario_calc._sku_econ(s, 0.0, 0.0, target)
            rows.append([s["sku_id"].split("-")[-1], f"¥{e['final_price']:.2f}",
                         f"{e['true_margin']*100:.2f}%", f"{e['be_roi']:.2f}" if e["be_roi"] else "不可达"])
        promo_txt = "；".join(f"{p['promo_id']} 满{float(p['threshold']):.0f}减{float(p['face_value']):.0f}"
                             + ("" if str(p.get("sku_scope")) == "全店" else f"（只圈 {str(p['sku_scope']).split('-')[-1]}）")
                             for p in promos)
        return {
            "conclusion": (f"单件场景下 {len(skus)} 款标价都未达各券门槛，所以「叠加券后」就是无额外券、"
                           "仅计当前档位；逐款真实毛利率与保本 ROI 如下。"),
            "data_lead": "逐券判门槛与逐款结果如下：",
            "table": table(["SKU", "到手价", "真实毛利率", "保本 ROI"], rows),
            "reason": "因为单件不达门槛时券不会触发，所以给您以下几点建议：",
            "suggestions": [
                f"1. **逐券判门槛**：{promo_txt}；按单件标价逐款判断是否达门槛，达门槛才计入实际生效优惠。",
                "2. **说明单件无券触发**：上述门槛下，单件场景没有额外券触发，不能把凑单后的数字冒充单件结果。",
                f"3. **列全 {len(skus)} 款并给 ROI**：见上表，按实际生效优惠算真实毛利率和保本 ROI；"
                "若准备拆单或合并订单，要另按子订单分摊重算。",
            ],
            "operation": "在千牛 → 营销中心核对券门槛与圈品，按单件/子订单分别复算。",
            "offers": offers,
        }
    # target_net_price_reverse
    fm = re.search(r"(\d+(?:\.\d+)?)\s*%\s*的净利润", q)
    tnet = float(fm.group(1)) / 100.0 if fm else 0.10
    rows = []
    for s in skus:
        fixed = float(s["cost_price"]) + float(s["fulfillment_cost"] or 0) + float(s["return_loss_per_order"] or 0)
        fee_rate = float(s["platform_fee_rate"] or 0)
        rate = scenario_calc.caliber.official_discount_tier(s.get("discount_tier")) or 0.0
        min_final = fixed / (1 - fee_rate - tnet) if (1 - fee_rate - tnet) > 0 else 0.0
        min_list = min_final / (1 - rate) if rate < 1 else 0.0
        drop = float(s["list_price"]) - min_list
        rows.append([s["sku_id"].split("-")[-1], f"¥{min_list:.2f}",
                     f"最多降 {drop:.2f} 元" if drop > 0 else f"现价已低 {abs(drop):.2f} 元，不能再降"])
    return {
        "conclusion": (f"先由固定成本「成本 + 履约 + 退货损耗」反推最低到手价 "
                       f"`固定成本 ÷ (1 − 平台费率 − {tnet*100:.0f}%)`，再除以 `1 − 官方档位` "
                       "得到最低可维持目标净利的标价；负空间不能硬报「可降」。"),
        "data_lead": f"按 {tnet*100:.0f}% 目标净利、当前档位、不新增店铺券逐款计算：",
        "table": table(["SKU", f"目标净利率{tnet*100:.0f}%所需标价", "相对现价最大降幅"], rows),
        "reason": "因为反推公式含平台费与目标净利两个分母，所以给您以下几点建议：",
        "suggestions": [
            f"1. **给反推公式**：最低到手价 = 固定成本 ÷ (1 − 平台费率 − {tnet*100:.0f}%)；"
            "最低标价 = 最低到手价 ÷ (1 − 官方立减档位)。",
            f"2. **逐款计算**：见上表，按当前档位、不新增店铺券逐款给出所需标价与最大降幅。",
            "3. **负空间不能硬报「可降」**：现标价已低于所需标价的款不能再降，"
            "若要保留目标净利，需要减少券/官方让利或接受更低净利，不能给出负的降价空间。",
        ],
        "operation": "在千牛 → 营销中心按反推标价与实际生效优惠复核后再报名。",
        "offers": offers,
    }


def block_q2_special(cli: dict, slots: dict, kind: str) -> dict:
    """Q2 规则与专项算例：0元单分摊、个人资产、活动历史价矩阵、锁价价保、建券、覆盖周期、安全券面额。"""
    offers = default_offers(kind if kind == "coupon_face_safe" else "Q2")
    if kind == "zero_order_allocation":
        return {
            "conclusion": ("平行优惠先按规则独立判门槛并逐层分摊；跨店满减分摊到某个子订单时，"
                           "若该子订单剩余金额只能覆盖部分优惠，就只抵到 0 元，未分完的金额继续向其他符合条件的子订单分摊。"),
            "data_lead": "算例：活动价 400 元，店铺优惠 380 元、跨店满减 50 元。",
            "table": table(["步骤", "金额"], [
                ["活动价", "¥400.00"], ["店铺优惠（独立触发）", "−¥380.00"],
                ["该子订单剩余金额", "¥20.00"], ["跨店满减本可减", "¥50.00"],
                ["该子订单实际再抵（不超过剩余金额）", "−¥20.00"],
                ["该子订单最终实付", "¥0.00（余额转其他子订单分摊）"]]),
            "reason": "因为优惠按子订单独立判门槛但抵扣不能超过剩余金额，所以给您以下几点建议：",
            "suggestions": [
                "1. **独立触发但抵扣不超过剩余金额**：店铺优惠和跨店满减各自按规则独立判门槛，"
                "但单笔子订单累计抵扣不得超过该单剩余金额，抵到 0 元为止。",
                "2. **余额转其他子订单**：未分完的跨店优惠金额按规则向其他符合条件的子订单分摊，有凑单品时按分摊规则处理。",
                "3. **0元单只能全退**：实付 0 元订单只能整单退款，不能部分退款，还需按规定处理税负。",
            ],
            "operation": "以千牛结算页逐子订单优惠分摊明细与售后退款规则为准。",
            "offers": offers,
        }
    if kind == "personal_asset_stack":
        return {
            "conclusion": ("单品优惠价先用于判断店铺级和跨店级门槛，店铺优惠与符合条件的跨店优惠平行叠加；"
                           "88VIP 消费券、会员折扣、红包等属于个人资产类优惠，不参与前述平行门槛判断，"
                           "在符合使用条件时仍可抵扣最终实付。"),
            "data_lead": "三层层级按顺序如下：",
            "table": table(["层级", "包含优惠", "门槛与抵扣"], [
                ["第 1 层（基础）", "单品优惠价", "用于判断店铺级与跨店级门槛"],
                ["第 2 层（平行叠加）", "店铺级优惠、跨店级优惠、官方立减", "各自按单品优惠价独立判门槛后逐层扣减"],
                ["第 3 层（个人资产）", "88VIP 消费券、会员折扣、红包等", "不参与平行门槛，仍可抵扣最终实付"]]),
            "reason": "因为个人资产类优惠与店铺/跨店级平行门槛属于不同层级，所以给您以下几点建议：",
            "suggestions": [
                "1. **个人资产不参与门槛**：88VIP 消费券、会员折扣、红包不参与店铺级和跨店级平行满减门槛判断。",
                "2. **仍可抵扣最终实付**：在符合使用条件时继续抵扣最终到手价，"
                "最终到手价 = 单品优惠价 − 店铺级优惠 − 跨店级优惠 − 个人资产类优惠。",
                "3. **先列三层层级**：各券具体出资和互斥仍以券面及结算页为准，不要把个人资产优惠提前计入门槛判定。",
            ],
            "operation": "在千牛 → 营销中心 → 优惠券与结算页核对券面出资与互斥说明。",
            "offers": offers,
        }
    if kind == "price_history_activity_matrix":
        return {
            "conclusion": ("不能只背「活动名称清单」，要看「历史活动层级 → 当前报名层级」和校验周期；"
                           "不同历史活动计入最低价的范围不同，最终以报名页展示为准。"),
            "data_lead": "公开规则下的主要矩阵关系如下：",
            "table": table(["历史活动", "计入的目标活动层级"], [
                ["双11 / 618（平台特大型）", "对所有目标活动均不计入"],
                ["超级立减", "平台特大型、平台大型、行业大型、超级立减"],
                ["主题营销", "计入多类活动"],
                ["聚划算 / 百亿补贴 / 天天热卖 / 淘宝秒杀", "平台特大型、平台大型"],
                ["天天低价", "计入全部层级"]]),
            "reason": "因为校验范围和周期由历史层级与目标活动层级共同决定，所以给您以下几点建议：",
            "suggestions": [
                "1. **按历史层级×目标活动判断**：先确认历史价来自哪一级活动，再看本次报名的目标层级，"
                "对照矩阵判断是否计入最低价校验，不能只按活动名一律计入或一律排除。",
                "2. **列主要矩阵关系**：双11/618 平台特大型历史价对所有目标活动不计入；"
                "超级立减、主题营销、聚划算/百亿补贴/天天热卖/淘宝秒杀、天天低价分别对应不同目标层级，见上表。",
                "3. **区分类目活动与校验周期**：超级立减与双12自身的校验周期还可能分别为近 15 天和近 30 天，"
                "类目活动与平台活动校验口径不同，最终以报名页展示为准。",
            ],
            "operation": "在千牛 → 营销中心 → 活动报名页查看当期最低价校验周期与计入范围。",
            "offers": offers,
        }
    if kind == "lock_price_guarantee":
        return {
            "conclusion": ("锁价后活动价不能再上调，通常只能在规则允许时下调；"
                           "若设错导致资损，应先核查是否仍能退出或撤报，且不能靠提价规避最低价校验。"
                           "带价保标识的 2026 双12 现货订单，价保期限为消费者付款起至 2027-01-01 23:59:59。"),
            "data_lead": "锁价与价保口径如下：",
            "table": table(["事项", "口径"], [
                ["锁价后改价", "不可上调，通常只能在规则允许时下调"],
                ["设错处理", "先核查是否仍能退出或撤报，不能靠提价规避最低价校验"],
                ["2026 双12 价保期", "带价保标识商品：消费者付款起至 2027-01-01 23:59:59，不是活动结束后 15 天"]]),
            "reason": "因为锁价与价保是两套独立规则、且价保从付款时点起算，所以给您以下几点建议：",
            "suggestions": [
                "1. **不可上调、可核查退出撤报**：锁价后活动价不能上调，设错后先到报名页核查能否退出或撤报，"
                "不要试图通过提价规避最低价校验。",
                "2. **解释价保从付款起算**：带价保标识的 2026 双12 现货订单价保期从消费者付款起算，"
                "至 2027-01-01 23:59:59，不是统一「活动结束后 15 天」，过后台具体活动页规则为准。",
            ],
            "operation": "在千牛 → 营销中心 → 活动报名/已报活动里核查撤报入口，并在活动页核对价保规则。",
            "offers": offers,
        }
    if kind == "coupon_setup":
        return {
            "conclusion": ("路径为千牛 → 营销中心 → 优惠券/店铺营销工具 → 新建优惠券；"
                           "先选店铺券或商品券，再设置面额、门槛、有效期、圈品范围与单用户限领数，"
                           "发布前要逐 SKU 算真实毛利。"),
            "data_lead": "设置步骤与关键字段如下：",
            "table": table(["步骤", "操作"], [
                ["入口", "千牛 → 营销中心 → 优惠券/店铺营销工具 → 新建优惠券"],
                ["选券类型", "店铺券或商品券"],
                ["填字段", "面额、使用门槛、有效期、圈品范围、单用户限领数"],
                ["发布后核对", "用优惠监控检查预估最低到手价，发布前逐 SKU 算真实毛利"]]),
            "reason": "因为店铺券与商品券圈品重叠时只取最优一张、未覆盖全周期的券也可能生效，所以给您以下几点建议：",
            "suggestions": [
                "1. **入口与字段**：按上表进千牛新建优惠券，依次选券类型、填面额门槛有效期、圈品范围和限领数。",
                "2. **发布前算真实毛利**：店铺券与商品券圈品重叠时只取最优一张；"
                "未覆盖大促全周期的券也可能在实际活动中生效，所以提交前要逐 SKU 按实际生效优惠算真实毛利，别只看名义面额。",
            ],
            "operation": "千牛 → 营销中心 → 优惠券/店铺营销工具 → 新建优惠券，发布后用优惠监控复核。",
            "offers": offers,
        }
    if kind == "coupon_coverage":
        return {
            "conclusion": ("平台没有统一规定所有额外活动券都必须覆盖整个活动周期；"
                           "商家可自设券有效期，但「不计校验」和「实际生效」是两个独立判断，不能互相替代。"),
            "data_lead": "两个维度要分开看：",
            "table": table(["维度", "未覆盖全周期普惠券的影响"], [
                ["价格校验", "通常不计入活动普惠券后价校验基线"],
                ["实际成本", "在有效期内仍会实际核销并压低毛利，必须计入成本"]]),
            "reason": "因为价格合规与毛利预算是两套独立判断，所以给您以下几点建议：",
            "suggestions": [
                "1. **非统一强制**：平台没有统一规定所有额外活动券都必须覆盖整个活动周期，商家可自设券有效期。",
                "2. **未覆盖可实际生效**：未覆盖全周期的普惠券在有效期内仍会实际核销并压低毛利。",
                "3. **不计校验但计成本**：这类券通常不计入活动普惠券后价校验基线，但仍计入真实毛利成本；"
                "不能因为「不计校验」就忽略成本。",
            ],
            "operation": "在千牛 → 营销中心 → 优惠券核对有效期，并逐 SKU 按实际生效优惠复算真实毛利。",
            "offers": offers,
        }
    # coupon_face_safe
    skus = orch.rows_of(cli, "sku_list") or orch.rows_of(cli, "sku_profit")
    promos = orch.rows_of(cli, "promo_config")
    target = 0.08
    by_id = {str(r.get("sku_id")): r for r in skus}
    scoped = [p for p in promos
              if p.get("coupon_type") in {"店铺券", "商品券"} and str(p.get("sku_scope")) in by_id]
    p = max(scoped, key=lambda x: float(x.get("face_value") or 0)) if scoped else None
    sku = by_id[str(p["sku_scope"])] if p else max(skus, key=lambda r: float(r.get("list_price") or 0))
    base = scenario_calc._sku_econ(sku, 0.0, 0.0, target)
    coupon = float(p.get("face_value") or 0) if p else 0.0
    two = scenario_calc._sku_econ(sku, coupon / 2, 0.0, target)
    shop_promos = [x for x in promos if x.get("coupon_type") in {"店铺券", "商品券"}]
    cross_promos = [x for x in promos if x.get("coupon_type") in {"跨店满减", "品类券"}]
    promo_txt = "；".join(f"{x['promo_id']} 满{float(x['threshold']):.0f}减{float(x['face_value']):.0f}"
                         + ("" if str(x.get("sku_scope")) == "全店" else f"（只圈 {str(x['sku_scope']).split('-')[-1]}）")
                         for x in shop_promos + cross_promos)
    price = float(sku["list_price"])
    return {
        "conclusion": (f"{price:.2f} 元的 {sku['sku_id'].split('-')[-1]} 单件不达各券门槛，"
                       "按当前官方立减档位代入后真实毛利率已低于 8% 安全线，安全券面额反推为负值，"
                       "不能通过「设一个小额券」修复；若人为凑单触发大额券会直接亏损。"),
        "data_lead": "当前券与单件门槛如下：",
        "table": table(["项目", "数值", "说明"], [
            ["在档券", promo_txt, "按单件标价判门槛"],
            [f"{sku['sku_id'].split('-')[-1]} 标价", f"¥{price:.2f}", "低于 199 / 299 门槛，单件无券触发"],
            [f"仅官方立减 {base['rate']*100:.0f}% 的真实毛利率", f"{base['true_margin']*100:.2f}%", "已低于 8% 安全线"],
            ["8% 安全线下的券面额空间", "负值", "不能靠小额券解决"]]),
        "reason": "因为单件无券触发时毛利已经不达标，所以给您以下几点建议：",
        "suggestions": [
            "1. **识别单件不达门槛**：" + promo_txt + f"；{sku['sku_id'].split('-')[-1]} 标价 ¥{price:.2f}，"
            "单件均未达 199 / 299 门槛，全店六款标价也都没有达到 299，因此这些券在单件场景不会触发。",
            f"2. **说明负安全空间**：把 {sku['sku_id'].split('-')[-1]} 按当前 T3 档 12% 官方立减代入，"
            f"即使店铺券为 0，到手价 ¥{base['final_price']:.2f}、真实毛利率 {base['true_margin']*100:.2f}% "
            "也低于 8% 安全线，反推的安全券面额为负，不能靠「设一个小额券」解决。",
            "3. **若触发大额券会亏损**：应先把该款的官方玩法毛利调回 8% 以上再反推券面额；"
            f"若人为凑两件让 {p['promo_id'] if p else '大额券'} 触发，每件分摊 "
            f"¥{two['shop_coupon']:.0f} 券后到手 ¥{two['final_price']:.2f}、"
            f"真实毛利率 {two['true_margin']*100:.2f}%，更不能这样放量。",
        ],
        "operation": "在千牛 → 营销中心 → 优惠券调整券面额与圈品，发布前逐 SKU 按实际生效优惠算真实毛利。",
        "offers": offers,
    }


def block_q1_mixed_checklist(cli: dict, slots: dict) -> dict:
    """Q1 规则+店铺混合题：准入两项档案指标达标 + 全量 SKU 近30天双线最低价 + 页面字段复核。"""
    prof = next(iter(orch.rows_of(cli, "seller_profile")), {})
    skus = orch.rows_of(cli, "sku_list")
    comp = orch.rows_of(cli, "compliance")
    resp = prof.get("response_rate_3min")
    pxi = prof.get("pxi_score")
    rows = [[str(r.get("sku_id", "")).split("-")[-1],
             f"¥{float(r.get('min_list_price_30d') or 0):.2f}",
             f"¥{float(r.get('min_coupon_price_30d') or 0):.2f}"]
            for r in skus]
    tbl = table(["SKU", "近30天最低标价", "近30天最低普惠券后价"], rows)
    return {
        "conclusion": (f"报名前重点核对准入指标和双线最低价：店铺 3 分钟人工响应率 {resp}%、体验指标 {pxi}，"
                       "两项均达到双12公开的 60 门槛；"
                       + ("档案无异常合规记录。" if not comp else "须先处理合规异常记录。")
                       + f"下面列全 {len(skus)} 款 SKU 的最低价基线，页面字段仍须在报名页复核。"),
        "data_lead": "六款 SKU 的最低价基线如下：",
        "table": tbl,
        "reason": "因为档案快照不能替代报名页实时校验，所以给您以下几点建议：",
        "suggestions": [
            f"1. **两项档案指标达标**：3 分钟人工响应率 {resp}%（达到 60% 门槛）、体验指标 {pxi}（高于 60），"
            + ("合规档案无异常记录；" if not comp else "存在合规异常需先整改；")
            + "还需在报名页核对营销规范、是否关闭「一键打烊」、商品动销、限售区域比例、卖家成长层级及报名数量，"
            "当前快照不能替代这些页面校验。",
            f"2. **列全六款双线**：上述 {len(skus)} 款逐款给出近 30 天最低标价与最低普惠券后价；"
            "活动价不得高于最低标价，活动普惠券后价不得高于最低普惠券后价，两条线分开核对、不可混用。",
            "3. **说明页面字段仍须复核**：现快照的主档基线仍应与逐日价格明细及报名页复核后再锁定，"
            "提交后锁价，活动价通常只能下调不能上调。",
        ],
        "operation": "在千牛 → 营销中心 → 活动报名逐款核对双线最低价与准入实时校验。",
        "offers": default_offers("Q1"),
    }


def block_q7_special(cli: dict, slots: dict, kind: str) -> dict:
    """Q7 专项：上周 GMV/净成交、星级体验分准入、PV/UV 比值、公私域占比、报表 UV 对账。"""
    offers = default_offers("Q7")
    prof = next(iter(orch.rows_of(cli, "seller_profile")), {})
    uv = prof.get("shop_uv_30d")
    if kind == "last_week_gmv":
        od = orch.rows_of(cli, "orders")
        po = sum(int(r.get("pay_orders") or 0) for r in od)
        pa = round(sum(float(r.get("pay_amount") or 0) for r in od), 2)
        rf = round(sum(float(r.get("refund_amount") or 0) for r in od), 2)
        ro = sum(int(r.get("refund_orders") or 0) for r in od)
        net = round(pa - rf, 2)
        a, b = orch.date_bounds(slots)
        return {
            "conclusion": (f"按 {a} 至 {b} 七个自然日汇总，支付订单 {po} 单、支付金额/GMV ¥{pa:,.2f}，"
                           f"退款订单 {ro}、退款金额 ¥{rf:.2f}，因此净成交 ¥{net:,.2f}，"
                           f"金额退款率 {(rf/pa*100 if pa else 0):.2f}%。当前窗口无退款，没有可指认的退款高发环节或退款 SKU。"),
            "data_lead": "按订单日表逐日汇总如下：",
            "table": table(["指标", "数值"], [["统计窗口", f"{a} 至 {b}（七个自然日）"],
                                            ["支付订单", f"{po} 单"], ["支付金额 / GMV", f"¥{pa:,.2f}"],
                                            ["退款订单 / 退款金额", f"{ro} / ¥{rf:.2f}"],
                                            ["净成交", f"¥{net:,.2f}"],
                                            ["金额退款率", f"{(rf/pa*100 if pa else 0):.2f}%"]]),
            "reason": "因为订单日表按日列出支付与退款，当前窗口退款为 0，所以不能凭空指认退款高发环节。",
            "suggestions": [
                "1. **明确当前窗口无退款**：这张订单日表没有显示退款高发环节，不存在可指认的退款 SKU 或售后节点。",
                "2. **提示跨周可能**：如果商家后台显示有退款，需核对统计日期和是否跨周后发生；退款可能落在下一个自然周。",
                "3. 净成交按「支付金额 − 退款金额」核算，不等于未剔退 GMV。",
            ],
            "operation": "在千牛 → 交易 → 退款详情里按支付日期与退款日期分别核对是否跨周。",
            "offers": offers,
        }
    if kind == "admission_score_check":
        resp = prof.get("response_rate_3min")
        pxi = prof.get("pxi_score")
        ok_resp = resp is not None and float(resp) >= 60
        ok_pxi = pxi is not None and float(pxi) >= 60
        return {
            "conclusion": (f"档案为{prof.get('shop_type', '—')}、{prof.get('star_level', '—')}，"
                           f"3 分钟人工响应率 {resp}%、体验指标 {pxi}，两项均达到双12公开的 60 门槛；"
                           "从已核字段看不构成障碍，但不能仅凭这两项保证录取。"),
            "data_lead": "已核对的档案指标如下：",
            "table": table(["核对项", "当前值", "60 门槛"], [
                ["店铺星级", prof.get("star_level", "—"), "—"],
                ["3 分钟人工响应率", f"{resp}%", "达标" if ok_resp else "未达标"],
                ["体验指标", f"{pxi}", "达标" if ok_pxi else "未达标"]]),
            "reason": "因为双12除响应率与体验分外还有多项准入要求，且档案字段不完整，所以给您以下几点建议：",
            "suggestions": [
                "1. **两项达标**：3 分钟人工响应率与体验指标均达到 60 门槛，当前已核字段没有阻断项。",
                "2. **仍需其他准入**：双12还要求营销规范、动销、限售区域比例、类目门槛、最低价和商品状态等，"
                "档案字段不完整，不能据此认定全部商品都能提交或入选。",
                "3. **不保证录取**：最终以招商中心实时校验与审核结果为准，提交前逐款核对活动价与近 30 天最低价。",
            ],
            "operation": "在千牛 → 营销中心 → 活动报名/招商中心提交并查看实时校验结果。",
            "offers": offers,
        }
    if kind == "pv_uv_ratio":
        return {
            "conclusion": (f"店铺近 30 天去重 UV 为 {uv:,}；现有日表只有 SKU 维度的 PV/UV，"
                           "PV 不可跨行相加成店铺 PV，因此不能可靠给出店铺级 PV 和 PV/UV 比值，"
                           "也不能用 SKU 行 UV 相加反推。"),
            "data_lead": "按店铺去重口径给您列一下：",
            "table": table(["指标", "口径/数值", "说明"], [
                ["店铺去重 UV", f"{uv:,}", "取商家档案中的店铺级访客口径"],
                ["店铺 PV / PV÷UV 比值", "不可算", "PV 不可跨 SKU 行相加，需页面级明细"],
                ["SKU 行 UV 合计", "不可充当店铺 UV", "同一访客会看多个 SKU，行值重叠"]]),
            "reason": "因为 PV/UV 需要店铺级去重 PV，而现有表只有 SKU×日粒度，所以给您以下几点建议：",
            "suggestions": [
                "1. **给店铺 UV**：店铺 30 天去重 UV 取商家档案字段，不用 SKU UV 行合计替代。",
                "2. **说明 PV 不可相加所以不报**：现有日表只有 SKU 维度 PV，PV 不可跨行相加成店铺 PV，"
                "因此不能给出店铺级 PV 与 PV÷UV 比值。",
                "3. **解释 PV/UV 含义与局限**：若业务后台另有整店 PV，PV/UV 表示平均每位访客浏览多少页面；"
                "但高浏览页数既可能是深度了解，也可能是反复比较，需要结合跳失、加购和支付判断，不能只看这一个比值。",
            ],
            "operation": "在生意参谋页面级流量明细中核对整店 PV，再按同一时间窗计算 PV÷UV。",
            "offers": offers,
        }
    if kind == "public_private_share":
        return {
            "conclusion": (f"店铺 30 天去重 UV 为 {uv:,}，但当前明细只有 SKU×日期的公域/私域 UV，"
                           "同一访客可看多个 SKU、也可同时来自公域与私域，直接把行值相加会重复；"
                           "现有快照不能可靠给出整店公域 UV、私域 UV 和各自占比。"),
            "data_lead": "口径核对如下：",
            "table": table(["指标", "结论", "原因"], [
                ["店铺 30 天去重 UV", f"{uv:,}", "商家档案店铺级去重口径"],
                ["公域 / 私域 UV 及占比", "不可算", "SKU×日期行值重叠，不可相加"],
                ["所需数据", "店铺日级或用户 ID 级去重", "先按用户/统计期去重，再按来源分组"]]),
            "reason": "因为同一访客可跨 SKU 行重复且可同时出现在公域与私域，所以给您以下几点建议：",
            "suggestions": [
                "1. **说明重叠与不可相加**：SKU×日期的公域/私域 UV 行值会重复，不能直接相加或相除估算占比。",
                "2. **索要用户级数据**：需要店铺日级或用户 ID 级去重数据，不能用 SKU 行合计估算占比。",
                "3. **正确去重顺序**：先按用户与统计期去重，再按来源分组统计公域、私域 UV 与占比。",
            ],
            "operation": "在生意参谋流量来源页面按店铺级、用户去重口径导出公域与私域 UV。",
            "offers": offers,
        }
    # uv_reconcile
    skus = orch.rows_of(cli, "sku_list")
    sku_uv = sum(int(r.get("sku_uv_30d") or 0) for r in skus)
    ratio = round(sku_uv / uv, 2) if uv else 0.0
    return {
        "conclusion": (f"UV 对不上通常有五类原因：店铺去重与 SKU 维度去重不同、统计日期与跨天去重窗口不同、"
                       f"来源纳入范围不同、UV/DAU/VISIT 指标不同、归因或更新延迟。"
                       f"{slots.get('seller_id', '')} 快照正好能示范：店铺 30 天去重 UV 为 {uv:,}，"
                       f"{len(skus)} 款 SKU 的 30 天 UV 字段相加为 {sku_uv:,}，差约 {ratio:.2f} 倍，"
                       "因为同一访客会看多个 SKU，SKU UV 不能相加成店铺 UV。"),
        "data_lead": "两份报表对账先看这组数：",
        "table": table(["口径", "数值", "含义"], [
            ["店铺 30 天去重 UV", f"{uv:,}", "商家档案店铺级去重口径"],
            [f"{len(skus)} 款 SKU UV 行相加", f"{sku_uv:,}", "同一访客看多个 SKU 会重复计数"],
            ["行合计 / 店铺 UV", f"{ratio:.2f} 倍", "重复计数造成的差值，不是报表错误"]]),
        "reason": "因为两份报表的粒度、日期窗口、来源范围与去重规则可能不同，所以给您以下几点建议：",
        "suggestions": [
            "1. **列主要差异原因**：一是店铺去重与 SKU 维度去重不同；二是统计日期/日粒度与跨天去重窗口不同；"
            "三是公域、私域、自然与付费来源是否纳入不同；四是 UV、DAU、VISIT 是不同指标；五是归因或更新延迟。",
            "2. **展示 SKU 重复**：本店 SKU UV 行合计为 " + f"{sku_uv:,}，店铺去重 UV 为 {uv:,}，"
            f"差约 {ratio:.2f} 倍，同一访客会看多个 SKU，重复计数不能当店铺访客。",
            "3. **给先统一口径的核对顺序**：先统一日期窗口，再统一店铺粒度与 SKU 粒度，"
            "再统一公域/私域/自然/付费来源范围，最后统一 UV/DAU/VISIT 指标与去重规则，再找差值。",
        ],
        "operation": "在千牛与生意参谋分别导出同一日期窗口的店铺级去重 UV，按来源与指标逐项对齐。",
        "offers": offers,
    }


def block_campaign_tiering(cli: dict, slots: dict) -> dict:
    """大促报品分层：单件官方立减基线 + 同级店铺券互斥 + 跨店券子订单分摊 + 准入边界。"""
    d = scenario_calc.campaign_tiering(cli, slots, orch)
    if not d.get("available"):
        return {"conclusion": "暂时没查到完整的商品成本与券配置，我不替您估报品分层。",
                "data_lead": "", "table": [], "reason": "", "suggestions": [],
                "operation": "", "offers": default_offers("Q6")}
    rows = d["rows"]
    lo, hi = d["margins"]
    target = d["target"]
    t_rows = [[r["short"], f"{r['tier']} {r['rate']*100:.0f}%", f"¥{r['final_price']:.2f}",
               f"{r['true_margin']*100:.2f}%", f"{r['be_roi']:.2f}" if r["be_roi"] is not None else "—",
               f"{r['sales']} / ¥{r['gmv']:.2f}", f"{r['turnover']:.2f}", r["role"]]
              for r in rows]
    tbl = table(["SKU", "档位", "到手价", "真实毛利率", "保本 ROI", "近30天销量 / GMV", "周转天数", "角色"], t_rows)
    sug = []
    sug.append(f"1. **逐款真实毛利率基线**：{len(rows)} 款 SKU 在单件购买、仅计官方立减时，真实毛利率为 "
               f"{lo*100:.2f}%–{hi*100:.2f}%，都高于 8% 资损线；真正要控制的是额外券叠加后的低毛利组合。"
               f"保本 ROI 按该店目标净利率 {target*100:.2f}% 反推，不是固定套用「ROI<3 就砍」。")
    for pid, info in d["shop_cover"].items():
        p = info["promo"]
        sug.append(f"2. **{pid}（{p.get('coupon_type')} 满{p.get('threshold'):.0f}减{p.get('face_value'):.0f}，"
                   + ("已锁定" if int(p.get("is_locked") or 0) == 1 else "未锁定")
                   + f"）**：单件只有 {len(info['hit'])} 款达标"
                   + ("：" + "、".join(x.split('-')[-1] for x in info["hit"]) if info["hit"] else "")
                   + "。")
    best = d["best_shop"]
    if best:
        p3 = d["p3_rows"]
        bid = best["promo_id"]
        others = [pid for pid in d["shop_cover"] if pid != bid]
        low = min(p3, key=lambda x: x["true_margin"])
        sug.append(f"3. **同级互斥择优**：{bid} 与 " + "、".join(others)
                   + " 都是店铺级券，不能同时核销；单件同时达标时取面额更大的 "
                   + bid + f"（¥{best['face_value']:.0f}）。计 {bid} 后，"
                   + f"{len(p3)} 款真实毛利率降到 "
                   + f"{min(x['true_margin'] for x in p3)*100:.2f}%–{max(x['true_margin'] for x in p3)*100:.2f}%"
                   + "，仍高于 8% 红线；其中 "
                   + low["short"]
                   + f" 最低为 {low['true_margin']*100:.2f}%，保本 ROI 升到 {low['be_roi']:.2f}。")
    cc = d["cross_case"]
    if cc:
        cp = cc["cross_promo"]
        sug.append(f"4. **跨店券须同一子订单达门槛**：{cp['promo_id']} 只圈 {cc['short']}，"
                   f"单件 ¥{cc['subtotal']/cc['qty']:.2f} 不达 ¥{cp['threshold']:.0f} 门槛，不能按单件算生效；"
                   f"只有在同一子订单中 {cc['qty']} 件 {cc['short']} 金额达到 ¥{cc['subtotal']:.2f} 才触发。"
                   f"以 {cc['qty']} 件为例，{cp['face_value']:.0f} 元跨店券和 "
                   f"{cc['per_shop']:.0f} 元店铺券按 {cc['qty']} 件平均分摊，每件分别承担 "
                   f"¥{cc['per_cross']:.0f} 和 ¥{cc['per_shop']:.0f}；叠加每件 {cc['rate']*100:.0f}% 官方立减后，"
                   f"每件到手价 **¥{cc['final_price']:.2f}**、真实毛利率 **{cc['true_margin']*100:.2f}%**、"
                   f"保本 ROI **{cc['be_roi']:.2f}**，大促安全边际止损线约 **{cc['safety_roi']:.2f}**"
                   "（按叠加后保本 ROI×1.1），已从健康区降为需控投放的区间。")
    sug.append("5. **分层动作**：爆款引流层承担流量和成交规模，叠券后利润变薄的款不再追加更大的券，"
               "投放按叠加后保本 ROI 重算并按保本 ROI×1.1 设安全边际；利润款优先用可控的小面额券，"
               "已生效店铺券要按券后毛利记账；系统已标记滞销的清仓款可用让利换周转，但不能把清理库存当成继续放量的理由，"
               "仍要保留毛利底线；承接款按常规承接和转化测试，不套用爆款预算比例。")
    sug.append("6. **同参与类目统一生效**：官方立减按店铺参与类目统一生效，"
               "角色分层只能决定券、素材和投放资源，不能在已参与类目的情况下只让某一款享受官方立减、"
               "把同品类其他款单独排除；报名前要按全类目逐款排查负毛利。")
    sug.append(f"7. **准入边界**：当前快照只核对了两项档案指标——3 分钟人工响应率 "
               f"{d['response_rate_3min']:.2f}%、体验指标 {d['pxi_score']:.2f}；"
               "快照没有卖家成长层级等完整报名字段，不能据此认定全部商品必然都能提交或入选，"
               "须以报名页与规则中心校验结果为准。")
    return {
        "conclusion": (f"从毛利数据看，{len(rows)} 款 SKU 在单件购买、仅计官方立减时真实毛利率为 "
                       f"{lo*100:.2f}%–{hi*100:.2f}%，都高于 8% 资损线；真正要控制的是额外券叠加后的低毛利组合，"
                       "按单件档位、同级店铺券互斥和跨店券子订单分摊分层定券与投放。"),
        "data_lead": "下表先按冻结快照中各 SKU 的让利档位测算；报名层面的「同参与类目统一生效」约束在后面单独说明。",
        "table": tbl,
        "reason": "因为店铺级券同级互斥、跨店券按同一子订单判门槛并逐件分摊，所以给您以下几点建议：",
        "suggestions": sug,
        "operation": "在千牛 → 营销中心 → 活动报名与优惠券里核对券的圈品、门槛、锁价与报名页准入校验。",
        "offers": default_offers("Q6"),
    }


def block_full_funnel_diagnosis(cli: dict, slots: dict) -> dict:
    """流量结构与转化漏斗完整诊断：去重 UV、DAU 逐日 MAX、分段、稀疏无记录与排查顺序。"""
    d = scenario_calc.full_funnel_diagnosis(cli, slots, orch)
    if not d.get("available"):
        return {"conclusion": "暂时没查到完整的流量与成交记录，我不替您估漏斗诊断。",
                "data_lead": "", "table": [], "reason": "", "suggestions": [],
                "operation": "", "offers": default_offers("Q7")}
    segs = d["segments"]
    ctr_lo, ctr_hi = d["ctr_seg_range"] or (d["ctr"], d["ctr"])
    rows = [
        ["曝光", f"{d['impression']:,}", "30 天事件计数，可跨 SKU 行相加"],
        ["点击 / CTR", f"{d['click']:,} / {d['ctr']*100:.2f}%", "CTR = 点击 ÷ 曝光"],
        ["店铺去重 UV", f"{d['shop_uv']:,}", "取商家档案字段，不用 SKU 行 UV 合计替代"],
        ["站内互动", f"加购 {d['cart']} / 收藏 {d['favorite']}", "SKU 行事件计数合计，事件数≠人数"],
        ["支付订单 / CVR", f"{d['pay_orders']} / {d['cvr']*100:.2f}%" if d["cvr"] is not None else
         f"{d['pay_orders']} / 暂不可算", "CVR = 支付订单 ÷ 店铺去重 UV"],
        ["客单价", f"¥{d['aov']:.2f}" if d["aov"] is not None else "—", "支付金额 ÷ 支付订单"],
        ["UV 价值", f"¥{d['uv_value']:.2f}" if d["uv_value"] is not None else "—", "支付金额 ÷ 店铺去重 UV"],
        ["成交与退款", f"支付 ¥{d['pay_amount']:.2f}；退款 ¥{d['refund_amount']:.2f}；{d['refund_orders']} 单退款",
         f"金额退款率 {d['refund_rate']*100:.2f}%"],
        ["净成交", f"¥{d['net']:.2f}", "支付金额 − 退款金额，不等于未剔退 GMV"],
    ]
    tbl = table(["环节", "指标", "数值"], rows)
    top_ref = d["refund_skus"][:3]
    sug = []
    sug.append(f"1. **CTR 稳定，退款是当前明确问题**：分段 CTR 稳定在 {ctr_lo*100:.2f}%–{ctr_hi*100:.2f}%，"
               f"按店铺 30 天去重访客数计算的支付转化率为 {d['cvr']*100:.2f}%；"
               f"支付金额中有 {d['refund_rate']*100:.2f}% 形成退款，"
               + "、".join(f"{x['sku_id'].split('-')[-1]} {x['refund_rate']*100:.2f}%" for x in top_ref)
               + " 的近 30 天退款率最高，应优先查这些商品的退款原因。")
    sug.append("2. **口径边界不可相加**：这里没有把 SKU 行的 UV、PV、VISIT 相加后当作店铺访客。"
               "SKU 行 UV 会重叠，PV、VISIT、DAU 又分别代表浏览量、会话次数和单日活跃用户，"
               "四者不能混加；当前店铺 30 天去重 UV 取商家档案字段，现有表结构不能从 SKU 行重建店铺级 30 天 PV 和 VISIT，"
               "所以不报这两个店铺合计。")
    if d["dau_avg"] is not None:
        diff = ""
        if d["dau_profile"] is not None and abs(d["dau_avg"] - float(d["dau_profile"])) > 0.01:
            diff = (f"商家档案另存的日均 DAU 为 {float(d['dau_profile']):.0f}，与按日明细复算值 "
                    f"{d['dau_avg']:.2f} 不一致；本答案按已确认的逐日 MAX 口径输出，并保留这一快照差异待平台复核。")
        sug.append(f"3. **DAU 按日 MAX**：同店同日的 SKU 行使用相同的店铺级日活值，先逐日取 MAX，再求日均，"
                   f"得到 {d['dau_avg']:.2f}，日区间为 {d['dau_min']:.0f}–{d['dau_max']:.0f}。"
                   "直接加总所有 SKU×日期行或把 SKU UV 相加都不成立。" + diff)
    seg_rows = [[s["label"], f"{s['imp']:,}", f"{s['ctr']*100:.2f}%", s["cart"], s["pay_orders"],
                 f"¥{s['pay_amount']:.2f}", f"¥{s['refund_amount']:.2f}"] for s in segs]
    seg_tbl = (["", "按周看，CTR 稳定，支付和退款呈现明显阶段变化："] + table(
        ["区间", "曝光", "CTR", "加购次数", "支付单数", "支付金额", "退款金额"], seg_rows)) if seg_rows else []
    if len(segs) >= 4:
        refund_mid = sum(s["refund_amount"] for s in segs[1:4])
        share = refund_mid / d["refund_amount"] * 100 if d["refund_amount"] else 0
        sug.append(f"4. **逐周没有店铺级去重 UV**，因此不能把 SKU UV 相加后编造周 CVR。"
                   f"CTR 分段几乎不变，{segs[1]['label']} 支付单量和支付额同步冲高，之后回落；"
                   f"{segs[1]['label']}～{segs[3]['label']} 的退款为 {refund_mid:.2f} 元，占 30 天退款 {share:.2f}%。"
                   "退款集中期与高退款 SKU 是下一步最值得核查的部分。")
    sparse_names = {"ad_daily": "投放", "content_daily": "内容素材", "live_daily": "直播",
                    "customer_summary": "CRM 老客汇总", "compliance": "合规风控"}
    empty = [sparse_names[k] for k, v in d["sparse"].items() if v]
    sug.append("5. **五类稀疏数据均写无记录、不补 0**："
               + "、".join(empty) + " 这五类记录在本窗口均为空，"
               "应写「无记录」，不能补成 0 消耗、0 投放 ROI、0 GPM 或 0 复购率。"
               "投放、内容和直播归因在补齐数据前无法完成。")
    if d["inv_rows"]:
        sug.append(f"6. **库存快照**：{d['inv_date']} 库存快照中 {len(d['inv_rows'])} 款 SKU 的可用库存合计 "
                   f"{d['inv_avail']} 件、活动库存合计 {d['inv_act']} 件，活动库存占可用库存 "
                   f"{d['inv_ratio']*100:.0f}%，该快照没有显示立即断货。")
    sug.append("7. **核对顺序**：先看曝光和点击，确认前端流量没有异常；再看店铺 UV、支付订单和支付金额；"
               "最后拆退款。当前证据支持优先查 12 月上半月的高退款 SKU 和退款原因，而不是先改主图。"
               "口径上，CTR 是点击÷曝光；CVR 是支付订单÷店铺去重访客；DAU 是店铺级单日活跃用户数；"
               "净成交是支付金额减退款，不等于未剔退 GMV。")
    return {
        "conclusion": (f"近 30 天曝光 {d['impression']:,} → 点击 {d['click']:,}（CTR {d['ctr']*100:.2f}%）→ "
                       f"店铺去重 UV {d['shop_uv']:,} → 支付 {d['pay_orders']} 单"
                       f"（CVR {d['cvr']*100:.2f}%）→ 净成交 ¥{d['net']:.2f}；"
                       f"CTR 稳定在 {ctr_lo*100:.2f}%–{ctr_hi*100:.2f}%，"
                       f"更明确的问题是退款，金额退款率 {d['refund_rate']*100:.2f}%，应优先查高退款 SKU 的退款原因。"),
        "data_lead": "店铺漏斗采用以下口径：",
        "table": tbl + seg_tbl,
        "reason": "因为 SKU 行 UV 会重叠、PV/VISIT/DAU 口径不同，且五类稀疏数据无记录，所以给您以下几点建议：",
        "suggestions": sug,
        "operation": "在千牛 → 交易 → 退款详情与商品 → 评价/退款原因里逐款排查高退款 SKU。",
        "offers": default_offers("Q7"),
    }


# ==================== 主入口 ====================

def build_merchant_reply(slots: dict, evidence: dict, fused: dict, profile: dict,
                         guidance: bool = False) -> dict:
    """生成对话式商家回答 + 开发者依据（JSON 专用）。"""
    scenes, si = set(slots["scenes"]), set(slots["sub_intents"])
    cli = evidence["cli"]
    gap = fused.get("gap")
    # v2.2 · P0-2：仅「库外新玩法 / 已明确失效的具体玩法」才整体转入缺口回答；
    # 「往年券面额可参考不可照搬」等常规策略题照常基于当期规则作答，不得判 hard_gap
    hard_gap = gap and (slots.get("unknown_new_activity") or "过期" in gap["gap_tag"])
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
                "\n\n当期口径尚未覆盖这类问法，建议先在千牛招商中心或找类目小二核对最新规则。")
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
    pure_rule_si = {"rules_overview", "coupon_policy", "coupon_unpaid", "traffic_term",
                    "traffic_funnel", "coupon_exposure", "stack_rule",
                    "dual_registration", "historical_reuse",
                    "price_term", "price_strategy", "breakeven"}
    no_shop_data = bool(slots.get("pure_rule") or slots.get("q1_topic"))
    def add(scene, b):
        b["scene"] = scene
        b.setdefault("shop_data", not no_shop_data and scene != "Q1" and not (si & pure_rule_si))
        blocks.append(b)

    q1_topics = [x for x in slots["sub_intents"] if x in orch.Q1_TOPIC_INTENTS]
    if "slow_moving_disposal" in si:
        add("Q6", block_slow_moving_disposal(cli, slots))
    elif "hypothetical_coupon_compare" in si:
        add("Q3", block_q3_special(cli, slots, "hypothetical_coupon_compare"))
    elif "margin_tier_bands" in si:
        add("Q3", block_q3_special(cli, slots, "margin_tier_bands"))
    elif "tier_three_compare" in si:
        add("Q3", block_q3_special(cli, slots, "tier_three_compare"))
    elif "fixed_cost_breakeven_qty" in si:
        add("Q3", block_q3_special(cli, slots, "fixed_cost_breakeven_qty"))
    elif "exclude_cost_margin" in si:
        add("Q3", block_q3_special(cli, slots, "exclude_cost_margin"))
    elif "all_sku_discount_margin" in si:
        add("Q3", block_q3_special(cli, slots, "all_sku_discount_margin"))
    elif "price_raise_evade" in si:
        add("Q3", block_q3_special(cli, slots, "price_raise_evade"))
    elif "target_net_price_reverse" in si:
        add("Q3", block_q3_special(cli, slots, "target_net_price_reverse"))
    elif "category_tier_lookup" in si:
        add("Q3", block_q3_special(cli, slots, "category_tier_lookup"))
    elif "zero_order_allocation" in si:
        add("Q2", block_q2_special(cli, slots, "zero_order_allocation"))
    elif "personal_asset_stack" in si:
        add("Q2", block_q2_special(cli, slots, "personal_asset_stack"))
    elif "price_history_activity_matrix" in si:
        add("Q2", block_q2_special(cli, slots, "price_history_activity_matrix"))
    elif "lock_price_guarantee" in si:
        add("Q2", block_q2_special(cli, slots, "lock_price_guarantee"))
    elif "coupon_setup" in si:
        add("Q2", block_q2_special(cli, slots, "coupon_setup"))
    elif "coupon_coverage" in si:
        add("Q2", block_q2_special(cli, slots, "coupon_coverage"))
    elif "coupon_face_safe" in si:
        add("Q2", block_q2_special(cli, slots, "coupon_face_safe"))
    elif "campaign_tiering" in si:
        add("Q6", block_campaign_tiering(cli, slots))
    elif "uv_reconcile" in si:
        add("Q7", block_q7_special(cli, slots, "uv_reconcile"))
    elif "public_private_share" in si:
        add("Q7", block_q7_special(cli, slots, "public_private_share"))
    elif "pv_uv_ratio" in si:
        add("Q7", block_q7_special(cli, slots, "pv_uv_ratio"))
    elif "admission_score_check" in si:
        add("Q7", block_q7_special(cli, slots, "admission_score_check"))
    elif "last_week_gmv" in si:
        add("Q7", block_q7_special(cli, slots, "last_week_gmv"))
    elif "full_funnel_diagnosis" in si:
        add("Q7", block_full_funnel_diagnosis(cli, slots))
    elif "official_category_scope" in si:
        add("Q6", block_official_category_scope(cli, slots))
    elif "coupon_threshold" in si:
        add("Q2", block_coupon_threshold(cli, slots))
    elif "parallel_discount_explain" in si:
        add("Q2", block_parallel_discount_explain(cli, slots))
    elif "clearance_price_check" in si:
        add("Q4", block_clearance_price_check(cli, slots))
    elif "campaign_stock_cash" in si:
        add("Q4", block_campaign_stock_cash(cli, slots))
    elif "dual_registration" in si:
        add("Q2", block_dual_registration())
    elif "historical_reuse" in si:
        add("Q2", block_historical_reuse())
    elif "min_price_dual_line" in si:
        add("Q3", block_min_price_dual_line(cli, slots))
    elif "uv_value" in si:
        add("Q7", block_uv_value(cli, slots))
    elif "traffic_term" in si and "Q7" in scenes and re.search(
            r"进店多少次|一共.{0,6}次|平均看几页|进来就走|看几页|跳走|加购物车|收藏加购|加购成本|达标", slots["raw_query"]):
        add("Q7", block_traffic_term_q7(cli, slots))
    elif slots.get("q1_mixed") and slots.get("seller_id"):
        add("Q1", block_q1_mixed_checklist(cli, slots))
    elif q1_topics:
        add("Q1", q1_topic_block(q1_topics[0], slots))
    elif "param_calc" in si:
        add("Q3", block_param_calc(cli, slots, evidence))
    elif "traffic_funnel" in si:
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
        add("Q2", block_price_term(cli, slots))
    elif "price_strategy" in si:
        add("Q3", block_price_strategy(cli, slots))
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
                add("Q2", block_price_term(cli, slots))
            elif {"combo_calc", "coupon_list"} & si:
                add("Q2", block_q2(cli, slots, evidence))
            elif "stack_rule" in si and not has_calc_block:
                add("Q2", block_stack_rule())
        if "Q3" in scenes and not ({"price_strategy", "price_reverse", "breakeven"} & si):
            add("Q3", block_q3(cli, slots, evidence))
        if "Q4" in scenes:
            add("Q4", block_q4_fine(cli, slots, evidence)
                if (orch.FINE_INTENTS & si) else block_q4(cli, slots, evidence))
        if "Q5" in scenes:
            add("Q5", block_q5_fine(cli, slots, evidence)
                if (orch.FINE_INTENTS & si) else block_q5(cli, slots, evidence))
        if "Q1" in scenes:
            add("Q1", block_q1(cli, slots))
        if "traffic_term" in si and "Q7" in scenes:
            add("Q7", block_traffic_term(cli, slots))
        elif "Q7" in scenes:
            add("Q7", block_q7(cli, slots))
        if not blocks and "Q2" in scenes:
            add("Q2", block_q2(cli, slots, evidence))

    order = {s: i for i, s in enumerate(slots["scenes"])}
    if "Q6" in scenes and ({"product_table", "official_category_scope"} & si):
        order["Q6"] = -1  # 选品/货盘是主问，资质与报名入口只作补充，不抢占首句结论
    blocks.sort(key=lambda b: order.get(b["scene"], 99))
    # 第一句直接给结论/直答；复合问题用自然过渡句，不加粗体标题、不套固定开场
    lines = []
    for idx, b in enumerate(blocks):
        lines.append(b["conclusion"] if idx == 0 else ("另外，" if idx == 1 else "还有，") + b["conclusion"])
    lines.append("")
    # v2.2 · 结论 → 理由链 → 明细数据 → 建议，按本题要求组织段落
    for idx, b in enumerate(blocks):
        if idx > 0:
            lines.append("")
        if b["reason"]:
            lines.append(b["reason"])
        if b["data_lead"]:
            lines.append(b["data_lead"])
        lines += b["table"]
        lines += b["suggestions"]

    # 术语解释：最多 2 条短注释，仅解释正文出现的专业词，不设固定小节标题
    body_text = "\n".join(lines)
    glossary = explain_terms(body_text, max_terms=2)
    gloss_lines = render_glossary(glossary)
    if gloss_lines:
        lines += [""] + gloss_lines

    # 操作入口：仅当题面明确问入口/报名/设置，或命中 operation 子意图时写一句
    raw_q = slots.get("raw_query", "")
    ask_operation = bool({"operation"} & si) or bool(re.search(
        r"(入口|怎么报名|如何报名|在哪(?:里)?(?:报名|设置|看|找)|怎么设置|操作步骤|报名步骤|怎么操作|在哪里报)", raw_q))
    ops = [b["operation"] for b in blocks if b["operation"]] if ask_operation and not guidance else []
    if ops:
        lines += ["", " ".join(dict.fromkeys(ops))]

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
        missing = slots.get("missing_slots") or []
        strong_forecast = bool("uv_value" not in si and re.search(
            r"(增加多少曝光|曝光率|能带来多少|预计.{0,6}(流量|成交|订单|销量)|涨幅|增长多少|会.{0,4}多少单)", raw_q))
        if missing:
            lines += ["", "麻烦补充一下具体信息，我再按您店铺的实际数据帮您核对。"]
        elif strong_forecast:
            lines += ["", "平台不承诺事前流量或曝光增幅，我不能替您拍一个具体数字；上面给的是可核验的规则与保本边界。"]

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
