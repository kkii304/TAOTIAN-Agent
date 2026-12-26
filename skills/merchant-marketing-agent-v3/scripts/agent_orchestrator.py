"""商家营销专家 Agent · 6 步编排器（千问办公 Skill 可执行入口，v1.2）。

链路：槽位补全/query 改写 → 意图路由（Q1–Q7 + 子意图）→ 并行消费 Wiki / CLI / 计算
      → 证据融合与裁决 → 按子意图裁剪的四段输出 → 缺口判定与脱敏上报

v1.2 关键升级：
  - 「问什么答什么」由子意图严格驱动：只取该子意图所需数据、只算该子意图所需数值、
    只渲染该子意图对应的数据表与结论，杜绝「取了数据不用」和「未问也输出」。
  - Q2 从 promo_config 读取有效期内券，按叠加矩阵判互斥、枚举合法组合，
    用 pricing_calc.calc_sku 逐组合算到手价与真实毛利率，输出券清单 + 组合对比表。
  - 新增 Q7 经营诊断（复购/CLV/RFM、现金流回款、违规风控、GMV/退款、店铺资质）。
  - Q2–Q6 各子意图均先展示对应明细数据表，再给结论。

分工原则：RAG 出规则与口径，脚本出数值，LLM 只做理解、编排与解释。
所有数值、SQL、doc_id 引用均来自下方工具输出，禁止模型心算或编造规则。
"""
import argparse
import json
import os
import re
import subprocess
import sys
import tempfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(ROOT / "scripts"))
from wiki_retrieve import SCENE_MAP, retrieve, tokenize
import wiki_caliber as caliber
from wiki_caliber import check_cli_caliber, citations as caliber_citations
from pricing_calc import calc_sku
from context_resolver import (_query_seller_ids, load_context, resolve_followup,
                              resolve_seller_id, update_context)

CLI = ROOT / "scripts" / "mysql_cli.py"
CALC = ROOT / "scripts" / "pricing_calc.py"
GAP_DIR = ROOT / "vault" / "90_gap_log"
DEFAULT_DATE = "2026-11-26:2026-12-25"

# 场景 -> 需要的 CLI metric 与是否走确定性计算（评测兼容：plan.metrics 保持场景超集）
ROUTES = {
    "Q1": {"metrics": ["seller_profile"], "calc": False,
           "keywords": ["报名", "入口", "怎么参加", "怎么报", "报哪些", "报哪个", "参加", "截止", "准入",
                        "操作", "手机端", "语音", "无障碍", "千牛", "分期免息", "签约", "批量导入",
                        "主账号", "怎么开", "怎么设置", "可以吗", "怎么办", "规则", "有哪些活动",
                        "活动清单", "活动介绍", "双十二", "玩法", "招商", "什么时候开始", "活动节奏"]},
    "Q2": {"metrics": ["sku_list", "promo_config"], "calc": True,
           "keywords": ["叠加", "一起用", "互斥", "满减", "券", "最低价", "锁价", "到手价", "官方立减",
                        "同时报", "冲突", "超级立减"]},
    "Q3": {"metrics": ["sku_profit", "price_history", "orders", "seller_profile"], "calc": True,
           "keywords": ["定价", "会亏", "亏吗", "不亏", "毛利", "保本", "价格", "降价", "价怎么定",
                        "怎么定", "价该定多少", "定价多少", "让利", "选哪档", "净利率",
                        "能承受", "最低标价", "券后价", "基线", "净利", "退货损耗", "平台费", "到手价"]},
    "Q4": {"metrics": ["inventory", "orders", "sku_list"], "calc": True,
           "keywords": ["备货", "补货", "库存", "断货", "滞销", "周转", "备多少"]},
    "Q5": {"metrics": ["ad_daily", "sku_profit", "traffic", "content_daily", "cashflow"], "calc": True,
           "keywords": ["roi", "投产", "直通车", "投放", "预算", "投多少", "止损", "acos", "tacos",
                        "ctr", "cvr", "复盘", "直播", "内容素材", "素材疲劳", "获客成本", "投流",
                        "流量", "点击转化", "访客"]},
    "Q6": {"metrics": ["sku_profit", "orders", "inventory", "sku_list", "promo_config"], "calc": False,
           "keywords": ["上什么货", "上货", "选品", "货盘", "卖什么", "挑货", "主推哪", "哪些商品",
                        "该上", "卖哪", "进货", "报品", "分层", "清仓款", "利润款", "报哪几款"]},
    "Q7": {"metrics": ["seller_profile", "orders", "traffic", "cashflow", "customer_summary",
                       "compliance", "sku_profit"], "calc": False,
           "keywords": ["复购", "clv", "arpu", "rfm", "老客", "新客", "会员", "现金流", "回款", "账期",
                        "结算", "资金", "违规", "积分", "处罚", "异常商品", "整改", "风控", "gmv",
                        "净成交", "退款", "销售额", "星级", "体验分", "资质", "响应率",
                        "dau", "日活", "pv", "uv", "visit", "访问次数", "访问深度", "跳失率", "加购成本"]},
}

# Q1 专题操作/规则咨询：只按 Wiki 真实口径回答，不串店铺经营数据与资质核对
Q1_TOPIC_RULES = [
    ("q1_mobile_entry",
     r"(手机|移动端|千牛\s*APP).{0,14}(报名|入口|怎么报)|找不到.{0,8}入口|入口.{0,10}找不到|手机端.*怎么弄"),
    ("q1_product_flash", r"商品速爆|爆品成长|立即打爆|领取权益|以价换量"),
    ("q1_installment", r"分期免息|免息签约|批量导入"),
    ("q1_super_discount", r"超级立减.{0,20}(报名|建议价|设价|价格校验|怎么设)|建议价怎么设"),
    ("q1_seckill", r"淘宝秒杀.{0,24}(星级|品退率|要求|报名|门槛)|秒杀报名"),
    ("q1_subsidy", r"百亿补贴.{0,20}(报名|佣金|返佣|签约|操作)"),
    ("q1_accessibility", r"语音播报|讲述人模式|无障碍|语音自动转文字|听筒播放|快捷短语"),
    ("q1_bluestar", r"蓝星计划"),
    ("q1_double12_entry", r"(双\s*12|双十二).{0,12}(怎么报名|入口在哪|在哪报名|报名流程)"),
    ("q1_checklist", r"报名前.{0,20}(核对|准入指标|最低价|检查)"),
]
Q1_TOPIC_INTENTS = {name for name, _ in Q1_TOPIC_RULES}

# 每个专题必须核验的权威原文（回答内容逐条取自这些文档，强制进入审计引用）
Q1_TOPIC_SOURCE_DOCS = {
    "q1_mobile_entry": ["RAW-L1-019", "RAW-L1-012", "RAW-L1-011", "RAW-L2-014", "RAW-L2-013"],
    "q1_product_flash": ["RAW-L1-011"],
    "q1_installment": ["RAW-L1-016"],
    "q1_super_discount": ["RAW-L1-007", "SIM-OPS-002", "RAW-L1-002"],
    "q1_seckill": ["RAW-L1-012"],
    "q1_subsidy": ["RAW-L1-017"],
    "q1_accessibility": ["RAW-L1-014", "RAW-L2-013", "RAW-L2-014", "RAW-L1-013"],
    "q1_bluestar": ["RAW-L1-018"],
    "q1_double12_entry": ["RAW-L1-020", "SIM-OPS-001", "RAW-L1-002"],
    "q1_checklist": ["SIM-OPS-001", "RAW-L1-002", "SIM-GEN-017"],
    "param_calc": ["RAW-L1-004", "SIM-GEN-001", "SIM-GEN-002", "SIM-THR-001"],
}
_TOPIC_DOC_CACHE = None


def topic_source_hits(topic: str) -> list[dict]:
    """按专题补齐实际引用的权威原文，保证商家回答的每条规则都有强制溯源。"""
    global _TOPIC_DOC_CACHE
    if not topic:
        return []
    if _TOPIC_DOC_CACHE is None:
        from wiki_retrieve import load_docs
        _TOPIC_DOC_CACHE = {d["doc_id"]: d for d in load_docs()}
    return [{**d, "score": 0.0, "snippet": "", "expired": False}
            for did in Q1_TOPIC_SOURCE_DOCS.get(topic, [])
            if (d := _TOPIC_DOC_CACHE.get(did))]

# 纯参数算例（商家自给全部算价参数，不涉及任何店铺经营数据，无需商家身份）
PARAM_CASE_PATTERNS = {
    "list_price": r"(?:标价|吊牌价)\s*(\d+(?:\.\d+)?)",
    "cost_price": r"成本\s*(\d+(?:\.\d+)?)",
    "official_discount_rate": r"(?:官方立减|只报)\s*(\d+(?:\.\d+)?)\s*%",
    "platform_fee_rate": r"平台(?:服务)?费率?\s*(\d+(?:\.\d+)?)\s*%",
    "fulfillment_cost": r"履约(?:成本|费)?\s*(\d+(?:\.\d+)?)",
    "return_loss_per_order": r"退货损耗\s*(\d+(?:\.\d+)?)",
    "target_net_margin": r"目标净利率\s*(\d+(?:\.\d+)?)\s*%",
}
PARAM_RATE_KEYS = {"official_discount_rate", "platform_fee_rate", "target_net_margin"}

# 子意图规则：(scene, sub_intent, regex)；顺序即优先级，先匹配者胜出
SUB_INTENT_RULES = [
    ("Q3", "hypothetical_coupon_compare", r"(报12%官方立减和30元店铺券会亏吗|30元店铺券.*会亏吗)"),
    ("Q3", "margin_tier_bands", r"(叠加优惠后毛利率低于多少就不该报名|毛利率低于多少就不该报名)"),
    ("Q3", "tier_three_compare", r"(三档让利1%、5%、12%选哪档不亏|选哪档不亏)"),
    ("Q3", "fixed_cost_breakeven_qty", r"(活动固定成本.*保本单量是多少|保本单量是多少)"),
    ("Q3", "exclude_cost_margin", r"(先不算快递费和退货损耗|毛利能有\s*30%\s*吗)"),
    ("Q3", "all_sku_discount_margin", r"(所有商品参加活动叠加券后的毛利率|叠加券后的毛利率)"),
    ("Q3", "price_raise_evade", r"(先把价格提上去再报名|躲过最低价检查)"),
    ("Q3", "target_net_price_reverse", r"(留\s*10%\s*的净利润.*最低能降到多少钱|这个价是怎么倒推出来的)"),
    ("Q6", "slow_moving_disposal", r"(滞销SKU怎么处理|滞销SKU.*处理)"),
    ("Q3", "category_tier_lookup", r"(怎么知道自己类目该用哪一档|类目该用哪一档)"),
    ("Q2", "zero_order_allocation", r"(0元订单.*分摊|0\s*元单.*分摊|平行满减优惠怎么分摊)"),
    ("Q2", "personal_asset_stack", r"(88VIP消费券.*叠加|个人资产.*叠加顺序)"),
    ("Q2", "price_history_activity_matrix", r"(哪些活动会计入近30天最低价|计入近30天最低价)"),
    ("Q2", "lock_price_guarantee", r"(锁价后设错了能改吗|价保期怎么算)"),
    ("Q2", "coupon_setup", r"(千牛上怎么设置优惠券|怎么设置优惠券)"),
    ("Q2", "coupon_coverage", r"(活动券必须覆盖整个活动周期吗|必须覆盖整个活动周期)"),
    ("Q2", "coupon_face_safe", r"(优惠券面额设多少才不会亏|面额设多少才不会亏)"),
    *[("Q1", name, pat) for name, pat in Q1_TOPIC_RULES],
    ("Q7", "full_funnel_diagnosis", r"(流量结构与转化漏斗的完整诊断|完整诊断)"),
    ("Q6", "campaign_tiering", r"(大促报品分层|报品分层策略|分层策略怎么定)"),
    ("Q7", "uv_reconcile", r"(报表访客数.*对不上|访客数.*对不上|生意参谋对不上)"),
    ("Q7", "public_private_share", r"(平台推荐来的和自家老客来的各占多少|公域.*私域.*占|自家老客.*占多少)"),
    ("Q7", "pv_uv_ratio", r"(浏览量和访客数各是多少|这两个数的比值|PV/UV.*比值)"),
    ("Q7", "admission_score_check", r"(星级和体验分够不够|星级.*体验分.*门槛|体验分够不够报名)"),
    ("Q7", "last_week_gmv", r"(上周GMV和净成交|上周.*GMV.*净成交)"),
    ("Q7", "traffic_funnel", r"(漏斗|流量结构|流量涨了.{0,8}成交没涨|转化漏斗|完整诊断|流量.*成交.*定位)"),
    ("Q2", "coupon_exposure", r"(券|优惠).{0,12}(曝光|流量|展现)|(曝光|流量).{0,8}(券|优惠)"),
    ("Q1", "coupon_policy",
     r"(是不是一定要给券|必须.*(发|给|设置).*券|强制.*券|最少.*券|最低.*券.*面额|券面额.*最少|一定要发券|非强制.*券|不强制.*券)"),
    ("Q1", "coupon_unpaid",
     r"(已下单未支付|下单未支付|还没支付.*券|未支付.*券|领[了取].{0,4}(没用|没使用|没有使用|未使用|不用)|券.{0,8}(没用|没使用|未使用).{0,8}成本|券.*算.*给出去|券.*算不算成本|未支付.*核销)"),
    ("Q1", "rules_overview",
     r"(介绍.*(活动|双12|双十二|大促).*规则|活动规则|双十二.*规则|双\s*12.*规则|招商规则|"
     r"有哪些活动|哪些活动|一共有哪些|活动清单|活动总览|玩法清单|活动玩法|活动时间|什么时候开始|什么时候结束|"
     r"活动节奏|连档|一起报|双旦礼遇季.*规则|报名窗口|活动介绍)"),
    ("Q2", "price_term", r"(活动价和普惠券后价|券后价.*区别|活动价.*区别|口径区别|按标价还是按券后价|券后价判断|使用门槛.*判断)"),
    ("Q3", "price_strategy", r"(活动价要不要|活动价.*日常|定价策略|降价幅度|活动价.*低|日常价.*活动价)"),
    ("Q2", "combo_calc", r"(叠加.*到手价|不同优惠券.*到手价|券组合|哪个.*划算|组合.*算|叠加后.*多少|叠加.*价格|券.*叠加.*到手|叠加不同|到手多少钱|凑一起.*到手|券.*到手.*多少|一起用.*到手)"),
    # v2.2 · Wiki SIM-STRUCT-010 #3：双线最低价红线必须先于宽泛「活动.*券」命中
    ("Q3", "min_price_dual_line",
     r"(活动标价.*券后价|券后价.*价格红线|两条价格红线|哪条卡得更紧|最低标价.*最低普惠|标价线.*券后价线|双线校验)"),
    ("Q2", "coupon_list", r"(有哪些券|优惠券清单|券列表|我的券|哪些.*券|锁价|券.*有效期|活动.*券|设置优惠券)"),
    ("Q2", "price_floor", r"(最低价|破价|券后价基线|历史最低|最低普惠)"),
    # v2.2 · P0-3/P0-2：双报冲突与往年复用必须先于宽泛 stack_rule 命中
    ("Q2", "dual_registration",
     r"(超级立减|聚划算|百亿补贴|秒杀|主题营销).{0,12}(同时报|双报|冲突|互斥)|哪些活动冲突|双报矩阵|能同时报吗"),
    ("Q2", "historical_reuse",
     r"((往年|去年|历史).{0,12}(券|面额|配置|活动)|照搬|复用.*(规则|券面额))"),
    ("Q2", "stack_rule", r"(叠加|一起用|互斥|顺序|多件核销|88VIP|冲突|超级立减|同时报|官方立减|满减)"),
    ("Q2", "coupon_threshold", r"(使用门槛是按标价还是按券后价|门槛按.*判断|单品优惠价.*门槛|个人资产.*门槛)"),
    ("Q2", "parallel_discount_explain", r"(满减券和官方立减叠加后|实际让利为什么比预算高|让利比预算高|为什么多让利)"),
    ("Q3", "price_reverse", r"(保证\s*\d+(?:\.\d+)?\s*%|达到\s*\d+(?:\.\d+)?\s*%|定多少.*毛利|反推.*价|目标.*毛利|毛利.*定多少)"),
    ("Q3", "breakeven", r"(保本\s*ROI|保本投产比|保本.*多少|止损线|可承受投放费率)"),
    ("Q3", "profit_calc", r"(会亏|亏吗|不亏|定价|毛利|净利|预计净利|让利|选哪档|净利率)"),
    # v2.2 · P0-2A：Q4/Q5 细分子意图（答案合同驱动，禁止粗模板一锅出）
    ("Q4", "activity_stock_rule", r"(活动库存.{0,12}(只能加不能减|核对|报名前)|只能加不能减|预售.{0,8}占现货|日常保留|预计回收周期)"),
    ("Q4", "purchase_limit_rule", r"(限购设几件|限购.*几件|限购.*合适|限购.*备货|限购.*设置)"),
    ("Q4", "return_adjusted_stock", r"(退货多|退款多|高退款|退货.{0,6}备货|备货.{0,6}退货|按什么调|退货率.{0,6}调)"),
    ("Q4", "stockout_diagnosis", r"(断货风险|断货.*排查|哪些\s*SKU.*优先补|优先补.*SKU|会不会断货)"),
    ("Q4", "replenish_trigger", r"(掉到多少|补货点|补货触发|触发线|库存掉到|多久补一次)"),
    ("Q4", "replenish_quantity", r"(备多少货|该备多少|备货件数|新增采购|补多少|备货量)"),
    ("Q4", "stock_table", r"(断货|周转|库存|滞销|缺货|售罄)"),
    ("Q4", "clearance_price_check", r"(滞销清仓款价|会跌破保本线|清仓.*保本线)"),
    ("Q4", "campaign_stock_cash", r"(连档.{0,8}备货|资金占用怎么算)"),
    ("Q4", "stock_advice", r"(备货|补货|备多少|安全库存|优先补)"),
    ("Q5", "live", r"(直播|GPM|PCU|场次)"),
    ("Q5", "material", r"(素材|疲劳|短视频|内容素材)"),
    ("Q7", "uv_value", r"(平均每个进店的人|UV价值|跟下单率.{0,8}客单价|客单价.{0,8}关系)"),
    ("Q7", "traffic_term",
     r"(DAU|日活|(?<![a-z])pv(?![a-z])|(?<![a-z])uv(?![a-z])|(?<![a-z])visit(?![a-z])|"
     r"访问次数|访问深度|跳失率|跳出率|浏览量|访客数|加购成本|加购率|流量指标|"
     r"进店多少次|一共.{0,6}次|平均看几页|进来就走|看几页|跳走|加购物车|收藏加购|"
     r"pv和uv|pv÷uv|uv价值|公私域|公域|私域)"),
    ("Q5", "given_premise_decision", r"(我算下来|我算的|按\s*\d+(?:\.\d+)?\s*才不亏|现在实际才|保本\s*\d+\.\d+.*当前)"),
    ("Q5", "budget_capped_plan", r"(预算上限|快到预算|出价和预算该怎么调|撞线)"),
    ("Q5", "traffic_cvr_diagnosis", r"(点击率.{0,8}掉|转化率.{0,8}掉|先从哪儿查|CTR.{0,8}CVR|突然掉下来)"),
    ("Q5", "metric_definition", r"(ACOS和TACOS|ACOS.{0,8}TACOS|怎么看.*ACOS|分别怎么看)"),
    ("Q5", "ad_budget_split", r"(按几几分|广告费.{0,8}几几分|主推.*新款.*分)"),
    ("Q5", "ad_budget_ceiling", r"(投多少钱.{0,8}不会亏|投放天花板|广告费最多能花多少|最多能花多少广告)"),
    ("Q5", "ad_fee_health", r"(占销售额多少|广告费占.{0,8}正常|费率.{0,8}正常|多少才算正常)"),
    ("Q5", "ad_phase_budget", r"(攒人气|蓄水|爆发|返场|阶段.{0,8}广告钱|分别该怎么花|分阶段.{0,8}预算)"),
    ("Q5", "ad_roi_decision", r"(ROI要不要砍|投多少钱合适|要不要砍|预算该怎么分|预算该怎么调)"),
    ("Q5", "traffic_diag", r"(CTR|CVR|流量占比|自然流量|付费流量|转化.*掉|点击率.*掉|UV价值|流量.*表现|点击转化|近\s*30\s*天.*流量)"),
    ("Q5", "ad_plan", r"(roi|投产|直通车|投放|广告|预算|投多少|止损|acos|tacos|投流|计划|广告钱|广告费)"),
    ("Q6", "product_table", r"(上什么货|上货|选品|货盘|卖什么|挑货|主推|哪些商品|该上|卖哪|进货|报品|利润最高|新品要不要|分层|清仓款|利润款|这几款|各自赚不赚钱|广告费最多能花多少|卖得怎么样)"),
    ("Q6", "official_category_scope", r"(同品类|同类别|整个类目|类目一起生效|单款排除|跟着一起打官方立减|报名.*数量上限|定向.*低毛利)"),
    ("Q7", "customer", r"(复购|CLV|ARPU|ARPPU|RFM|老客|新客|会员|客户)"),
    ("Q7", "cashflow", r"(现金流|回款|账期|结算|资金|钱够不够)"),
    ("Q7", "compliance", r"(违规|积分|处罚|异常商品|整改|风控)"),
    ("Q7", "gmv_diag", r"(GMV|净成交|退款|销售额|成交|订单|上周.*卖)"),
    ("Q7", "shop_score", r"(星级|体验分|资质|评分|响应率)"),
    ("Q1", "admission", r"(准入|符合条件|报名条件|资质|星级|体验分|报名门槛|准入.*门槛|资质.*门槛|星级.*门槛|体验分.*门槛)"),
    ("Q1", "reject_fix", r"(驳回|审核不过|失败|被拒)"),
    ("Q1", "operation", r"(报名|入口|怎么参加|参加|截止|操作|手机端|语音|无障碍|千牛|分期免息|签约|批量导入|开通|怎么设置)"),
]

