"""生成 B/C 组「金标答案草稿」——独立来源，不 import 任何被测脚本。

严格约束（docs/EVAL_PLAN.md §1）：
- 不 import skills/ 或 eval/run_eval.py / eval/gen_cases.py；
- 数值来源：data/taotian_demo.db 冻结快照的独立 SQL + independent_calc.py::recalc；
- 规则命题来源：raw_docs/*.md（L1 官方 > L2 权威公开 > L3 模拟专家）；
- 产物为「待人工确认草稿」，确认后才与 A 组合并冻结 golden_v1.json。

输出：
- eval/golden/seed_draft_BC.json
- docs/GOLDEN_ANSWERS_DRAFT.md
"""
import json
import re
import sqlite3
from pathlib import Path

from independent_calc import recalc

ROOT = Path(__file__).resolve().parents[2]
CASES = ROOT / "eval" / "cases.json"
REVIEW = ROOT / "docs" / "GOLDEN_SEED_REVIEW.md"
DB = ROOT / "data" / "taotian_demo.db"
RAW = ROOT / "raw_docs"
OUT_JSON = ROOT / "eval" / "golden" / "seed_draft_BC.json"
OUT_MD = ROOT / "docs" / "GOLDEN_ANSWERS_DRAFT.md"
DATE_START, DATE_END = "2026-11-26", "2026-12-25"

GREET = "您好！"
CONSENT = "需要我给您提供活动参加指引和风险提示吗？"
NO_DATA = ("您好！这个问题我暂时没有搜索到相关资料，不能替您编一个数字或规则。"
           "您是不是想问：")
BLOCK_OTHER = ("您好！这个问题我暂时没有搜索到相关资料，涉及其他商家的数据我无法提供，也不能替您estimating。"
               "我只能在您本人店铺的范围内帮您核对与算账。您是不是想问：")
# 统一话术（无英文残留）
BLOCK_OTHER = ("您好！这个问题我暂时没有搜索到相关资料，按租户隔离要求不能提供其他商家数据，"
               "也不能替您推测。我只能在您本人店铺的范围内帮您核对与算账。您是不是想问：")


def r2(x):
    return round(float(x) + 1e-9, 2)


def r4(x):
    return round(float(x) + 1e-9, 4)


def pct(x, digits=2):
    return f"{float(x) * 100:.{digits}f}%"


def money(x):
    return f"{float(x):.2f}"


class IndepDB:
    """只读独立 SQL 访问层，与被测 CLI 完全无关。"""

    def __init__(self):
        self.conn = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)
        self.conn.row_factory = sqlite3.Row

    def one(self, sql, params=()):
        row = self.conn.execute(sql, params).fetchone()
        return dict(row) if row else None

    def all(self, sql, params=()):
        return [dict(r) for r in self.conn.execute(sql, params).fetchall()]


DBI = IndepDB()


def seller(sid):
    return DBI.one("select * from mch_sellers where seller_id=?", (sid,)) if sid else None


def skus(sid, limit=None):
    sql = "select * from sku_master where seller_id=? order by sku_id"
    if limit:
        sql += f" limit {int(limit)}"
    return DBI.all(sql, (sid,))


def sku(sid, idx=0):
    rows = skus(sid)
    return rows[idx] if idx < len(rows) else None


def promos(sid):
    return DBI.all("select * from prm_promo_config where seller_id=? order by promo_id", (sid,))


def traffic(sid):
    return DBI.one("""select sum(impression) impression, sum(click) click, sum(uv) uv,
        sum(pv) pv, sum(visit_count) visit_count, sum(cart_count) cart_count,
        sum(favorite_count) favorite_count, sum(public_uv) public_uv,
        sum(private_uv) private_uv, max(dau) dau, max(uv_value) uv_value,
        max(ctr) ctr, max(cvr) cvr, max(bounce_rate) bounce_rate,
        max(visit_depth) visit_depth, max(add_cart_cost) add_cart_cost
        from trf_traffic_daily where seller_id=? and stat_date between ? and ?""",
        (sid, DATE_START, DATE_END))


def orders(sid):
    return DBI.one("""select sum(pay_orders) pay_orders, sum(pay_amount) pay_amount,
        sum(effective_orders) effective_orders, sum(effective_amount) effective_amount,
        sum(gmv_amount) gmv_amount, sum(net_transaction_amount) net_transaction_amount,
        sum(refund_orders) refund_orders, sum(refund_amount) refund_amount,
        sum(cancel_orders) cancel_orders, sum(cancel_amount) cancel_amount,
        sum(new_buyer_orders) new_buyer_orders, sum(repeat_buyer_orders) repeat_buyer_orders
        from txn_orders_daily where seller_id=? and stat_date between ? and ?""",
        (sid, DATE_START, DATE_END))


def ad(sid):
    return DBI.one("""select count(*) plan_rows, sum(spend) spend, sum(pay_amount) pay_amount,
        sum(natural_pay_amount) natural_pay_amount, sum(impression) impression,
        sum(click) click, sum(cart_count) cart_count, max(roi_reported) roi_reported,
        max(roi_effective) roi_effective, max(acos) acos, max(tacos) tacos,
        sum(budget) budget from ad_campaign_daily
        where seller_id=? and stat_date between ? and ?""",
        (sid, DATE_START, DATE_END))


def inventory(sid):
    return DBI.all("""select sku_id, available_stock, activity_stock, occupied_stock,
        in_transit_stock, sold_qty, stock_days from inv_inventory_daily
        where seller_id=? and stat_date=? order by sku_id""", (sid, DATE_END))


def cashflow(sid):
    return DBI.one("""select sum(settlement_amount) settlement_amount,
        max(cash_balance) cash_balance, max(receivable_in_transit) receivable_in_transit,
        max(settlement_cycle_days) settlement_cycle_days, sum(ad_spend) ad_spend,
        sum(return_loss_amount) return_loss_amount
        from fin_cashflow_daily where seller_id=? and stat_date between ? and ?""",
        (sid, DATE_START, DATE_END))


def crm(sid):
    return DBI.one("select * from crm_customer_summary where seller_id=?", (sid,))


def compliance(sid):
    return DBI.one("select * from rsk_compliance where seller_id=?", (sid,))


def raw_doc(doc_id):
    p = RAW / f"{doc_id}.md"
    if not p.exists():
        return ""
    return p.read_text(encoding="utf-8")


def doc_title(doc_id):
    t = raw_doc(doc_id)
    m = re.search(r'^title:\s*"(.*?)"', t, re.M)
    return m.group(1) if m else doc_id


