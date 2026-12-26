"""输出门禁（Skill v2 · P0-3 / P2-10）。

最后一道出口校验：任何进入商家可见 `reply` 的文本都必须通过本模块。
职责：
  1. 拦截内部标签、文档编号、内部表名与实现信息泄露；
  2. 纯规则题（plan.no_sql）禁止出现店铺经营数值与在档配置；
  3. 拦截未通过口径守卫的 SKU 行合计冒充店铺去重指标的表述；
  4. 记录 violations 到 developer，不进入商家正文。
"""
from __future__ import annotations

import re

INTERNAL_PATTERNS = [
    (r"\[(?:WIKI|SQL|CALC)\s*:", "内部溯源标签"),
    (r"\b(?:RAW-L[123]-\d{3}|SIM-[A-Z]+-\d{3})\b", "内部文档编号"),
    (r"(脚本路由|兜底回复|developer\.|citations|agent_orchestrator|pricing_calc|mysql_cli)", "内部实现信息"),
    (r"\b(?:trf_traffic_daily|mch_sellers|txn_orders_daily|prm_promo_config|"
     r"ad_campaign_daily|fin_cashflow_daily|sku_master|inv_inventory_daily|"
     r"crm_customer_summary|rsk_compliance|price_history_daily|live_session_daily|"
     r"cnt_content_daily|content_daily)\b", "内部表名"),
    (r"(按\s*SKU\s*行合计|SKU\s*行合计口径|SKU\s*UV\s*合计)", "未通过口径守卫的 SKU 行合计"),
    (r"(?<!\w)(?:L1|L2|L3)\s*(?:官方|经验|口径|阈值)(?!\w)", "内部来源分层"),
]

# 纯规则题不得出现的店铺经营数值信号
SHOP_DATA_PATTERNS = [
    (r"¥\s*\d[\d,]*\.\d{2}", "店铺金额"),
    (r"(?:体验分|响应率|退款率|违规积分|在档|已锁定|近\s*30\s*天\s*(?:GMV|成交|销量|退款))\s*[是为：:]?\s*\d", "店铺经营指标"),
    (r"(?:GMV|净成交|现金余额|可用资金)\s*[¥￥]\s*\d", "店铺经营数值"),
    (r"(?:S\d{4}-SKU\d{2}).{0,20}(?:标价|销量|库存|毛利率)", "店铺 SKU 明细"),
]


def _meaningful_line(line: str) -> bool:
    s = line.strip()
    return bool(s) and not s.startswith("|") and s not in {"---", "---|"}


def guard_reply(reply: str, slots: dict, plan: dict | None = None,
                evidence: dict | None = None) -> dict:
    """校验并清洗商家可见回答；返回 {ok, violations, clean_reply, blocked}。"""
    plan = plan or {}
    text = reply or ""
    violations = []
    for pat, label in INTERNAL_PATTERNS:
        if re.search(pat, text, re.I):
            violations.append({"type": "internal_leak", "label": label, "pattern": pat})
    # 纯参数算例虽不取店铺库，但允许输出算出的金额，不属于「纯规则题禁店铺数值」
    no_sql = bool(((slots.get("pure_rule") or slots.get("q1_topic")) and not slots.get("q1_mixed"))
                  or (plan.get("no_sql") and not plan.get("param_calc") and not slots.get("param_case")))
    # 纯规则算例（0元单分摊 / 参数算例）允许出现假设金额，不属于店铺经营数据
    example_rule = bool({"zero_order_allocation", "param_calc"} & set(slots.get("sub_intents") or []))
    if no_sql and not example_rule:
        for pat, label in SHOP_DATA_PATTERNS:
            if re.search(pat, text, re.I):
                violations.append({"type": "rule_question_shop_data", "label": label, "pattern": pat})
    if not violations:
        return {"ok": True, "violations": [], "clean_reply": text, "blocked": False}

    # 剔除命中内部泄露或越权数据的行；表格整段若含违规行则一并剔除
    lines = text.splitlines()
    keep = []
    for line in lines:
        bad = any(re.search(p, line, re.I) for p, _ in INTERNAL_PATTERNS)
        if no_sql:
            bad = bad or any(re.search(p, line, re.I) for p, _ in SHOP_DATA_PATTERNS)
        if not bad:
            keep.append(line)
    cleaned = "\n".join(keep).strip()
    # 纯规则题若剔除后仍残留店铺数值，或正文已被掏空，则降级为安全兜底
    if no_sql and not example_rule and cleaned and any(re.search(p, cleaned, re.I) for p, _ in SHOP_DATA_PATTERNS):
        cleaned = ""
    if len(cleaned) < 20:
        cleaned = ("您好！这个问题我按平台当期口径为您核对，暂不涉及您店铺的具体经营数据。"
                   "如果您需要结合本店数据算一笔账，告诉我商家 ID 和具体商品，我马上帮您逐项核对。")
    return {"ok": False, "violations": violations, "clean_reply": cleaned, "blocked": True}