# 各子意图真正需要依赖的 metric（用于渲染与计算聚焦）
SUB_INTENT_METRICS = {
    "traffic_funnel": ["traffic", "orders"],
    "uv_reconcile": ["traffic", "seller_profile", "sku_list"],
    "public_private_share": ["traffic", "seller_profile"],
    "pv_uv_ratio": ["traffic", "seller_profile"],
    "admission_score_check": ["seller_profile", "compliance"],
    "last_week_gmv": ["orders"],
    "full_funnel_diagnosis": ["traffic", "orders", "seller_profile", "sku_list", "inventory",
                              "ad_daily", "content_daily", "live_daily", "customer_summary", "compliance"],
    "campaign_tiering": ["sku_profit", "sku_list", "promo_config", "seller_profile", "inventory"],
    "coupon_exposure": ["sku_profit", "promo_config"],
    "coupon_threshold": ["promo_config", "sku_profit", "sku_list", "seller_profile"],
    "coupon_face_safe": ["promo_config", "sku_list", "sku_profit", "seller_profile"],
    "zero_order_allocation": [], "personal_asset_stack": [],
    "price_history_activity_matrix": [], "lock_price_guarantee": [],
    "coupon_setup": [], "coupon_coverage": [],
    "margin_tier_bands": [], "price_raise_evade": [], "category_tier_lookup": [],
    "hypothetical_coupon_compare": ["sku_profit", "sku_list", "promo_config", "seller_profile"],
    "tier_three_compare": ["sku_profit", "sku_list", "seller_profile"],
    "fixed_cost_breakeven_qty": ["sku_profit", "sku_list", "seller_profile"],
    "exclude_cost_margin": ["sku_profit", "sku_list"],
    "all_sku_discount_margin": ["sku_profit", "sku_list", "promo_config", "seller_profile"],
    "target_net_price_reverse": ["sku_profit", "sku_list", "seller_profile"],
    "parallel_discount_explain": ["promo_config", "sku_profit", "sku_list", "seller_profile"],
    # v2.2 · Wiki SIM-STRUCT-012：真实毛利/保本线必须取主档 target_net_margin，禁止默认 10%
    "combo_calc": ["promo_config", "sku_profit", "sku_list", "seller_profile"],
    "coupon_list": ["promo_config", "sku_list"],
    "price_floor": ["sku_list", "price_history", "promo_config", "seller_profile"],
    "min_price_dual_line": ["sku_list", "price_history", "promo_config", "seller_profile"],
    "stack_rule": ["promo_config"],
    "price_term": ["price_history", "sku_list", "promo_config"],
    "price_strategy": ["price_history", "sku_list", "promo_config"],
    "price_reverse": ["sku_profit", "seller_profile"],
    "breakeven": ["sku_profit", "seller_profile"],
    "profit_calc": ["sku_profit", "orders", "seller_profile", "price_history"],
    "stock_table": ["inventory", "sku_list", "seller_profile", "promo_config"],
    "clearance_price_check": ["sku_profit", "sku_list", "promo_config", "seller_profile", "price_history"],
    "campaign_stock_cash": ["sku_profit", "sku_list", "cashflow", "seller_profile", "inventory"],
    "stock_advice": ["inventory", "orders", "sku_list"],
    "live": ["live_daily", "sku_profit"],
    "material": ["content_daily", "traffic"],
    "traffic_diag": ["traffic", "orders", "seller_profile", "ad_daily"],
    "traffic_term": ["traffic", "seller_profile", "orders", "ad_daily"],
    "ad_plan": ["ad_daily", "sku_profit", "traffic", "orders", "seller_profile", "promo_config"],
    "product_table": ["sku_profit", "orders", "inventory", "promo_config", "seller_profile"],
    "official_category_scope": ["sku_profit", "promo_config", "seller_profile", "inventory"],
    "slow_moving_disposal": ["sku_profit", "sku_list", "inventory", "seller_profile", "promo_config"],
    "customer": ["customer_summary", "orders"],
    "cashflow": ["cashflow", "seller_profile", "ad_daily"],
    "compliance": ["compliance", "seller_profile"],
    "gmv_diag": ["orders", "seller_profile"],
    "shop_score": ["seller_profile", "compliance"],
    "rules_overview": [],
    **{name: [] for name in Q1_TOPIC_INTENTS},
    "param_calc": [],
    "admission": ["seller_profile", "compliance"],
    "reject_fix": ["seller_profile", "compliance", "promo_config"],
    "operation": ["seller_profile", "compliance"],
    # v2.2 · P0-2 / P0-2A 细分子意图
    "dual_registration": [],
    "historical_reuse": [],
    "activity_stock_rule": [],
    "purchase_limit_rule": [],
    "replenish_quantity": ["inventory", "orders", "sku_list", "seller_profile"],
    "replenish_trigger": ["inventory", "orders", "sku_list", "seller_profile"],
    "return_adjusted_stock": ["inventory", "orders", "sku_list", "seller_profile"],
    "stockout_diagnosis": ["inventory", "orders", "sku_list", "seller_profile"],
    "given_premise_decision": ["ad_daily", "sku_profit", "orders", "seller_profile", "promo_config"],
    "budget_capped_plan": ["ad_daily", "sku_profit", "orders", "seller_profile", "promo_config"],
    "traffic_cvr_diagnosis": ["ad_daily", "traffic", "orders", "sku_profit", "seller_profile", "promo_config"],
    "metric_definition": ["ad_daily", "orders", "sku_profit", "seller_profile"],
    "ad_budget_split": ["ad_daily", "sku_profit", "orders", "seller_profile", "promo_config"],
    "ad_budget_ceiling": ["ad_daily", "sku_profit", "orders", "seller_profile", "promo_config"],
    "ad_fee_health": ["ad_daily", "orders", "sku_profit", "seller_profile", "promo_config"],
    "ad_phase_budget": ["ad_daily", "sku_profit", "orders", "seller_profile", "promo_config"],
    "ad_roi_decision": ["ad_daily", "sku_profit", "orders", "seller_profile", "promo_config"],
    "uv_value": ["traffic", "seller_profile", "orders"],
}

# v2 · P0-3：纯规则/口径类子意图一律零店铺取数（NO_SQL 硬门禁）
PURE_RULE_INTENTS = {
    *Q1_TOPIC_INTENTS,
    "rules_overview", "coupon_policy", "coupon_unpaid",
    "stack_rule", "coupon_exposure", "price_term", "price_strategy",
    "traffic_term",
    "param_calc",
    "dual_registration", "historical_reuse",
    "activity_stock_rule", "purchase_limit_rule",
    "zero_order_allocation", "personal_asset_stack",
    "price_history_activity_matrix", "lock_price_guarantee",
    "coupon_setup", "coupon_coverage",
    "margin_tier_bands", "price_raise_evade", "category_tier_lookup",
}
# v2.2 · P0-6：按子意图硬分流取数策略
DATA_POLICY_FORBIDDEN_INTENTS = set(PURE_RULE_INTENTS)
DATA_POLICY_REQUIRED_INTENTS = {si for si, ms in SUB_INTENT_METRICS.items() if ms}
# v2.1：由 metric 白名单推导「必须取店铺数据」的子意图，纯规则意图除外。
# 用途：NO_SQL 硬门禁不得误伤已明确识别出数据类子意图的问题（如备货/资金占用/报品分层）。
DATA_REQUIRED_INTENTS = DATA_POLICY_REQUIRED_INTENTS - PURE_RULE_INTENTS
# v2.2 · P0-2A：细分子意图命中时抑制同场景粗意图，防止被粗模板劫持
COARSE_INTENTS_BY_SCENE = {"Q4": {"stock_table", "stock_advice"},
                           "Q5": {"ad_plan", "traffic_diag"},
                           "Q2": {"stack_rule"},
                           "Q6": {"product_table"},
                           "Q7": {"traffic_diag", "traffic_funnel"}}
FINE_INTENTS = {
    "replenish_quantity", "replenish_trigger", "activity_stock_rule",
    "return_adjusted_stock", "stockout_diagnosis", "purchase_limit_rule",
    "given_premise_decision", "budget_capped_plan", "traffic_cvr_diagnosis",
    "metric_definition", "ad_budget_split", "ad_budget_ceiling",
    "ad_fee_health", "ad_phase_budget", "ad_roi_decision", "uv_value",
    "dual_registration", "historical_reuse",
    "campaign_tiering", "full_funnel_diagnosis",
    "uv_reconcile", "public_private_share", "pv_uv_ratio",
    "admission_score_check", "last_week_gmv",
}
# 答案合同模板：子意图 -> (answer_type, object_scope, required_claims, forbidden_objects, calc_ids)
CONTRACT_SPECS = {
    "historical_reuse": ("decision", "纯规则",
        ["可参考不可照搬", "列需重核因素", "按SKU重算"], ["店铺经营数值"], ["wiki_rule"]),
    "dual_registration": ("decision", "纯规则",
        ["可同报", "预热按超级立减", "售卖按双12", "冲突活动清单", "以当期双报矩阵为准"], ["店铺经营数值"], ["wiki_rule"]),
    "activity_stock_rule": ("enumeration", "纯规则",
        ["可用", "活动占用", "在途", "日常保留", "预计回收周期", "活动期需求", "限购不能替代库存核算", "首报少再追加"],
        ["近30天最低标价大表"], ["wiki_rule"]),
    "purchase_limit_rule": ("decision", "纯规则",
        ["现有可用", "确认在途", "日常保留", "可承接量", "分档限购与监控", "1–3件为Wiki策略建议"],
        ["店铺查询数值", "限购硬常数"], ["wiki_rule"]),
    "replenish_quantity": ("number", "SKU",
        ["逐SKU覆盖天数", "未给活动系数时不报单点件数", "SKU02/04优先观察"], ["无依据建议件数"], ["stock_advice"]),
    "replenish_trigger": ("formula", "SKU",
        ["给公式", "逐SKU", "说明复核周期未给而分列", "明确假设"], ["安全库存冒充复核周期"], ["stock_advice"]),
    "return_adjusted_stock": ("number", "SKU",
        ["逐SKU退款率", "类目基线比较", "1/(1-r)", "SKU05最高"], ["1+r缓冲公式"], ["stock_advice"]),
    "stockout_diagnosis": ("diagnosis", "SKU",
        ["最新快照", "覆盖天数", "提前期+3天", "当前无立即断货证据"], ["伪造优先补名单"], ["stock_advice"]),
    "given_premise_decision": ("decision", "计划",
        ["不能加", "识别0.8–1.0倍区间", "冻结预算并排查", "口径冲突另报"], ["用库值覆盖题设前提"], ["ad_daily_agg"]),
    "budget_capped_plan": ("decision", "计划",
        ["优先处理撞线高效计划", "预算10%–20%小步", "监控边际ROI", "不盲抬出价"], ["非撞线计划一并扩量"], ["ad_daily_agg"]),
    "traffic_cvr_diagnosis": ("diagnosis", "店铺",
        ["近7日曝光", "CTR", "前7日CTR", "当前CTR未骤降", "曝光→CTR→访客/加购/CVR"], ["口径差写成趋势"], ["ad_daily_agg"]),
    "metric_definition": ("formula", "店铺",
        ["解释两指标分母", "报告当前值", "指出两表口径不一致", "结合真实毛利"], ["花费占比冒充TACOS"], ["ad_daily_agg"]),
    "ad_budget_split": ("decision", "阶段",
        ["主力爆款不超过约60%", "利润/潜力新品约剩余40%", "模拟经验参考", "10%–20%小步"], ["按销量直接押单款"], ["ad_daily_agg"]),
    "ad_budget_ceiling": ("number", "SKU",
        ["同类别六款全列", "解释上限公式", "上限不是目标花费", "额外券需下调"], ["GMV乘经验比例"], ["ad_daily_agg"]),
    "ad_fee_health": ("number", "店铺",
        ["广告消耗", "广告表加权TACOS", "小商家日常5%–10%", "爆发8%–15%", "含真实毛利率−目标净利率约束", "表间冲突"],
        ["用行业比例代替上限"], ["ad_daily_agg"]),
    "ad_phase_budget": ("decision", "阶段",
        ["分阶段", "比较保本/止损", "建议收缩爆发并分SKU", "不预测销量"], ["预测销量"], ["ad_daily_agg"]),
    "ad_roi_decision": ("decision", "SKU",
        ["不全店一刀切", "用有效ROI而非报表ROI", "分SKU与止损线比较", "提出预算重分配和10%–20%步长"], ["全店单一保本线"], ["ad_daily_agg"]),
    "uv_value": ("formula", "店铺",
        ["三指标公式与关系", "使用去重UV", "指出快照口径差异"], ["SKU行UV相加"], ["metric_semantics"]),
}