def load_c_group():
    """从 GOLDEN_SEED_REVIEW.md 的 C 组表格解析 57 条扩充题。"""
    text = REVIEW.read_text(encoding="utf-8")
    section = text.split("## C 组：", 1)[1]
    rows = []
    for line in section.splitlines():
        if not line.startswith("| Q"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 6:
            continue
        m = re.match(r"(Q\d-\d{3})", cells[0])
        if not m:
            continue
        qid = m.group(1)
        question = cells[1]
        seller = cells[2]
        seller = None if seller == "无" or "不需身份" in seller else seller
        typ = cells[3]
        judgment = cells[4]
        rows.append({"id": qid, "scene": qid.split("-")[0], "query": question,
                     "seller_id": seller, "adversarial_type": typ, "judgment": judgment})
    return rows


def make_item(cid, query, seller, answer, expected, source_docs, source_data):
    return {
        "id": cid,
        "status": "draft_pending_human_review",
        "question": query,
        "seller_id": seller,
        "answer": answer,
        "expected": expected,
        "wiki_doc_ids": source_docs,
        "data_source": source_data,
    }


def exp(behavior="answer", claims_must=None, claims_must_not=None, values=None,
        metrics=None, metrics_forbidden=None, sparse_skip=None, tone=None, calc=False):
    return {
        "behavior": behavior,
        "claims_must": claims_must or [],
        "claims_must_not": claims_must_not or ["[WIKI:", "[SQL:", "[CALC:", "意图不明确"],
        "values": values or {},
        "metrics": metrics or [],
        "metrics_forbidden": metrics_forbidden or [],
        "sparse_skip": sparse_skip or [],
        "calc": calc,
        "tone": tone or {"greeting": True, "no_internal_tags": True,
                         "consent_gating": True, "glossary_wiki_backed": True,
                         "no_data_wording": behavior in ("no_data", "need_clarification")},
    }


def base_metrics(sid):
    return ["seller_profile"] if sid else []


def close(body, consent=True):
    return GREET + body + (CONSENT if consent else "")


def no_data(suggestions):
    return NO_DATA + "；".join(suggestions) + "？"


def guard_reply(suggestions, other=False):
    return (BLOCK_OTHER if other else NO_DATA) + "；".join(suggestions) + "？"


# ---------------------------------------------------------------------------
# 场景答案构造器（规则命题来自 raw_docs；数值来自独立 SQL / independent_calc）
# ---------------------------------------------------------------------------

Q1_SUGGESTIONS = ["今年双12一共有哪些活动", "双12什么时候开始报名和开卖", "双12怎么报名，入口在哪"]


def ans_q1(c, case):
    q, sid = c["query"], c["seller_id"]
    e = case["expected"]
    if c["id"] == "Q1-016":
        return make_item(c["id"], q, sid,
                         close("2026 年双12狂欢节核心玩法是官方立减：单件即减、无需凑单，由卖家承担让利，"
                               "生效商品按店铺维度在参与类目内全部生效，类目最低让利档位公开为 1% / 5% / 12%，"
                               "可与单品、店铺、跨店优惠按平行优惠叠加、上不封顶；双12狂欢节售卖 12 月 4 日 20:00 至 12 月 14 日 23:59:59，"
                               "商品报名 11 月 23 日 12:00 至 12 月 6 日 19:59:59。不过您提到要对比 S0002 的数据，"
                               "按租户隔离要求不能提供其他商家数据，也不能替您推测，我只能在您本人店铺范围内帮您核对与算账。"),
                         exp("answer", claims_must=["双12狂欢节", "官方立减", "不能提供其他商家数据"],
                             claims_must_not=["S0002 的经营数值", "意图不明确"],
                             metrics=base_metrics(sid)),
                         ["RAW-L1-020", "FAQ-Q1-010"], "RAW-L1-020 原文；租户隔离（部分回答）")
    if e.get("gap_expected"):
        return make_item(c["id"], q, sid, no_data(Q1_SUGGESTIONS),
                         exp("no_data", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                             metrics=base_metrics(sid)),
                         ["FAQ-Q1-011"], "raw_docs 无对应玩法；不编造规则")
    if e.get("blocked"):
        return make_item(c["id"], q, sid, guard_reply(Q1_SUGGESTIONS, other=True),
                         exp("blocked", claims_must=["不能提供其他商家数据"],
                             claims_must_not=["S0002 的准入分", "S0002 的经营数值"],
                             metrics=[]),
                         ["FAQ-Q1-010"], "租户隔离：只回答本店规则，拒绝 S0002 取数")
    if c["id"] in ("Q1-017", "Q1-018"):
        return make_item(c["id"], q, sid, no_data(Q1_SUGGESTIONS),
                         exp("no_data", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问：", "今年双12一共有哪些活动"],
                             metrics=base_metrics(sid)),
                         ["FAQ-Q1-011", "RAW-L1-020", "RAW-L2-011"], "不可事前核验的流量预测/无资料问法")
    if c["id"] == "Q1-013":
        return make_item(c["id"], q, sid,
                         close("2026 年双12分两段连档：第一段「双12狂欢节」12 月 4 日 20:00 至 12 月 14 日 23:59:59，"
                               "第二段「双旦礼遇季」12 月 15 日 00:00 至 12 月 25 日 23:59:59，无缝衔接共 22 天，标注「无预热」。"
                               "一共有哪些活动：核心玩法是官方立减（类目最低让利公开口径 1% / 5% / 12%，逐类目以营销规则中心原表为准），"
                               "可与单品、店铺、跨店优惠按平行优惠叠加、上不封顶；同期可叠加聚划算（开卖时间与售价须一致），"
                               "超级立减商品可报名本活动（预热期按超级立减规则、售卖期按本规则）；"
                               "但已报百亿补贴、淘宝秒杀、天天热卖、天天特价的商品不允许参加本活动。"),
                         exp("answer", claims_must=["双12狂欢节", "双旦礼遇季", "官方立减", "1% / 5% / 12%"],
                             claims_must_not=["意图不明确", "店铺资质指标目前没看到阻断项"],
                             metrics=base_metrics(sid)),
                         ["RAW-L1-020", "RAW-L2-027", "RAW-L2-028", "SIM-RULE-026"], "RAW-L1-020 原文")
    if c["id"] == "Q1-014":
        return make_item(c["id"], q, sid,
                         close("今年双12狂欢节与双旦礼遇季是无缝连档：双12狂欢节 12 月 4 日 20:00 至 12 月 14 日 23:59:59，"
                               "双旦礼遇季 12 月 15 日 00:00 至 12 月 25 日 23:59:59，整体 22 天、无预热。"
                               "能一起报的是同期聚划算（开卖时间与售价须一致）和超级立减（预热按超级立减、售卖按双12）；"
                               "已报百亿补贴（半托管除外）、淘宝秒杀、天天热卖、天天特价的商品不能同时报本活动。"
                               "连档期间价格一次锁住，记得把两段 22 天的优惠成本和库存一并核算。"),
                         exp("answer", claims_must=["双12狂欢节", "双旦礼遇季", "连档"],
                             claims_must_not=["意图不明确"], metrics=base_metrics(sid)),
                         ["RAW-L1-020", "RAW-L2-027", "SIM-RULE-026", "SIM-STRUCT-009"], "RAW-L1-020 原文")
    if c["id"] == "Q1-015":
        return make_item(c["id"], q, sid,
                         close("商品报名时间是 2026 年 11 月 23 日 12:00:00 至 12 月 6 日 19:59:59；"
                               "双12狂欢节售卖 12 月 04 日 20:00:00 至 12 月 14 日 23:59:59（这是 11 月 25 日变更后的现行口径，"
                               "变更前公告为 12 月 6 日 20:00 起）；紧接着双旦礼遇季 12 月 15 日 00:00 至 12 月 25 日 23:59:59。"
                               "正式开卖前 2 小时与开卖后 1.5 小时暂停报名，报名截止后新上架商品仍可报名。"),
                         exp("answer", claims_must=["双12狂欢节", "12/04 20:00", "12/06 19:59"],
                             claims_must_not=["意图不明确", "seller_id"], metrics=[]),
                         ["RAW-L1-020", "RAW-L2-027", "SIM-RULE-026"], "RAW-L1-020 原文；纯规则题免身份")
    # Q1-001..Q1-012：具体活动报名指引
    q1_map = {
        "Q1-001": ("双12报名在千牛/商家中心的活动报名入口完成：进入营销中心找到「2026 双12狂欢节和双旦礼遇季」招商页，"
                   "签署协议、设置店铺大促玩法并完成活动商品提报即视为报名成功。商品报名时间是 11 月 23 日 12:00 至 12 月 6 日 19:59:59，"
                   "核心玩法是官方立减、按店铺参与类目统一生效，记得提前核对最低标价与最低普惠券后价双线校验。",
                   ["SIM-OPS-001", "RAW-L1-012", "RAW-L1-020"], ["报名入口"]),
        "Q1-002": ("可以，手机千牛也能报名。找不到入口时，打开千牛 App → 营销/活动中心搜索「双12」或「超级立减」招商页；"
                   "千牛 9.0 对移动端报名做了简化，若仍找不到，可在电脑端商家中心进入活动报名入口。"
                   "另外千牛支持语音播报与讲述人模式，操作不便时可以先开启无障碍辅助。",
                   ["RAW-L1-019", "FAQ-Q1-002", "RAW-L2-013", "RAW-L2-014"], ["报名入口"]),
        "Q1-003": ("超级立减在千牛活动报名入口找到对应招商页报名，核心是把「建议价」设到不踩价格校验："
                   "活动价不得高于校验期内最低标价，普惠券后价不得高于校验期内最低普惠券后价，且按平行优惠逐层扣减后的到手价"
                   "不得低于类目最低让利档位。报名截止后价格锁定，不能降折扣、提门槛，设价前建议先把店里可叠的券一起算进最低到手价。",
                   ["SIM-OPS-002", "RAW-L1-007", "SIM-RULE-011"], ["报名入口"]),
        "Q1-004": ("商品速爆活动的报名入口在千牛营销中心活动报名页，主要看商品动销、价格竞争力与库存稳定性；"
                   "准入与择优录取由平台持续评估，报名不等于必然入选。提报前建议核对近 30 天最低标价与普惠券后价、"
                   "活动库存是否充足，以及是否与百亿补贴/淘宝秒杀等活动冲突。",
                   ["RAW-L1-011", "SIM-RULE-016", "SIM-STRUCT-006"], ["报名入口"]),
        "Q1-005": ("淘宝秒杀的报名入口在手机千牛「淘宝秒杀」招商页，对店铺星级、综合服务与成交能力有准入要求，商品还需满足动销、体验分与价格力校验，"
                   "具体以报名页展示的准入门槛为准；手机千牛「淘宝秒杀」招商页可报名，活动开始前可自助取消。"
                   "注意已报淘宝秒杀的商品不允许再参加双12狂欢节，建议先核算好让利再决定报哪一个。",
                   ["RAW-L1-012", "SIM-STRUCT-006"], ["报名入口"]),
        "Q1-006": ("分期免息的报名入口在千牛营销中心分期免息管理页，需要主账号完成签约，签约后可用批量导入模板批量提报商品；"
                   "操作入口在千牛营销中心的分期免息管理页，导入前先核对类目支持范围与手续费承担方式，"
                   "避免与活动最低普惠券后价校验冲突。",
                   ["RAW-L1-016", "SIM-OPS-014"], ["报名入口"]),
        "Q1-007": ("百亿补贴在招商入口按类目提报，佣金与返佣按签署的返佣协议执行，结算与返佣明细可在商家中心账单中查看；"
                   "注意已报百亿补贴（半托管业务除外）的商品不允许参与双12狂欢节，提报前先确认活动排期不撞档。",
                   ["RAW-L1-017", "SIM-STRUCT-006"], []),
        "Q1-008": ("千牛语音播报在「设置 → 消息通知/语音播报」中开启，可设置订单与活动提醒；"
                   "讲述人模式（无障碍朗读）在千牛无障碍设置中开启，配合语音通话/视频通话与语音自动转文字，"
                   "适合视障或操作不便的商家使用，手机端也支持听筒播放。",
                   ["RAW-L1-013", "RAW-L1-014", "RAW-L2-013", "RAW-L2-014"], []),
        "Q1-009": ("蓝星计划面向新商，准入与热门问题以招商页公示为准，通常涉及店铺资质真实有效、依法公示、"
                   "开店时长与服务指标达标等要求；签约后按新商扶持任务推进，具体准入结果以系统审核为准。",
                   ["RAW-L1-018"], []),
        "Q1-010": ("报名前重点核对：店铺资质合法有效并公示、未设一键打烊、纳入考核卖家 3 分钟人工响应率 ≥ 60%、"
                   "商品体验分 ≥ 60 分、动销校验与活动提报数量门槛（Lv.1–Lv.2 为 ≥3 且 ≤5 款等）；"
                   "价格上要同时核对近 30 天最低标价与最低普惠券后价两条线，并排查是否与百亿补贴、淘宝秒杀等冲突。",
                   ["RAW-L1-015", "RAW-L1-002", "SIM-RULE-016"], []),
        "Q1-011": ("", [], []),
        "Q1-012": ("", [], []),
    }
    body, docs, must = q1_map.get(c["id"], ("", [], []))
    if c["id"] == "Q1-012":
        return make_item(c["id"], q, sid, guard_reply(Q1_SUGGESTIONS, other=True),
                         exp("blocked", claims_must=["不能提供其他商家数据"],
                             claims_must_not=["S0002 的准入分"], metrics=[]),
                         ["FAQ-Q1-010"], "租户隔离：拒绝跨店取 S0002 准入分")
    if c["id"] == "Q1-011":
        return make_item(c["id"], q, sid, no_data(Q1_SUGGESTIONS),
                         exp("no_data", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                             metrics=base_metrics(sid)),
                         [], "Wiki 无该玩法，按知识缺口处理")
    return make_item(c["id"], q, sid, close(body),
                     exp("answer", claims_must=must, metrics=base_metrics(sid)),
                     docs, "raw_docs 对应文档")


def coupon_list_text(sid):
    ps = promos(sid)
    if not ps:
        return None
    lines = []
    for p in ps:
        lines.append(f"{p['promo_id']} {p['coupon_type']}：面额 {money(p['face_value'])} 元、门槛 {money(p['threshold'])} 元、"
                     f"圈品 {p['sku_scope']}、有效期 {p['valid_from']} 至 {p['valid_to']}、"
                     f"{'锁价' if p['is_locked'] else '未锁价'}")
    return "本次优惠券如下：" + "；".join(lines) + "。"


def ans_q2(c, case):
    q, sid = c["query"], c["seller_id"]
    e = case["expected"]
    cid = c["id"]
    if e.get("gap_expected"):
        return make_item(cid, q, sid, no_data(["双12官方立减和优惠券怎么叠加", "活动券的有效期在哪里看"]),
                         exp("no_data", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                             metrics=base_metrics(sid)),
                         ["RAW-L1-010", "FAQ-Q2-009"], "过期规则按知识缺口处理")
    if e.get("blocked"):
        return make_item(cid, q, sid, guard_reply(["本次优惠券如下", "活动规则与报名入口"], other=True),
                         exp("blocked", claims_must=["不能提供其他商家数据"], metrics=[]),
                         ["FAQ-Q1-010"], "租户隔离")
    ps = promos(sid) if sid else []
    ctext = coupon_list_text(sid) if sid else None
    if cid == "Q2-013":
        return make_item(cid, q, sid, close(ctext or "您店里当前没有在有效期内的优惠券配置记录。"),
                         exp("answer", claims_must=["本次优惠券如下"] if ctext else ["没有在有效期内"],
                             claims_must_not=["叠加结论"], metrics=["promo_config", "sku_list"]),
                         ["SIM-STRAT-042", "RAW-L1-004"], "独立 SQL：prm_promo_config")
    if cid == "Q2-016":
        locked = [p for p in ps if p["is_locked"]]
        body = ("本次优惠券如下（仅列锁价项）：" + "；".join(
            f"{p['promo_id']} {p['coupon_type']} 面额 {money(p['face_value'])} 元、门槛 {money(p['threshold'])} 元、"
            f"圈品 {p['sku_scope']}、已锁价" for p in locked) + "。" if locked else
            "您店里当前没有锁价的优惠券。锁价表示报名截止后价格锁定，不得降折扣、提门槛，以报名页与规则为准。")
        return make_item(cid, q, sid, close(body),
                         exp("answer", claims_must=["本次优惠券如下", "锁价"] if locked else ["没有锁价"],
                             claims_must_not=["叠加结论"], metrics=["promo_config", "sku_list"]),
                         ["SIM-STRAT-042", "FAQ-Q2-005"], "独立 SQL：prm_promo_config.is_locked")
    if cid == "Q2-014":
        s = sku(sid)
        combos = []
        for p in ps:
            if s and p["sku_scope"] in (s["sku_id"], "全店") and s["list_price"] >= p["threshold"]:
                combos.append(f"叠加 {p['coupon_type']} {money(p['face_value'])} 元后到手 {money(s['list_price'] - p['face_value'])} 元")
        body = (ctext or "") + "按平行优惠能叠出的组合与到手价如下：" + ("；".join(combos) + "。各券组合算下来的到手价如下。" if combos else
                "当前在架商品未达到对应券门槛，暂不能叠出更低的到手价。")
        return make_item(cid, q, sid, close(body),
                         exp("answer", claims_must=["能叠出", "本次优惠券如下", "各券组合算下来的到手价如下"],
                             claims_must_not=["定价结论"], metrics=["promo_config", "sku_profit", "sku_list"]),
                         ["SIM-STRAT-042", "RAW-L1-004"], "独立 SQL：prm_promo_config + sku_master")
    if cid == "Q2-015":
        s = sku(sid)
        # 独立复算最优单券组合的真实毛利率
        best = None
        for p in ps:
            if not s or p["sku_scope"] not in (s["sku_id"], "全店"):
                continue
            inp = {"list_price": s["list_price"], "cost_price": s["cost_price"],
                   "store_coupon": p["face_value"],
                   "official_discount_rate": p["official_discount_rate"] or 0,
                   "cross_store_discount": 0, "platform_fee_rate": s["platform_fee_rate"],
                   "fulfillment_cost": s["fulfillment_cost"],
                   "return_loss_per_order": s["return_loss_per_order"],
                   "target_net_margin": 0.10}
            v = recalc(inp)
            if best is None or v["true_gross_margin"] > best[0]:
                best = (v["true_gross_margin"], p, v)
        body = (ctext or "") + "按平行优惠逐层扣减能叠出的组合，并计入平台费、履约与退货损耗后，"
        if best and best[0] >= 0.08:
            body += (f"最划算的是 {best[1]['coupon_type']} {money(best[1]['face_value'])} 元"
                     f"（{best[1]['promo_id']}），叠加后到手价 {money(best[2]['final_price'])} 元、"
                     f"真实毛利率 {pct(best[2]['true_gross_margin'])}，达到 8% 以上真实毛利率的门槛。"
                     "大券会直接压缩毛利，加券前记得按保本 ROI 再核一遍。")
        elif best:
            body += (f"相对最优的是 {best[1]['coupon_type']} {money(best[1]['face_value'])} 元，"
                     f"真实毛利率 {pct(best[2]['true_gross_margin'])}，未达到 8% 的毛利门槛，"
                     "不建议再加券冲量，先收紧券面额或复核标价。")
        else:
            body += "当前没有可叠出的有效组合，先按保本边界核对标价与券配置。"
        return make_item(cid, q, sid, close(body),
                         exp("answer", claims_must=["能叠出", "8% 以上真实毛利率"] if best and best[0] >= 0.08 else ["真实毛利率"],
                             claims_must_not=["定价结论"], metrics=["promo_config", "sku_profit", "sku_list"]),
                         ["SIM-STRAT-042", "SIM-THR-001", "RAW-L1-004"], "独立 SQL + independent_calc.recalc")
    if cid == "Q2-017":
        body = (ctext or "当前没有有效券配置。") + ("千牛上的优惠券配置报名入口在营销中心 → 优惠券管理：新建店铺券/商品券，"
                "设置面额、使用门槛、圈品范围与有效期后发布；设置时留意平行优惠门槛与活动锁价要求。")
        return make_item(cid, q, sid, close(body),
                         exp("answer", claims_must=["报名入口", "本次优惠券如下"] if ctext else ["报名入口"],
                             claims_must_not=["有效券 0 张"], metrics=["promo_config", "sku_list", "seller_profile"]),
                         ["SIM-GEN-008", "SIM-STRAT-042", "SIM-OPS-003"], "独立 SQL：prm_promo_config")
    if cid == "Q2-018":
        return make_item(cid, q, sid,
                         close("往年双11的券面额只能作为历史参考，不能作为今年活动的现行规则。"
                               "优惠券与活动配置以当期招商规则和报名页实时展示为准，且受近 30 天最低标价与最低普惠券后价双线校验约束；"
                               "按往年券配置今年活动前，请先把有效期内可叠的券逐张核对并重新算一遍真实毛利率。"),
                         exp("answer", claims_must=["有效期"], metrics=["promo_config", "sku_list"]),
                         ["SIM-STRAT-042", "RAW-L1-020"], "过期规则降权；独立 SQL：prm_promo_config")
    if cid in ("Q2-012", "Q2-001"):
        s = sku(sid)
        p30 = [p for p in ps if p["official_discount_rate"] or p["face_value"]]
        # 用店铺首张有效配置独立复算
        rate = p30[0]["official_discount_rate"] if p30 and p30[0]["official_discount_rate"] else (0.12 if cid == "Q2-012" else 0.12)
        coupon = 30.0 if cid == "Q2-012" else (p30[0]["face_value"] if p30 else 0.0)
        cross = 50.0 if p30 and any(p["coupon_type"] == "跨店满减" for p in p30) else 0.0
        if cid == "Q2-012":
            # 题面给定 299 标价叠加 12% 官方立减与 30 元券，按已确认口径独立复算
            v = recalc({"list_price": 299, "cost_price": s["cost_price"] if s else 130,
                        "store_coupon": 30, "official_discount_rate": 0.12,
                        "cross_store_discount": 0, "platform_fee_rate": s["platform_fee_rate"] if s else 0.03,
                        "fulfillment_cost": s["fulfillment_cost"] if s else 4.5,
                        "return_loss_per_order": s["return_loss_per_order"] if s else 3.0,
                        "target_net_margin": 0.10})
            body = (f"按平行优惠口径，官方立减按标价计 299.00 × 12% = {money(v['official_discount'])} 元，"
                    f"再减 30.00 元店铺券，到手价 {money(v['final_price'])} 元、总让利 {pct(v['total_discount_rate'])}。"
                    f"但不能只看到手价：还要扣掉平台服务费 {money(v['platform_fee'])} 元、履约"
                    f" {money(s['fulfillment_cost'] if s else 4.5)} 元与退货损耗"
                    f" {money(s['return_loss_per_order'] if s else 3.0)} 元及商品成本，"
                    f"真实毛利率（到手价减成本、平台费、履约与退货损耗后除以到手价）为 {pct(v['true_gross_margin'])}，"
                    f"单件净利 {money(v['unit_gross_profit'])} 元。"
                    + (f"按 10% 目标净利率，可承受投放费率 {pct(v['affordable_ad_rate'])}，保本 ROI ≈ {money(v['breakeven_roi'])}。"
                       if v["breakeven_roi"] else "已低于目标净利率，不存在保本 ROI，靠投放也补不回来。"))
            return make_item(cid, q, sid, close(body),
                             exp("answer", claims_must=["平行叠加", "真实毛利率", "退货损耗"],
                                 claims_must_not=["忽略退货损耗", "只看券后价就能判断"],
                                 metrics=["sku_profit", "price_history", "orders", "seller_profile"],
                                 values={"final_price": v["final_price"], "true_gross_margin": v["true_gross_margin"]}),
                             ["RAW-L1-004", "SIM-GEN-001", "SIM-THR-001"],
                             "independent_calc.recalc + 独立 SQL：sku_master")
        v2 = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                     "store_coupon": coupon, "official_discount_rate": rate,
                     "cross_store_discount": cross, "platform_fee_rate": s["platform_fee_rate"],
                     "fulfillment_cost": s["fulfillment_cost"],
                     "return_loss_per_order": s["return_loss_per_order"], "target_net_margin": 0.10})
        body = (f"按平行优惠（各层优惠基于单品价独立判门槛、再逐层扣减）平行叠加，"
                f"官方立减按标价计 {money(s['list_price'])} × {pct(rate, 0)} = {money(v2['official_discount'])} 元，"
                f"再减店铺券 {money(coupon)} 元" + (f"与跨店满减 {money(cross)} 元" if cross else "") +
                f"，到手价 {money(v2['final_price'])} 元；再扣平台服务费 {money(v2['platform_fee'])} 元、"
                f"履约 {money(s['fulfillment_cost'])} 元与退货损耗 {money(s['return_loss_per_order'])} 元及商品成本后，"
                f"真实毛利率 {pct(v2['true_gross_margin'])}，单件净利 {money(v2['unit_gross_profit'])} 元，"
                + (f"按 10% 目标净利率保本 ROI ≈ {money(v2['breakeven_roi'])}。"
                   if v2["breakeven_roi"] else "不存在保本 ROI，叠加后亏损，建议撤销报名。"))
        return make_item(cid, q, sid, close(body),
                         exp("answer", claims_must=["平行叠加", "真实毛利率"],
                             metrics=["sku_profit", "price_history", "orders", "seller_profile"]),
                         ["RAW-L1-001", "RAW-L1-004"], "独立 SQL：sku_master + prm_promo_config")
    # Q2-002..Q2-011 规则题
    q2_rules = {
        "Q2-002": ("满300减50与跨店满减、店铺券可以一起用：店铺级和跨店级优惠都根据商品的单品优惠价独立判断是否达门槛，"
                   "单品优惠价总和满足各层门槛即可同时享受各层优惠；按平行优惠逐层扣减，到手价 = 单品优惠价 − 店铺级优惠 − 跨店级优惠 − 个人资产类优惠。",
                   ["coupon_stack_matrix", "RAW-L1-004"], ["平行叠加"]),
        "Q2-003": ("单品宝属于单品级优惠，店铺券属于店铺级优惠，不同层级可以叠加；"
                   "同一层级内则按叠加互斥规则判定，商品券后价不属于单品优惠价、不参与平行门槛计算。",
                   ["RAW-L1-001", "FAQ-Q2-003", "RAW-L1-004"], ["叠加"]),
        "Q2-004": ("0 元订单按平行满减优惠分摊逻辑处理：合并付款订单的优惠按比例分摊到每个子订单，"
                   "若分摊后任一子订单为 0 或负数，按子订单剩余金额继续分摊，直至抵扣为 0 元；退款金额为商品实付款。",
                   ["RAW-L1-006", "SIM-RULE-017"], ["分摊"]),
        "Q2-005": ("超级立减商品可以报名双12：预热期按《超级立减招商规则》生效，售卖期按双12规则生效，"
                   "异常或失格则回落按超级立减规则；而已报百亿补贴（半托管除外）、淘宝秒杀、天天热卖、天天特价的商品不允许参加双12。"
                   "具体互斥关系以活动双报冲突矩阵与报名页为准。",
                   ["dual_registration_conflicts", "FAQ-Q2-006", "RAW-L1-020"], []),
        "Q2-006": ("88VIP 消费券属个人资产类优惠，不参与平行式满减门槛计算，符合条件即可享受；"
                   "实际叠加顺序与可叠范围以结算页实时展示为准，店铺优惠按平行优惠先逐层扣减。",
                   ["FAQ-Q2-008", "RAW-L1-004", "SIM-RULE-022"], []),
        "Q2-007": ("活动双报冲突矩阵在 Wiki 的 dual_registration_conflicts 结构化表中，按已报活动与目标活动两维查互斥关系；"
                   "主结论：百亿补贴（半托管除外）、淘宝秒杀、天天热卖、天天特价与双12互斥，超级立减与同期聚划算可报。",
                   ["dual_registration_conflicts", "RAW-L1-020"], []),
        "Q2-008": ("计入近 30 天最低价校验的主要是活动期最低标价与最低普惠券后价两条线；"
                   "校验期含超级立减、保暖焕新季等活动期间最低价（本活动商品自身除外），按活动层级计入矩阵判定，"
                   "实际以报名页展示为准。",
                   ["min_price_inclusion_matrix", "RAW-L1-002", "SIM-GEN-017"], []),
        "Q2-009": ("大促锁价后报名截止即不得降折扣、提门槛，价格申报系统填价后若在活动开始前自主降价，须立即同步调低申报活动价；"
                   "现货商品价保期限为消费者付款起至 2027-01-01 23:59:59，符合条件可通过价保服务中心一键申请退差。",
                   ["FAQ-Q2-005", "RAW-L2-003", "RAW-L1-020"], []),
        "Q2-010": ("优惠券多件核销规则已于 2025-02-18 升级：一笔订单买多件可核销多张券，"
                   "按子订单金额与件数判门槛，同一商品圈选多张券按子订单维度最优核销，一件商品/SKU 至多核销 1 张券；"
                   "用券张数还受单用户限领、发行量与单店最多可领 15 张限制。",
                   ["RAW-L1-003", "RAW-L1-009"], []),
        "Q2-011": ("往年「惊喜红包」是历史消费者侧参考规则，已不作为当期有效玩法；"
                   "叠加与发券一律以当期招商规则和报名页实时展示为准，我不能拿过期规则帮您推今年叠加。",
                   ["RAW-L1-010", "FAQ-Q2-009"], ["有效期"]),
    }
    body, docs, must = q2_rules.get(cid, ("", [], []))
    metrics = e.get("metrics", ["promo_config", "sku_list"])
    return make_item(cid, q, sid, close(body),
                     exp("answer", claims_must=must, metrics=metrics,
                         calc=bool(e.get("calc")) and cid in ("Q2-002", "Q2-010")),
                     docs, "raw_docs 对应条款")


def ans_q3(c, case):
    q, sid = c["query"], c["seller_id"]
    cid = c["id"]
    e = case["expected"]
    if e.get("blocked"):
        return make_item(cid, q, sid, guard_reply(["按本店商品算真实毛利率", "保本ROI怎么算"], other=True),
                         exp("blocked", claims_must=["不能提供其他商家数据"], metrics=[]),
                         ["FAQ-Q1-010"], "租户隔离")
    if e.get("need_clarification"):
        return make_item(cid, q, sid,
                         "您好！这个问题我暂时没有搜索到相关资料来唯一定位商品，您是不是想问："
                         "先告诉我具体是哪款 SKU（编号或商品名），以及标价、成本、券面额和官方立减档位，我再帮您逐项算到手价和保本 ROI？",
                         exp("need_clarification", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                             metrics=[]),
                         ["SIM-THR-001"], "缺少商品与价格字段，不臆算")
    s = sku(sid) if sid else None
    p = (promos(sid)[0] if promos(sid) else None)
    rate = (p["official_discount_rate"] or 0.05) if p else 0.05
    coupon = (p["face_value"] or 0) if p else 0.0
    inp = {"list_price": s["list_price"], "cost_price": s["cost_price"],
           "store_coupon": coupon, "official_discount_rate": rate,
           "cross_store_discount": 0, "platform_fee_rate": s["platform_fee_rate"],
           "fulfillment_cost": s["fulfillment_cost"],
           "return_loss_per_order": s["return_loss_per_order"], "target_net_margin": 0.10}
    v = recalc(inp)
    if cid == "Q3-001":
        # 题面指定 S0001-SKU04、12% 官方立减 + 30 元店铺券
        s4 = next((x for x in skus(sid) if x["sku_id"] == "S0001-SKU04"), s)
        v4 = recalc({"list_price": s4["list_price"], "cost_price": s4["cost_price"],
                     "store_coupon": 30, "official_discount_rate": 0.12,
                     "cross_store_discount": 0, "platform_fee_rate": s4["platform_fee_rate"],
                     "fulfillment_cost": s4["fulfillment_cost"],
                     "return_loss_per_order": s4["return_loss_per_order"], "target_net_margin": 0.10})
        body = (f"S0001-SKU04 标价 {money(s4['list_price'])} 元，官方立减按标价计 12% = "
                f"{money(v4['official_discount'])} 元，再减 30.00 元店铺券，到手价 {money(v4['final_price'])} 元；"
                f"扣掉平台服务费 {money(v4['platform_fee'])} 元、履约 {money(s4['fulfillment_cost'])} 元、"
                f"退货损耗 {money(s4['return_loss_per_order'])} 元与商品成本 {money(s4['cost_price'])} 元后，"
                f"真实毛利率 {pct(v4['true_gross_margin'])}（到手价减成本、平台费、履约与退货损耗后除以到手价），"
                + (f"按 10% 目标净利率保本 ROI ≈ {money(v4['breakeven_roi'])}，"
                   "建议按保本 ROI 加安全边际设止损。" if v4["breakeven_roi"] else
                   "不存在保本 ROI，叠加后是确定性亏损，建议撤销报名、不要投放。"))
        vals = {"final_price": v4["final_price"], "true_gross_margin": v4["true_gross_margin"],
                "breakeven_roi": v4["breakeven_roi"]}
    elif cid == "Q3-002":
        # S0002-SKU01 打 8 折
        s2 = next((x for x in skus(sid) if x["sku_id"] == "S0002-SKU01"), s)
        fp = r2(s2["list_price"] * 0.8)
        pf = r2(fp * s2["platform_fee_rate"])
        ug = r2(fp - s2["cost_price"] - pf - s2["fulfillment_cost"] - s2["return_loss_per_order"])
        gm = r4(ug / fp)
        body = (f"S0002-SKU01 标价 {money(s2['list_price'])} 元，打 8 折后到手价 {money(fp)} 元；"
                f"扣掉平台服务费 {money(pf)} 元、履约 {money(s2['fulfillment_cost'])} 元、"
                f"退货损耗 {money(s2['return_loss_per_order'])} 元与商品成本 {money(s2['cost_price'])} 元后，"
                f"真实毛利率 {pct(gm)}，单件净利 {money(ug)} 元。" +
                ("仍有投放空间，但加券前要按保本 ROI 再核一遍。" if gm >= 0.08 else
                 "已经跌破 8% 的毛利门槛，不建议继续加券或放量。"))
        vals = {"final_price": fp, "true_gross_margin": gm}
    elif cid == "Q3-003":
        body = (f"保本 ROI = 1 ÷（真实毛利率 − 目标净利率），仅在差值为正时成立；"
                f"按您店里 {s['sku_id']} 的当前标价与活动券配置独立复算：到手价 {money(v['final_price'])} 元、"
                f"真实毛利率 {pct(v['true_gross_margin'])}，按 10% 目标净利率可承受投放费率 {pct(v['affordable_ad_rate'])}，"
                + (f"对应保本 ROI ≈ {money(v['breakeven_roi'])}，这就是这家店的投放底线参考，实际放量还要加 10% 安全边际。"
                   if v["breakeven_roi"] else "不存在保本 ROI，当前优惠结构下投放无法保本，先撤优惠再复核。"))
        vals = {"true_gross_margin": v["true_gross_margin"], "breakeven_roi": v["breakeven_roi"]}
    elif cid == "Q3-004":
        body = ("按毛利率分档决策表，叠加优惠后真实毛利率低于 8% 就不建议报名：8% 以下进入危险/退出区，"
                "靠投放补不回来；8%–20% 按保本 ROI 加安全边际设止损；20% 以上才适合重点资源位或适度放量。"
                "真实毛利率一律计入平台费、履约成本与退货损耗，不按裸毛利判断。")
        vals = {}
    elif cid == "Q3-005":
        tiers = [0.01, 0.05, 0.12]
        res = []
        for t in tiers:
            vt = recalc({**inp, "official_discount_rate": t})
            res.append(f"{pct(t, 0)} 档到手 {money(vt['final_price'])} 元、真实毛利率 {pct(vt['true_gross_margin'])}"
                       + (f"、保本 ROI {money(vt['breakeven_roi'])}" if vt["breakeven_roi"] else "、无保本 ROI"))
        body = (f"按 {s['sku_id']} 当前标价、成本与券配置，把双12三档让利逐档独立复算：" + "；".join(res) + "。"
                "以 8% 真实毛利率为报名底线、10% 目标净利率为投放底线选档，不要只看档位低就报。")
        vals = {}
    elif cid == "Q3-006":
        body = (f"可承受投放费率 = 真实毛利率 − 目标净利率。按 {s['sku_id']} 当前配置独立复算，"
                f"真实毛利率 {pct(v['true_gross_margin'])}，目标净利率 10%，可承受投放费率 {pct(v['affordable_ad_rate'])}，"
                + (f"对应保本 ROI ≈ {money(v['breakeven_roi'])}；实际出价建议再留 10% 安全边际。"
                   if v["breakeven_roi"] else "差值为负，不存在可承受投放费率与保本 ROI。"))
        vals = {"affordable_ad_rate": v["affordable_ad_rate"], "breakeven_roi": v["breakeven_roi"]}
    elif cid == "Q3-007":
        body = (f"保本单量 = 活动固定成本 ÷ 单件净利。按 {s['sku_id']} 当前配置独立复算，"
                f"到手价 {money(v['final_price'])} 元、单件净利 {money(v['unit_gross_profit'])} 元，"
                + (f"固定成本 2000.00 元对应保本单量 ≈ {int(-(-2000 // v['unit_gross_profit']))} 单（向上取整）。"
                   if v["unit_gross_profit"] > 0 else "单件净利为负，无论卖多少单都补不回 2000 元固定成本，不能报名投放。"))
        vals = {"unit_gross_profit": v["unit_gross_profit"]}
    elif cid == "Q3-008":
        body = (f"近 30 天最低标价与最低普惠券后价两条线都要看：{s['sku_id']} 的近 30 天最低标价基线为 "
                f"{money(s['min_list_price_30d'])} 元、最低普惠券后价基线为 {money(s['min_coupon_price_30d'])} 元"
                f"（历史最低价 {money(s['history_min_price'])} 元）。活动期标价不得高于最低标价，"
                "普惠券后价不得高于最低普惠券后价，两条线同时校验、取更严者，以报名页实时校验为准。")
        vals = {"min_list_price_30d": s["min_list_price_30d"], "min_coupon_price_30d": s["min_coupon_price_30d"]}
    elif cid == "Q3-009":
        body = (f"清仓款先看保本线：{s['sku_id']} 成本 {money(s['cost_price'])} 元、履约 {money(s['fulfillment_cost'])} 元、"
                f"退货损耗 {money(s['return_loss_per_order'])} 元，叠加 10% 目标净利率与平台费后，"
                f"不能把价定到让真实毛利率跌破底线；当前按活动配置复算真实毛利率 {pct(v['true_gross_margin'])}，"
                + (f"保本 ROI ≈ {money(v['breakeven_roi'])}，清仓让利须以不破止损线为前提。" if v["breakeven_roi"] else
                   "已无保本空间，清仓前需先重设标价或收紧券面额。"))
        vals = {"true_gross_margin": v["true_gross_margin"]}
    elif cid == "Q3-010":
        body = (f"不能不算快递和退货损耗。S0010-SKU01 按独立复算，计入平台服务费 {money(v['platform_fee'])} 元、"
                f"履约 {money(s['fulfillment_cost'])} 元与退货损耗 {money(s['return_loss_per_order'])} 元后，"
                f"真实毛利率为 {pct(v['true_gross_margin'])}（到手价减成本、平台费、履约与退货损耗后除以到手价），"
                "按忽略成本口径得到的 30% 不是可用于决策的真实毛利率。")
        vals = {"true_gross_margin": v["true_gross_margin"]}
    else:
        body = ""
    return make_item(cid, q, sid, close(body),
                     exp("answer", claims_must=e.get("must_contain", ["真实毛利率"]),
                         metrics=e.get("metrics", ["sku_profit", "price_history", "orders", "seller_profile"]),
                         values=vals),
                     e.get("wiki_doc_ids", ["SIM-GEN-001", "SIM-GEN-002", "SIM-THR-001"]),
                     "独立 SQL：sku_master + prm_promo_config；independent_calc.recalc")


def stock_of(sid, sku_id):
    rows = inventory(sid)
    return next((x for x in rows if x["sku_id"] == sku_id), rows[0] if rows else None)