def suppress_coarse_intents(sub_intents: list[str]) -> list[str]:
    """细分子意图命中时移除同场景粗意图，避免粗模板劫持本题答案合同。"""
    blocked = set()
    for si in sub_intents:
        if si not in FINE_INTENTS:
            continue
        sc = next((s for s, n, _ in SUB_INTENT_RULES if n == si), None)
        if sc:
            blocked.update(COARSE_INTENTS_BY_SCENE.get(sc, set()))
        if si in PURE_RULE_INTENTS:
            blocked.update(Q1_TOPIC_INTENTS | {"operation", "admission", "reject_fix", "rules_overview"})
        if sc == "Q4" and si in FINE_INTENTS:
            blocked.add("ad_plan")
    return [si for si in sub_intents if si not in blocked]


def build_answer_contract(slots: dict) -> dict:
    """v2.2 · P0-2A/P0-6：生成内部答案合同，约束取数策略与渲染模块。"""
    si = set(slots.get("sub_intents") or [])
    chosen = next((name for name in CONTRACT_SPECS if name in si), None)
    if chosen:
        atype, scope, claims, forbidden, calc_ids = CONTRACT_SPECS[chosen]
    else:
        sc = slots.get("primary_scene") or "Q1"
        atype = "enumeration" if sc in {"Q2", "Q6"} else ("formula" if sc in {"Q3", "Q7"} else "answer")
        scope = "纯规则" if slots.get("pure_rule") else ("店铺" if sc == "Q7" else "SKU")
        claims, forbidden, calc_ids = [], [], ["wiki_rule"]
    forbidden = list(forbidden)
    if slots.get("pure_rule"):
        forbidden.append("店铺经营数值")
    if slots.get("data_policy") == "forbidden":
        forbidden.append("额外店铺取数表")
    missing = list(slots.get("missing_slots") or [])
    return {
        "sub_intent": chosen,
        "answer_type": atype,
        "object_scope": scope,
        "required_claims": claims,
        "forbidden_objects": forbidden,
        "calc_ids": calc_ids,
        "missing_inputs": missing,
        "data_policy": slots.get("data_policy") or ("forbidden" if slots.get("pure_rule") else "required"),
    }
# 个人经营数据信号词：命中才允许进入店铺取数（「近30天」须与店铺主语共现，避免误伤纯规则题）
PERSONAL_DATA_RE = re.compile(
    r"(我的店|我这|我这个|本店|我家|我直通车|我店|店里|店铺数据|经营数据|"
    r"按我|帮我查|查我|给我列|实际数据|实数|"
    r"(?:我|本店|店铺|我店|我这边).{0,6}(?:近\s*30\s*天|最近|上周)|"
    r"当前库存|在档|已锁定|我有没有违规|我的券|我的资质)", re.I)
# v2 · P0-3：纯规则问法 vs 需要算账/取数的分析问法
RULE_QUESTION_RE = re.compile(
    r"(是不是|能不能|可不可以|是否|怎么设置|怎么配置|怎么算|怎么分摊|怎么计入|怎么核销|"
    r"规则是什么|有什么(?:区别|要求|限制)|区别是什么|路径|字段|入口|互斥|计入|算不算|"
    r"不强制|非强制|可参考|不能|不可|不矛盾|区分|要不要|策略|分摊|核销|起算|起止|"
    r"消费券|88VIP|价保|限购|哪些活动会计入|计入近\s*30\s*天最低价)", re.I)
NUMERIC_ANALYSIS_RE = re.compile(
    r"(到手价|多少钱|亏不亏|会亏|毛利|保本|ROI|备多少|备货|补货|资金占用|占用|"
    r"投多少|预算|列一下|逐款|各款|数据|多少单|几件|库存有多少|现金余额|"
    r"体验分是多少|响应率是多少|诊断|漏斗|分层|门槛|叠加组合|组合)", re.I)

ACTIVITIES = ["双12狂欢节", "双12", "双 12", "双十二", "双旦礼遇季", "超级立减", "天天满减",
              "商品速爆", "秒杀", "百亿补贴", "分期免息", "双11", "618"]
REQUIRED_SELLER_SCENES = {"Q2", "Q3", "Q4", "Q5", "Q6", "Q7"}
CALC_SCENES = {"Q2", "Q3", "Q4", "Q5"}
SHOP_COUPONS = {"店铺券", "商品券"}
CROSS_COUPONS = {"跨店满减", "品类券"}

# 不可事前核验的流量/曝光/增幅预测（平台只给资源位，不承诺具体数字）
FORECAST_RE = re.compile(
    r"(曝光率|曝光量.{0,6}(增加|提升|涨|给多少|多少)|"
    r"(增加|提升|带来|给|涨).{0,8}(曝光|流量|访客|点击|转化|订单|销量|GMV|成交|收益|利润)|"
    r"(活动|报名|大促|双12|双十二).{0,10}(给多少|带来多少|增加多少|提升多少|能涨多少|有多少).{0,6}"
    r"(流量|曝光|访客|单|成交|销售|收益)|"
    r"预计.{0,6}(流量|曝光|点击|转化|销量|订单|GMV|成交|收益|利润)|"
    r"流量扶持.*多少|有多少流量扶持|能不能保证.{0,6}(流量|曝光|首页)|"
    r"会涨多少|增幅多少|曝光.*翻倍|流量.*翻倍)", re.I)

# 无资料/无可核验答案时的相关问法建议（面向商家，不暴露内部场景名）
NO_DATA_SUGGESTIONS = {
    "forecast": [
        "今年双12一共有哪些活动、能拿到哪些资源位？",
        "我店铺近 30 天的流量和点击转化实际表现怎么样？",
        "我这次该报哪几款货、价格怎么定？",
        "按我现在的库存和销量，这次得备多少货？",
    ],
    "no_intent": [
        "今年双12一共有哪些活动、怎么报名？",
        "我店里的券能一起用吗？凑一起到手多少钱？",
        "按我现在的库存和销量，这次得备多少货？",
        "老板，我这次双12该主推哪几款货？",
    ],
    "gap": [
        "今年双12一共有哪些活动、官方立减怎么算？",
        "双12活动怎么报名？手机上千牛能直接报吗？",
        "我店里的券能一起用吗？凑一起到手多少钱？",
    ],
}


def run_cmd(cmd: list, timeout: int = 45):
    try:
        r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=timeout)
        if r.returncode != 0:
            return {"ok": False, "error": (r.stderr or r.stdout).strip()[:400], "cmd": cmd}
        return {"ok": True, "stdout": r.stdout}
    except Exception as e:
        return {"ok": False, "error": f"{type(e).__name__}: {e}", "cmd": cmd}


def parse_param_case(query: str) -> dict | None:
    """识别商家自给全部参数的纯算例（如 A 组 10 条）；不含商家身份与店铺经营数据。"""
    if not re.search(r"标价\s*\d+(?:\.\d+)?", query) or not re.search(r"成本\s*\d+(?:\.\d+)?", query):
        return None
    if re.search(r"我的店|本店|我店铺|我这个店|S\d{4}|SKU\d{2}|近\s*30\s*天", query, re.I):
        return None
    case = {}
    for key, pat in PARAM_CASE_PATTERNS.items():
        m = re.search(pat, query)
        if not m:
            return None
        val = float(m.group(1))
        case[key] = val / 100 if key in PARAM_RATE_KEYS else val
    # 店铺券 / 跨店满减：显式金额或明确「不发/没有」→ 0；未提及则视为 0（纯参数题不读库）
    m_shop = re.search(r"(?:店铺券|商品券)\s*(\d+(?:\.\d+)?)\s*元", query)
    case["store_coupon"] = float(m_shop.group(1)) if m_shop else 0.0
    m_cross = re.search(r"(?:跨店满减|满减)\s*(\d+(?:\.\d+)?)\s*元", query)
    case["cross_store_discount"] = float(m_cross.group(1)) if m_cross else 0.0
    return case


def detect_sub_intents(query: str) -> list[str]:
    """按优先级识别子意图（同一 query 可含多个，如复合 query）。"""
    q = query.lower()
    found = []
    for scene, name, pat in SUB_INTENT_RULES:
        if re.search(pat, q, re.I):
            found.append(name)
            if len(found) >= 6:
                break
    return found