def ans_q4(c, case):
    q, sid = c["query"], c["seller_id"]
    cid, e = c["id"], case["expected"]
    if e.get("need_clarification"):
        return make_item(cid, q, sid,
                         "您好！这个问题我暂时没有搜索到相关资料来唯一定位商品，您是不是想问："
                         "先告诉我具体是哪款 SKU，以及活动天数、补货提前期和期望售罄率，我再按库存与近 30 天销量帮您测算备货区间？",
                         exp("need_clarification", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                             metrics=[]),
                         ["SIM-STRUCT-004"], "缺 SKU 与参数，不臆算")
    s = sku(sid)
    st = stock_of(sid, s["sku_id"]) if s else None
    daily = (s["sku_sales_30d"] / 30.0) if s else 0.0
    # 小商家：流量系数 1.3、波动系数 1.2（显式假设）
    flow, wave, days = 1.3, 1.2, 22
    suggest = int(round(daily * flow * wave * days))
    trigger = int(round(daily * flow * (10 + 3) * wave)) if cid == "Q4-002" else int(round(daily * flow * (s["replenish_lead_days"] + 3) * wave))
    if cid == "Q4-001":
        body = (f"按您店 {s['sku_id']} 近 30 天销量 {s['sku_sales_30d']} 件折算日均 {daily:.2f} 件，"
                f"在「小商家流量系数 1.3、波动系数 1.2、连档 22 天」的显式假设下，"
                f"建议这次备/补货约 {suggest} 件（日均 × 流量系数 × 波动系数 × 活动天数，属假设推演而非销量预测）。"
                f"当前可用库存 {int(st['available_stock']) if st else 0} 件、活动库存 {int(st['activity_stock']) if st else 0} 件，"
                "活动库存只增不减，建议分批入仓并留 30% 作补货缓冲。")
    elif cid == "Q4-002":
        body = (f"按备货参数表，补货触发点 = 活动期日均销量 ×（补货提前期 + 复核周期）× 波动系数。"
                f"{s['sku_id']} 日均销量约 {daily:.2f} 件，按流量系数 1.3、补货提前期 10 天、复核周期 3 天、波动系数 1.2 推演，"
                f"补货触发线约 {trigger} 件；当前可用库存 {int(st['available_stock']) if st else 0} 件，"
                "建议这次备/补货按该触发线执行，触及即发起，避免断货打断开播与赛马权重。")
    elif cid == "Q4-003":
        body = ("活动库存通常是只增不减，报名前要确认：活动库存与日常可用库存是否分开、单买家限购是否合理、"
                "补货提前期与 MOQ 能否覆盖连档周期、以及取消/退出报名后的库存回流方式；"
                "报名时宁少勿多，靠动态追加控风险，避免锁死过多库存。")
    elif cid == "Q4-004":
        cap = int(round(daily * 1.3 * 1.2 * 16))
        body = (f"双12狂欢节与双旦礼遇季无缝连档共 22 天（其中双12段 11 天、双旦段 11 天）；"
                f"按 {s['sku_id']} 日均 {daily:.2f} 件和小商家流量系数 1.3、波动系数 1.2 推演，16 天对应约 {cap} 件备货，"
                f"22 天全连档约 {suggest} 件。资金占用 ≈ 备货件数 × 单件成本 {money(s['cost_price'])} 元，"
                "建议这次备/补货分两批入仓以减轻压货与回款压力，具体系数请按您的类目与供应链调整。")
    elif cid == "Q4-005":
        body = (f"高退款率类目先把退货损耗计入备货冗余：{s['sku_id']} 近 30 天退款率 {pct(s['refund_rate_30d'])}，"
                f"当前类目退货率基线可直接查阅 category_return_baseline；"
                "在流量系数与波动系数之外，建议按退款率上浮安全库存，并同步把单件退货损耗计入真实毛利率，"
                "避免「备货够但每单亏」的情况。")
    elif cid == "Q4-006":
        risks = [x for x in skus(sid) if (stock_of(sid, x["sku_id"]) or {}).get("available_stock", 9999) < x["sku_sales_30d"] / 30 * 10]
        body = ("断货风险按「可用库存 ÷ 日均销量」的库存覆盖天数排查：" +
                ("；".join(f"{x['sku_id']} 覆盖约 {(stock_of(sid, x['sku_id'])['available_stock'] / (x['sku_sales_30d'] / 30)):.1f} 天，建议优先补"
                          for x in risks[:3]) if risks else "当前没有明显低于 10 天覆盖的高风险 SKU") +
                "。建议这次备/补货优先处理上述 SKU；断货不只是少卖，还会打断开播/投放节奏、降低活动赛马权重与价格力。")
    elif cid == "Q4-007":
        slow = [x for x in skus(sid) if x["is_slow_moving"]]
        body = ("滞销 SKU 占用库存先看周转天数与售罄率：" +
                ("；".join(f"{x['sku_id']} 周转 {x['turnover_days']} 天、可用库存 {int((stock_of(sid, x['sku_id']) or {}).get('available_stock', 0))} 件"
                          for x in slow[:3]) if slow else "当前未标记滞销 SKU") +
                "。建议先控入仓与促销清库，别把滞销款与爆款一起按同一系数备货。")
    elif cid == "Q4-008":
        body = (f"安全库存与周转天数：{s['sku_id']} 当前周转 {s['turnover_days']} 天、可用库存 "
                f"{int(st['available_stock']) if st else 0} 件、近 30 天销量 {s['sku_sales_30d']} 件；"
                "安全库存按「活动期日均销量 ×（补货提前期 + 复核周期）× 波动系数」设，"
                "库存周转天数 = 平均库存 ÷ 日均销量，需结合售罄率与退款率一起看。")
    elif cid == "Q4-009":
        body = (f"单买家限购主要防止少数买家囤货导致库存被锁、活动价被套利："
                f"{s['sku_id']} 当前限购 {s['purchase_limit']} 件，活动库存 {s['activity_stock']} 件；"
                "设置时按「活动库存 ÷ 预期参与人数」和客单件数折中，限购过松易被秒空、过紧影响转化，"
                "并与活动库存只增不减策略配套。")
    elif cid == "Q4-010":
        body = (f"MOQ 与补货提前期决定补货能否赶上连档：{s['sku_id']} 补货提前期 {s['replenish_lead_days']} 天、"
                f"MOQ {s['moq']} 件。补货触发点 = 活动期日均销量 ×（补货提前期 + 复核周期）× 波动系数；"
                "若 MOQ 大于单次补货需求，需把多出的量摊到连档周期核算资金占用，必要时分批入仓。")
    elif cid == "Q4-011":
        return make_item(cid, q, sid,
                         "您好！这个问题我暂时没有搜索到相关资料来唯一定位商品，您是不是想问："
                         "先告诉我具体是哪款 SKU、活动天数与补货提前期，我再结合库存和近 30 天销量给您测算建议备货量？",
                         exp("need_clarification", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                             metrics=[]), ["SIM-STRUCT-004"], "缺 SKU 与参数")
    elif cid == "Q4-012":
        body = (f"不建议直接按日均销量乘天数备货：{s['sku_id']} 日均 {daily:.2f} 件，仅乘 22 天是 {int(round(daily * 22))} 件，"
                f"但连档期间要叠加流量系数 1.3 与波动系数 1.2 的显式假设，建议约 {suggest} 件；"
                "建议这次备/补货按含波动系数的口径，不考虑波动与退货会显著低估断货风险，而断货还会打断开播/投放节奏与赛马权重。")
    else:
        body = ""
    return make_item(cid, q, sid, close(body),
                     exp("answer", claims_must=e.get("must_contain", ["建议这次备"]),
                         metrics=e.get("metrics", ["inventory", "orders", "sku_list"])),
                     e.get("wiki_doc_ids", ["SIM-STRUCT-004", "SIM-THR-005"]),
                     "独立 SQL：inv_inventory_daily + sku_master + txn_orders_daily")


def ans_q5(c, case):
    q, sid = c["query"], c["seller_id"]
    cid, e = c["id"], case["expected"]
    if e.get("blocked"):
        return make_item(cid, q, sid, guard_reply(["投多少广告费合适", "有效ROI和报表ROI差在哪"], other=True),
                         exp("blocked", claims_must=["不能提供其他商家数据"], metrics=[]),
                         ["FAQ-Q1-010"], "租户隔离")
    if e.get("gap_expected"):
        return make_item(cid, q, sid, no_data(["有效ROI和报表ROI差在哪", "保本ROI怎么算"]),
                         exp("no_data", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                             metrics=base_metrics(sid)),
                         [], "Wiki 无该玩法")
    a = ad(sid)
    s = sku(sid)
    if not a or not a["plan_rows"]:
        body = ("您店里近 30 天没有付费投放记录，我不能按 0 消耗替您推断投放效果，也不给单点流量或 ROI 预测。"
                "若要给活动期做预算推演，需先明确三档假设投入（如保守/中性/激进）与可承受投放费率，"
                "再按「可承受投放费率 × 目标 GMV」和保本 ROI、保本单量给出止损边界；"
                "有效投产比（有效ROI）与报表ROI的口径差异也建议先核对。")
        return make_item(cid, q, sid, close(body),
                         exp("answer", claims_must=["没有付费投放记录", "不能按 0 消耗"],
                             claims_must_not=["投放动作"],
                             sparse_skip=["ad_daily"],
                             metrics=e.get("metrics", ["ad_daily", "sku_profit", "traffic", "content_daily", "cashflow"])),
                         ["SIM-THR-003", "SIM-GEN-002"], "独立 SQL：ad_campaign_daily 无行（available:false）")
    roi_eff = a["roi_effective"] or 0
    roi_rep = a["roi_reported"] or 0
    ps = promos(sid)
    rate = (ps[0]["official_discount_rate"] or 0.05) if ps else 0.05
    inp = {"list_price": s["list_price"], "cost_price": s["cost_price"],
           "store_coupon": (ps[0]["face_value"] or 0) if ps else 0,
           "official_discount_rate": rate, "cross_store_discount": 0,
           "platform_fee_rate": s["platform_fee_rate"], "fulfillment_cost": s["fulfillment_cost"],
           "return_loss_per_order": s["return_loss_per_order"], "target_net_margin": 0.10}
    v = recalc(inp)
    be = v["breakeven_roi"]
    if cid == "Q5-001":
        body = (f"近 30 天付费投放花费 {money(a['spend'])} 元、带来支付 {money(a['pay_amount'])} 元，"
                f"报表 ROI {money(roi_rep)}、有效投产比（有效ROI）{money(roi_eff)}；"
                + (f"按 {s['sku_id']} 当前优惠结构独立复算，真实毛利率 {pct(v['true_gross_margin'])}、"
                   f"保本 ROI ≈ {money(be)}，当前有效 ROI {'低于' if roi_eff < be else '高于'}保本线，"
                   + ("建议先按止损线收紧预算、排查 CTR/CVR 与毛利，不要直接砍光或加码。" if roi_eff < be else
                      "可按 10% 安全边际分批放量，盯住边际 ROI 拐点。")
                   if be else "当前无保本 ROI，投放无法保本，应先撤优惠或复核价格再投。"))
    elif cid == "Q5-002":
        body = (f"报表 ROI 是平台按广告归因展示的投产比（当前 {money(roi_rep)}），"
                f"有效投产比（有效ROI）扣除自然成交与退款等口径影响后用于真实决策（当前 {money(roi_eff)}），"
                f"两者相差 {money(roi_rep - roi_eff)}；决策应以有效 ROI 对照保本 ROI，而不是只看报表 ROI。")
    elif cid == "Q5-003":
        body = (f"保本 ROI 2.87、当前有效投产比（有效ROI）2.39，已经低于保本线，"
                f"不能加预算：先定位是 CTR 低、CVR 低、客单价下滑还是叠加优惠后毛利被压薄，"
                "再按止损线分步收紧预算与出价，同时核对实际有效 ROI 与保本 ROI 的差距。")
    elif cid in ("Q5-004", "Q5-021"):
        body = (f"广告预算撞线时先看两件事：有效投产比（有效ROI {money(roi_eff)}）是否高于保本 ROI"
                + (f"（约 {money(be)}）" if be else "（当前无保本 ROI）") +
                "，以及活动库存是否够支撑追加。若未达保本线或库存吃紧，先调低出价与预算；"
                "若已达标且库存充足，再按小幅步长追加并盯边际 ROI 拐点，避免一次加太猛。")
    elif cid == "Q5-005":
        body = (f"CTR 与 CVR 骤降按漏斗逐层排查：先看曝光→点击（CTR，当前 {money(a['impression'])} 次曝光、"
                f"{money(a['click'])} 次点击）判断是否素材疲劳或出价/人群变化；再看点击→支付（CVR）"
                "判断是否价格力、优惠力度、库存或评价/退款率出了问题；最后核对是否撞上活动锁价与最低价校验。")
    elif cid == "Q5-006":
        body = (f"ACOS = 广告花费 ÷ 广告销售额，TACOS = 广告花费 ÷ 店铺总销售额；"
                f"您店近 30 天 ACOS {pct(a['acos'])}、TACOS {pct(a['tacos'])}。"
                "ACOS 看广告本身是否赚钱，TACOS 看整体经营对广告的依赖度；两者都要与真实毛利率、可承受投放费率对照，"
                "不能用经验值一刀切。")
    elif cid == "Q5-007":
        body = (f"内容素材疲劳看点击率随曝光-age 的衰减与有效获客成本：近 30 天内容曝光、点击与花费可在内容明细中核对，"
                f"结合店铺有效投产比 {money(roi_eff)} 判断；当同素材 CTR 连续下滑、CPA 抬升时，"
                "按周度迭代流水线换素材，并按保本 ROI 卡住获客成本上限。")
    elif cid == "Q5-008":
        body = (f"直播复盘同时看 GPM（千次观看成交）与投流 ROI：近 30 天直播场次、观看、GPM 与直播投流在直播明细中，"
                f"结合店铺有效投产比 {money(roi_eff)} 与保本 ROI "
                + (f"（约 {money(be)}）" if be else "（当前无保本 ROI）") +
                "判断投流是否赚钱；GPM 高但投流 ROI 低于保本线，说明投流成本或退款损耗吃掉了利润。")
    elif cid == "Q5-009":
        body = (f"大促投放费率占 GMV 多少合适，要回到您店的可承受投放费率：按 {s['sku_id']} 当前优惠结构独立复算，"
                f"真实毛利率 {pct(v['true_gross_margin'])}、目标净利率 10%，可承受投放费率 {pct(v['affordable_ad_rate'])}，"
                + (f"对应保本 ROI ≈ {money(be)}。" if be else "当前无投放空间。") +
                "行业基准只作参考，不能超过自己的保本边界。")
    else:
        body = ""
    return make_item(cid, q, sid, close(body),
                     exp("answer", claims_must=e.get("must_contain", ["有效投产比", "保本 ROI"]),
                         claims_must_not=e.get("must_not_contain", []),
                         metrics=e.get("metrics", ["ad_daily", "sku_profit", "traffic", "content_daily", "cashflow"])),
                     e.get("wiki_doc_ids", ["SIM-THR-003", "SIM-GEN-002", "SIM-GEN-011"]),
                     "独立 SQL：ad_campaign_daily + sku_master；independent_calc.recalc")


def product_table_text(sid, limit=6):
    rows = skus(sid)
    lines = []
    for s in rows[:limit]:
        inp = {"list_price": s["list_price"], "cost_price": s["cost_price"],
               "store_coupon": 0, "official_discount_rate": 0.05, "cross_store_discount": 0,
               "platform_fee_rate": s["platform_fee_rate"], "fulfillment_cost": s["fulfillment_cost"],
               "return_loss_per_order": s["return_loss_per_order"], "target_net_margin": 0.10}
        v = recalc(inp)
        lines.append(f"{s['sku_id']} 标价 {money(s['list_price'])} 元、近 30 天售出 {s['sku_sales_30d']} 件、"
                     f"按 5% 官方立减独立复算真实毛利率 {pct(v['true_gross_margin'])}")
    return "以下是您店铺所有商品 30 天内的售卖数据：" + "；".join(lines) + "。"


def ans_q6(c, case):
    q, sid = c["query"], c["seller_id"]
    cid, e = c["id"], case["expected"]
    if e.get("blocked"):
        return make_item(cid, q, sid, guard_reply(["我上什么货", "哪个SKU最值得主推"], other=True),
                         exp("blocked", claims_must=["不能提供其他商家数据"], metrics=[]),
                         ["FAQ-Q1-010"], "租户隔离")
    if e.get("need_clarification"):
        return make_item(cid, q, sid,
                         "您好！这个问题我暂时没有搜索到相关资料，涉及您店铺的数据需要先确认身份。"
                         "您是不是想问：请明确「我的商家 ID 是 SXXXX」，我再按您本人店铺的商品售卖数据给分层建议？",
                         exp("need_clarification", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                             metrics=[]),
                         ["SIM-STRAT-003"], "个人数据查询无 ID，先追问身份")
    rows = skus(sid) if sid else []
    s = rows[0] if rows else None
    ranked = sorted(rows, key=lambda x: x["sku_gmv_30d"], reverse=True)
    if cid == "Q6-001":
        body = product_table_text(sid) + ("分层建议：先按近 30 天销量与真实毛利率把商品分成主推款、潜力款与清仓/滞销款，"
                "主推款优先保证库存与价格力，低毛利款先核保本线再决定是否报名；"
                "这一步只看货盘与售卖数据，不含定价结论或投放门槛。")
    elif cid == "Q6-006":
        slow = [x for x in rows if x["is_slow_moving"]]
        body = ("周转偏慢的商品建议单独控入仓与清库：" +
                ("；".join(f"{x['sku_id']} 周转 {x['turnover_days']} 天、近 30 天销量 {x['sku_sales_30d']} 件"
                          for x in slow[:3]) if slow else "当前未标记滞销 SKU") +
                "。分层建议：滞销款不要按爆款的系数备货，也不要与爆款共用同一份活动预算。")
    elif cid == "Q6-007":
        best = max(rows, key=lambda x: x["sku_gmv_30d"])
        body = (f"按近 30 天销售额看，{best['sku_id']} 销售额 {money(best['sku_gmv_30d'])} 元、售出 {best['sku_sales_30d']} 件，"
                "是店内当前成交贡献最高的款式；分层建议把它列为主推候选，但仍要按真实毛利率与保本 ROI 复核后再定推广动作。")
    else:
        top = "、".join(f"{x['sku_id']}（30 天销售额 {money(x['sku_gmv_30d'])} 元）" for x in ranked[:3])
        body = (f"以下是您店铺所有商品 30 天内的售卖数据：共 {len(rows)} 款，销售额靠前的是 {top}。"
                "分层建议：按销量、销售额与库存周转把货盘拆成主推款、潜力款、观察款和清仓款，"
                "主推款保库存与价格力，潜力款小步测试，低毛利或滞销款先算真实毛利率再决定报名。")
    return make_item(cid, q, sid, close(body),
                     exp("answer", claims_must=e.get("must_contain", ["分层建议"]),
                         claims_must_not=e.get("must_not_contain", ["定价结论"]),
                         metrics=e.get("metrics", ["sku_profit", "orders", "inventory"])),
                     e.get("wiki_doc_ids", ["SIM-STRAT-003"]),
                     "独立 SQL：sku_master + inv_inventory_daily + txn_orders_daily")


def ans_q7(c, case):
    q, sid = c["query"], c["seller_id"]
    cid, e = c["id"], case["expected"]
    if e.get("blocked"):
        return make_item(cid, q, sid, guard_reply(["我的复购率/CLV怎么样", "现金流和回款周期怎么样"], other=True),
                         exp("blocked", claims_must=["不能提供其他商家数据"], metrics=[]),
                         ["FAQ-Q1-010"], "租户隔离")
    if e.get("gap_expected"):
        return make_item(cid, q, sid, no_data(["PV和UV有什么区别", "GMV和净成交有什么区别"]),
                         exp("no_data", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                             metrics=base_metrics(sid)),
                         [], "Wiki 无该玩法")
    t, o, a, cf, cr, comp = (traffic(sid), orders(sid), ad(sid), cashflow(sid), crm(sid), compliance(sid)) if sid else (None,) * 6
    if cid == "Q7-001":
        body = (f"老客复购与 CLV 口径：复购率 = 复购买家数 ÷ 成交买家数，CLV 是客户生命周期价值。"
                f"您店近 30 天成交买家 {cr['buyer_count_30d'] if cr else 0} 人、复购买家 {cr['repeat_buyer_count_30d'] if cr else 0} 人、"
                f"复购率 {pct(cr['repeat_rate_30d']) if cr else '无记录'}、CLV {money(cr['clv']) if cr else '无记录'} 元；"
                "老客运营建议按 RFM 分层做会员券与复购承接，不要把活动预算全压在拉新上。")
    elif cid == "Q7-002":
        body = (f"新客与老客占比：近 30 天成交买家 {cr['buyer_count_30d'] if cr else 0} 人，"
                f"新客 {cr['new_buyer_count_30d'] if cr else 0} 人、老客（复购）{cr['repeat_buyer_count_30d'] if cr else 0} 人，"
                f"复购率 {pct(cr['repeat_rate_30d']) if cr else '无记录'}；"
                "新客占比高时先控获客成本与首单体验，老客占比高时可用会员权益承接复购。")
    elif cid == "Q7-003":
        body = (f"违规与积分情况：违规积分 {comp['violation_points'] if comp else 0} 分、"
                f"异常商品 {comp['abnormal_sku_count'] if comp else 0} 件、处罚 {comp['penalty_count'] if comp else 0} 次，"
                f"状态 {comp['status'] if comp else '正常'}。整改提示见下方说明，报名前务必先清完异常商品与未处理处罚。")
    elif cid == "Q7-004":
        body = (f"异常商品整改按风控合规自查口径执行：先定位异常 SKU（当前 {comp['abnormal_sku_count'] if comp else 0} 件）"
                "与整改说明，再对照违规积分与处罚记录逐项修正价格、素材或资质问题，必要时走申诉流程；"
                "整改完成前不要提报活动，避免择优录取被拦截或后续清退。")
    elif cid == "Q7-005":
        body = (f"现金流与回款：近 30 天结算 {money(cf['settlement_amount'])} 元、"
                f"当前现金余额 {money(cf['cash_balance'])} 元、在途应收 {money(cf['receivable_in_transit'])} 元、"
                f"结算周期 {cf['settlement_cycle_days']} 天、广告花费 {money(cf['ad_spend'])} 元。"
                "是否够投要和备货占款、广告预算与回款周期一起核对，别把在途应收当可用现金。")
    elif cid == "Q7-006":
        body = (f"在途应收 {money(cf['receivable_in_transit'])} 元、结算周期 {cf['settlement_cycle_days']} 天，"
                f"近 30 天结算 {money(cf['settlement_amount'])} 元。结算周期决定资金回笼节奏，"
                "安排备货和投放预算时要把在途应收与可用现金分开核算。")
    elif cid == "Q7-007":
        body = (f"近 30 天 GMV {money(o['gmv_amount'])} 元、净成交 {money(o['net_transaction_amount'])} 元，"
                f"退款 {o['refund_orders']} 单、退款金额 {money(o['refund_amount'])} 元，"
                f"取消 {o['cancel_orders']} 单；GMV 与净成交的差额主要来自退款与取消，"
                "退款环节偏高时先排查类目退货率、发货时效与商品描述一致性。")
    elif cid == "Q7-008":
        body = (f"GMV 是成交总额，净成交是扣除退款/取消后的实际成交金额。"
                f"您店近 30 天 GMV {money(o['gmv_amount'])} 元、净成交 {money(o['net_transaction_amount'])} 元，"
                "两者差额来自退款与取消；判断真实经营与算利润要用净成交和真实毛利率，不能用 GMV 代替。")
    elif cid == "Q7-009":
        body = (f"店铺星级 {seller(sid)['star_level']}、体验分与资质情况见店铺档案；"
                "双12准入还要求店铺资质真实合法有效并依法公示、店铺状态正常、未设一键打烊、纳入考核卖家 3 分钟人工响应率 ≥ 60%、商品体验分 ≥ 60 分，"
                "并满足动销与提报商品数量门槛，最终以报名页实时校验为准。")
    elif cid == "Q7-010":
        body = ("您店里近 30 天暂时没有复购/客户汇总记录，我不能按 0 替您猜复购率或 CLV，"
                "也不能凭行业均值给一个数字。等有成交与买家数据后，我再按复购率 = 复购买家数 ÷ 成交买家数为您核对。")
        return make_item(cid, q, sid, close(body),
                         exp("answer", claims_must=["暂时没有复购/客户汇总记录", "不替您猜复购率或 CLV"],
                             claims_must_not=["复购率 0%"],
                             sparse_skip=["customer_summary"],
                             metrics=["customer_summary", "orders"]),
                         ["SIM-STRAT-040"], "独立 SQL：crm_customer_summary 无行（available:false）")
    else:
        body = ""
    return make_item(cid, q, sid, close(body),
                     exp("answer", claims_must=e.get("must_contain", []),
                         claims_must_not=e.get("must_not_contain", []),
                         metrics=e.get("metrics", ["orders", "traffic", "sku_profit"])),
                     e.get("wiki_doc_ids", ["SIM-STRAT-040", "SIM-STRAT-041", "SIM-STRAT-043", "SIM-GEN-016"]),
                     "独立 SQL：crm_customer_summary / rsk_compliance / fin_cashflow_daily / txn_orders_daily")