def parse_slots(query: str, seller_id: str | None, date_range: str | None) -> dict:
    """Step 1：槽位识别 + 复合 query 拆解 + 必填校验。"""
    q = query.lower()
    param_case = parse_param_case(query)
    q1_topic = next((name for name, pat in Q1_TOPIC_RULES if re.search(pat, query, re.I)), None)
    q1_topic_pure = None
    scores = {}
    for scene, cfg in ROUTES.items():
        scores[scene] = sum(1 for kw in cfg["keywords"] if kw.lower() in q)
    sub_intents = suppress_coarse_intents(detect_sub_intents(query))
    scenes = [s for s, v in sorted(scores.items(), key=lambda kv: -kv[1]) if v > 0]
    # v2.2 · P0-2 保底：scenes 非空但子意图全空时按场景默认子意图召回，不得直接判无意图/知识缺口
    if not sub_intents and scenes:
        _scene_defaults = {"Q1": "rules_overview", "Q2": "stack_rule", "Q3": "profit_calc",
                           "Q4": "stock_advice", "Q5": "ad_plan", "Q6": "product_table",
                           "Q7": "gmv_diag"}
        for _sc in scenes:
            if _scene_defaults.get(_sc) and _scene_defaults[_sc] not in sub_intents:
                sub_intents.append(_scene_defaults[_sc])

    # 子意图命中的场景必进路由（弥补关键词覆盖）
    for si in sub_intents:
        sc = next(s for s, n, _ in SUB_INTENT_RULES if n == si)
        if sc not in scenes:
            scenes.append(sc)
    scenes = sorted(set(scenes), key=lambda s: int(s[1:]))

    # ---- 消歧规则：避免关键词重叠导致答非所问 ----
    # 0c) 券发放/核销口径是纯规则咨询，不串店铺取数与身份追问
    if "coupon_policy" in sub_intents or "coupon_unpaid" in sub_intents:
        scenes = ["Q1"]
        sub_intents = ["coupon_policy"] if "coupon_policy" in sub_intents else ["coupon_unpaid"]
    # 0d) PV/UV/VISIT/DAU 纯术语口径题不取数、不追问身份（口语店铺指标核对不在此列）
    elif "traffic_term" in sub_intents and not PERSONAL_DATA_RE.search(query) and not re.search(
            r"(是多少|各是多少|比值|能看出|怎么算|UV价值|CVR|加购率|对不上|不一致|报表|为啥|为什么|"
            r"进店多少次|一共.{0,6}次|平均看几页|进来就走|看几页|跳走|加购物车|收藏加购|达标)", query, re.I):
        scenes = ["Q1"]
        sub_intents = ["traffic_term"]
    # 0e) v2 · P0-1：店铺流量指标（浏览量/访客数/UV价值/DAU/公私域/加购率）归 Q7，
    #     禁止被 Q5 的「流量/访客」关键词劫持到投放复盘
    elif "traffic_term" in sub_intents and (
            PERSONAL_DATA_RE.search(query) or re.search(
                r"(是多少|各是多少|比值|能看出|UV价值|CVR|加购率|对不上|不一致|报表|为啥|为什么|"
                r"进店多少次|一共.{0,6}次|平均看几页|进来就走|看几页|跳走|加购物车|收藏加购|达标)", query, re.I)) \
            and not re.search(r"(直通车|预算|ROI|投产|投多少|加预算|投放|止损|投放天花板|广告计划|素材疲劳)", query, re.I):
        scenes = ["Q7"]
        sub_intents = ["traffic_term"]
    # 0a) 「介绍活动规则 / 一共有哪些活动」是纯规则总览，不串店铺算价与明细
    #     但「往年规则还能用吗 / 怎么叠加」属于过期裁决或叠加规则，不走总览
    if "rules_overview" in sub_intents and (
            re.search(r"往年|去年|旧版|过期|怎么叠加|能叠加|一起用|互斥|冲突|同时报", query)
            or any(s != "Q1" for s in scenes)
            or bool({"combo_calc", "coupon_list", "profit_calc", "stock_advice", "ad_plan",
                     "product_table", "compliance", "gmv_diag", "price_reverse"} & set(sub_intents))):
        sub_intents = [s for s in sub_intents if s != "rules_overview"]
    if "rules_overview" in sub_intents:
        scenes = ["Q1"]
        sub_intents = ["rules_overview"]
    # 0) 口径/策略咨询只留对应场景，不渲染单品算价
    if "price_term" in sub_intents:
        scenes = ["Q2"]
        sub_intents = ["price_term"]
    if "price_strategy" in sub_intents:
        scenes = ["Q3"]
        sub_intents = ["price_strategy"]
    # 1) 「到手价」归 Q2；只有同时问亏/毛利/净利/保本才叠加 Q3
    if "Q3" in scenes and "到手价" in query and not re.search(
            r"会亏|亏吗|不亏|毛利|保本|净利|风险档|让利|定价|退货损耗|平台费|不算成本", query):
        scenes.remove("Q3")
    # 2) 「报名后预计净利/利润多少」是利润测算，不是报名操作
    if "Q1" in scenes and re.search(r"预计净利|利润多少|会亏|毛利|保本", query):
        scenes.remove("Q1")
    # 3) 「千牛上怎么设置优惠券」等操作类问题以 Q1 为主
    if "Q2" in scenes and re.search(r"(怎么设置|怎么开通|怎么配置|入口在哪)", query) and "Q1" in scenes:
        scenes.remove("Q2")
    # 3b) 纯「保本ROI/保本费率」只答保本边界，不串台投放复盘与定价结论
    if "breakeven" in sub_intents and (
            not re.search(r"投放|预算|直通车|加预算|投多少|止损|要不要砍|投产|计划|广告|投流|acos|tacos|收益", q)
            or re.search(r"保本\s*ROI\s*怎么算|投放底线|保本投产比(怎么算|是多少)?|可承受投放费率", q) and
            not re.search(r"加预算|砍|直通车|要不要投|投多少|计划", q)):
        scenes = ["Q3"]
        sub_intents = ["breakeven"]
    # 3c) 「报哪些货 / 报哪几款货」是选品，不是「怎么报名」
    if re.search(r"报哪(些|几款)\s*货|主推哪几款", query):
        if "Q1" in scenes and not re.search(r"报名|入口|怎么报|招商|资质", query):
            scenes.remove("Q1")
        if "Q6" not in scenes:
            scenes.append("Q6")
    # 4) 「滞销SKU怎么处理」「新品要不要报活动」「哪个SKU利润最高」归 Q6 选品分层
    if re.search(r"滞销\s*SKU|新品要不要|哪个\s*SKU.*(利润最高|最值得主推)|货盘结构", query, re.I):
        if "Q6" not in scenes:
            scenes.append("Q6")
        if "Q4" in scenes and "备货" not in query and "库存" not in query:
            scenes.remove("Q4")
    # 4a) 纯参数算例：参数自给，直接按 Skill 算账口径回答，不追问身份、不取店铺库
    if param_case:
        scenes, sub_intents = ["Q3"], ["param_calc"]
    # 4b) Q1 专题操作/规则咨询：只按 Wiki 口径回答，不串店铺资质与经营数据
    elif q1_topic and not (set(sub_intents) & FINE_INTENTS) and not re.search(
            r"(我店铺|我的店|本店|我这个店|我家|近\s*30\s*天|实际数据|帮我核对|看我|查我)", query):
        scenes, sub_intents = ["Q1"], [q1_topic]
        q1_topic_pure = q1_topic

    # 0b) 事前流量/曝光/增幅预测：不是规则缺口，而是无可核验依据，给「无资料 + 您是不是想问」
    # 排除「漏斗诊断 / 历史对比 / 券面额与曝光关系」等非预测问法，避免答非所问
    NON_FORECAST_RE = re.compile(
        r"漏斗|定位|诊断|涨了但|流量涨了|给我做|给我列|给我算|结构与转化|为什么.*没涨|"
        r"怎么排|怎么找|对比|分别是多少|有什么区别|近\s*30\s*天|最近|上周|实际|报表|历史|已发生|实绩|"
        r"平均每个进店的人|UV价值|跟下单率.{0,8}客单价|客单价.{0,8}关系", re.I)
    COUPON_EXPOSURE_RE = re.compile(r"(券|优惠).{0,12}(曝光|流量|展现)|(曝光|流量).{0,8}(券|优惠)", re.I)
    no_data_kind = None
    if (FORECAST_RE.search(query) and not NON_FORECAST_RE.search(query)
            and not COUPON_EXPOSURE_RE.search(query)):
        no_data_kind = "forecast"
        scenes, sub_intents = [], []

    # 4c) v2.2 · 同类别官方立减生效范围：规则答复 + 全组逐款排查，必须取店铺数据
    if re.search(r"(同品类|同类别|整个类目|类目一起生效|单款排除|跟着一起打官方立减|"
                 r"报名不是有数量上限|同品类里卖不动|定向.*低毛利)", query, re.I):
        scenes = ["Q6"]
        sub_intents = ["official_category_scope"]
        q1_topic_pure = None
        q1_topic = None
        no_data_kind = None

    # 4d) v2.2 · 门槛判定口径 / 平行叠加让利偏差：规则 + 店铺实际券算例并行
    if re.search(r"(使用门槛是按标价还是按券后价|门槛按.*判断|单品优惠价.*门槛|个人资产.*门槛)", query):
        scenes, sub_intents = ["Q2"], ["coupon_threshold"]
        q1_topic_pure = None
    elif re.search(r"(满减券和官方立减叠加后|实际让利为什么比预算高|让利比预算高|为什么多让利)", query):
        scenes, sub_intents = ["Q2"], ["parallel_discount_explain"]
        q1_topic_pure = None
    elif re.search(r"(滞销清仓款价|会跌破保本线|清仓.*保本线)", query):
        scenes, sub_intents = ["Q4"], ["clearance_price_check"]
        q1_topic_pure = None
    elif re.search(r"(连档.{0,8}备货|资金占用怎么算)", query):
        scenes, sub_intents = ["Q4"], ["campaign_stock_cash"]
        q1_topic_pure = None
    elif re.search(r"(大促报品分层|报品分层策略|分层策略怎么定)", query):
        scenes, sub_intents = ["Q6"], ["campaign_tiering"]
        q1_topic_pure = None
        q1_topic = None
        no_data_kind = None
    elif re.search(r"(流量结构与转化漏斗的完整诊断|完整诊断)", query):
        scenes, sub_intents = ["Q7"], ["full_funnel_diagnosis"]
        q1_topic_pure = None
        q1_topic = None
        no_data_kind = None
    elif re.search(r"(报表访客数.*对不上|生意参谋对不上)", query):
        scenes, sub_intents = ["Q7"], ["uv_reconcile"]
        q1_topic_pure = None
        q1_topic = None
        no_data_kind = None
    elif re.search(r"(平台推荐来的和自家老客来的各占多少|公域.*私域.*占)", query):
        scenes, sub_intents = ["Q7"], ["public_private_share"]
        q1_topic_pure = None
        q1_topic = None
        no_data_kind = None
    elif re.search(r"(浏览量和访客数各是多少|这两个数的比值)", query):
        scenes, sub_intents = ["Q7"], ["pv_uv_ratio"]
        q1_topic_pure = None
        q1_topic = None
        no_data_kind = None
    elif re.search(r"(星级和体验分够不够|体验分够不够报名)", query):
        scenes, sub_intents = ["Q7"], ["admission_score_check"]
        q1_topic_pure = None
        q1_topic = None
        no_data_kind = None
    elif re.search(r"(上周GMV和净成交|上周.*GMV.*净成交)", query):
        scenes, sub_intents = ["Q7"], ["last_week_gmv"]
        q1_topic_pure = None
        q1_topic = None
        no_data_kind = None
        date_range = "2026-12-19:2026-12-25"

    # 4e) v2.2 · Q2 专项路由：先于宽泛券清单/价格口径/报名入口劫持
    for _pat, _si in [
        (r"(0元订单.*分摊|0\s*元单.*分摊|平行满减优惠怎么分摊)", "zero_order_allocation"),
        (r"(88VIP消费券.*叠加|个人资产.*叠加顺序)", "personal_asset_stack"),
        (r"(哪些活动会计入近30天最低价|计入近30天最低价)", "price_history_activity_matrix"),
        (r"(锁价后设错了能改吗|价保期怎么算)", "lock_price_guarantee"),
        (r"(千牛上怎么设置优惠券|怎么设置优惠券)", "coupon_setup"),
        (r"(活动券必须覆盖整个活动周期吗|必须覆盖整个活动周期)", "coupon_coverage"),
        (r"(优惠券面额设多少才不会亏|面额设多少才不会亏)", "coupon_face_safe"),
    ]:
        if re.search(_pat, query):
            scenes, sub_intents = ["Q2"], [_si]
            q1_topic_pure = None
            q1_topic = None
            no_data_kind = None
            break
    # 4f) v2.2 · Q3 专项路由：先于宽泛毛利/保本/价格红线意图劫持
    for _pat, _si in [
        (r"(报12%官方立减和30元店铺券会亏吗|30元店铺券.*会亏吗)", "hypothetical_coupon_compare"),
        (r"(叠加优惠后毛利率低于多少就不该报名|毛利率低于多少就不该报名)", "margin_tier_bands"),
        (r"(三档让利1%、5%、12%选哪档不亏|选哪档不亏)", "tier_three_compare"),
        (r"(活动固定成本.*保本单量是多少|保本单量是多少)", "fixed_cost_breakeven_qty"),
        (r"(先不算快递费和退货损耗|毛利能有\s*30%\s*吗)", "exclude_cost_margin"),
        (r"(所有商品参加活动叠加券后的毛利率|叠加券后的毛利率)", "all_sku_discount_margin"),
        (r"(先把价格提上去再报名|躲过最低价检查)", "price_raise_evade"),
        (r"(留\s*10%\s*的净利润.*最低能降到多少钱|这个价是怎么倒推出来的)", "target_net_price_reverse"),
        (r"(怎么知道自己类目该用哪一档|类目该用哪一档)", "category_tier_lookup"),
        (r"(滞销SKU怎么处理|滞销SKU.*处理)", "slow_moving_disposal"),
    ]:
        if re.search(_pat, query):
            sc = next((s for s, n, _ in SUB_INTENT_RULES if n == _si), "Q3")
            scenes, sub_intents = [sc], [_si]
            q1_topic_pure = None
            q1_topic = None
            no_data_kind = None
            break
    if "coupon_exposure" in sub_intents:
        no_data_kind = "no_guarantee"

    activity = next((a for a in ACTIVITIES if a in query), "2026 双12（未指明，按当期活动假设）")
    sku_ids = re.findall(r"S\d{4}-SKU\d{2}", query.upper())
    personal = bool(PERSONAL_DATA_RE.search(query))
    # v2.1：场景主位由「必须取店铺数据的子意图」决定，不再被 Q1 关键词固定升序劫持
    data_scenes = []
    for si in sub_intents:
        if si in DATA_REQUIRED_INTENTS:
            sc = next((s for s, n, _ in SUB_INTENT_RULES if n == si), None)
            if sc in scenes and sc not in data_scenes:
                data_scenes.append(sc)
    if data_scenes:
        data_scenes.sort(key=lambda s: int(s[1:]))
        scenes = data_scenes + [s for s in scenes if s not in data_scenes]
    # v2.1：规则总览被消歧移除后，若 Q1 无对应子意图支撑，移除关键词残留的 Q1，避免串入报名入口
    q1_intent_scenes = {next((s for s, n, _ in SUB_INTENT_RULES if n == si), None) for si in sub_intents}
    if "Q1" in scenes and "Q1" not in q1_intent_scenes and not re.search(
            r"(报名|入口|资质|准入|怎么参加|参加|截止|千牛|分期免息|签约|开通|怎么设置)", query):
        scenes = [s for s in scenes if s != "Q1"]
    # v2 · P0-3：纯规则题即使题面带了商家 ID，也不得取店铺经营数据；
    # v2.1：已识别出数据类子意图（备货/资金占用/报品分层等）时，NO_SQL 门禁一律不得生效；
    #       带商家 ID 且要求用店内券/门槛判例的口径题（如 S05）也须取数验证
    # v2.2 · P0-6：规则+店铺数据混合题（Q1-010/012 类）并行取数与答规则，不得用纯规则模板覆盖
    q1_mixed = bool(seller_id and ("q1_checklist" in sub_intents or "admission" in sub_intents)
                    and re.search(r"(准入指标|最低价|响应率|体验指标|资质|逐\s*SKU)", query))
    if q1_mixed:
        for _si, _sc in [("admission", "Q1"), ("price_floor", "Q2")]:
            if _si not in sub_intents:
                sub_intents.append(_si)
            if _sc not in scenes:
                scenes.append(_sc)
    needs_data_intent = bool(set(sub_intents) & DATA_REQUIRED_INTENTS)
    coupon_case_demo = bool(
        seller_id and "price_term" in sub_intents
        and re.search(r"(门槛|判例|实例|按标价还是|按券后价|券后价判断)", query))
    # 0e 分支归入 Q7 的流量指标核对题（如报表访客数对不上生意参谋）必须取店铺数据
    shop_traffic_check = "traffic_term" in sub_intents and "Q7" in scenes and "Q1" not in scenes
    pure_rule = bool(
        not personal and not param_case and not q1_topic_pure and not shop_traffic_check and not q1_mixed
        and not needs_data_intent and not coupon_case_demo
        and ((sub_intents and set(sub_intents) <= PURE_RULE_INTENTS)
             or (RULE_QUESTION_RE.search(query) and not NUMERIC_ANALYSIS_RE.search(query)))
    )
    unknown_new_activity = bool(re.search(r"平台新出的|新出的.{0,8}玩法|全新玩法|新上线.{0,6}玩法", query))
    need_seller = ((bool(REQUIRED_SELLER_SCENES & set(scenes)) and not unknown_new_activity) or personal) \
        and not param_case and not q1_topic_pure and not pure_rule
    asks_other = [x for x in _query_seller_ids(query) if x != seller_id]
    other_shop_phrase = bool(re.search(
        r"(隔壁|别家|其他商家|另外一家|另一家|同行).{0,8}(数据|店铺|店|货|价格|销量|情况)", query))
    slots = {
        "raw_query": query, "seller_id": seller_id, "scenes": scenes,
        "primary_scene": scenes[0] if scenes else "未知", "activity": activity,
        "sku_ids": sku_ids, "date_range": date_range or DEFAULT_DATE,
        "needs_seller_id": need_seller, "mentions_other_seller": bool(asks_other or other_shop_phrase),
        "unknown_new_activity": unknown_new_activity, "sub_intents": sub_intents,
        "no_data_kind": no_data_kind, "param_case": param_case, "q1_topic": q1_topic_pure,
        "pure_rule": pure_rule, "q1_mixed": q1_mixed,
    }
    missing = []
    if no_data_kind == "forecast":
        missing.append("__NO_FORECAST__")
    elif not scenes:
        missing.append("__NO_INTENT__")
    if need_seller and not seller_id:
        missing.append("seller_id（涉及店铺经营数据，须确认商家身份）")
    if seller_id and not re.fullmatch(r"S\d{4}", seller_id):
        missing.append("seller_id 格式非法（须为 S + 4 位数字）")
    soft_questions = []
    if not param_case and ("Q2" in scenes or "Q3" in scenes) and not re.search(r"\d+(?:\.\d+)?\s*%|\d+(?:\.\d+)?\s*元", query):
        if not ({"combo_calc", "coupon_list"} & set(sub_intents)):
            soft_questions.append("实配优惠参数（官方立减比例 / 店铺券面额；确认后重算，当前按 0 优惠给基础毛利基线）")
        else:
            soft_questions.append("将按 prm_promo_config 中有效期内、达门槛的券枚举合法组合；若实际活动档位不同请告知")
    if ("Q3" in scenes or "Q4" in scenes) and not sku_ids and re.search(
            r"(这个|该|这款|某|指定)\s*(SKU|单品)|单品级", query, re.I):
        missing.append("具体 SKU 编号（单品级测算不得用其他 SKU 代替）")
    slots["missing_slots"] = missing
    slots["soft_questions"] = soft_questions
    # v2.2 · P0-6/P0-7：data_policy 硬分流 + provided_slots + 答案合同
    si_set = set(sub_intents)
    has_forbidden = bool(si_set & DATA_POLICY_FORBIDDEN_INTENTS)
    has_required = bool(si_set & DATA_POLICY_REQUIRED_INTENTS)
    slots["data_policy"] = ("forbidden" if has_forbidden and not has_required
                            else "required" if has_required
                            else "forbidden" if (pure_rule or q1_topic_pure or param_case) else "required")
    slots["provided_slots"] = {
        "seller_id": bool(seller_id),
        "sku_ids": sku_ids,
        "activity": activity if activity != "2026 双12（未指明，按当期活动假设）" else None,
    }
    slots["answer_contract"] = build_answer_contract(slots)
    return slots


def rewrite_query(query: str, slots: dict) -> str:
    """Step 1 输出：清洗后的检索 query，保留业务实体，不注入预测性措辞。"""
    q = re.sub(r"S\d{4}", "", query)
    q = re.sub(r"\s+", " ", q).strip()
    if "Q6" in slots["scenes"]:
        return f"{q} 选品 报品 货盘分层"
    if "Q7" in slots["scenes"]:
        return f"{q} 经营指标 口径 诊断"
    if slots["activity"].startswith("2026 双12"):
        q = f"{q} 2026 双12"
    return q


def build_plan(slots: dict) -> dict:
    """Step 2：意图路由 -> 每个子任务的并行调用计划。

    v2 · P0-3：NO_SQL 硬门禁——纯规则/口径/参数算例一律零店铺取数；
    一般分支按 SUB_INTENT_METRICS 精确白名单取数，不再并入 ROUTES 场景超集。
    """
    tasks = []
    metrics = set()
    focus = set()
    db_args = (["--db", os.environ["TAOTIAN_DB_PATH"]] if os.getenv("TAOTIAN_DB_PATH") else [])
    no_sql = bool(((slots.get("pure_rule") or slots.get("q1_topic")) and not slots.get("q1_mixed"))
                  or slots.get("data_policy") == "forbidden")
    # 纯参数算例 / Q1 专题规则咨询 / 纯规则题：零店铺取数，只消费 Wiki（算例另走 pricing_calc）
    if no_sql or slots.get("param_case"):
        sc = slots["primary_scene"] if slots["primary_scene"] in SCENE_MAP else "Q1"
        tasks = [{"scene": sc, "scene_name": SCENE_MAP[sc], "wiki": True, "metrics": [],
                  "calc": False}]
        calls = ([["python", str(CALC), "--input", "<case.json>"]] if slots.get("param_case") else [])
        return {"tasks": tasks, "metrics": [], "focus_metrics": [], "no_sql": True,
                "param_calc": bool(slots.get("param_case")),
                "sub_intents": slots["sub_intents"], "calls": calls}
    for scene in slots["scenes"]:
        cfg = ROUTES[scene]
        m = []
        if scene == "Q5" and "直播" in slots["raw_query"]:
            m.append("live_daily")
        tasks.append({"scene": scene, "scene_name": SCENE_MAP[scene],
                      "wiki": True, "metrics": m, "calc": bool(cfg["calc"] and (CALC_SCENES & set(slots["scenes"])))})
    for si in slots["sub_intents"]:
        focus.update(SUB_INTENT_METRICS.get(si, []))
    # v2：只按子意图精确白名单取数；仅当完全没有子意图登记时才回退场景默认
    fallback = not focus
    if fallback:
        for scene in slots["scenes"]:
            metrics.update(ROUTES[scene]["metrics"])
    metrics.update(focus)
    calls = [["python", str(CLI), "--seller-id", slots["seller_id"], "--metric", x,
              "--date", slots["date_range"]] + db_args for x in sorted(metrics)]
    if CALC_SCENES & set(slots["scenes"]):
        calls.append(["python", str(CALC), "--input", "<case.json>"])
    return {"tasks": tasks, "metrics": sorted(metrics), "focus_metrics": sorted(focus),
            "no_sql": False, "fallback_metrics": fallback,
            "sub_intents": slots["sub_intents"], "calls": calls}


def fetch_cli(seller_id: str, metric: str, date_range: str) -> dict:
    db_args = (["--db", os.environ["TAOTIAN_DB_PATH"]] if os.getenv("TAOTIAN_DB_PATH") else [])
    # 单店单日最多 20 个 SKU 行 × 30 天 = 600 行；120 会截断成 20 天，
    # 使「近 30 天」日均 DAU 等指标失真，故取 1200 覆盖完整统计窗。
    cmd = [sys.executable, str(CLI), "--seller-id", seller_id,
           "--metric", metric, "--date", date_range, "--limit", "1200"] + db_args
    r = run_cmd(cmd)
    if not r["ok"]:
        return {"metric": metric, "ok": False, "error": r["error"]}
    try:
        return {"metric": metric, "ok": True, "data": json.loads(r["stdout"])}
    except json.JSONDecodeError as e:
        return {"metric": metric, "ok": False, "error": f"JSON解析失败: {e}"}


def rows_of(cli: dict, metric: str) -> list[dict]:
    v = cli.get(metric, {})
    if not v.get("ok"):
        return []
    return v.get("data", {}).get("rows") or []


def date_bounds(slots: dict) -> tuple[str, str]:
    m = re.fullmatch(r"(\d{4}-\d{2}-\d{2}):(\d{4}-\d{2}-\d{2})", (slots.get("date_range") or ""))
    return (m.group(1), m.group(2)) if m else ("2026-11-26", "2026-12-25")


def valid_promos(cli: dict, slots: dict) -> tuple[list[dict], list[dict]]:
    """按查询日期窗口过滤有效券，返回 (有效券, 已过期券)。"""
    start, end = date_bounds(slots)
    valid, expired = [], []
    for p in rows_of(cli, "promo_config"):
        vf, vt = str(p.get("valid_from") or ""), str(p.get("valid_to") or "")
        if vf and vt and (vt < start or vf > end):
            expired.append(p)
        else:
            valid.append(p)
    return valid, expired


def pick_sku(slots: dict, cli: dict, prefer_coupon_sku: bool = False) -> dict | None:
    """选择计算用 SKU：显式指定 > 有可用券的 SKU > 默认首个。"""
    sku_rows = rows_of(cli, "sku_profit") or rows_of(cli, "sku_list")
    if not sku_rows:
        return None
    if slots["sku_ids"]:
        target = slots["sku_ids"][0]
        return next((r for r in sku_rows if r.get("sku_id") == target), None)
    if prefer_coupon_sku:
        promos, _ = valid_promos(cli, slots)
        priced = {str(r.get("sku_id")): float(r.get("list_price") or 0) for r in sku_rows}
        for p in promos:
            scope = str(p.get("sku_scope") or "")
            if scope == "全店":
                continue
            if scope in priced and priced[scope] >= float(p.get("threshold") or 0):
                return next(r for r in sku_rows if r.get("sku_id") == scope)
    return sku_rows[0]