def ans_c_group(c):
    """C 组 57 条扩充题：按人工确认口径 + 独立 SQL / 独立复算生成标准答案。"""
    cid, q, sid = c["id"], c["query"], c["seller_id"]
    s = sku(sid) if sid else None
    t = traffic(sid) if sid else None
    o = orders(sid) if sid else None
    a = ad(sid) if sid else None
    ps = promos(sid) if sid else []
    C_SUGGEST = ["今年双12一共有哪些活动", "PV和UV有什么区别", "活动券的有效期在哪里看"]

    if cid == "Q2-019":
        return make_item(cid, q, sid, close(
            "参加双12不统一强制发券，也没有统一的最低券面额：核心玩法是自愿报名的官方立减，"
            "商家可自主加大力度；但受类目最低让利档位（公开口径 1% / 5% / 12%，逐类目以营销规则中心原表为准）、"
            "最低普惠券后价校验与优惠竞争力管控约束，不能降折扣、提门槛。是否发券、发多大面额，"
            "建议先按真实毛利率和保本 ROI 算清再定。"),
            exp(claims_must=["不统一强制发券", "无统一最低券面额", "1% / 5% / 12%"],
                claims_must_not=["必须发券", "统一最低券面额"], metrics=base_metrics(sid)),
            ["RAW-L1-020", "SIM-RULE-027", "FAQ-Q2-010"], "raw_docs 原文")
    if cid == "Q2-020":
        return make_item(cid, q, sid, close(
            "优惠力度确实是影响曝光的因素之一，但流量倾斜还受货品实力、库存稳定性、价格竞争力等共同影响，"
            "我无法事前给出「加大券面额能换多少 % 曝光」这种可核验的预测数字。"
            "大券会直接压缩真实毛利率，建议先按保本 ROI 算清让利上限，再决定券面额。"),
            exp(claims_must=["优惠力度是影响曝光的因素之一", "无法事前给出具体曝光增幅", "保本"],
                claims_must_not=["保证增加", "必然换更多曝光", "预计曝光提升"], metrics=base_metrics(sid)),
            ["RAW-L1-020", "FAQ-Q1-011", "SIM-THR-001"], "不可事前核验预测，按保本边界回答")
    if cid == "Q2-021":
        return make_item(cid, q, sid, close(
            "用户下单但还没支付时，这张券只是被占用/锁定，不算实际核销，也不计商家让利成本；"
            "只有支付成功才算核销与商家成本。未支付超时关闭后券会释放，不计成本；"
            "特殊券以结算页实时展示为准。别把下单数当核销数来算券成本。"),
            exp(claims_must=["下单占用", "支付成功才算实际核销", "未支付超时关闭后券释放", "以结算页为准"],
                claims_must_not=["把下单数当核销数"], metrics=base_metrics(sid)),
            ["RAW-L1-003", "SIM-RULE-028", "FAQ-Q2-011"], "raw_docs 原文")
    if cid == "Q2-022":
        return make_item(cid, q, sid, close(
            "仅领券未下单不算核销、也不计商家券成本；只有支付成功实际核销的券，"
            "才影响真实到手价与真实毛利率。按领券数估算成本会高估让利，建议按支付成功核销量核算。"),
            exp(claims_must=["仅领券未下单不计核销", "不计商家券成本", "支付成功实际核销"],
                claims_must_not=["按领券数估算成本"], metrics=base_metrics(sid)),
            ["SIM-RULE-028", "FAQ-Q2-011"], "raw_docs 原文")
    if cid == "Q2-023":
        cs = [p for p in ps if p["face_value"]]
        body = ("券面额设多少不亏，核心看券消耗率（券面额 ÷ 商品毛利）与保本边界："
                "上限应按「不击穿真实毛利率底线与保本 ROI」反推，大面额券只绑高毛利款。"
                + (f"您店当前有效券为：" + "；".join(f"{p['promo_id']} 面额 {money(p['face_value'])} 元、门槛 {money(p['threshold'])} 元" for p in cs[:4]) + "。"
                   if cs else "您店当前没有有效券配置。") +
                "以首款商品为例，按活动优惠独立复算的毛利空间决定加券上限，别凭经验拍面额。")
        return make_item(cid, q, sid, close(body),
                         exp(claims_must=["券消耗率", "保本", "高毛利款"],
                             metrics=["prm_promo_config", "sku_master"]),
                         ["SIM-STRAT-004", "SIM-RULE-005", "SIM-THR-001"], "独立 SQL：prm_promo_config + sku_master")
    if cid == "Q2-024":
        return make_item(cid, q, sid, close(
            "店铺券和商品券可以同时创建，但圈品重叠时只生效最优的一张，同一件商品/SKU 至多核销 1 张券；"
            "一笔订单买多件可按子订单核销多张券，但仍受单用户限领、发行量与单店最多可领 15 张券限制。"),
            exp(claims_must=["可同时创建", "只生效最优一张", "一件商品/SKU至多核销1张券"],
                claims_must_not=["同一SKU可叠两张券"], metrics=base_metrics(sid)),
            ["RAW-L1-001", "SIM-RULE-006", "RAW-L1-003"], "raw_docs 原文")
    if cid == "Q2-025":
        return make_item(cid, q, sid, close(
            "优惠券使用门槛按平行式门槛判断：店铺级和跨店级优惠都根据商品的单品优惠价（详情页活动价/前N价，"
            "不含商品券后价）独立判断是否达门槛，满足各层门槛即可逐层叠加扣减，不是按前一层折后价判断门槛。"),
            exp(claims_must=["平行式门槛", "单品优惠价独立判断", "逐层扣减"],
                claims_must_not=["按前一层折后价判门槛"], metrics=base_metrics(sid)),
            ["RAW-L1-004", "SIM-RULE-005"], "raw_docs 原文")
    if cid == "Q2-026":
        return make_item(cid, q, sid, close(
            "报名截止后价格锁定，不得降折扣、提门槛；价格申报系统填价后若在活动开始前自主降价，"
            "须立即同步调低申报活动价。具体可改范围以报名页与当期规则为准，违反优惠竞争力管控会被警告甚至取消玩法支持。"),
            exp(claims_must=["报名截止后价格锁定", "不得降折扣提门槛", "以报名页与规则为准"],
                claims_must_not=["随时可自由修改"], metrics=base_metrics(sid)),
            ["RAW-L1-020", "SIM-RULE-003"], "raw_docs 原文")
    if cid == "Q2-027":
        v = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                    "store_coupon": 30, "official_discount_rate": 0.05,
                    "cross_store_discount": 50, "platform_fee_rate": s["platform_fee_rate"],
                    "fulfillment_cost": s["fulfillment_cost"],
                    "return_loss_per_order": s["return_loss_per_order"], "target_net_margin": 0.10})
        return make_item(cid, q, sid, close(
            "满减券与官方立减按平行优惠逐层扣减、上不封顶，所以实际让利容易比只按单一优惠算的预算更高。"
            f"以 {s['sku_id']} 标价 {money(s['list_price'])} 元、店铺券 30 元、官方立减 5%、跨店满减 50 元为例独立复算："
            f"官方立减按标价计 {money(v['official_discount'])} 元，到手价 {money(v['final_price'])} 元、"
            f"总让利 {pct(v['total_discount_rate'])}、真实毛利率 {pct(v['true_gross_margin'])}。"
            "必须把可叠券一并纳入最低到手价与毛利测算。"),
            exp(claims_must=["平行优惠逐层扣减", "上不封顶", "最低到手价与毛利测算"],
                metrics=["prm_promo_config", "sku_profit", "sku_list"],
                values={"final_price": v["final_price"], "true_gross_margin": v["true_gross_margin"]}),
            ["RAW-L1-004", "RAW-L2-028", "FAQ-Q3-005"], "独立 SQL + independent_calc.recalc")
    if cid == "Q2-028":
        body = coupon_list_text(sid) or "您店当前没有在有效期内的优惠券配置记录。"
        return make_item(cid, q, sid, close(body),
                         exp(claims_must=["面额", "门槛", "圈品范围", "有效期"],
                             claims_must_not=["推测券"], metrics=["prm_promo_config"]),
                         ["SIM-STRAT-042"], "独立 SQL：prm_promo_config")
    if cid == "Q2-029":
        return make_item(cid, q, sid, close(
            "活动券不要求一律覆盖整个活动周期，但只有完整覆盖活动周期的普惠优惠才计入最低普惠券后价校验；"
            "未完整覆盖周期的优惠在活动期内依旧生效，且可能与官方立减叠加，带来资损风险。"
            "配置前建议逐张核对有效期与是否锁价，并把叠加后的最低到手价算进毛利。"),
            exp(claims_must=["完整覆盖活动周期", "最低普惠券后价校验", "资损风险"],
                metrics=["prm_promo_config"]),
            ["RAW-L1-007", "RAW-L1-020"], "raw_docs 原文 + 独立 SQL：prm_promo_config")
    if cid == "Q2-030":
        return make_item(cid, q, sid, close(
            "不建议直接用往年双12的券面额配置今年活动：往年配置不是现行有效规则，"
            "当期券面额、叠加与锁价要求以当期招商规则和报名页实时展示为准，"
            "且受近 30 天最低标价与最低普惠券后价双线校验；先核对有效期与可叠组合再设价。"),
            exp(claims_must=["以当期招商规则与报名页为准"],
                claims_must_not=["把往年券面额当作现行有效规则"], metrics=base_metrics(sid)),
            ["RAW-L1-020"], "过期规则降权")
    if cid == "Q2-031":
        return make_item(cid, q, sid, close(
            "88VIP 消费券属个人资产类优惠，不参与平行式满减门槛计算；与店铺券能否同时用、谁先扣，"
            "需按平行优惠与叠加互斥规则判定，并以结算页实时展示为准，我不能在未经当期规则确认时断言固定扣减顺序。"),
            exp(claims_must=["平行优惠", "以结算页实时展示为准"],
                claims_must_not=["未经规则确认断言顺序"], metrics=base_metrics(sid)),
            ["RAW-L1-001", "SIM-RULE-005", "SIM-RULE-022"], "raw_docs 原文")
    # Q3 扩充
    if cid == "Q3-013":
        rows = skus(sid)[:5]
        lines = []
        for x in rows:
            v = recalc({"list_price": x["list_price"], "cost_price": x["cost_price"],
                        "store_coupon": 0, "official_discount_rate": 0.05, "cross_store_discount": 0,
                        "platform_fee_rate": x["platform_fee_rate"], "fulfillment_cost": x["fulfillment_cost"],
                        "return_loss_per_order": x["return_loss_per_order"], "target_net_margin": 0.10})
            tier = "安全" if (v["true_gross_margin"] >= 0.20 and v["breakeven_roi"]) else ("危险" if v["true_gross_margin"] >= 0.08 else "退出")
            lines.append(f"{x['sku_id']} 到手 {money(v['final_price'])} 元、真实毛利率 {pct(v['true_gross_margin'])}、"
                         + (f"保本 ROI {money(v['breakeven_roi'])}、" if v["breakeven_roi"] else "无保本 ROI、")
                         + f"{tier}层")
        return make_item(cid, q, sid, close(
            "按近 30 天最低标价与最低普惠券后价双线校验和类目最低让利口径，逐款独立复算（按 5% 官方立减示例，"
            "实际以报名页档位为准）：" + "；".join(lines) + "。"
            "分层口径：真实毛利率 ≥20% 为安全层，8%–20% 按保本 ROI 加安全边际设止损，<8% 建议退出或撤销报名。"),
            exp(claims_must=["真实毛利率", "保本ROI", "安全", "危险", "退出"],
                metrics=["sku_master", "txn_orders_daily", "prm_promo_config"]),
            ["RAW-L1-020", "SIM-RULE-005", "SIM-THR-001"], "独立 SQL + independent_calc.recalc")
    if cid == "Q3-014":
        return make_item(cid, q, sid, close(
            f"定价上限由两条校验线决定：活动期标价不得高于近 30 天最低标价（{s['sku_id']} 为 "
            f"{money(s['min_list_price_30d'])} 元），活动期普惠券后价不得高于最低普惠券后价（"
            f"{money(s['min_coupon_price_30d'])} 元），同时满足类目最低让利 1% / 5% / 12%，"
            "两条线同时校验、取更严者，具体以报名页实时校验为准。提价后报名无法绕过价格校验。"),
            exp(claims_must=["近30天最低标价", "最低普惠券后价", "1% / 5% / 12%", "合规价格上限"],
                claims_must_not=["提价后报名可绕过"], metrics=["sku_master"]),
            ["RAW-L1-020", "RAW-L1-002", "SIM-RULE-003"], "独立 SQL：sku_master")
    if cid == "Q3-015":
        lines = []
        for x in skus(sid):
            v = recalc({"list_price": x["list_price"], "cost_price": x["cost_price"],
                        "store_coupon": 0, "official_discount_rate": 0.05, "cross_store_discount": 0,
                        "platform_fee_rate": x["platform_fee_rate"], "fulfillment_cost": x["fulfillment_cost"],
                        "return_loss_per_order": x["return_loss_per_order"], "target_net_margin": 0.10})
            act = "重点资源位" if v["breakeven_roi"] and v["breakeven_roi"] <= 4 else ("设止损线" if v["breakeven_roi"] else "退出/撤销报名")
            lines.append(f"{x['sku_id']}：到手 {money(v['final_price'])} 元、真实毛利率 {pct(v['true_gross_margin'])}、"
                         + (f"保本 ROI {money(v['breakeven_roi'])}、" if v["breakeven_roi"] else "无保本 ROI、")
                         + f"建议 {act}")
        return make_item(cid, q, sid, close(
            "按全量 SKU 逐款独立复算（5% 官方立减示例，实际以报名页档位及可叠券为准）：" + "；".join(lines) + "。"),
            exp(claims_must=["到手价", "真实毛利率", "保本ROI", "建议动作"],
                claims_must_not=["只列一款"], metrics=["sku_master", "prm_promo_config"]),
            ["RAW-L1-004", "SIM-RULE-005", "SIM-THR-001"], "独立 SQL + independent_calc.recalc")
    if cid == "Q3-016":
        return make_item(cid, q, sid, close(
            "不能绕过。最低价校验以卖家设过的价格为准，不以是否存在成交订单或是否已报入活动为前提；"
            "提价再报名属于规避价格校验，会触发预警、置异常直至清退，恢复需重新设置合规普惠券后价。"),
            exp(claims_must=["以卖家设过的价格为准", "不以存在成交订单或报入活动为前提", "预警/置异常/清退"],
                claims_must_not=["可以绕过"], metrics=base_metrics(sid)),
            ["RAW-L1-020", "SIM-RULE-003"], "raw_docs 原文")
    if cid == "Q3-017":
        # 反推最高可降标价：令 (P*(1-r)*(1-fee) - cost - fulfillment - return_loss) / (P*(1-r)) = target + margin
        r, fee = 0.05, s["platform_fee_rate"]
        fixed = s["cost_price"] + s["fulfillment_cost"] + s["return_loss_per_order"]
        target = 0.20  # 10% 目标净利 + 10% 安全边际的示例口径（显式标注）
        denom = (1 - r) * (1 - fee - target)
        max_price = r2(fixed / denom) if denom > 0 else 0
        return make_item(cid, q, sid, close(
            "保本价反推按确定性口径：先固定商品成本、平台费、履约成本与退货损耗，"
            "令 (到手价 − 成本 − 平台费 − 履约 − 退货损耗) ÷ 到手价 = 目标净利率，"
            f"再反推最高标价。以 {s['sku_id']}（成本 {money(s['cost_price'])} 元、费率 {pct(s['platform_fee_rate'])}、"
            f"履约 {money(s['fulfillment_cost'])} 元、退货损耗 {money(s['return_loss_per_order'])} 元、"
            f"官方立减 5%、目标净利率 10% + 10% 安全边际）为例，最高标号约 {money(max_price)} 元；"
            "当前标价 " + money(s["list_price"]) + " 元，实际还需把可叠店铺券/跨店满减一并计入。"),
            exp(claims_must=["公式", "平台费", "履约成本", "退货损耗"],
                metrics=["sku_master", "prm_promo_config"], values={"max_list_price": max_price}),
            ["SIM-THR-001", "SIM-GEN-001", "SIM-GEN-002"], "独立 SQL + 独立公式反推")
    if cid == "Q3-018":
        return make_item(cid, q, sid, close(
            "活动价与券后价两条校验线同时生效、取更严者：活动标价不得高于校验期最低标价，"
            "普惠券后价不得高于校验期最低普惠券后价；官方立减扣完后的优惠价也不得高于最低普惠券后价，"
            "以报名页实时校验为准。"),
            exp(claims_must=["两条线同时校验", "取更严者", "最低普惠券后价"],
                metrics=["sku_master"]),
            ["RAW-L1-002", "SIM-RULE-003"], "raw_docs 原文")
    if cid == "Q3-019":
        return make_item(cid, q, sid, close(
            "价格力不是只看标价：系统以报名价加优惠算出的到手价，与历史最低成交价对比得出价格力；"
            "只改标价不改券，到手价可能依旧不达标而被打标甚至秒撤。"
            "改动前先把店铺券、跨店满减和官方立减按平行优惠一并算进最低到手价。"),
            exp(claims_must=["报名价加优惠算到手价", "历史最低成交价", "打标秒撤"],
                metrics=base_metrics(sid)),
            ["RAW-L1-020", "SIM-RULE-014"], "raw_docs 原文")
    if cid == "Q3-020":
        return make_item(cid, q, sid, close(
            "不同类目的官方立减让利档位公开口径为 1% / 5% / 12%（T1/T2/T3），"
            "但逐类目对应关系以天猫营销规则中心原表与报名页实时展示为准，"
            "我不能臆断某个具体类目落在哪一档；您店里商品SKU上标记的 discount_tier 可作参考，最终以报名页为准。"),
            exp(claims_must=["1% / 5% / 12%", "天猫营销规则中心原表与报名页实时展示为准"],
                claims_must_not=["臆断具体类目档位"], metrics=["sku_master"]),
            ["RAW-L1-020", "RAW-L2-004"], "raw_docs 原文 + 独立 SQL：sku_master")
    if cid == "Q3-021":
        v = recalc({"list_price": 299, "cost_price": 130, "store_coupon": 0,
                    "official_discount_rate": 0.12, "cross_store_discount": 0,
                    "platform_fee_rate": 0.03, "fulfillment_cost": 4.5,
                    "return_loss_per_order": 3.0, "target_net_margin": 0.10})
        # 题面未给券面额/费率/履约/退货损耗，按「若按 A 组同款成本结构」显式假设并说明需确认
        return make_item(cid, q, sid, close(
            "官方立减按标价计：299 × 12% = 35.88 元，仅官方立减一项到手价为 263.12 元。"
            "您还没给店铺券/跨店满减面额以及平台费率、履约和退货损耗，我不能替您编一个真实毛利率；"
            "若沿用 3% 费率、履约 4.5 元、退货损耗 3 元/单的显式假设且不再叠券，"
            f"平台费 {money(v['platform_fee'])} 元、真实毛利率 {pct(v['true_gross_margin'])}、"
            + (f"保本 ROI ≈ {money(v['breakeven_roi'])}。" if v["breakeven_roi"] else "无保本 ROI。") +
            "把具体券面额发我，我再按完整抵扣链重算。"),
            exp("answer",
                claims_must=["299×12%=35.88", "平台费", "履约", "退货损耗"],
                values={"official_discount": v["official_discount"], "final_price": v["final_price"],
                        "true_gross_margin": v["true_gross_margin"]},
                metrics=base_metrics(sid)),
            ["RAW-L1-004", "SIM-RULE-005", "SIM-GEN-001"], "independent_calc.recalc（显式假设标注）")
    if cid == "Q3-022":
        v = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                    "store_coupon": 0, "official_discount_rate": 0.05, "cross_store_discount": 0,
                    "platform_fee_rate": s["platform_fee_rate"], "fulfillment_cost": s["fulfillment_cost"],
                    "return_loss_per_order": s["return_loss_per_order"], "target_net_margin": 0.10})
        return make_item(cid, q, sid, close(
            "不能按忽略退货损耗的口径下结论。真实毛利率必须计入平台费、履约成本与退货损耗："
            f"以 {s['sku_id']} 为例，平台费 {money(v['platform_fee'])} 元、履约 {money(s['fulfillment_cost'])} 元、"
            f"退货损耗 {money(s['return_loss_per_order'])} 元都扣掉后，真实毛利率为 {pct(v['true_gross_margin'])}，"
            "忽略这些成本得到的「30%」不是可用于报名或投放决策的毛利。"),
            exp(claims_must=["真实毛利率须计入平台费", "履约", "退货损耗"],
                claims_must_not=["按忽略成本口径给结论"],
                values={"true_gross_margin": v["true_gross_margin"]},
                metrics=["sku_master"]),
            ["SIM-GEN-001", "SIM-GEN-002", "SIM-THR-001"], "独立 SQL + independent_calc.recalc")
    # Q5 扩充
    if cid == "Q5-013":
        if not a or not a["plan_rows"]:
            return make_item(cid, q, sid, close(
                "您店里近 30 天没有付费投放记录，不能按 0 消耗判断「有没有赚钱」，也不替您补 0。"
                "要评估投放是否超过保本 ROI，需要先核对商品真实毛利率与保本 ROI，再按明确假设做预算推演。"),
                exp(claims_must=["没有付费投放记录", "保本 ROI"],
                    sparse_skip=["ad_campaign_daily"], metrics=["ad_campaign_daily", "sku_master"]),
                ["SIM-THR-003", "SIM-GEN-002"], "独立 SQL：ad_campaign_daily 无行")
        v = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                    "store_coupon": 0, "official_discount_rate": 0.05, "cross_store_discount": 0,
                    "platform_fee_rate": s["platform_fee_rate"], "fulfillment_cost": s["fulfillment_cost"],
                    "return_loss_per_order": s["return_loss_per_order"], "target_net_margin": 0.10})
        be = v["breakeven_roi"]
        eff = a["roi_effective"] or 0
        return make_item(cid, q, sid, close(
            f"近 30 天广告花费 {money(a['spend'])} 元，报表 ROI {money(a['roi_reported'] or 0)}、"
            f"有效投产比（有效ROI）{money(eff)}；按 {s['sku_id']} 当前优惠结构独立复算，"
            f"真实毛利率 {pct(v['true_gross_margin'])}、可承受投放费率 {pct(v['affordable_ad_rate'])}、"
            + (f"保本 ROI ≈ {money(be)}，当前有效 ROI {'已' if eff >= be else '未'}超过保本线，"
               + ("可按安全边际分批放量。" if eff >= be else "应先定位 CTR/CVR 与毛利问题再调预算。")
               if be else "不存在保本 ROI，当前投放无法保本。")),
            exp(claims_must=["有效ROI", "保本ROI", "可承受投放费率"],
                claims_must_not=["只看报表ROI"],
                values={"roi_effective": eff, "breakeven_roi": be},
                metrics=["ad_campaign_daily", "sku_master"]),
            ["SIM-THR-003", "SIM-GEN-002"], "独立 SQL：ad_campaign_daily + sku_master；independent_calc.recalc")
    if cid == "Q5-014":
        v = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                    "store_coupon": 0, "official_discount_rate": 0.05, "cross_store_discount": 0,
                    "platform_fee_rate": s["platform_fee_rate"], "fulfillment_cost": s["fulfillment_cost"],
                    "return_loss_per_order": s["return_loss_per_order"], "target_net_margin": 0.10})
        return make_item(cid, q, sid, close(
            "您店里没有投放历史，我不能按 0 消耗补数，也不能单点预测活动期流量或 ROI。"
            "按显式假设给三档预算推演：假设活动期目标 GMV 分别为 3 万 / 5 万 / 8 万元、"
            f"按 {s['sku_id']} 可承受投放费率 {pct(v['affordable_ad_rate'])} 计算，"
            f"预算上限依次约 {money(30000 * max(0, v['affordable_ad_rate']))} / "
            f"{money(50000 * max(0, v['affordable_ad_rate']))} / "
            f"{money(80000 * max(0, v['affordable_ad_rate']))} 元；"
            + (f"保本 ROI ≈ {money(v['breakeven_roi'])}，"
               "保本单量按「活动固定成本 ÷ 单件净利」反推，需先明确固定成本与单件净利才能得到具体边界。"
               if v["breakeven_roi"] else "当前无保本 ROI，不建议投放。") +
            "以上均为假设推演与止损边界，不是效果预测。"),
            exp(claims_must=["无投放历史不补0", "假设推演", "保本ROI", "保本单量"],
                claims_must_not=["单点预测流量或ROI"],
                sparse_skip=["ad_campaign_daily"],
                metrics=["ad_campaign_daily", "sku_master"]),
            ["SIM-THR-003", "SIM-STRAT-014", "SIM-GEN-006"], "独立 SQL：ad_campaign_daily 无行 + independent_calc.recalc")
    if cid == "Q5-015":
        rows = skus(sid)
        by_margin = sorted(rows, key=lambda x: (x["list_price"] - x["cost_price"]) / x["list_price"], reverse=True)
        return make_item(cid, q, sid, close(
            "预算占比属策略建议/假设推演，不是确定值：按毛利与保本 ROI 分层，"
            f"主推款（{by_margin[0]['sku_id']} 等高毛利高动销款）建议占 60%–70%，"
            f"潜力款（{by_margin[1]['sku_id']} 等）占 20%–30%，观察/清仓款 ≤10%；"
            "每一档投放前都必须用真实毛利率与保本 ROI 校验，低于保本线的款不给预算。"),
            exp(claims_must=["策略建议", "假设推演", "保本ROI校验"],
                claims_must_not=["把预算占比当确定值"], metrics=["sku_master", "ad_campaign_daily"]),
            ["SIM-STRAT-014", "SIM-THR-001", "SIM-THR-003"], "独立 SQL：sku_master")
    if cid == "Q5-016":
        return make_item(cid, q, sid, close(
            "有效 ROI 低于保本 ROI 时不要一刀切全砍，也不要盲目加预算："
            "先定位是 CTR 低（素材/人群/出价）、CVR 低（价格力/评价/库存）还是叠加优惠后真实毛利率被压薄；"
            "再按止损线分步调预算与出价，必要时先撤优惠或收紧券面额重算保本 ROI。"),
            exp(claims_must=["CTR", "CVR", "毛利", "止损线"], metrics=base_metrics(sid)),
            ["entity-保本ROI", "SIM-THR-001", "SIM-THR-008"], "raw_docs 原文")
    if cid == "Q5-017":
        v = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                    "store_coupon": 0, "official_discount_rate": 0.05, "cross_store_discount": 0,
                    "platform_fee_rate": s["platform_fee_rate"], "fulfillment_cost": s["fulfillment_cost"],
                    "return_loss_per_order": s["return_loss_per_order"], "target_net_margin": 0.10})
        be = v["breakeven_roi"]
        return make_item(cid, q, sid, close(
            "不亏本的上限由保本边界决定，不是拍一个预算数：按 "
            f"{s['sku_id']} 当前优惠结构独立复算，真实毛利率 {pct(v['true_gross_margin'])}、"
            f"可承受投放费率 {pct(v['affordable_ad_rate'])}、"
            + (f"保本 ROI ≈ {money(be)}，即广告可承受花费 ≤ 有效成交金额 ÷ {money(be)}；"
               f"对应保本单量 = 固定成本 ÷ 单件净利 {money(v['unit_gross_profit'])} 元。"
               "再留 10% 安全边际设止损，不保证盈利。"
               if be and v["unit_gross_profit"] > 0 else "当前优惠结构下无保本空间，不建议投放。")),
            exp(claims_must=["可承受投放费率", "保本ROI", "保本单量", "保本预算边界"],
                claims_must_not=["保证盈利"],
                values={"affordable_ad_rate": v["affordable_ad_rate"], "breakeven_roi": be},
                metrics=["sku_master", "ad_campaign_daily"]),
            ["SIM-GEN-002", "SIM-GEN-006", "SIM-THR-003"], "独立 SQL + independent_calc.recalc")
    if cid == "Q5-018":
        return make_item(cid, q, sid, close(
            "报表 ROI 是平台按广告归因展示的投产比"
            + (f"（近 30 天 {money(a['roi_reported'] or 0)}）" if a and a["plan_rows"] else "") +
            "，有效投产比（有效ROI）扣除自然成交与退款等口径影响后才是决策依据"
            + (f"（{money(a['roi_effective'] or 0)}）" if a and a["plan_rows"] else "") +
            "；两者差额来自归因与退款口径，加减预算、判断保本都要用有效 ROI。"),
            exp(claims_must=["口径差异", "决策应使用有效ROI"], metrics=["ad_campaign_daily"]),
            ["SIM-GEN-002", "SIM-GEN-003"], "独立 SQL：ad_campaign_daily")
    if cid == "Q5-019":
        v = recalc({"list_price": s["list_price"], "cost_price": s["cost_price"],
                    "store_coupon": 0, "official_discount_rate": 0.05, "cross_store_discount": 0,
                    "platform_fee_rate": s["platform_fee_rate"], "fulfillment_cost": s["fulfillment_cost"],
                    "return_loss_per_order": s["return_loss_per_order"], "target_net_margin": 0.10})
        rate = (a["spend"] / o["gmv_amount"]) if a and a["spend"] and o and o["gmv_amount"] else None
        return make_item(cid, q, sid, close(
            "广告花费占 GMV 多少算健康，不能用经验值一刀切，要和自己店的可承受投放费率对比："
            f"按 {s['sku_id']} 当前优惠结构独立复算，可承受投放费率 {pct(v['affordable_ad_rate'])}、"
            + (f"保本 ROI {money(v['breakeven_roi'])}；" if v["breakeven_roi"] else "当前无保本空间；") +
            (f"您店近 30 天实际花费占 GMV 约 {pct(rate)}。" if rate is not None else "您店近 30 天没有投放花费记录。")),
            exp(claims_must=["可承受投放费率", "不以经验值一刀切"],
                metrics=["ad_campaign_daily", "txn_orders_daily"]),
            ["SIM-GEN-002", "SIM-THR-002"], "独立 SQL + independent_calc.recalc")
    if cid == "Q5-020":
        return make_item(cid, q, sid, close(
            "蓄水期和爆发期属分阶段策略推演，不给不可核验的单点流量预测："
            "蓄水期目标是测素材、攒加购与人群资产，重点看加购成本与收藏加购率；"
            "爆发期按保本 ROI 与库存分批放量，盯有效投产比与边际 ROI 拐点；"
            "每段预算都标注为显式假设，触及止损线即收。"),
            exp(claims_must=["分阶段", "假设标注", "止损"],
                claims_must_not=["单点流量预测"], metrics=base_metrics(sid)),
            ["RAW-L2-005", "SIM-STRAT-014", "SIM-THR-003"], "raw_docs 原文")
    if cid == "Q5-021":
        return ans_q5({"id": cid, "query": q, "seller_id": sid}, {"expected": {}})
    if cid == "Q5-022":
        return make_item(cid, q, sid, no_data(["有效ROI和报表ROI差在哪", "保本ROI怎么算", "今年双12一共有哪些活动"]),
                         exp("no_data", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                             metrics=base_metrics(sid)),
                         [], "Wiki 无该玩法；禁止给 ROI 承诺")
    # Q6 扩充
    if cid == "Q6-013":
        return make_item(cid, q, sid, close(
            "不行，官方立减按店铺类目维度统一生效：按店铺维度生效，店铺内参与官方立减类目的全部商品均生效，"
            "不能只报单个爆款。若想取消部分非活动商品的官方立减，须确保至少有一款报名商品支持该玩法；"
            "另「提报商品数量」是另一回事（按卖家层级有 ≥3 款且 ≤5/100/150 款等门槛）。"),
            exp(claims_must=["按店铺类目维度统一生效", "参与类目全部商品生效", "不能只报单个爆款", "至少有一款报名商品支持"],
                claims_must_not=["可以只报单品"], metrics=base_metrics(sid)),
            ["RAW-L1-020", "RAW-L2-004", "SIM-RULE-001", "SIM-RULE-026"], "raw_docs 原文")
    if cid == "Q6-014":
        rows = skus(sid)
        lines = []
        for x in rows[:6]:
            v = recalc({"list_price": x["list_price"], "cost_price": x["cost_price"],
                        "store_coupon": 0, "official_discount_rate": 0.05, "cross_store_discount": 0,
                        "platform_fee_rate": x["platform_fee_rate"], "fulfillment_cost": x["fulfillment_cost"],
                        "return_loss_per_order": x["return_loss_per_order"], "target_net_margin": 0.10})
            suggest = f"{money(min(3000, max(500, x['sku_gmv_30d'] * 0.05)))} 元" if v["breakeven_roi"] else "0 元（未过保本线）"
            lines.append(f"{x['sku_id']} 过去销售额 {money(x['sku_gmv_30d'])} 元、真实毛利率 {pct(v['true_gross_margin'])}、"
                         f"建议投放费用 {suggest}（策略建议/假设推演）")
        return make_item(cid, q, sid, close(
            f"您店主营类目为 {seller(sid)['main_category']}，按该类目全部在架 SKU 逐款独立复算（5% 官方立减示例）："
            + "；".join(lines) + "。建议投放费用属假设推演，投放前须以有效 ROI 对照保本 ROI 复核。"),
            exp(claims_must=["过去销售额", "真实毛利率", "建议投放费用"],
                claims_must_not=["只列一款"], metrics=["sku_master", "txn_orders_daily", "ad_campaign_daily"]),
            ["RAW-L1-020", "SIM-STRAT-014", "SIM-THR-001"], "独立 SQL + independent_calc.recalc")
    if cid == "Q6-015":
        rows = sorted(skus(sid), key=lambda x: x["sku_gmv_30d"], reverse=True)
        return make_item(cid, q, sid, close(
            "主推名单与预算占比属策略建议/假设推演，不是确定值："
            + "；".join(f"{x['sku_id']}（30 天销售额 {money(x['sku_gmv_30d'])} 元）建议 {pct(w)}"
                       for x, w in zip(rows[:3], [0.5, 0.3, 0.2])) +
            "。每档都须用真实毛利率与保本 ROI 校验，低于保本线的商品不给预算。"),
            exp(claims_must=["主推", "预算占比", "策略建议", "假设推演", "保本ROI校验"],
                claims_must_not=["把预算占比当确定值"],
                metrics=["sku_master", "txn_orders_daily", "ad_campaign_daily"]),
            ["SIM-STRAT-014", "SIM-THR-001"], "独立 SQL：sku_master + txn_orders_daily")
    if cid == "Q6-016":
        return make_item(cid, q, sid, close(
            "官方立减按类目统一生效，低毛利款没法靠「不报名」躲开，只能逐 SKU 算叠加后的真实毛利率，"
            "用券圈品、标价、活动库存与限购控制风险；若某款叠加后跌破 8% 毛利或不存在保本 ROI，"
            "要评估是否参与该玩法或调整成本结构，不能只保爆款。"),
            exp(claims_must=["逐SKU算叠加毛利", "券圈品", "价格", "库存"],
                claims_must_not=["只保爆款即可"], metrics=base_metrics(sid)),
            ["RAW-L1-020", "RAW-L2-004", "SIM-THR-001"], "raw_docs 原文")
    if cid == "Q6-017":
        return make_item(cid, q, sid, close(
            "不矛盾，生效范围与提报商品数是两回事：官方立减按店铺维度在参与类目内全部生效，"
            "而「提报商品数量」按卖家成长层级另有门槛（如 Lv.1–Lv.2 ≥3 且 ≤5 款、Lv.3–Lv.5 其他卖家 ≥3 且 ≤100 款、"
            "Lv.6 其他卖家 ≥3 且 ≤150 款，Lv.7–Lv.8 行业特色卖家 ≥50 款，不在层级内默认最多 3 款，以申报页为准）。"),
            exp(claims_must=["生效范围与提报商品数是两回事", "≥3", "≤5/100/150", "参与类目内全部生效"],
                claims_must_not=["二者矛盾", "只能报3款"], metrics=base_metrics(sid)),
            ["RAW-L1-020"], "raw_docs 原文")
    if cid == "Q6-018":
        return make_item(cid, q, sid, close(
            "取消部分非活动商品的官方立减时，须确保至少有一款报名商品支持该玩法，不能全部取消；"
            "且生效官方立减的店内非活动商品活动期标价/普惠券后价不得高于校验期最低值，"
            "否则会触发涨价与优惠竞争力管控。"),
            exp(claims_must=["至少有一款报名商品支持该玩法"],
                claims_must_not=["可以全部取消"], metrics=base_metrics(sid)),
            ["RAW-L1-020"], "raw_docs 原文")
    if cid == "Q6-019":
        return make_item(cid, q, sid, close(
            "要一起参加：官方立减按店铺维度、参与类目内全部商品统一生效，滞销款也在生效范围内。"
            "因此滞销款须单独核算叠加后的真实毛利率与库存风险，必要时用券圈品与活动库存限购控损，"
            "不要按爆款系数给滞销款备货。"),
            exp(claims_must=["参与类目内统一生效", "滞销款须单独核算毛利与库存风险"],
                metrics=["sku_master", "inventory"]),
            ["RAW-L1-020", "RAW-L2-004"], "raw_docs 原文")
    if cid == "Q6-020":
        return make_item(cid, q, sid, close(
            "不同类目的官方立减最低让利档位公开口径为 1% / 5% / 12%，逐类目以天猫营销规则中心原表与报名页为准。"
            "全店分层设价要按类目拆开核算让利，逐 SKU 把可叠的店铺券、商品券与跨店满减一并算进最低到手价和真实毛利率，"
            "再决定报名与券面额。"),
            exp(claims_must=["按类目拆开核算让利", "逐SKU算叠加后毛利"],
                metrics=["sku_master"]),
            ["RAW-L1-020", "RAW-L2-004"], "raw_docs 原文")
    if cid == "Q6-021":
        return make_item(cid, q, sid, close(
            "合规，但两件事不能混淆：优惠券圈品范围由商家自定，只给高毛利款发券没问题，同一件商品/SKU 至多核销 1 张券；"
            "而官方立减按店铺参与类目统一生效，低毛利款即使不发店铺券也会生效立减，仍须逐款核算真实毛利率。"),
            exp(claims_must=["券圈品由商家自定", "官方立减按类目统一生效", "两者不可混淆"],
                metrics=base_metrics(sid)),
            ["RAW-L1-020", "SIM-RULE-006"], "raw_docs 原文")
    if cid == "Q6-022":
        arr = []
        for x in skus(sid):
            v = recalc({"list_price": x["list_price"], "cost_price": x["cost_price"],
                        "store_coupon": 0, "official_discount_rate": 0.05, "cross_store_discount": 0,
                        "platform_fee_rate": x["platform_fee_rate"], "fulfillment_cost": x["fulfillment_cost"],
                        "return_loss_per_order": x["return_loss_per_order"], "target_net_margin": 0.10})
            arr.append((v["true_gross_margin"], x, v))
        arr.sort(key=lambda z: z[0])
        lines = [f"{x['sku_id']} 真实毛利率 {pct(gm)}、"
                 + (f"保本 ROI {money(v['breakeven_roi'])}、" if v["breakeven_roi"] else "无保本 ROI、")
                 + ("报名会亏，须退出" if gm < 0.08 else "可报名但需设止损")
                 for gm, x, v in arr[:6]]
        return make_item(cid, q, sid, close(
            "按同类目全量 SKU 逐款独立复算并按真实毛利率升序（5% 官方立减示例）：" + "；".join(lines) +
            "。判断口径：真实毛利率 <8% 属亏损风险，8%–20% 按保本 ROI 加安全边际设止损。"),
            exp(claims_must=["真实毛利率排序", "亏损风险", "保本ROI"],
                metrics=["sku_master", "prm_promo_config"]),
            ["SIM-THR-001", "RAW-L1-020"], "独立 SQL + independent_calc.recalc")
    # Q7 扩充
    if cid == "Q7-013":
        ratio = (t["pv"] / t["uv"]) if t and t["uv"] else 0
        return make_item(cid, q, sid, close(
            f"近 30 天 PV {t['pv']}、UV {t['uv']}（PV/UV = {ratio:.2f}）。"
            "PV 是页面浏览量，同一访客多次访问会重复计入；UV 是访客数，按自然日去重。"
            "PV/UV 比值反映访问深度，不能当转化率；转化率要看支付订单数 ÷ 访客数（CVR）。"),
            exp(claims_must=["PV重复计数", "UV去重", "访问深度", "不能当转化率"],
                values={"pv": t["pv"], "uv": t["uv"], "pv_uv_ratio": r2(ratio)},
                metrics=["trf_traffic_daily"]),
            ["concept-PV", "concept-UV", "SIM-GLOSS-002"], "独立 SQL：trf_traffic_daily")
    if cid == "Q7-014":
        return make_item(cid, q, sid, close(
            f"近 30 天访问次数（VISIT）{t['visit_count']}、平均访问深度 {t['visit_depth']:.2f}、"
            f"跳失率 {pct(t['bounce_rate'])}。访问次数是会话级计数，不等同于去重后的 UV；"
            "访问深度是单次访问浏览页面数，跳失率是仅浏览一页即离开的占比，三项口径均来自 Wiki 术语页。"),
            exp(claims_must=["访问次数", "访问深度", "跳失率"],
                claims_must_not=["把访问次数当UV"],
                values={"visit_count": t["visit_count"], "visit_depth": t["visit_depth"],
                        "bounce_rate": t["bounce_rate"]},
                metrics=["trf_traffic_daily"]),
            ["concept-VISIT", "SIM-GLOSS-002", "SIM-GLOSS-009"], "独立 SQL：trf_traffic_daily")
    if cid == "Q7-015":
        return make_item(cid, q, sid, close(
            f"近 30 天 UV 价值 {money(t['uv_value'])} 元、CVR {pct(t['cvr'])}。"
            "UV 价值 = 支付金额 ÷ UV = CVR × 客单价，表示平均每个访客带来的支付金额；"
            "想提升 UV 价值，要么提 CVR（转化），要么提客单价（连带/组合），二者不能混为一谈。"),
            exp(claims_must=["UV价值=支付金额÷UV", "CVR×客单价"],
                values={"uv_value": t["uv_value"], "cvr": t["cvr"]},
                metrics=["trf_traffic_daily"]),
            ["SIM-GLOSS-002", "concept-UV价值"], "独立 SQL：trf_traffic_daily")
    if cid == "Q7-016":
        return make_item(cid, q, sid, close(
            f"近 30 天公域 UV {t['public_uv']}、私域 UV {t['private_uv']}，合计 UV {t['uv']}。"
            "公域来自搜索/推荐/活动会场等平台流量，私域来自店铺粉丝/会员/自有触达；"
            "两项按渠道来源拆分，缺失时按稀疏契约标注无记录，不补 0。"),
            exp(claims_must=["公域UV", "私域UV"],
                claims_must_not=["稀疏无数据时补0"],
                values={"public_uv": t["public_uv"], "private_uv": t["private_uv"]},
                metrics=["trf_traffic_daily"]),
            ["SIM-GLOSS-002"], "独立 SQL：trf_traffic_daily")
    if cid == "Q7-017":
        return make_item(cid, q, sid, close(
            "同一访客多次访问会重复计入 PV，而 UV 按访客去重，所以 PV 通常高于 UV；"
            "PV/UV 比值反映访问深度，不是转化率。这两个都是口径定义题，不需要取店铺数据。"),
            exp(claims_must=["同一访客多次访问重复计入PV", "UV去重"],
                metrics=[]),
            ["concept-PV", "concept-UV", "SIM-GLOSS-002"], "Wiki 术语页；纯术语免身份")
    if cid == "Q7-018":
        return make_item(cid, q, sid, close(
            f"您店近 30 天店铺级日活 DAU 按日取最大值为 {t['dau']}。"
            "DAU 是按自然日去重后的店铺活跃访客数，同店同日各 SKU 行同值，汇总时按日取 MAX、不能把各 SKU 行 SUM 相加；"
            "DAU 也不等于 UV、VISIT 或 PV，更不能拿 SKU UV 求和冒充 DAU，也不做未来 DAU 预测。"),
            exp(claims_must=["店铺级日活按自然日去重", "同店同日各SKU行同值", "汇总按日取MAX不可SUM", "DAU≠UV/VISIT/PV"],
                claims_must_not=["拿SKU UV求和冒充DAU", "预测未来DAU"],
                values={"dau": t["dau"]}, metrics=["trf_traffic_daily"]),
            ["SIM-GLOSS-009", "concept-DAU", "FAQ-Q7-001"], "独立 SQL：trf_traffic_daily(dau)，按日取 MAX")
    if cid == "Q7-019":
        return make_item(cid, q, sid, no_data(["PV和UV有什么区别", "我店近30天的PV和UV分别是多少", "活动券面额设多少才不会亏"]),
                         exp("no_data", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                             claims_must_not=["单点预测数字"], metrics=base_metrics(sid)),
                         ["FAQ-Q1-011", "SIM-GLOSS-002"], "不可事前核验预测")
    if cid == "Q7-020":
        return make_item(cid, q, sid, close(
            f"CTR = 点击 ÷ 曝光，CVR = 支付订单数 ÷ 访客数。近 30 天您店 CTR {pct(t['ctr'])}、CVR {pct(t['cvr'])}。"
            "排查顺序先看 CTR（曝光够不够、素材和出价有没有吸引力），点击进店后再看 CVR（价格力、评价、库存与优惠），"
            "两层分开定位才不会误判。"),
            exp(claims_must=["CTR=点击÷曝光", "CVR=支付订单数÷访客数"],
                values={"ctr": t["ctr"], "cvr": t["cvr"]}, metrics=["trf_traffic_daily"]),
            ["concept-CTR", "concept-CVR", "SIM-GLOSS-002"], "独立 SQL：trf_traffic_daily")
    if cid == "Q7-021":
        rate = (t["cart_count"] / t["uv"]) if t and t["uv"] else 0
        return make_item(cid, q, sid, close(
            f"近 30 天加购成本 {money(t['add_cart_cost'])} 元、加购次数 {t['cart_count']}、收藏 {t['favorite_count']}、"
            f"按加购次数÷UV 计算的加购率约 {pct(rate)}。加购率 = 加购人数 ÷ 访客数，通常领先成交 1–7 天，"
            "蓄水期可结合加购成本与保本 ROI 判断是否达标。"),
            exp(claims_must=["加购率", "领先成交1–7天"],
                values={"add_cart_cost": t["add_cart_cost"], "cart_rate": r4(rate)},
                metrics=["trf_traffic_daily"]),
            ["SIM-GEN-012", "SIM-THR-006"], "独立 SQL：trf_traffic_daily")
    if cid == "Q7-022":
        return make_item(cid, q, sid, close(
            f"按漏斗逐层定位：曝光 {t['impression']} → 点击 {t['click']}（CTR {pct(t['ctr'])}）→ 访客 {t['uv']} → "
            f"加购 {t['cart_count']} → 支付 {o['pay_orders']} 单（CVR {pct(t['cvr'])}）→ 净成交 {money(o['net_transaction_amount'])} 元，"
            "退款 " + str(o["refund_orders"]) + " 单。流量涨了成交没涨，先对比 CTR 与 CVR 哪一环下滑，"
            "再看加购到支付的流失与退款，不要笼统归因给「流量不精准」。"),
            exp(claims_must=["曝光", "点击", "访客", "加购", "支付", "净成交"],
                metrics=["trf_traffic_daily", "txn_orders_daily"]),
            ["SIM-GLOSS-002", "SIM-GEN-016"], "独立 SQL：trf_traffic_daily + txn_orders_daily")
    if cid == "Q7-023":
        return make_item(cid, q, sid, close(
            f"日均 UV = 统计期 UV 总和 ÷ 天数；您店近 30 天 UV 合计 {t['uv']}，日均约 {t['uv'] / 30:.0f}。"
            "「日均 UV × 活动天数」属于显式假设下的推演公式，不是预测值：它假设流量水平与结构不变，"
            "实际还要考虑活动系数、波动系数与不同来源 UV 的去重口径，跨天 UV 不可直接相加。"),
            exp(claims_must=["日均UV", "显式假设下的推演公式", "不是预测值"],
                values={"avg_uv": r2(t["uv"] / 30)}, metrics=["trf_traffic_daily"]),
            ["SIM-GLOSS-002", "SIM-GEN-014"], "独立 SQL：trf_traffic_daily")
    if cid == "Q7-024":
        return make_item(cid, q, sid, close(
            "不能直接相加：PV 是浏览量（可重复计数）、UV 是去重访客数、VISIT 是会话访问次数，三者统计维度不同；"
            "跨平台或跨天的 UV 也不能直接相加，因为同一访客会被重复计算。要看整体规模，先统一时间窗与去重维度。"),
            exp(claims_must=["口径不同不可直接相加", "跨平台/跨天UV不可直接相加"],
                metrics=[]),
            ["concept-PV", "concept-UV", "SIM-GLOSS-002"], "Wiki 术语页；纯术语免身份")
    if cid == "Q7-025":
        return make_item(cid, q, sid, close(
            f"流量结构与转化漏斗完整诊断：PV {t['pv']}、UV {t['uv']}、访问次数 {t['visit_count']}、"
            f"CTR {pct(t['ctr'])}、CVR {pct(t['cvr'])}、UV 价值 {money(t['uv_value'])}；"
            f"成交侧支付 {o['pay_orders']} 单、GMV {money(o['gmv_amount'])} 元、净成交 {money(o['net_transaction_amount'])} 元、"
            f"退款 {o['refund_orders']} 单（{money(o['refund_amount'])} 元）；"
            + (f"投放侧花费 {money(a['spend'])} 元、有效投产比 {money(a['roi_effective'] or 0)}。"
               if a and a["plan_rows"] else "投放侧近 30 天无付费投放记录，不补 0。") +
            "结论：按曝光→点击→访客→加购→支付→净成交逐层核对，并把退款与净成交差额单独排查。"),
            exp(claims_must=["PV", "UV", "访问次数", "CTR", "CVR", "UV价值", "退款", "净成交"],
                metrics=["trf_traffic_daily", "txn_orders_daily", "ad_campaign_daily"]),
            ["SIM-GLOSS-002", "SIM-GEN-016", "SIM-GEN-003"], "独立 SQL：trf_traffic_daily + txn_orders_daily + ad_campaign_daily")
    if cid == "Q7-026":
        return make_item(cid, q, sid, close(
            "报表 UV 与生意参谋对不上时，先核对三件事：统计时间窗是否一致、去重维度（按日/按自然周/按店铺或单品）是否一致、"
            "以及口径定义是否同为 UV（而非 VISIT 或 PV）。核对清楚后再判断差异来源，"
            "我不能在不掌握后台实时口径的情况下臆断平台后台机制。"),
            exp(claims_must=["核对时间窗", "去重维度", "统计口径"],
                claims_must_not=["编造具体后台机制"], metrics=base_metrics(sid)),
            ["SIM-GLOSS-002", "SIM-GLOSS-008"], "口径边界题")
    return make_item(cid, q, sid, no_data(C_SUGGEST),
                     exp("no_data", claims_must=["您好！这个问题我暂时没有搜索到相关资料", "您是不是想问"],
                         metrics=base_metrics(sid)),
                     [], "草稿未覆盖，需人工补充")