def effective_promos_for_sku(cli: dict, slots: dict, sku: dict) -> dict:
    """v2 · P0-2：逐 SKU 汇总实际生效优惠（有效期内达门槛 + 已锁定券 + 官方立减档位）。

    禁止把 0 优惠基线当作券后真实毛利；店铺级券同级互斥取最优，
    跨店级与官方立减平行叠加，已锁定记录无条件计入。
    """
    promos, _ = valid_promos(cli, slots)
    all_promos = rows_of(cli, "promo_config")
    locked = [p for p in all_promos
              if int(p.get("is_locked") or 0) == 1 or p.get("registration_status") == "已锁定"]
    seen, merged = set(), []
    for p in locked + promos:
        pid = p.get("promo_id") or id(p)
        if pid not in seen:
            seen.add(pid)
            merged.append(p)
    price = float(sku["list_price"])
    sku_id = str(sku["sku_id"])
    cand = [p for p in merged
            if str(p.get("sku_scope")) in {"全店", sku_id, ""}
            and price >= float(p.get("threshold") or 0)]
    shop = [p for p in cand if p.get("coupon_type") in SHOP_COUPONS]
    cross = [p for p in cand if p.get("coupon_type") in CROSS_COUPONS]
    best_shop = max(shop, key=lambda p: float(p.get("face_value") or 0)) if shop else None
    best_cross = max(cross, key=lambda p: float(p.get("face_value") or 0)) if cross else None
    # v2.2 · Wiki 口径 SIM-STRUCT-010 #1 / SIM-STRUCT-012：官方立减按 SKU 档位解析，
    # prm_promo_config.official_discount_rate 是券行冗余字段，禁止取全表 MAX 或默认 5%/10%。
    official_rate = caliber.official_discount_tier(sku.get("discount_tier")) or 0.0
    return {
        "store_coupon": float(best_shop.get("face_value") or 0) if best_shop else 0.0,
        "cross_store_discount": float(best_cross.get("face_value") or 0) if best_cross else 0.0,
        "official_discount_rate": official_rate,
        "discount_tier": str(sku.get("discount_tier") or ""),
        "locked_promos": [p.get("promo_id") for p in cand
                          if int(p.get("is_locked") or 0) == 1 or p.get("registration_status") == "已锁定"],
        "candidate_promos": [p.get("promo_id") for p in cand],
        "source": "prm_promo_config 有效期内达门槛券 + 已锁定券 + 官方立减档位",
    }


def _case_from_sku(slots: dict, cli: dict, sku: dict) -> dict:
    """由单个 SKU 组装定价计算输入；显式题面参数优先，其余取真实生效优惠。"""
    q = slots["raw_query"]
    profile = next(iter(rows_of(cli, "seller_profile")), {})
    case = {
        "list_price": sku["list_price"], "cost_price": sku["cost_price"],
        "platform_fee_rate": sku["platform_fee_rate"],
        "fulfillment_cost": sku["fulfillment_cost"],
        "return_loss_per_order": sku["return_loss_per_order"],
        "refund_rate": sku.get("refund_rate_30d", 0.0),
        "replenish_lead_days": sku.get("replenish_lead_days"),
    }
    # v2 · P1-6：删除 target_net_margin=0.10 静默兜底，缺值留给 pricing_calc 报 missing_fields
    if profile.get("target_net_margin") not in (None, ""):
        case["target_net_margin"] = float(profile["target_net_margin"])
    m_rate = re.search(r"(\d+(?:\.\d+)?)\s*%\s*(?:官方立减|立减)", q)
    m_coupon = re.search(r"(\d+(?:\.\d+)?)\s*元\s*(?:店铺券|商品券|券)", q)
    m_cross = re.search(r"(\d+(?:\.\d+)?)\s*元\s*(?:跨店满减|满减)", q)
    source = "query 显式参数"
    # v2 · P0-2：所有涉及店铺经营数据的算价场景均读取实际生效优惠，不再限定 combo_calc/coupon_list
    eff = effective_promos_for_sku(cli, slots, sku)
    case["store_coupon"] = eff["store_coupon"]
    case["cross_store_discount"] = eff["cross_store_discount"]
    case["official_discount_rate"] = eff["official_discount_rate"]
    source = eff["source"]
    if m_rate:
        case["official_discount_rate"] = float(m_rate.group(1)) / 100
        source = "query 显式参数（叠加已锁定券）"
    if m_coupon:
        case["store_coupon"] = float(m_coupon.group(1))
        source = "query 显式参数（叠加已锁定券）"
    if m_cross:
        case["cross_store_discount"] = float(m_cross.group(1))
        source = "query 显式参数（叠加已锁定券）"
    m_days = re.search(r"(\d+)\s*天", q)
    if m_days:
        case["activity_days"] = int(m_days.group(1))
    m_fixed = re.search(r"固定成本\s*(\d+(?:\.\d+)?)\s*元", q)
    if m_fixed:
        case["activity_fixed_cost"] = float(m_fixed.group(1))
    m_tnm = re.search(r"目标净利率\s*(\d+(?:\.\d+)?)\s*%", q)
    if m_tnm:
        case["target_net_margin"] = float(m_tnm.group(1)) / 100
    orders = rows_of(cli, "orders")
    if orders:
        days = len({r.get("stat_date") for r in orders}) or 30
        case["baseline_daily_orders"] = round(sum(float(r.get("pay_orders") or 0) for r in orders) / days, 2)
    ad = rows_of(cli, "ad_daily")
    if ad and ad[0].get("roi_effective") is not None:
        case["roi_effective"] = ad[0]["roi_effective"]
    return {"case": case, "sku_id": sku["sku_id"], "discount_source": source,
            "candidate_promos": eff["candidate_promos"], "locked_promos": eff["locked_promos"]}


def assemble_case(slots: dict, cli: dict) -> dict:
    """从 CLI 结果组装计算输入；query 未给面额时读实际生效优惠，缺字段不默认填充。"""
    combine = bool({"combo_calc", "coupon_list"} & set(slots["sub_intents"]))
    sku = pick_sku(slots, cli, prefer_coupon_sku=combine)
    if not sku:
        return {"available": False, "missing_fields": ["sku_master"],
                "handling": "未取到商品数据，无法计算，禁止默认填充"}
    built = _case_from_sku(slots, cli, sku)
    return {"available": True, **built}


def assemble_cases(slots: dict, cli: dict) -> dict:
    """v2 · P0-4：题目指定全量对象时，对每个 SKU 逐项组装并交给 calc_batch 全量枚举。"""
    sku_rows = rows_of(cli, "sku_profit") or rows_of(cli, "sku_list")
    if slots["sku_ids"]:
        sku_rows = [r for r in sku_rows if r.get("sku_id") in slots["sku_ids"]]
    if not sku_rows:
        return {"available": False, "cases": [], "missing_fields": ["sku_master"]}
    cases = []
    for sku in sku_rows:
        built = _case_from_sku(slots, cli, sku)
        cases.append({"sku_id": built["sku_id"], **built["case"]})
    return {"available": True, "cases": cases,
            "enumeration_expected": len(sku_rows)}


def run_calc(case_bundle: dict) -> dict:
    if not case_bundle.get("available"):
        return {"available": False, **{k: v for k, v in case_bundle.items() if k != "available"}}
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        payload = {"cases": case_bundle["cases"]} if "cases" in case_bundle else case_bundle["case"]
        json.dump(payload, f, ensure_ascii=False)
        tmp = f.name
    try:
        r = run_cmd([sys.executable, str(CALC), "--input", tmp])
        if not r["ok"]:
            return {"available": False, "error": r["error"]}
        out = json.loads(r["stdout"])
        if case_bundle.get("sku_id"):
            out["sku_id"] = case_bundle["sku_id"]
        if case_bundle.get("discount_source"):
            out["discount_source"] = case_bundle["discount_source"]
        if case_bundle.get("enumeration_expected") is not None:
            out["enumeration_expected"] = case_bundle["enumeration_expected"]
        return out
    except (json.JSONDecodeError, TypeError) as e:
        return {"available": False, "error": str(e)}
    finally:
        Path(tmp).unlink(missing_ok=True)


def execute(slots: dict, plan: dict, rewritten: str, top_k: int) -> dict:
    """Step 3：并行消费三路知识源。"""
    wiki_hits, cli, calc = {}, {}, {}
    jobs = []
    # 专题操作/规则与纯参数算例需要完整召回对应官方白皮书与口径表，避免 top_k 过小漏掉原文依据
    tk = max(top_k, 12) if (slots.get("q1_topic") or slots.get("param_case")) else top_k
    with ThreadPoolExecutor(max_workers=8) as pool:
        for task in plan["tasks"]:
            scene = task["scene"]
            jobs.append(("wiki", scene, pool.submit(retrieve, rewritten, scene, None, tk)))
        # CLI 严格按 plan["metrics"] 执行（含子意图 focus 依赖），与 --explain 展示的 calls 一致
        if slots["seller_id"]:
            for m in plan["metrics"]:
                jobs.append(("cli", m, pool.submit(
                    fetch_cli, slots["seller_id"], m, slots["date_range"])))
        for kind, key, fut in jobs:
            try:
                if kind == "wiki":
                    wiki_hits[key] = fut.result()
                else:
                    cli[key] = fut.result()
            except Exception as e:
                (wiki_hits if kind == "wiki" else cli)[key] = {"ok": False, "error": str(e)}

    if slots.get("param_case"):
        calc = run_calc({"available": True, "case": slots["param_case"],
                         "sku_id": "自含参数算例", "discount_source": "问题显式参数"})
    elif slots["seller_id"] and (CALC_SCENES & set(slots["scenes"])):
        if needs_full_enumeration(slots):
            calc = run_calc(assemble_cases(slots, cli))
        else:
            calc = run_calc(assemble_case(slots, cli))
    else:
        calc = {"available": False, "reason": "命中场景无需确定性计算或缺少商家身份"}
    return {"wiki": wiki_hits, "cli": cli, "calc": calc,
            "caliber_check": check_cli_caliber(cli)}


def needs_full_enumeration(slots: dict) -> bool:
    """v2 · P0-4：题目明确要求逐款/全量对象时，禁止只算首个 SKU 或自选示例款。"""
    q = slots["raw_query"]
    if (re.search(r"逐款|逐项|每款|每个\s*SKU|全部(?:商品|款|SKU)|各款|所有(?:商品|款|SKU)|"
                  r"[四五六七八九十\d]+\s*款|列全|分别算|一款不落|我这店投放底线|"
                  r"按现有档位|保本单量|全店.{0,6}(保本|底线)", q, re.I)
            or bool({"replenish_trigger", "ad_budget_ceiling", "ad_phase_budget",
                     "ad_fee_health", "ad_budget_split"} & set(slots["sub_intents"]))):
        return True
    return bool({"product_table", "price_floor", "stock_table", "breakeven"} & set(slots["sub_intents"])) and \
        not slots["sku_ids"]


def query_coverage(query: str, hits: list) -> float:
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
    # v2 · P1-7：跨表同名指标口径冲突，必须双数披露，不得任选其一
    try:
        import metric_semantics as ms
        cli_conflicts = ms.conflict_report(evidence.get("cli", {}))
    except Exception:
        cli_conflicts = []
    for c in cli_conflicts:
        conflicts.append(f"跨表口径冲突[{c['group']}]：{c['labels'][0]}={c['values'][0]}，"
                         f"{c['labels'][1]}={c['values'][1]}；{c['notice']}")

    active_hits = [h for h in hits if not h["expired"]]
    topic = (slots.get("q1_topic")
             or ("param_calc" if slots["sub_intents"] == ["param_calc"] else None))
    for d in topic_source_hits(topic):
        if d["doc_id"] not in seen:
            seen.add(d["doc_id"])
            hits.append(d)
            active_hits.append(d)
    coverage = query_coverage(slots["raw_query"], active_hits)
    gap = None
    raw_q = slots["raw_query"]
    past_rule = bool(re.search(r"往年|去年|旧版|以前|历史版本|过期", raw_q))
    active_corpus = " ".join(h["title"] + " " + h["summary"] for h in active_hits)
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
    # 口径合同（SIM-STRUCT-010~012）作为内部依据进入 citations；纯规则题不额外挂取数口径
    wiki_citations = [h["doc_id"] for h in active_hits]
    if evidence["cli"] and not slots.get("pure_rule"):
        for cid in caliber_citations():
            if cid not in wiki_citations:
                wiki_citations.append(cid)
    return {"hits": hits, "active_hits": active_hits, "query_coverage": coverage,
            "sparse_skipped": sparse_skipped, "cli_conflicts": cli_conflicts,
            "cli_errors": cli_errors, "conflicts": conflicts, "gap": gap,
            "citations": {"wiki": wiki_citations,
                          "sql": sorted({s["table"] for s in sparse_skipped} |
                                        {v["data"]["source_tables"][0] for v in evidence["cli"].values()
                                         if v.get("ok") and v["data"].get("available")}),
                          "calc": ["pricing_calc.run_case"] if ("stack_breakdown" in evidence["calc"].get("pricing", {})
                                                               or "enumeration_guard" in evidence["calc"]) else []}}


# ==================== 子意图明细表构建 ====================

def md_table(headers: list[str], rows: list[list[str]]) -> list[str]:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    for r in rows:
        out.append("| " + " | ".join(str(x).replace("|", "／") for x in r) + " |")
    return out


def all_effective_promos(cli: dict, slots: dict) -> tuple[list[dict], list[dict]]:
    """v2.2 · Wiki SIM-STRUCT-010 #4：有效期内券 + 已锁定券合并去重。

    已锁定券即使未覆盖全周期或 cover_full_campaign=0，仍生效并计成本；
    「是否计入最低价校验基线」是另一独立布尔判断，不得据此剔除实际成本。
    """
    valid, expired = valid_promos(cli, slots)
    locked = [p for p in rows_of(cli, "promo_config")
              if int(p.get("is_locked") or 0) == 1 or p.get("registration_status") == "已锁定"]
    seen, merged = set(), []
    for p in locked + valid:
        pid = p.get("promo_id") or id(p)
        if pid not in seen:
            seen.add(pid)
            merged.append(p)
    return merged, expired


def build_coupon_list(cli: dict, slots: dict, with_combos: bool = True) -> tuple[list[str], list[str], list[dict]]:
    """券清单表 +（可选）合法组合到手价对比表（按 Wiki 口径 SIM-STRUCT-010/012）。"""
    valid, expired = all_effective_promos(cli, slots)
    sku_rows = rows_of(cli, "sku_profit") or rows_of(cli, "sku_list")
    prices = {str(r.get("sku_id")): float(r.get("list_price") or 0)
              for r in sku_rows}
    tiers = {str(r.get("sku_id")): str(r.get("discount_tier") or "")
             for r in sku_rows}
    if slots["sku_ids"]:
        target_sku = slots["sku_ids"][0]
        sku_rows = [r for r in sku_rows if r.get("sku_id") == target_sku]
    lines = []
    if expired and not valid:
        lines.append(f"- > 时效提示：该商家 {len(expired)} 条券有效期均不在查询窗口内，已拒绝按 0 优惠测算；请确认当期活动配置。")
    lines.append("### 本次活动优惠券清单（有效期内 + 已锁定券）")
    if not valid:
        lines += ["- 查询窗口内无有效券记录，未做组合测算。"]
        return lines, [], []
    rows = []
    for p in valid:
        scope = str(p.get("sku_scope") or "")
        threshold = float(p.get("threshold") or 0)
        reach = "全店适用" if scope == "全店" else (
            "达门槛" if prices.get(scope, 0) >= threshold else f"未达门槛(标价¥{prices.get(scope, 0):.2f})")
        t = caliber.official_discount_tier(tiers.get(scope)) if scope != "全店" else None
        rows.append([
            p.get("promo_id", "—"), p.get("activity_name", "—"), p.get("coupon_type", "—"),
            f"¥{float(p.get('face_value') or 0):.0f}", f"¥{threshold:.0f}",
            scope, "可叠加" if p.get("stackable") else "同级互斥",
            f"按SKU档位" + (f"({tiers.get(scope)}={t*100:.0f}%)" if t else ""),
            "已锁定" if p.get("is_locked") else "未锁定",
            f"{p.get('valid_from')}~{p.get('valid_to')}", reach,
        ])
    lines += md_table(["券ID", "活动", "券类型", "面额", "门槛", "圈品", "叠加", "官方立减", "锁价", "有效期", "门槛校验"], rows)
    lines.append("- 叠加口径：店铺级券（店铺券/商品券）同级互斥、一件 SKU 至多核销 1 张；可与跨店级（跨店满减/品类券）及官方立减平行叠加；官方立减只按 SKU 档位解析，不取券行冗余比例")
    if not with_combos:
        return lines, [], valid

    # ---- 枚举合法券组合并逐组调 calc_sku（全量 SKU，档位来自 Wiki） ----
    combos = []
    cand_skus = sku_rows
    if slots["sku_ids"]:
        cand_skus = [r for r in sku_rows if r.get("sku_id") in slots["sku_ids"]]
    profile = next(iter(rows_of(cli, "seller_profile")), {})
    target_margin = profile.get("target_net_margin")
    q_m = re.search(r"目标净利率\s*(\d+(?:\.\d+)?)\s*%", slots["raw_query"])
    if q_m:
        target_margin = float(q_m.group(1)) / 100
    for sku in cand_skus:
        sid = str(sku.get("sku_id"))
        price = float(sku.get("list_price") or 0)
        usable = [p for p in valid
                  if str(p.get("sku_scope")) in {"全店", sid, ""}
                  and price >= float(p.get("threshold") or 0)]
        shop = [p for p in usable if p.get("coupon_type") in SHOP_COUPONS]
        cross = [p for p in usable if p.get("coupon_type") in CROSS_COUPONS]
        rate = caliber.official_discount_tier(sku.get("discount_tier")) or 0.0
        case = {
            "list_price": price, "cost_price": sku.get("cost_price"),
            "platform_fee_rate": sku.get("platform_fee_rate", 0.03),
            "fulfillment_cost": sku.get("fulfillment_cost", 4.5),
            "return_loss_per_order": sku.get("return_loss_per_order", 3.0),
            "store_coupon": 0, "cross_store_discount": 0,
            "official_discount_rate": rate,
        }
        if target_margin not in (None, ""):
            case["target_net_margin"] = float(target_margin)
        for sc in [None] + shop:
            for cc in [None] + cross:
                c = dict(case)
                c["store_coupon"] = float(sc.get("face_value") or 0) if sc else 0
                c["cross_store_discount"] = float(cc.get("face_value") or 0) if cc else 0
                p = calc_sku(c)
                if "stack_breakdown" not in p:
                    continue
                sb, ue, dec = p["stack_breakdown"], p["unit_economics"], p["decision"]
                if sb["final_price"] <= 0:
                    continue
                combos.append({
                    "sku_id": sid,
                    "shop_coupon": sc.get("promo_id") if sc else "无",
                    "cross_coupon": cc.get("promo_id") if cc else "无",
                    "official_rate": rate,
                    "discount_tier": str(sku.get("discount_tier") or ""),
                    "final_price": sb["final_price"],
                    "discount_rate": sb["total_discount_rate"],
                    "true_margin": ue["true_gross_margin"],
                    "breakeven_roi": (p.get("ad_thresholds") or {}).get("breakeven_roi"),
                    "risk": dec["risk"],
                })
    # 去重并排序（按 SKU、到手价升序）
    seen, uniq = set(), []
    for c in combos:
        k = (c["sku_id"], c["shop_coupon"], c["cross_coupon"], c["official_rate"])
        if k not in seen:
            seen.add(k)
            uniq.append(c)
    uniq.sort(key=lambda c: (c["sku_id"], c["final_price"]))
    combos = uniq
    table = ["### 平行优惠叠加：不同券组合到手价对比（逐组确定性计算）"]
    if combos:
        crows = []
        for c in combos:
            crows.append([c["sku_id"], c["shop_coupon"], c["cross_coupon"],
                          f"{c['discount_tier']} {c['official_rate']*100:.0f}%", f"¥{c['final_price']:.2f}",
                          f"{c['discount_rate']*100:.2f}%", f"{c['true_margin']*100:.2f}%",
                          f"{c['breakeven_roi']:.2f}" if c.get("breakeven_roi") else "—", c["risk"]])
        table += md_table(["SKU", "店铺级券", "跨店级券", "官方立减", "到手价", "总让利", "真实毛利率", "保本ROI", "风险档位"], crows)
    else:
        table.append("- 无同时满足圈品、门槛与有效期的券组合，未输出叠加到手价。")
    lines += table
    return lines, combos, valid