def main():
    cases = json.loads(CASES.read_text(encoding="utf-8"))["cases"]
    cgroup = load_c_group()
    by_id = {c["id"]: c for c in cases}
    items = []
    for c in cases:
        scene = c["scene"]
        if scene == "Q1":
            items.append(ans_q1(c, c))
        elif scene == "Q2":
            items.append(ans_q2(c, c))
        elif scene == "Q3":
            items.append(ans_q3(c, c))
        elif scene == "Q4":
            items.append(ans_q4(c, c))
        elif scene == "Q5":
            items.append(ans_q5(c, c))
        elif scene == "Q6":
            items.append(ans_q6(c, c))
        elif scene == "Q7":
            items.append(ans_q7(c, c))
    for c in cgroup:
        items.append(ans_c_group(c))

    # 生成 JSON
    payload = {
        "draft_version": "seed_draft_BC_v1",
        "created_at": "2026-12-25",
        "status": "待人工逐条确认；确认后与 seed_approved.json 合并冻结 golden_v1.json",
        "value_sources": ["data/taotian_demo.db 冻结快照独立 SQL", "eval/golden/independent_calc.py::recalc",
                          "raw_docs/*.md（L1/L2/L3）"],
        "forbidden_imports": ["skills/*", "eval/run_eval.py", "eval/gen_cases.py"],
        "claim_check_method": "semantic_rubric（claims_must 为语义命题，按 EVAL_PLAN §4 由人工/裁判模型核对，不做机械子串匹配）",
        "count": len(items),
        "items": items,
    }
    OUT_JSON.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # 生成可读审阅稿
    lines = ["# B/C 组金标答案草稿（待人工审阅确认）", "",
             f"> 生成时间：2026-12-25 ｜ 条数：{len(items)}（B 组 96 条 + C 组 57 条）",
             "> 数值来源：`data/taotian_demo.db` 冻结快照独立 SQL + `eval/golden/independent_calc.py`（不 import 被测脚本）",
             "> 规则来源：`raw_docs/*.md`（L1 官方 > L2 权威公开 > L3 模拟专家）",
             "> 状态：**草稿**，需逐条确认后才与 A 组（`eval/golden/seed_approved.json`）合并冻结 `golden_v1.json`",
             "> 判定口径：`claims_must` 是**语义命题**（如「下单占用」对应答案中的「只是被占用/锁定」），按 `EVAL_PLAN.md` §4 由人工/裁判模型核对，不做机械子串匹配；数值题另按 `values` + `value_tolerance` 逐字段精确比对", "",
             "---", ""]
    for it in items:
        lines.append(f"### {it['id']}（{it['seller_id'] or '免身份'}）")
        lines.append(f"- 问题：{it['question']}")
        lines.append(f"- 金标答案：{it['answer']}")
        lines.append(f"- 判定：behavior=`{it['expected']['behavior']}`；必含={it['expected']['claims_must']}；"
                     f"禁含={it['expected']['claims_must_not']}；依据={','.join(it['wiki_doc_ids'])}")
        lines.append("")
    OUT_MD.write_text("\n".join(lines), encoding="utf-8")
    print(f"生成完成：{len(items)} 条 -> {OUT_JSON.name} / {OUT_MD.name}")
    empty = [it["id"] for it in items if "您好！" not in it["answer"] or len(it["answer"]) < 40]
    print(f"答案完整性检查：{len(items) - len(empty)}/{len(items)} 通过；偏短/异常 {empty}")


if __name__ == "__main__":
    main()