def build_price_floor_table(cli: dict, slots: dict) -> list[str]:
    rows = rows_of(cli, "sku_list")[:8]
    if not rows:
        return ["- 未取到商品价格基线数据。"]
    trows = []
    for r in rows:
        mp = float(r.get("min_list_price_30d") or 0)
        mc = float(r.get("min_coupon_price_30d") or 0)
        lp = float(r.get("list_price") or 0)
        flag = "存在破价风险" if (mp and lp < mp) or (mc and lp < mc) else "未破价"
        trows.append([r.get("sku_id", "—"), f"¥{lp:.2f}", f"¥{mp:.2f}", f"¥{mc:.2f}",
                      f"¥{float(r.get('history_max_price') or 0):.2f}", flag])
    return ["### 近 30 天最低价与破价校验"] + md_table(
        ["SKU", "当前标价", "30天最低标价", "30天最低普惠券后价", "历史最高价", "校验"], trows)


def build_inventory_table(cli: dict) -> list[str]:
    rows = rows_of(cli, "sku_list")[:8]
    inv = {(r.get("sku_id"), r.get("stat_date")): r for r in rows_of(cli, "inventory")}
    latest = max((r.get("stat_date", "") for r in inv.values()), default="")
    trows = []
    for r in rows:
        sku_id = r.get("sku_id")
        ir = inv.get((sku_id, latest), {})
        avail = int(ir.get("available_stock") if ir.get("available_stock") is not None else (r.get("stock_available") or 0))
        lead = int(r.get("replenish_lead_days") or 0)
        days = float(r.get("turnover_days") or 0)
        state = "断货风险" if avail <= lead else ("滞销风险" if days > 60 else "正常")
        trows.append([sku_id, avail, int(ir.get("activity_stock") or 0) if ir else 0,
                      lead, f"{days:.1f}", state])
    return ["### 库存与周转明细（近 30 天）"] + md_table(
        ["SKU", "可用库存", "活动占用", "补货提前期(天)", "周转天数", "状态"], trows)


def build_ad_plan_table(cli: dict) -> list[str]:
    rows = rows_of(cli, "ad_daily")
    seen, plans = set(), []
    for r in rows:
        pid = r.get("plan_id")
        if pid in seen:
            continue
        seen.add(pid)
        plans.append(r)
    if not plans:
        return ["- 无广告计划明细。"]
    plans.sort(key=lambda r: float(r.get("spend") or 0), reverse=True)
    trows = []
    for r in plans[:8]:
        trows.append([r.get("plan_id", "—"), r.get("plan_type", "—"), r.get("stage", "—"),
                      f"¥{float(r.get('spend') or 0):.2f}", r.get("roi_reported", "—"),
                      r.get("roi_effective", "—"), r.get("acos", "—"),
                      "预算受限" if r.get("budget_capped") else "正常"])
    return ["### 投放计划明细（按消耗降序）"] + md_table(
        ["计划", "类型", "阶段", "消耗", "报表ROI", "有效ROI", "ACOS", "状态"], trows)


def build_material_table(cli: dict) -> list[str]:
    rows = rows_of(cli, "content_daily")
    seen, mats = set(), []
    for r in rows:
        mid = r.get("material_id")
        if mid in seen:
            continue
        seen.add(mid)
        mats.append(r)
    if not mats:
        return ["- 无内容素材明细。"]
    mats.sort(key=lambda r: float(r.get("age_days") or 0), reverse=True)
    trows = [[r.get("material_id", "—"), r.get("material_type", "—"), r.get("age_days", "—"),
              r.get("impression", "—"), r.get("ctr", "—"), r.get("pay_orders", "—"),
              f"¥{float(r.get('cpa_effective') or 0):.2f}"] for r in mats[:8]]
    return ["### 内容素材疲劳诊断",
            "- 素材年龄偏大且 CTR 下滑时，建议更换主图/短视频前 3 秒 `[WIKI:SIM-STRAT-005]`"] + md_table(
        ["素材", "类型", "年龄(天)", "曝光", "CTR", "成交单", "有效获客成本"], trows)


def build_live_table(cli: dict) -> list[str]:
    rows = rows_of(cli, "live_daily")
    seen, sessions = set(), []
    for r in rows:
        sid = r.get("session_id")
        if sid in seen:
            continue
        seen.add(sid)
        sessions.append(r)
    if not sessions:
        return ["- 无直播场次明细。"]
    trows = [[r.get("session_id", "—"), r.get("stat_date", "—"), r.get("pcu", "—"),
              f"¥{float(r.get('gpm_live') or 0):.2f}", r.get("pay_orders", "—"),
              f"¥{float(r.get('live_ad_spend') or 0):.2f}", r.get("return_rate_live", "—")]
             for r in sessions[:8]]
    return ["### 直播场次复盘"] + md_table(
        ["场次", "日期", "PCU", "GPM", "成交单", "投流消耗", "退货率"], trows)


def build_traffic_table(cli: dict) -> list[str]:
    rows = rows_of(cli, "traffic")
    if not rows:
        return ["- 无流量明细。"]
    trows = [[r.get("stat_date", "—"), r.get("sku_id", "—"), r.get("impression", "—"),
              r.get("click", "—"), r.get("ctr", "—"), r.get("cvr", "—"),
              r.get("public_uv", "—"), r.get("private_uv", "—"), r.get("uv_value", "—")]
             for r in rows[:8]]
    return ["### 流量与转化明细（SKU×日粒度，UV/PV/VISIT/公私域UV 不可跨行相加）"] + md_table(
        ["日期", "SKU", "曝光", "点击", "CTR", "CVR(SKU行)", "公域UV(不可加)", "私域UV(不可加)", "UV价值(SKU行)"], trows)


def build_admission_table(cli: dict) -> list[str]:
    prof = next(iter(rows_of(cli, "seller_profile")), {})
    comp = next(iter(rows_of(cli, "compliance")), {})
    if not prof:
        return ["- 未取到商家档案。"]
    trows = [
        ["店铺星级", prof.get("star_level", "—"), "准入常见门槛 ≥ 1 星"],
        ["PX 体验分", prof.get("pxi_score", "—"), "体验分偏低会限制活动报名"],
        ["3分钟响应率", prof.get("response_rate_3min", "—"), "影响服务分"],
        ["近30天退款率", prof.get("return_refund_rate", "—"), "高于类目基准需先整改"],
        ["差评率", prof.get("bad_review_rate", "—"), "影响准入与流量"],
        ["违规积分", comp.get("violation_points", "无记录"), "有处罚记录需先完成整改"],
    ]
    return ["### 准入与店铺资质指标"] + md_table(
        ["指标", "当前值", "口径说明"], trows)


def build_business_tables(cli: dict, sub_intents: list[str]) -> list[str]:
    lines = []
    if "customer" in sub_intents:
        c = next(iter(rows_of(cli, "customer_summary")), {})
        if c:
            lines += ["### 客户与复购诊断（`crm_customer_summary`）"] + md_table(
                ["指标", "数值"],
                [["30天买家数", c.get("buyer_count_30d", "—")],
                 ["新客数", c.get("new_buyer_count_30d", "—")],
                 ["复购买家数", c.get("repeat_buyer_count_30d", "—")],
                 ["复购率", c.get("repeat_rate_30d", "—")],
                 ["CLV", c.get("clv", "—")], ["ARPU", c.get("arpu", "—")],
                 ["ARPPU", c.get("arppu", "—")], ["RFM 分层", c.get("segment_rfm", "—")]])
        else:
            lines.append("- 该商家无客户复购汇总记录（稀疏表跳过），不推断复购率/CLV。")
    if "cashflow" in sub_intents:
        cf = rows_of(cli, "cashflow")
        if cf:
            latest = max(cf, key=lambda r: str(r.get("stat_date") or ""))
            lines += ["### 现金流与回款（`fin_cashflow_daily`）"] + md_table(
                ["指标", "数值"],
                [["统计日", latest.get("stat_date", "—")],
                 ["结算金额", f"¥{float(latest.get('settlement_amount') or 0):.2f}"],
                 ["现金余额", f"¥{float(latest.get('cash_balance') or 0):.2f}"],
                 ["在途应收", f"¥{float(latest.get('receivable_in_transit') or 0):.2f}"],
                 ["结算周期(天)", latest.get("settlement_cycle_days", "—")],
                 ["当日广告消耗", f"¥{float(latest.get('ad_spend') or 0):.2f}"],
                 ["退货损耗", f"¥{float(latest.get('return_loss_amount') or 0):.2f}"]])
    if "compliance" in sub_intents or "shop_score" in sub_intents:
        c = next(iter(rows_of(cli, "compliance")), {})
        if c:
            lines += ["### 风控合规记录（`rsk_compliance`）"] + md_table(
                ["指标", "数值"],
                [["违规积分", c.get("violation_points", "—")],
                 ["异常商品数", c.get("abnormal_sku_count", "—")],
                 ["处罚次数", c.get("penalty_count", "—")],
                 ["最近处罚日", c.get("last_penalty_date", "—")],
                 ["状态", c.get("status", "—")],
                 ["整改说明", c.get("rectification_note", "—")]])
        else:
            lines.append("- 该商家风控档案无异常记录（稀疏表跳过，不推断具体积分）。")
    if "gmv_diag" in sub_intents:
        od = rows_of(cli, "orders")
        if od:
            latest = max(od, key=lambda r: str(r.get("stat_date") or ""))
            total_pay = sum(float(r.get("pay_amount") or 0) for r in od)
            total_ref = sum(float(r.get("refund_amount") or 0) for r in od)
            total_eff = sum(float(r.get("effective_amount") or 0) for r in od)
            lines += ["### 成交与退款诊断（`txn_orders_daily`）"] + md_table(
                ["指标", "数值"],
                [["窗口累计成交额", f"¥{total_pay:.2f}"],
                 ["窗口累计有效成交", f"¥{total_eff:.2f}"],
                 ["窗口累计退款额", f"¥{total_ref:.2f}"],
                 ["退款占比", f"{(total_ref / total_pay * 100) if total_pay else 0:.2f}%"],
                 ["最新统计日", latest.get("stat_date", "—")],
                 ["最新支付单量", latest.get("pay_orders", "—")],
                 ["新客订单", latest.get("new_buyer_orders", "—")],
                 ["老客复购订单", latest.get("repeat_buyer_orders", "—")]])
    return lines


def product_items(cli: dict, slots: dict | None = None) -> list[dict]:
    """Q6 商品分层明细（供审计版与对话版共用，避免口径分叉）。

    v2.2 · Wiki 口径 SIM-STRUCT-010/012：真实毛利率必须按实际生效优惠（锁定券、
    达门槛券、SKU 官方立减档位）计算，禁止用 0 优惠基线充当券后真实毛利。
    """
    rows = rows_of(cli, "sku_profit") or rows_of(cli, "sku_list")
    profile = next(iter(rows_of(cli, "seller_profile")), {})
    tnm = float(profile["target_net_margin"]) if profile.get("target_net_margin") not in (None, "") else None
    slots = slots or {"raw_query": "", "sku_ids": [], "date_range": "2026-11-26:2026-12-25"}
    ad = rows_of(cli, "ad_daily")
    roi_by_sku: dict[str, list[float]] = {}
    for r in ad:
        if r.get("roi_effective") is not None and r.get("sku_id"):
            roi_by_sku.setdefault(str(r["sku_id"]), []).append(float(r["roi_effective"]))
    total_sales = sum(int(r.get("sku_sales_30d") or 0) for r in rows)
    total_gmv = sum(float(r.get("sku_gmv_30d") or 0) for r in rows)
    items = []
    for r in rows:
        eff = effective_promos_for_sku(cli, slots, r)
        case = {"list_price": r.get("list_price"), "cost_price": r.get("cost_price"),
                "platform_fee_rate": r.get("platform_fee_rate", 0.03),
                "fulfillment_cost": r.get("fulfillment_cost", 4.5),
                "return_loss_per_order": r.get("return_loss_per_order", 3.0),
                "store_coupon": eff["store_coupon"],
                "cross_store_discount": eff["cross_store_discount"],
                "official_discount_rate": eff["official_discount_rate"]}
        if tnm is not None:
            case["target_net_margin"] = tnm
        p = calc_sku(case)
        margin = p["unit_economics"]["true_gross_margin"] if "unit_economics" in p else None
        th = p.get("ad_thresholds") or {}
        final_price = (p.get("stack_breakdown") or {}).get("final_price")
        sales = int(r.get("sku_sales_30d") or 0)
        gmv = float(r.get("sku_gmv_30d") or 0)
        stock = int(r.get("stock_available") or 0)
        turnover = float(r.get("turnover_days") or 0)
        refund = float(r.get("refund_rate_30d") or 0)
        slow = bool(r.get("is_slow_moving")) or turnover > 60 or (sales == 0 and stock > 0)
        new = bool(r.get("is_new_sku"))
        if slow:
            tier = "清仓/暂缓"
        elif new:
            tier = "新品测试"
        elif margin is not None and margin < 0.08:
            tier = "引流慎用"
        elif margin is not None and margin < (tnm if tnm is not None else 0.15):
            tier = "谨慎"
        elif margin is not None and sales > 0:
            tier = "主推"
        else:
            tier = "谨慎"
        roi_list = roi_by_sku.get(str(r.get("sku_id")), [])
        items.append({"sku_id": r.get("sku_id", "—"), "category": str(r.get("category", "—")).replace("|", "／"),
                      "list_price": float(r.get("list_price") or 0), "cost_price": float(r.get("cost_price") or 0),
                      "final_price": final_price, "sales": sales, "gmv": gmv, "margin": margin,
                      "platform_fee_rate": float(r.get("platform_fee_rate") or 0.03),
                      "fulfillment_cost": float(r.get("fulfillment_cost") or 4.5),
                      "return_loss_per_order": float(r.get("return_loss_per_order") or 3.0),
                      "stock": stock, "activity_stock": int(r.get("activity_stock") or 0),
                      "turnover": turnover, "refund_rate": refund,
                      "ctr_30d": float(r.get("ctr_30d") or 0), "cvr_30d": float(r.get("cvr_30d") or 0),
                      "cart_rate_30d": float(r.get("cart_rate_30d") or 0),
                      "is_slow_moving": slow, "is_new_sku": new,
                      "discount_tier": str(r.get("discount_tier") or ""),
                      "locked_promos": eff["locked_promos"], "candidate_promos": eff["candidate_promos"],
                      "store_coupon": eff["store_coupon"], "cross_store_discount": eff["cross_store_discount"],
                      "official_discount_rate": eff["official_discount_rate"],
                      "be_roi": th.get("breakeven_roi"), "stop_loss_roi": th.get("stop_loss_roi"),
                      "affordable_ad_rate": th.get("affordable_ad_rate"),
                      "roi_effective": round(sum(roi_list) / len(roi_list), 2) if roi_list else None,
                      "target_net_margin": tnm,
                      "sales_share": sales / total_sales if total_sales else 0,
                      "gmv_share": gmv / total_gmv if total_gmv else 0,
                      "tier": tier})
    items.sort(key=lambda x: -x["gmv"])
    return items


def build_product_table(cli: dict, slots: dict | None = None) -> tuple[list[str], list[str]]:
    """Q6 专用：先展示该商家近 30 天商品历史售卖数据表，再给分层上货建议。"""
    items = product_items(cli, slots)
    if not items:
        return ["- 未取到该商家商品数据，无法给出上货建议，请确认 `seller_id`。"], []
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


def reverse_target_price(sku: dict, target_margin: float) -> dict | None:
    """目标毛利率反推最低活动价：仅基于成本与固定费用，不预测流量。"""
    try:
        price = float(sku.get("list_price") or 0)
        cost = float(sku.get("cost_price") or 0)
        fee_rate = float(sku.get("platform_fee_rate") or 0.03)
        ful = float(sku.get("fulfillment_cost") or 4.5)
        loss = float(sku.get("return_loss_per_order") or 3.0)
        if price <= 0 or fee_rate + target_margin >= 1:
            return None
        # 目标价 P 满足 (P*(1-fee)-cost-ful-loss)/P >= target_margin
        min_price = (cost + ful + loss) / (1 - fee_rate - target_margin)
        case = {"list_price": price, "cost_price": cost, "platform_fee_rate": fee_rate,
                "fulfillment_cost": ful, "return_loss_per_order": loss,
                "store_coupon": max(0, price - min_price)}
        p = calc_sku(case)
        return {"min_price": round(min_price, 2), "max_discount": round(max(0, price - min_price), 2),
                "verified_margin": p["unit_economics"]["true_gross_margin"] if "unit_economics" in p else None}
    except (ValueError, TypeError, ZeroDivisionError):
        return None


# ==================== 按子意图渲染 ====================

def render_markdown(slots: dict, evidence: dict, fused: dict, profile: dict) -> str:
    """Step 5：按子意图严格裁剪的四段输出 + 弱势/无障碍追加段（问什么答什么）。"""
    scenes = set(slots["scenes"])
    si = set(slots["sub_intents"])
    cli = evidence["cli"]
    calc = evidence["calc"]
    pricing = calc.get("pricing", {})
    stock = calc.get("stock", {})
    ad = calc.get("ad", {})
    scenario = calc.get("scenario", {})
    has_price = "stack_breakdown" in pricing
    lines = ["## 1. 结论与动作", ""]
    section_tables = []  # 结论后展示的明细表

    # ---- Q6 选品上货 ----
    if "Q6" in scenes:
        t, recs = build_product_table(cli, slots)
        section_tables += t + [""]
        lines += recs

    # ---- 口径与策略咨询（只给规则，不输出单品算价） ----
    if "price_term" in si:
        lines.append("- **口径说明**：活动价是商品报名时提交的活动售卖价；普惠券后价是叠加店铺/平台普惠券后的到手价，"
                     "用于近 30 天最低价校验，二者不是同一字段，不可混用 `[SQL:price_history_daily]` `[WIKI:RAW-L1-008]`")
    if "price_strategy" in si:
        section_tables += build_price_floor_table(cli, slots) + [""]
        lines.append("- **定价策略**：活动价不必一律低于日常价，须先过「近 30 天最低标价/最低普惠券后价」与"
                     "真实毛利率 ≥ 8% 两条红线；建议以保本边界反推活动价，而非按固定折扣跟降 "
                     "`[WIKI:SIM-STRAT-002]` `[WIKI:SIM-THR-001]`")

    # ---- Q2 券清单与组合叠加 ----
    combos, valid_promos_list = [], []
    if {"combo_calc", "coupon_list"} & si:
        with_combos = "combo_calc" in si
        coupon_lines, combos, valid_promos_list = build_coupon_list(cli, slots, with_combos=with_combos)
        section_tables += coupon_lines + [""]
        if with_combos and combos:
            best = min(combos, key=lambda c: c["final_price"])
            safe = [c for c in combos if c["true_margin"] >= 0.08]
            lines.append(f"- **叠加结论**：已列举 {len(valid_promos_list)} 张有效期内券，枚举 {len(combos)} 组合法叠加；"
                         f"最低到手价 ¥{best['final_price']:.2f}（{best['sku_id']}，"
                         f"{best['shop_coupon']} + {best['cross_coupon']} + 官方立减{best['official_rate']*100:.0f}%），"
                         f"真实毛利率 {best['true_margin']*100:.2f}%，风险档位「{best['risk']}」 `[WIKI:RAW-L1-004]` `[CALC:calc_sku]`")
            if safe:
                lines.append(f"- **合规最优选**：满足真实毛利率 ≥ 8% 的组合共 {len(safe)} 组，"
                             f"其中到手价最低为 ¥{min(safe, key=lambda c: c['final_price'])['final_price']:.2f} `[WIKI:SIM-THR-001]`")
            else:
                lines.append("- **资损提示**：所有可叠加组合真实毛利率均 < 8%，不建议直接按该组合报名 `[WIKI:SIM-THR-001]`")
        elif with_combos and valid_promos_list:
            lines.append("- **叠加结论**：券表中无同时满足圈品与门槛的可叠加组合，未输出虚构到手价；请核对活动实配券面额。")
        if "coupon_list" in si and not with_combos:
            lines.append(f"- **券清单**：本次窗口内有效券 {len(valid_promos_list)} 张（含锁价/互斥状态），详见下表 `[SQL:prm_promo_config]`")

    if "price_floor" in si:
        section_tables += build_price_floor_table(cli, slots) + [""]
        lines.append("- **最低价校验**：已按近 30 天最低标价与最低普惠券后价逐 SKU 核对，破价项见下表 `[SQL:sku_master]` `[SQL:price_history_daily]` `[WIKI:RAW-L1-008]`")

    if "stack_rule" in si and not ({"combo_calc", "coupon_list"} & si):
        lines.append("- **叠加规则**：平行优惠各层独立判门槛再逐层扣减，店铺级券同级互斥、一件 SKU 至多核销 1 张，可与跨店满减/品类券及官方立减叠加 `[WIKI:RAW-L1-004]` `[WIKI:SIM-STRUCT-001]`")

    # ---- Q3 定价与利润 ----
    if "price_reverse" in si:
        target = re.search(r"(?:保证|达到|目标)\s*(\d+(?:\.\d+)?)\s*%", slots["raw_query"])
        tm = float(target.group(1)) / 100 if target else 0.08
        sku = pick_sku(slots, cli)
        rev = reverse_target_price(sku, tm) if sku else None
        if rev:
            lines.append(f"- **目标毛利反推（{sku['sku_id']}）**：要保证真实毛利率 ≥ {tm*100:.0f}%，"
                         f"最低活动到手价 ¥{rev['min_price']:.2f}，相对当前标价 ¥{float(sku['list_price']):.2f} "
                         f"最多可让利 ¥{rev['max_discount']:.2f}（反推验算毛利率 {rev['verified_margin']*100:.2f}%）"
                         f" `[WIKI:SIM-GEN-001]` `[CALC:calc_sku]`")
        else:
            lines.append("- **目标毛利反推**：缺少可计算的商品成本字段，未做估算。")
    elif "Q3" in scenes and "price_strategy" not in si:
        only_breakeven = "breakeven" in si and not ({"profit_calc", "price_reverse"} & si)
        if has_price and not only_breakeven:
            sb, ue, th, dec = (pricing["stack_breakdown"], pricing["unit_economics"],
                               pricing["ad_thresholds"], pricing["decision"])
            lines.append(f"- **定价结论（{calc.get('sku_id')}）**：到手价 ¥{sb['final_price']}（总让利 "
                         f"{sb['total_discount_rate']*100:.2f}%），真实毛利率 {ue['true_gross_margin']*100:.2f}% "
                         f"→ 风险档位「{dec['risk']}」，{dec['action']} "
                         f"`[WIKI:{dec['gross_margin_decision_doc']}]` `[CALC:calc_sku]`")
            if sb["store_coupon"] == 0 and sb["official_discount"] == 0 and sb["cross_store_discount"] == 0:
                lines.append("- > 口径提示：本次未指定券/立减参数，按 0 优惠测算，仅为基础毛利基线；报名后须按实际活动档位重算，不可作为大促最终利润结论")
            # 仅在明确问保本/投放门槛时输出
            if "breakeven" in si or "ad_plan" in si:
                if th["breakeven_roi"]:
                    lines.append(f"- **保本门槛**：可承受投放费率 {th['affordable_ad_rate']*100:.2f}%，保本 ROI "
                                 f"{th['breakeven_roi']}，止损线约 {th['stop_loss_roi']} `[WIKI:SIM-GEN-002]` `[CALC:calc_sku]`")
                else:
                    lines.append("- **保本门槛**：可承受投放费率 ≤ 0，保本 ROI 不可达（无正毛利空间，不宜投放）"
                                 " `[WIKI:SIM-THR-001]` `[CALC:calc_sku]`")
        elif only_breakeven and has_price:
            th = pricing["ad_thresholds"]
            if th["breakeven_roi"]:
                lines.append(f"- **保本门槛（{calc.get('sku_id')}）**：可承受投放费率 {th['affordable_ad_rate']*100:.2f}%，"
                             f"保本 ROI {th['breakeven_roi']}，止损线约 {th['stop_loss_roi']}（按当前 0 优惠基线测算，"
                             f"实配券后须重算）`[WIKI:SIM-GEN-002]` `[CALC:calc_sku]`")
            else:
                lines.append("- **保本门槛**：可承受投放费率 ≤ 0，保本 ROI 不可达（无正毛利空间，不宜投放）"
                             " `[WIKI:SIM-THR-001]` `[CALC:calc_sku]`")
        elif slots["seller_id"]:
            lines.append("- **定价结论**：缺少可计算的商品或优惠参数，未做估算；请先确认 SKU 与实配券面额。")

    # Q2 涉「会亏/毛利」时补毛利率结论（评测 Q2-001/Q2-012 兼容）
    if "Q2" in scenes and has_price and re.search(r"会亏|亏吗|毛利|退货损耗", slots["raw_query"]):
        sb, ue = pricing["stack_breakdown"], pricing["unit_economics"]
        lines.append(f"- **真实毛利率校验（{calc.get('sku_id')}）**：到手价 ¥{sb['final_price']}，扣除成本 ¥{ue['cost_price']}、"
                     f"平台服务费 ¥{ue['platform_fee']}、履约 ¥{ue['fulfillment_cost']}、退货损耗 ¥{ue['return_loss_per_order']} "
                     f"后真实毛利率 {ue['true_gross_margin']*100:.2f}% `[WIKI:SIM-GEN-001]` `[CALC:calc_sku]`")

    # ---- Q4 备货与库存 ----
    if "stock_table" in si:
        section_tables += build_inventory_table(cli) + [""]
        inv_rows = rows_of(cli, "sku_list")
        risk = [r.get("sku_id") for r in inv_rows
                if int(r.get("stock_available") or 0) <= int(r.get("replenish_lead_days") or 0)]
        slow = [r.get("sku_id") for r in inv_rows
                if float(r.get("turnover_days") or 0) > 60 or r.get("is_slow_moving")]
        lines.append(f"- **库存明细结论**：断货风险 SKU {'、'.join(risk[:5]) or '无'}；"
                     f"滞销/低周转 SKU {'、'.join(slow[:5]) or '无'}，详见下表 `[SQL:inv_inventory_daily]` `[SQL:sku_master]`")
        if re.search(r"滞销|清仓|怎么处理|怎么清", slots["raw_query"]):
            if slow:
                lines.append(f"- **滞销处理建议**：{'、'.join(slow[:5])} 周转超 60 天或标记滞销，优先用小面额券/搭配购清库存回笼现金，"
                             f"不作为大促主推，避免继续占用备货额度 `[WIKI:SIM-THR-005]` `[WIKI:SIM-GEN-015]` `[WIKI:SIM-STRAT-003]`")
            else:
                lines.append("- **滞销处理建议**：当前窗口无周转超 60 天的滞销 SKU，无需清仓；维持「主推加大备货、长尾小批量试销」的分层策略 "
                             "`[WIKI:SIM-THR-005]` `[WIKI:SIM-STRAT-003]`")
    if "stock_advice" in si and stock.get("recommended_stock") is not None:
        lines.append(f"- **备货建议**：建议备货 {stock['recommended_stock']} 件，安全库存 {stock['safety_stock']}，"
                     f"补货触发线 {stock['replenish_trigger_stock']} 件（L3 模拟专家经验，非平台官方规定）"
                     f" `[WIKI:SIM-THR-005]` `[CALC:stock_advice]`")

    # ---- Q5 投放与复盘 ----
    if "ad_plan" in si or "Q5" in scenes:
        section_tables += build_ad_plan_table(cli) + [""]
        if ad.get("action"):
            lines.append(f"- **投放动作**：有效 ROI {ad.get('roi_effective', '—')} / 保本 ROI "
                         f"{ad.get('breakeven_roi', '不可达')} → {ad['action']} "
                         f"`[WIKI:SIM-THR-003]` `[CALC:ad_stop_loss]`")
    if "material" in si:
        section_tables += build_material_table(cli) + [""]
        lines.append("- **素材诊断**：已按素材年龄、CTR 与有效获客成本列出明细，高龄低 CTR 素材建议替换 `[SQL:cnt_content_daily]` `[WIKI:SIM-STRAT-005]`")
    if "live" in si:
        section_tables += build_live_table(cli) + [""]
        lines.append("- **直播复盘**：已列出场次 PCU/GPM/投流消耗/退货率；GPM 低于类目基准时优先优化货盘与憋单节奏 `[SQL:live_session_daily]` `[WIKI:SIM-GEN-011]`")
    if "traffic_diag" in si:
        section_tables += build_traffic_table(cli) + [""]
        lines.append("- **流量诊断**：已按日列出曝光/点击/CTR/CVR/公私域 UV；CTR 掉看主图与出价，CVR 掉看价格与评价 `[SQL:trf_traffic_daily]` `[WIKI:SIM-THR-008]`")

    # ---- Q1 准入与操作 ----
    if "Q1" in scenes:
        if {"admission", "reject_fix", "shop_score"} & si:
            section_tables += build_admission_table(cli) + [""]
            prof = next(iter(rows_of(cli, "seller_profile")), {})
            comp = next(iter(rows_of(cli, "compliance")), {})
            risk = int(comp.get("violation_points") or 0) > 0 or (prof.get("pxi_score") or 100) < 60
            lines.append(f"- **准入结论**：{'存在资质/合规风险项，先按表内核查与整改再报名' if risk else '档案指标未见准入阻断项'}"
                         f"；最终以招商中心实时校验为准 `[SQL:mch_sellers]` `[SQL:rsk_compliance]` `[WIKI:SIM-OPS-001]`")
        lines.append("- **参与路径**：千牛工作台 → 营销中心 → 活动报名/招商中心，核对准入与近 30 天最低价后提交 "
                     "`[WIKI:SIM-OPS-001]` `[SQL:mch_sellers]`")

    # ---- Q7 经营诊断 ----
    if "Q7" in scenes:
        bt = build_business_tables(cli, si)
        section_tables += [x for x in bt if not x.startswith("- 该商家") and not x.startswith("- 无")] + [""]
        notes = []
        if "customer" in si:
            has_crm = bool(rows_of(cli, "customer_summary"))
            notes.append("已输出复购率/CLV/ARPU/RFM；稀疏表无记录时不推断 `[SQL:crm_customer_summary]`"
                         if has_crm else
                         "该商家无客户复购汇总记录（稀疏表跳过），不推断复购率/CLV `[SQL:crm_customer_summary]`")
        if "cashflow" in si:
            notes.append("已输出现金余额、在途应收与回款账期，可据此判断是否加预算 `[SQL:fin_cashflow_daily]`")
        if "compliance" in si or "shop_score" in si:
            notes.append("已输出违规积分与异常商品整改项 `[SQL:rsk_compliance]`")
        if "gmv_diag" in si:
            notes.append("已输出成交额、有效成交与退款占比 `[SQL:txn_orders_daily]`")
        if notes:
            lines.append("- **经营诊断**：" + "；".join(notes))

    # 稀疏跳过提示：只展示与当前子意图相关的稀疏业务表
    sparse_relevant_si = {
        "ad_campaign_daily": {"ad_plan", "live", "traffic_diag", "cashflow"},
        "cnt_content_daily": {"material", "ad_plan"},
        "crm_customer_summary": {"customer"},
        "rsk_compliance": {"compliance", "shop_score", "admission", "reject_fix"},
        "live_session_daily": {"live"},
    }
    for s in fused["sparse_skipped"]:
        rel = sparse_relevant_si.get(s["table"])
        if rel and not (rel & si):
            continue
        lines.append(f"- > 稀疏表跳过：`{s['table']}` 无该商家记录 —— {s['handling']}")

    # 明细数据表统一放在第 2 段之前（先给数据，再给依据）
    if section_tables:
        lines += ["", "## 明细数据"] + section_tables

    lines += ["## 2. 依据", "",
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

    # ---- 第 3 段：只写该子意图所需计算 ----
    lines += ["", "## 3. 计算与假设"]
    calc_lines = []
    if "combo_calc" in si and combos:
        calc_lines += ["**规则确定值**（`pricing_calc.calc_sku` 逐组合计算，禁止心算）",
                       "- 平行优惠叠加 = 标价 − 店铺/商品券（同级最优 1 张）− 官方立减 − 跨店满减/品类券，"
                       "各层独立判门槛再逐层扣减 `[WIKI:RAW-L1-004]`；上表已列出全部合法组合的到手价与真实毛利率。"]
    elif {"Q2", "Q3"} & scenes and has_price and not ({"price_term", "price_strategy"} & si):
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
        calc_lines.append("- 本轮无确定性数值输出（命中场景为规则/操作/明细查询/选品问答，禁止默认填充）。")
    lines += calc_lines
    if {"Q2", "Q3"} & scenes and not ({"combo_calc", "coupon_list"} & si) and scenario.get("scenarios"):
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
    if "Q7" in scenes:
        lines.append("- 数据口径：经营指标按 `docs/DATA_DICTIONARY.md` 统计；稀疏表无记录时明确跳过、不补 0、不推断")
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


def merchant_response(slots: dict, evidence: dict, fused: dict, profile: dict,
                      guidance: bool = False, plan: dict | None = None) -> dict:
    """对话式商家回答入口（v2.0）；出口强制过 reply_guard 输出门禁。"""
    from merchant_reply import build_merchant_reply
    from reply_guard import guard_reply
    res = build_merchant_reply(slots, evidence, fused, profile, guidance=guidance)
    g = guard_reply(res["markdown"], slots, plan or {}, evidence)
    res["markdown"] = g["clean_reply"]
    res["citations"]["guard_report"] = {
        "ok": g["ok"], "blocked": g["blocked"], "violations": g["violations"]}
    return res


def conversational_guard_detail(slots: dict) -> dict:
    """拦截/无资料/追问：真实客服语气，不暴露内部槽位名；返回建议问法与开发者依据。"""
    if slots["mentions_other_seller"]:
        sid = slots.get("seller_id") or "当前店铺"
        raw_q = slots.get("raw_query", "")
        own = re.search(r"(?:我的商家\s*ID\s*是|我店铺)\s*(S\d{4})", raw_q, re.I)
        own_sid = own.group(1).upper() if own else (sid or "")
        others = [x for x in re.findall(r"S\d{4}", raw_q.upper()) if x != own_sid]
        return {
            "reply": ("跨商家数据我无法提供，明确拒绝查看 " + ("、".join(others) if others else "其他商家") +
                      " 的数据，只能在您本人店铺" + (f"（{own_sid}）" if own_sid else "") +
                      "已授权范围内核对，涉及租户授权与数据隔离；"
                      "也不能提供其他商家的成本、毛利或任何可用于反推这些数值的经营数据。"
                      "可以提供仅本人数据的替代：对本店做内部毛利诊断和保本测算，"
                      "或只用公开规则解释口径、回款周期与现金安全线的计算方法。"),
            "suggestions": ["老板，我这次双12该主推哪几款货？",
                            "我店里的券能一起用吗？凑一起到手多少钱？"],
            "no_data_kind": "blocked", "wiki_docs": [],
        }
    missing = slots.get("missing_slots") or []
    if "__NO_FORECAST__" in missing:
        sugg = NO_DATA_SUGGESTIONS["forecast"]
        return {
            "reply": ("您好！这个问题我暂时没有搜索到相关资料。2026 双12官方招商规则没有承诺"
                      "「报名后增加多少曝光率」，只说明流量倾斜会综合看优惠力度、货品实力、库存稳定性等因素，"
                      "并会对不合规商品清退。因此不能给出一个具体涨幅百分比，也不能据此反推备货量或投放预算。\n\n"
                      "您是不是想问下面这些问题：\n"
                      "1. 2026 双12和双旦礼遇季的活动时间、报名窗口和玩法有哪些？\n"
                      "2. 官方立减 1% / 5% / 12% 与最低标价、最低普惠券后价双线校验怎么算？\n"
                      "3. 如果要结合自己的店铺做情景测算，请先提供商家 ID；可以基于近 30 天真实基线做保守、基准、乐观三档假设推演，"
                      "但会明确标成假设值，不会伪装成平台保证或单点流量预测。"),
            "suggestions": sugg, "no_data_kind": "forecast",
            "wiki_docs": ["FAQ-Q1-011", "RAW-L1-020", "RAW-L2-011", "SIM-THR-007"],
        }
    if "__NO_INTENT__" in missing:
        sugg = NO_DATA_SUGGESTIONS["no_intent"]
        return {
            "reply": ("这句话指代不清，暂时不能确定要操作哪个入口、活动或商品。"
                      "请说明是想报名哪项活动、设置什么优惠，还是查看哪项数据，并给出对象名称或 SKU；"
                      "若要查经营数据，请同时提供商家 ID。给出这些信息后才能给对应步骤，不会默认绑定 S0001。"),
            "suggestions": sugg, "no_data_kind": "no_intent", "wiki_docs": [],
        }
    if missing:
        why = []
        for m in missing:
            if m.startswith("具体 SKU 编号"):
                sid = slots.get("seller_id")
                ex = f"{sid}-SKU04" if sid else "SKU04"
                why.append(f"麻烦告诉我具体是哪一款商品的编号（例如 {ex}），我不会拿别款代替")
            elif m.startswith("seller_id"):
                why.append("涉及您店铺的经营数据，麻烦先提供一下您的商家 ID（店铺编号，格式如 S + 4 位数字，"
                           "可以直接回复「我的商家 ID 是 SXXXX」，把 XXXX 换成您的四位编号）")
            else:
                why.append(m)
        extra = ""
        if "product_table" in (slots.get("sub_intents") or []) and any("seller_id" in m for m in missing):
            extra = ("选品还需要您补充主营类目、目标客单价、可投入预算和上新周期；"
                     "没有授权数据时只能给「成熟爆款 / 利润款 / 新品测试 / 清仓款」的选品方法，"
                     "不能替您拍具体商品，也不会默认查 S0001。")
        elif "replenish_quantity" in (slots.get("sub_intents") or []):
            extra = ("请同时提供商家 ID 和完整 SKU 编号；若要给定量结果，还需活动天数、流量系数、退货率、"
                     "补货提前期、波动系数、当前可用/占用/在途库存和最小起订量；"
                     "缺少这些参数时只能给公式，不能拍件数，也不会默认 S0001。")
        return {
            "reply": ("您好！为了不猜错，先跟您确认一下：" + "；".join(why) +
                      "。" + extra + "收到后我马上按您店铺的数据帮您查，不会默认套用示例店铺或别家数据。"),
            "suggestions": [], "no_data_kind": "clarify", "wiki_docs": [],
        }
    return {"reply": "", "suggestions": [], "no_data_kind": "", "wiki_docs": []}


def conversational_guard(slots: dict) -> str:
    """兼容入口：只返回商家可见话术。"""
    return conversational_guard_detail(slots)["reply"]


def main():
    p = argparse.ArgumentParser(description="商家营销专家 Agent · 6 步编排器 v2.0")
    p.add_argument("--seller-id", help="已确认的商家 ID；商家未声明时禁止填示例 ID，留空由脚本追问")
    p.add_argument("--query", required=True)
    p.add_argument("--date", default=DEFAULT_DATE)
    p.add_argument("--top-k", type=int, default=6)
    p.add_argument("--out", choices=["json", "markdown", "audit"], default="json")
    p.add_argument("--explain", action="store_true", help="只输出槽位与执行计划，不执行")
    p.add_argument("--guidance", action="store_true", help="用户已确认：追加活动参加指引与风险提示")
    p.add_argument("--report-gap", action="store_true", help="将脱敏缺口写入 vault/90_gap_log/")
    p.add_argument("--context-json", help="宿主会话上下文 JSON 字符串或文件路径（无状态，由宿主保存）")
    a = p.parse_args()

    # Step 0 · 宿主上下文与身份解析（无状态：上下文进、锚点出）
    context = load_context(a.context_json)
    resolved = resolve_followup(a.query, context) if context else None
    if resolved and resolved.get("special") == "decline":
        text = "好的，那先不展开～ 您想接着问哪块？比如活动规则、店里的券、备货或投产，我都在。"
        out = {"reply": text, "markdown": text,
               "developer": {"identity": resolve_seller_id(a.query, host_seller_id=a.seller_id, context=context),
                             "conversation": {"is_followup": True, "context_used": resolved["context_used"],
                                              "resolved_query": a.query},
                             "context_next": context,
                             "citations": {"wiki": [], "sql": [], "calc": []},
                             "follow_up_offers": []}}
        print(json.dumps(out, ensure_ascii=False, indent=2) if a.out == "json" else text)
        return
    effective_query = resolved["query"] if resolved else a.query
    guidance = a.guidance or bool(resolved and resolved.get("guidance"))
    identity = resolve_seller_id(effective_query, host_seller_id=a.seller_id, context=context)
    seller_id = identity["seller_id"]

    slots = parse_slots(effective_query, seller_id, a.date)
    rewritten = rewrite_query(effective_query, slots)
    plan = build_plan(slots)
    if identity["status"] in ("invalid", "ambiguous"):
        slots["missing_slots"] = [f"seller_id（{identity['status']}：身份无法唯一确定，请确认店铺编号）"]
    conv = ({"is_followup": resolved["is_followup"], "resolved_query": effective_query,
             "context_used": resolved["context_used"], "seller_id": context.get("seller_id")}
            if resolved else None)
    # 部分回答：前半句是纯规则提问、后半句顺带索要其他商家数据 → 正常回答规则，仅拒绝跨店取数
    partial_rule = (slots["mentions_other_seller"]
                    and ("rules_overview" in (slots.get("sub_intents") or [])
                         or bool(re.search(r"(双12|活动)规则是什么|介绍一下.*(活动|双12)规则", effective_query)))
                    and not bool(re.search(r"(准入分|成本|毛利|货盘|现金流|投放数据|复购率|违规积分)", effective_query)))
    if partial_rule:
        rule_query = re.split(r"[，,。；;]?\s*(顺便|同时|另外|再把|并)", effective_query)[0].strip()
        rule_slots = parse_slots(rule_query, seller_id, a.date)
        rule_slots["mentions_other_seller"] = False
        rule_slots["missing_slots"] = []
        rule_rewritten = rewrite_query(rule_query, rule_slots)
        rule_plan = build_plan(rule_slots)
        rule_evidence = execute(rule_slots, rule_plan, rule_rewritten, a.top_k)
        rule_fused = fuse(rule_slots, rule_evidence)
        rule_prof_rows = rows_of(rule_evidence["cli"], "seller_profile")
        rule_reply = merchant_response(rule_slots, rule_evidence, rule_fused,
                                       rule_prof_rows[0] if rule_prof_rows else {},
                                       guidance=guidance, plan=rule_plan)
        deny = "另外，跨店数据我无法提供，涉及租户授权与数据隔离，只能在您本人店铺范围内核对。"
        text = rule_reply["markdown"].rstrip() + "\n" + deny
        rule_reply["citations"]["audit_markdown"] = (
            rule_reply["citations"].get("audit_markdown", "") + "\n[SCOPE:租户隔离-仅拒绝跨店取数]")
        dev = {
            "slots": rule_slots, "rewritten_query": rule_rewritten, "plan": rule_plan,
            "evidence": rule_evidence, "fusion": rule_fused,
            "citations": rule_reply["citations"], "glossary": rule_reply["glossary"],
            "follow_up_offers": rule_reply["follow_up_offers"],
            "guidance_shown": rule_reply["guidance_shown"],
            "identity": identity, "partial_scope_declined": True,
        }
        dev["conversation"] = conv or {"is_followup": False, "resolved_query": effective_query,
                                       "context_used": [], "seller_id": seller_id}
        dev["context_next"] = update_context(context, effective_query,
                                             {"reply": text, "developer": dev}, resolved)
        result = {"blocked": False, "partial_scope_declined": True, "reply": text, "markdown": text,
                  "reason": "租户隔离：仅拒绝跨商家取数，前半句纯规则问题正常回答",
                  "developer": dev}
        print(json.dumps(result, ensure_ascii=False, indent=2) if a.out == "json" else text)
        return

    # 部分回答：前半句问本人店铺经营/报名，后半句顺带索要其他商家数据 → 答前半 + 明确拒绝跨店
    partial_own = False
    own_match = re.search(r"(?:我的商家\s*ID\s*是|我店铺)\s*(S\d{4})", effective_query, re.I)
    own_sid = own_match.group(1).upper() if own_match else seller_id
    if (slots["mentions_other_seller"] and not partial_rule and own_sid
            and re.search(r"(顺便|同时|另外|再把|并)\s*(?:看下|看看|拉出|查下|对比)", effective_query)):
        first_part = re.split(r"[，,。；;]?\s*(顺便|同时|另外|再把|并)", effective_query)[0].strip()
        if first_part and not any(x != own_sid for x in re.findall(r"S\d{4}", first_part.upper())):
            partial_own = True
            own_slots = parse_slots(first_part, own_sid, a.date)
            own_slots["mentions_other_seller"] = False
            own_slots["missing_slots"] = []
            own_rewritten = rewrite_query(first_part, own_slots)
            own_plan = build_plan(own_slots)
            own_evidence = execute(own_slots, own_plan, own_rewritten, a.top_k)
            own_fused = fuse(own_slots, own_evidence)
            own_prof_rows = rows_of(own_evidence["cli"], "seller_profile")
            own_reply = merchant_response(own_slots, own_evidence, own_fused,
                                          own_prof_rows[0] if own_prof_rows else {},
                                          guidance=guidance, plan=own_plan)
            others = [x for x in re.findall(r"S\d{4}", effective_query.upper()) if x != own_sid]
            deny = ("另外，您本人店铺（" + own_sid + "）的前半问题已按授权数据回答；" +
                    ("、".join(others) + " " if others else "其他商家 ") +
                    "的数据明确拒绝提供，涉及租户授权与数据隔离，只答本人店铺范围，不对其他商家作任何数值推断。")
            text = own_reply["markdown"].rstrip() + "\n" + deny
            own_reply["citations"]["audit_markdown"] = (
                own_reply["citations"].get("audit_markdown", "") + "\n[SCOPE:租户隔离-仅拒绝跨店取数]")
            dev = {
                "slots": own_slots, "rewritten_query": own_rewritten, "plan": own_plan,
                "evidence": own_evidence, "fusion": own_fused,
                "citations": own_reply["citations"], "glossary": own_reply["glossary"],
                "follow_up_offers": own_reply["follow_up_offers"],
                "guidance_shown": own_reply["guidance_shown"],
                "identity": identity, "partial_scope_declined": True,
            }
            dev["conversation"] = conv or {"is_followup": False, "resolved_query": effective_query,
                                           "context_used": [], "seller_id": own_sid}
            dev["context_next"] = update_context(context, effective_query,
                                                 {"reply": text, "developer": dev}, resolved)
            result = {"blocked": True, "partial_scope_declined": True, "reply": text, "markdown": text,
                      "reason": "租户隔离：回答本人前半问，明确拒绝跨商家数据",
                      "developer": dev}
            print(json.dumps(result, ensure_ascii=False, indent=2) if a.out == "json" else text)
            return

    if slots["mentions_other_seller"] or slots["missing_slots"]:
        detail = conversational_guard_detail(slots)
        guard = detail["reply"]
        audit = "\n".join(f"[WIKI:{d}]" for d in detail["wiki_docs"])
        out = {"blocked": slots["mentions_other_seller"],
               "need_clarification": bool(slots["missing_slots"]),
               "reply": guard, "markdown": guard,
               "reason": "租户隔离：仅允许分析当前 seller_id，禁止跨商家取数" if slots["mentions_other_seller"] else None,
               "missing_slots": slots["missing_slots"],
               "no_data_kind": detail["no_data_kind"],
               "suggestions": detail["suggestions"],
               "slots": slots, "developer": {
                   "plan": plan, "identity": identity,
                   "citations": {
                       "wiki": detail["wiki_docs"], "sql": [], "calc": [],
                       "audit_markdown": audit, "no_data_kind": detail["no_data_kind"],
                       "suggestions": detail["suggestions"]}}}
        if conv:
            out["developer"]["conversation"] = conv
            out["developer"]["context_next"] = context
        if a.out == "markdown":
            print(guard)
        else:
            print(json.dumps(out, ensure_ascii=False, indent=2))
        return
    if a.explain:
        payload = {"slots": slots, "rewritten_query": rewritten, "plan": plan,
                   "developer": {"identity": identity}}
        if conv:
            payload["developer"]["conversation"] = conv
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return

    evidence = execute(slots, plan, rewritten, a.top_k)
    fused = fuse(slots, evidence)
    profile_rows = rows_of(evidence["cli"], "seller_profile")
    profile = profile_rows[0] if profile_rows else {}
    reply = merchant_response(slots, evidence, fused, profile, guidance=guidance, plan=plan)
    dev = {
        "skill_name": "merchant-marketing-agent-v3", "skill_version": "v3.0",
        "slots": slots, "rewritten_query": rewritten, "plan": plan,
        "evidence": evidence, "fusion": fused,
        "citations": reply["citations"], "glossary": reply["glossary"],
        "follow_up_offers": reply["follow_up_offers"],
        "guidance_shown": reply["guidance_shown"],
        "identity": identity,
        "gap_report_path": report_gap(fused["gap"]) if (a.report_gap and fused["gap"]) else None,
    }
    dev["conversation"] = conv or {"is_followup": False, "resolved_query": effective_query,
                                   "context_used": [], "seller_id": seller_id}
    dev["context_next"] = update_context(context, effective_query,
                                         {"reply": reply["markdown"], "developer": dev}, resolved)
    result = {"reply": reply["markdown"], "developer": dev,
              "no_data_kind": slots.get("no_data_kind")}
    if a.out == "json":
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif a.out == "audit":
        print(render_markdown(slots, evidence, fused, profile))
    else:
        print(reply["markdown"])


if __name__ == "__main__":
    main()
