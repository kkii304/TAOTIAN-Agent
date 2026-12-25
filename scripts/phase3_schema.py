"""阶段 3 统一 Schema 定义：14 张商家经营数据表。

单一信息源，同时产出：
- docs/DATA_DICTIONARY.md（字段口径与 Wiki 依据）
- data/mysql/00_schema.sql + 分类目录/*.sql（MySQL 建表 DDL）
- scripts 内其他模块 import TABLES 生成 CSV 与 SQLite 镜像

约定：
- 所有表属于同一个 MySQL 数据库 taotian_demo，可用 seller_id 直接 JOIN
- 所有业务表第一索引为 seller_id；日粒度表主键含 (seller_id, stat_date)
- sparse=True 表示该表仅部分商家有数据（稀疏表），CLI 缺失时返回 available:false
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_NAME = "taotian_demo"

# (列名, MySQL类型, 说明, 依据doc_id/来源)
SCHEMA = {
    "mch_sellers": {
        "dir": "01_merchant", "sparse": False, "cn": "商家主表",
        "pk": ["seller_id"],
        "fields": [
            ("seller_id", "CHAR(8)", "商家唯一ID，全库租户隔离主键", "用户指定 / PRD"),
            ("seller_name", "VARCHAR(64)", "店铺名称", "Demo扩展"),
            ("shop_type", "VARCHAR(16)", "店型：天猫/淘宝/天猫国际", "RAW-L1-015"),
            ("segment", "VARCHAR(8)", "规模档位：小/中/大", "PRD 三档画像"),
            ("main_category", "VARCHAR(32)", "主营类目", "SIM-GEN-019"),
            ("register_date", "DATE", "商家注册时间", "用户指定 / Demo扩展"),
            ("star_level", "VARCHAR(16)", "淘宝商家星级（1钻以上可报秒杀）", "RAW-L1-012"),
            ("pxi_score", "DECIMAL(5,1)", "商品体验分 PXI（天猫准入≥60）", "RAW-L1-015"),
            ("response_rate_3min", "DECIMAL(5,2)", "3分钟人工响应率（淘宝准入≥60%）", "RAW-L1-015"),
            ("return_refund_rate", "DECIMAL(5,2)", "品退率（秒杀准入<4%）", "RAW-L1-012"),
            ("bad_review_rate", "DECIMAL(5,2)", "差评率（秒杀准入<4%）", "RAW-L1-012"),
            ("active_sku_60d", "TINYINT", "60天内是否有动销（1/0）", "RAW-L1-015"),
            ("shop_total_sales_30d", "INT", "店铺总销量（近30天）", "用户指定 / Demo扩展"),
            ("shop_gmv_30d", "DECIMAL(12,2)", "店铺总GMV（近30天）", "用户指定 / SIM-GEN-016"),
            ("shop_uv_30d", "INT", "店铺访客数/人流量（近30天去重UV）", "用户指定 / SIM-GEN-003"),
            ("shop_dau_30d_avg", "INT", "店铺日均活跃用户数 DAU", "术语体系 / Demo扩展"),
            ("target_net_margin", "DECIMAL(6,4)", "商家目标净利率", "SIM-GEN-002"),
            ("cash_balance", "DECIMAL(12,2)", "可用资金余额", "SIM-THR-010"),
            ("enabled_services", "VARCHAR(128)", "开通服务：运费险/退货宝/价保/货品全站推", "SIM-GEN-019 / RAW-L1-012"),
            ("accessibility_pref", "VARCHAR(32)", "操作偏好：常规/简化/语音/无障碍", "RAW-L2-013/014"),
        ],
    },
    "sku_master": {
        "dir": "02_product", "sparse": False, "cn": "商品(SKU)主表",
        "pk": ["sku_id"], "index": ["seller_id"],
        "fields": [
            ("sku_id", "VARCHAR(24)", "SKU唯一ID", "SIM-GLOSS-001"),
            ("seller_id", "CHAR(8)", "所属商家ID（JOIN键）", "SIM-GEN-019"),
            ("spu_id", "VARCHAR(20)", "所属SPU ID", "SIM-GLOSS-001"),
            ("title", "VARCHAR(128)", "商品标题", "Demo扩展"),
            ("category", "VARCHAR(32)", "商品类目", "SIM-GEN-019"),
            ("list_price", "DECIMAL(10,2)", "当前页面标价", "SIM-GEN-001 / SIM-GEN-019"),
            ("cost_price", "DECIMAL(10,2)", "商品采购/生产成本", "SIM-GLOSS-004"),
            ("history_max_price", "DECIMAL(10,2)", "历史最高单价", "用户指定 / Demo扩展"),
            ("history_min_price", "DECIMAL(10,2)", "历史最低单价", "用户指定 / RAW-L1-002"),
            ("min_list_price_15d", "DECIMAL(10,2)", "近15天最低标价（超级立减校验）", "RAW-L1-007"),
            ("min_list_price_30d", "DECIMAL(10,2)", "近30天最低标价（大促双线校验）", "SIM-RULE-003 / SIM-GEN-017"),
            ("min_coupon_price_30d", "DECIMAL(10,2)", "近30天最低普惠券后价", "SIM-GEN-017 / RAW-L1-007"),
            ("sku_sales_30d", "INT", "单品销量（近30天）", "用户指定 / Demo扩展"),
            ("sku_gmv_30d", "DECIMAL(12,2)", "单品GMV（近30天）", "用户指定 / SIM-GEN-016"),
            ("sku_uv_30d", "INT", "单品访客数（近30天）", "用户指定 / SIM-GEN-003"),
            ("ctr_30d", "DECIMAL(6,4)", "近30天点击率 CTR", "用户指定 / SIM-GEN-003"),
            ("cvr_30d", "DECIMAL(6,4)", "近30天转化率 CVR", "SIM-GEN-003"),
            ("cart_rate_30d", "DECIMAL(6,4)", "近30天加购率", "SIM-THR-006"),
            ("refund_rate_30d", "DECIMAL(6,4)", "近30天退款率", "SIM-THR-004 / SIM-GEN-004"),
            ("stock_available", "INT", "可用库存", "SIM-GEN-019"),
            ("stock_occupied", "INT", "占用库存（已付款未发货/售后锁定）", "术语体系 / SIM-RULE-013"),
            ("stock_in_transit", "INT", "在途库存", "SIM-GEN-019"),
            ("replenish_lead_days", "INT", "补货提前期（天）", "SIM-GEN-014 / SIM-GEN-019"),
            ("moq", "INT", "最小起订量 MOQ", "术语体系 / Demo扩展"),
            ("activity_stock", "INT", "已报活动库存", "SIM-RULE-013 / SIM-OPS-009"),
            ("purchase_limit", "INT", "单买家限购件数（0=不限）", "SIM-OPS-009"),
            ("platform_fee_rate", "DECIMAL(6,4)", "平台服务费率", "SIM-GLOSS-004"),
            ("commission_rate", "DECIMAL(6,4)", "淘宝客/达人佣金率", "SIM-GLOSS-004"),
            ("fulfillment_cost", "DECIMAL(8,2)", "单均履约成本（快递+包装+运费险）", "SIM-GLOSS-004"),
            ("return_loss_per_order", "DECIMAL(8,2)", "单均退货损耗", "SIM-GLOSS-004"),
            ("discount_tier", "VARCHAR(8)", "类目官方立减档位 T1/T2/T3", "SIM-STRUCT-002"),
            ("price_force_score", "DECIMAL(5,2)", "价格力得分（与竞品价差%）", "SIM-RULE-014 / SIM-THR-009"),
            ("is_new_sku", "TINYINT", "是否新品（冷启动标记）", "SIM-THR-002"),
            ("is_slow_moving", "TINYINT", "是否滞销/死货", "SIM-STRAT-011 / 术语体系"),
            ("turnover_days", "DECIMAL(6,1)", "库存周转天数", "SIM-GEN-015 / 术语体系"),
        ],
    },
    "price_history_daily": {
        "dir": "02_product", "sparse": False, "cn": "价格历史日快照",
        "pk": ["seller_id", "sku_id", "stat_date"],
        "fields": [
            ("stat_date", "DATE", "统计日期", "RAW-L1-002"),
            ("seller_id", "CHAR(8)", "商家ID", "SIM-GEN-019"),
            ("sku_id", "VARCHAR(24)", "SKU ID", "SIM-GEN-019"),
            ("list_price", "DECIMAL(10,2)", "当日页面标价", "RAW-L1-007"),
            ("universal_coupon_price", "DECIMAL(10,2)", "当日普惠券后价", "SIM-GEN-017"),
            ("is_universal_coupon", "TINYINT", "是否为面向普通消费者的普惠券", "RAW-L1-007"),
            ("cover_full_campaign", "TINYINT", "优惠是否完整覆盖活动周期（资损陷阱判定）", "RAW-L1-007"),
            ("campaign_name", "VARCHAR(32)", "关联活动名", "SIM-STRUCT-006"),
        ],
    },
    "txn_orders_daily": {
        "dir": "03_transaction", "sparse": False, "cn": "订单日汇总",
        "pk": ["seller_id", "sku_id", "stat_date"],
        "fields": [
            ("stat_date", "DATE", "统计日期", "SIM-GEN-019"),
            ("seller_id", "CHAR(8)", "商家ID", "SIM-GEN-019"),
            ("sku_id", "VARCHAR(24)", "SKU ID", "SIM-GEN-019"),
            ("pay_orders", "INT", "支付订单数", "SIM-GEN-019"),
            ("pay_amount", "DECIMAL(12,2)", "支付金额", "SIM-GEN-019"),
            ("cancel_orders", "INT", "取消订单数", "SIM-GEN-016"),
            ("cancel_amount", "DECIMAL(12,2)", "取消订单金额（计入GMV）", "SIM-GEN-016"),
            ("reject_orders", "INT", "拒收订单数", "SIM-GEN-016"),
            ("refund_orders", "INT", "退款订单数", "SIM-GEN-019"),
            ("refund_amount", "DECIMAL(12,2)", "退款金额", "SIM-GEN-019"),
            ("abnormal_orders", "INT", "异常单数", "SIM-GEN-004"),
            ("effective_orders", "INT", "有效订单=支付−退款−异常", "SIM-GEN-004"),
            ("effective_amount", "DECIMAL(12,2)", "有效成交额=支付金额×(1−退款率)", "SIM-GEN-004"),
            ("gmv_amount", "DECIMAL(12,2)", "GMV=支付+取消+拒收+退货金额", "SIM-GEN-016 / 术语体系"),
            ("net_transaction_amount", "DECIMAL(12,2)", "净成交=支付金额−退款−异常单金额", "SIM-GEN-016"),
            ("aov", "DECIMAL(10,2)", "客单价=成交金额÷订单数", "SIM-GEN-003 / 术语体系"),
            ("new_buyer_orders", "INT", "新客订单数", "SIM-STRAT-016"),
            ("repeat_buyer_orders", "INT", "老客复购订单数", "SIM-STRAT-009"),
            ("influencer_commission", "DECIMAL(10,2)", "达人/分销佣金", "SIM-GLOSS-004 / 术语体系"),
            ("cart_count", "INT", "加购次数", "SIM-THR-006"),
            ("favorite_count", "INT", "收藏次数", "SIM-GEN-012"),
        ],
    },
    "trf_traffic_daily": {
        "dir": "04_traffic", "sparse": False, "cn": "流量与漏斗日表",
        "pk": ["seller_id", "sku_id", "stat_date"],
        "fields": [
            ("stat_date", "DATE", "统计日期", "SIM-GEN-003"),
            ("seller_id", "CHAR(8)", "商家ID", "SIM-GEN-019"),
            ("sku_id", "VARCHAR(24)", "SKU ID", "SIM-GEN-019"),
            ("impression", "INT", "曝光量", "SIM-GEN-019"),
            ("click", "INT", "点击量", "SIM-GEN-019"),
            ("uv", "INT", "独立访客数 UV（人流量）", "用户指定 / SIM-GEN-003"),
            ("pv", "INT", "页面浏览量 PV", "术语体系"),
            ("visit_count", "INT", "访问次数 Visit（30分钟会话窗口）", "术语体系"),
            ("bounce_rate", "DECIMAL(6,4)", "跳出率", "术语体系"),
            ("visit_depth", "DECIMAL(6,2)", "访问深度=PV÷Visit", "术语体系"),
            ("cart_count", "INT", "加购次数", "SIM-THR-006"),
            ("favorite_count", "INT", "收藏次数", "SIM-GEN-012"),
            ("public_uv", "INT", "公域访客数（搜索/推荐/信息流）", "SIM-STRAT-017 / 术语体系"),
            ("private_uv", "INT", "私域访客数（粉丝/群/老客）", "SIM-STRAT-017 / 术语体系"),
            ("add_cart_cost", "DECIMAL(10,2)", "加购成本=流量花费÷加购数", "SIM-THR-006"),
            ("ctr", "DECIMAL(6,4)", "点击率=点击÷曝光", "SIM-GEN-003"),
            ("cvr", "DECIMAL(6,4)", "转化率=支付订单÷访客", "SIM-GEN-003"),
            ("uv_value", "DECIMAL(10,2)", "UV价值=支付金额÷访客=CVR×客单价", "SIM-GEN-003 / 术语体系"),
            ("dau", "INT", "店铺日活跃用户数 DAU（店铺级日活，同店同日各SKU行同值，汇总取按日MAX不可相加）", "SIM-GLOSS-009"),
        ],
    },
    "prm_promo_config": {
        "dir": "05_promo", "sparse": False, "cn": "优惠与活动配置",
        "pk": ["promo_id"], "index": ["seller_id"],
        "fields": [
            ("promo_id", "VARCHAR(24)", "优惠/报名记录ID", "SIM-GEN-019"),
            ("seller_id", "CHAR(8)", "商家ID", "SIM-GEN-019"),
            ("activity_name", "VARCHAR(48)", "活动名（双12/超级立减/淘宝秒杀等）", "SIM-STRUCT-006"),
            ("activity_type", "VARCHAR(24)", "活动类型（平台特大型/店铺级/单品级）", "RAW-L1-002"),
            ("coupon_type", "VARCHAR(24)", "券类型（店铺券/商品券/跨店满减/品类券）", "RAW-L1-001"),
            ("face_value", "DECIMAL(10,2)", "券面额", "SIM-GEN-019"),
            ("threshold", "DECIMAL(10,2)", "使用门槛", "SIM-GEN-019"),
            ("sku_scope", "VARCHAR(64)", "圈品范围（SKU列表或全店）", "RAW-L1-001"),
            ("stackable", "TINYINT", "是否可与其他同级券叠加", "SIM-STRUCT-001"),
            ("valid_from", "DATE", "生效开始日", "SIM-GEN-019"),
            ("valid_to", "DATE", "生效结束日", "SIM-GEN-019"),
            ("official_discount_rate", "DECIMAL(6,4)", "官方立减比例", "SIM-STRUCT-002"),
            ("activity_price", "DECIMAL(10,2)", "报名活动价", "RAW-L1-007"),
            ("is_locked", "TINYINT", "是否已锁价", "SIM-RULE-003"),
            ("registration_status", "VARCHAR(16)", "报名状态（未报/已报/已锁定/已退出）", "SIM-OPS-006"),
            ("limit_per_buyer", "INT", "单买家限领张数", "RAW-L1-003"),
            ("cover_full_campaign", "TINYINT", "是否完整覆盖活动周期", "RAW-L1-007"),
        ],
    },
    "inv_inventory_daily": {
        "dir": "06_inventory", "sparse": False, "cn": "库存日快照",
        "pk": ["seller_id", "sku_id", "stat_date"],
        "fields": [
            ("stat_date", "DATE", "统计日期", "SIM-GEN-019"),
            ("seller_id", "CHAR(8)", "商家ID", "SIM-GEN-019"),
            ("sku_id", "VARCHAR(24)", "SKU ID", "SIM-GEN-019"),
            ("available_stock", "INT", "可用库存", "SIM-GEN-019"),
            ("activity_stock", "INT", "活动库存", "SIM-RULE-013"),
            ("occupied_stock", "INT", "占用库存", "术语体系"),
            ("in_transit_stock", "INT", "在途库存", "SIM-GEN-019"),
            ("sold_qty", "INT", "当日售出件数", "SIM-GEN-015"),
            ("sell_through_rate", "DECIMAL(6,4)", "售罄率=售出÷备货总量", "SIM-THR-005"),
            ("stock_days", "DECIMAL(6,1)", "可用库存天数", "SIM-THR-005"),
        ],
    },
    "ad_campaign_daily": {
        "dir": "07_ad", "sparse": True, "cn": "推广投放日表（稀疏）",
        "pk": ["seller_id", "sku_id", "plan_id", "stat_date"],
        "fields": [
            ("stat_date", "DATE", "统计日期", "SIM-GEN-019"),
            ("seller_id", "CHAR(8)", "商家ID", "SIM-GEN-019"),
            ("sku_id", "VARCHAR(24)", "SKU ID", "SIM-GEN-019"),
            ("plan_id", "VARCHAR(24)", "推广计划ID", "SIM-GEN-019"),
            ("plan_type", "VARCHAR(24)", "计划类型：直通车/万相台/全站推广/引力魔方", "SIM-GEN-009"),
            ("stage", "VARCHAR(16)", "活动阶段：日常/蓄水/爆发/返场", "SIM-THR-011"),
            ("spend", "DECIMAL(10,2)", "广告消耗", "SIM-GEN-019"),
            ("impression", "INT", "广告曝光", "SIM-GEN-019"),
            ("click", "INT", "广告点击", "SIM-GEN-019"),
            ("cpc", "DECIMAL(8,2)", "单次点击成本 CPC", "SIM-GEN-011 / 术语体系"),
            ("cpm", "DECIMAL(8,2)", "千次曝光成本 CPM", "术语体系"),
            ("cpa", "DECIMAL(8,2)", "单次行动成本 CPA", "SIM-GEN-011 / 术语体系"),
            ("cart_count", "INT", "广告加购数", "SIM-THR-006"),
            ("pay_orders", "INT", "广告支付订单数", "SIM-GEN-019"),
            ("pay_amount", "DECIMAL(12,2)", "广告归因支付金额（报表口径）", "SIM-GEN-011"),
            ("natural_pay_amount", "DECIMAL(12,2)", "同SKU自然流量支付金额（算TACOS）", "术语体系"),
            ("roi_reported", "DECIMAL(8,2)", "报表ROI=归因支付金额÷消耗", "SIM-GEN-011"),
            ("roi_effective", "DECIMAL(8,2)", "有效ROI=有效成交额÷消耗（剔退）", "SIM-GEN-002/004"),
            ("acos", "DECIMAL(6,4)", "ACOS=广告消耗÷广告销售额", "术语体系"),
            ("tacos", "DECIMAL(6,4)", "TACOS=广告消耗÷(广告+自然)销售额", "术语体系"),
            ("budget", "DECIMAL(10,2)", "日预算", "SIM-THR-011"),
            ("bid_type", "VARCHAR(24)", "出价方式：CPC/oCPM/控投产/最大化", "术语体系 / RAW-L1-012"),
            ("targeting", "VARCHAR(64)", "定向人群/关键词", "SIM-GEN-009"),
            ("budget_capped", "TINYINT", "是否预算撞线", "SIM-THR-007"),
        ],
    },
    "cnt_content_daily": {
        "dir": "08_content", "sparse": True, "cn": "内容素材日表（稀疏）",
        "pk": ["seller_id", "sku_id", "material_id", "stat_date"],
        "fields": [
            ("stat_date", "DATE", "统计日期", "SIM-STRAT-033"),
            ("seller_id", "CHAR(8)", "商家ID", "SIM-GEN-019"),
            ("sku_id", "VARCHAR(24)", "SKU ID", "SIM-GEN-019"),
            ("material_id", "VARCHAR(24)", "素材ID", "SIM-STRAT-033"),
            ("material_type", "VARCHAR(24)", "素材类型：短视频/图文/直播切片", "SIM-GEN-010"),
            ("publish_date", "DATE", "上线日期", "SIM-STRAT-033"),
            ("age_days", "INT", "素材上线天数（3–5天生命周期）", "SIM-STRAT-033"),
            ("impression", "INT", "素材曝光（3000次决策门槛）", "SIM-STRAT-033"),
            ("click", "INT", "素材点击（100次决策门槛）", "SIM-STRAT-033"),
            ("ctr", "DECIMAL(6,4)", "素材点击率（连续48h下滑判疲劳）", "SIM-STRAT-033"),
            ("cart_count", "INT", "加购数", "SIM-GEN-010"),
            ("pay_orders", "INT", "有效订单数", "SIM-GEN-010"),
            ("pay_amount", "DECIMAL(12,2)", "成交金额（含延迟/搜索回流）", "SIM-GEN-010"),
            ("content_cost", "DECIMAL(10,2)", "内容制作/加热成本", "SIM-GEN-010"),
            ("cpa_effective", "DECIMAL(10,2)", "有效获客成本=内容成本÷有效订单", "SIM-GEN-010"),
        ],
    },
    "fin_cashflow_daily": {
        "dir": "09_finance", "sparse": False, "cn": "结算与现金流日表",
        "pk": ["seller_id", "stat_date"],
        "fields": [
            ("stat_date", "DATE", "统计日期", "SIM-THR-010"),
            ("seller_id", "CHAR(8)", "商家ID", "SIM-THR-010"),
            ("settlement_amount", "DECIMAL(12,2)", "当日结算回款", "SIM-THR-010"),
            ("cash_balance", "DECIMAL(12,2)", "日末可用资金", "SIM-THR-010"),
            ("receivable_in_transit", "DECIMAL(12,2)", "担保支付在途货款", "术语体系"),
            ("settlement_cycle_days", "INT", "结算账期（天）", "SIM-THR-010 / 术语体系"),
            ("ad_spend", "DECIMAL(10,2)", "当日广告总消耗", "SIM-THR-010"),
            ("return_loss_amount", "DECIMAL(10,2)", "当日退货损耗与运费险", "SIM-GLOSS-004"),
            ("fulfillment_amount", "DECIMAL(10,2)", "当日履约支出", "SIM-GLOSS-004"),
        ],
    },
    "crm_customer_summary": {
        "dir": "09_finance", "sparse": True, "cn": "客户资产与复购汇总（稀疏）",
        "pk": ["seller_id"],
        "fields": [
            ("seller_id", "CHAR(8)", "商家ID", "SIM-STRAT-009"),
            ("buyer_count_30d", "INT", "近30天购买人数", "SIM-STRAT-016"),
            ("new_buyer_count_30d", "INT", "近30天新客数", "SIM-STRAT-016"),
            ("repeat_buyer_count_30d", "INT", "近30天复购人数", "SIM-STRAT-009"),
            ("repeat_rate_30d", "DECIMAL(6,4)", "复购率", "术语体系 / RAW-L2-017"),
            ("clv", "DECIMAL(10,2)", "客户生命周期价值 CLV/LTV", "术语体系"),
            ("arpu", "DECIMAL(10,2)", "每用户平均收入 ARPU", "术语体系"),
            ("arppu", "DECIMAL(10,2)", "每付费用户平均收入 ARPPU", "术语体系"),
            ("rfm_recency_days", "INT", "RFM-最近一次消费距今天数", "SIM-STRAT-009 / 术语体系"),
            ("rfm_frequency_90d", "INT", "RFM-90天消费频次", "SIM-STRAT-009 / 术语体系"),
            ("rfm_monetary_90d", "DECIMAL(10,2)", "RFM-90天消费金额", "SIM-STRAT-009 / 术语体系"),
            ("segment_rfm", "VARCHAR(24)", "RFM分层标签", "SIM-STRAT-009"),
        ],
    },
    "rsk_compliance": {
        "dir": "10_risk", "sparse": True, "cn": "风控与异常商品记录（稀疏）",
        "pk": ["seller_id"],
        "fields": [
            ("seller_id", "CHAR(8)", "商家ID", "RAW-L1-015"),
            ("violation_points", "INT", "违规积分", "术语体系 / RAW-L1-015"),
            ("abnormal_sku_count", "INT", "被置为异常商品数（券后价异常过低）", "RAW-L1-007 / SIM-RULE-020"),
            ("penalty_count", "INT", "处罚次数", "RAW-L1-015"),
            ("last_penalty_date", "DATE", "最近处罚日期", "RAW-L1-015"),
            ("status", "VARCHAR(16)", "状态：正常/整改中/受限", "SIM-RULE-020"),
            ("rectification_note", "VARCHAR(128)", "整改说明", "SIM-RULE-020"),
        ],
    },
    "wiki_gap_log": {
        "dir": "10_risk", "sparse": False, "cn": "知识缺口脱敏上报日志",
        "pk": ["gap_id"], "index": ["seller_id"], "system": True,
        "fields": [
            ("gap_id", "VARCHAR(24)", "缺口ID", "PRD 缺口Hook"),
            ("seller_id", "CHAR(8)", "来源商家ID（仅内部脱敏存储，不回传原文）", "PRD 缺口Hook"),
            ("query_abstract", "VARCHAR(256)", "脱敏query抽象（不含经营数据）", "PRD 缺口Hook"),
            ("gap_tags", "VARCHAR(128)", "缺口标签", "PRD 缺口Hook"),
            ("miss_doc_ids", "VARCHAR(128)", "未命中doc_id列表", "PRD 缺口Hook"),
            ("created_at", "DATE", "上报日期", "PRD 缺口Hook"),
            ("review_status", "VARCHAR(16)", "审核状态：待审/已采纳/已驳回", "PRD 缺口Hook"),
            ("reviewer", "VARCHAR(32)", "审核人", "PRD 缺口Hook"),
            ("reviewed_at", "DATE", "审核日期", "PRD 缺口Hook"),
        ],
    },
    "live_session_daily": {
        "dir": "11_live", "sparse": True, "cn": "直播场次日表（稀疏）",
        "pk": ["seller_id", "sku_id", "session_id", "stat_date"],
        "fields": [
            ("stat_date", "DATE", "统计日期", "SIM-STRAT-025"),
            ("seller_id", "CHAR(8)", "商家ID", "SIM-STRAT-025"),
            ("sku_id", "VARCHAR(24)", "SKU ID", "SIM-STRAT-025"),
            ("session_id", "VARCHAR(24)", "直播场次ID", "SIM-STRAT-025"),
            ("pcu", "INT", "直播间同时在线峰值 PCU", "术语体系"),
            ("watch_count", "INT", "累计观看人次", "术语体系"),
            ("gpm_live", "DECIMAL(10,2)", "每千次观看销售额 GPM", "术语体系"),
            ("cart_click_count", "INT", "小黄车点击次数", "术语体系"),
            ("pay_orders", "INT", "直播支付订单数", "SIM-STRAT-025"),
            ("pay_amount", "DECIMAL(12,2)", "直播成交金额", "SIM-STRAT-025"),
            ("live_ad_spend", "DECIMAL(10,2)", "直播投流/引流消耗", "术语体系"),
            ("return_rate_live", "DECIMAL(6,4)", "直播口径退货率", "术语体系"),
            ("duration_minutes", "INT", "直播时长（分钟）", "SIM-STRAT-025"),
        ],
    },
}

TABLES = list(SCHEMA.keys())


def sqlite_type(mysql_type: str) -> str:
    t = mysql_type.upper()
    if t.startswith("DECIMAL"):
        return "REAL"
    if t.startswith("TINYINT") or t.startswith("INT"):
        return "INTEGER"
    return "TEXT"


def mysql_ddl(table: str, include_db: bool = True) -> str:
    s = SCHEMA[table]
    cols = []
    for name, typ, desc, _ in s["fields"]:
        nn = " NOT NULL" if name in s["pk"] or name == "seller_id" else ""
        cols.append(f"  `{name}` {typ}{nn} COMMENT '{desc}'")
    pk = s["pk"]
    lines = []
    if include_db:
        lines.append(f"USE `{DB_NAME}`;")
    lines.append(f"DROP TABLE IF EXISTS `{table}`;")
    lines.append(f"CREATE TABLE `{table}` (")
    lines.append(",\n".join(cols) + ",")
    lines.append(f"  PRIMARY KEY ({', '.join('`' + c + '`' for c in pk)}),")
    # 全表强制 seller_id 索引（多表 JOIN 与租户隔离）
    idx_cols = ["seller_id"] + (["stat_date"] if "stat_date" in {f[0] for f in s["fields"]} else [])
    if idx_cols[0] != pk[0] or len(idx_cols) > 1:
        idx_name = f"idx_{table}_seller" if len(idx_cols) == 1 else f"idx_{table}_seller_date"
        lines.append(f"  KEY `{idx_name}` ({', '.join('`' + c + '`' for c in idx_cols)}),")
    auto_cols = set()
    for line in lines[1:]:
        m = re.search(r"KEY `[^`]+` \(([^)]+)\)", line)
        if m:
            auto_cols.add(m.group(1))
    for extra in s.get("index", []):
        if f"`{extra}`" in auto_cols:
            continue
        lines.append(f"  KEY `idx_{table}_{extra}` (`{extra}`),")
    lines[-1] = lines[-1].rstrip(",")
    lines.append(f") ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='{s['cn']}"
                 f"{'（稀疏表，仅部分商家有数据）' if s['sparse'] else ''}';")
    return "\n".join(lines) + "\n"


def sqlite_ddl(table: str) -> str:
    s = SCHEMA[table]
    cols = [f"    {name} {sqlite_type(typ)}{' NOT NULL' if name in s['pk'] or name == 'seller_id' else ''}"
            for name, typ, _, _ in s["fields"]]
    pk = ", ".join(s["pk"])
    idx_cols = ["seller_id"] + (["stat_date"] if "stat_date" in {f[0] for f in s["fields"]} else [])
    idx = f"  CREATE INDEX IF NOT EXISTS idx_{table}_seller ON {table} ({', '.join(idx_cols)});"
    return f"  CREATE TABLE {table} (\n" + ",\n".join(cols) + f",\n    PRIMARY KEY ({pk})\n  );\n{idx}\n"


def emit_schema_files() -> None:
    root = ROOT / "data" / "mysql"
    root.mkdir(parents=True, exist_ok=True)
    (root / "00_schema.sql").write_text(
        f"-- 商家营销Agent DEMO 数据库（统一库，14 张表按业务分类存放）\n"
        f"CREATE DATABASE IF NOT EXISTS `{DB_NAME}` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;\n"
        f"USE `{DB_NAME}`;\n"
        f"-- 所有表通过 seller_id 索引与多表 JOIN；稀疏表仅部分商家有数据。\n",
        encoding="utf-8")
    all_ddl = [
        "-- 商家营销Agent DEMO 数据库：一键建库建表（14 张表）",
        "-- 在 Navicat 中打开本文件，点击「运行」即可；随后按 CSV 导入数据",
        "",
        (root / "00_schema.sql").read_text(encoding="utf-8").rstrip(),
        "",
    ]
    for table, s in SCHEMA.items():
        d = root / s["dir"]
        d.mkdir(parents=True, exist_ok=True)
        ddl = mysql_ddl(table)
        (d / f"{table}.sql").write_text(ddl, encoding="utf-8")
        all_ddl += ["-- " + s["dir"] + "/" + table + " — " + s["cn"], ddl.rstrip(), ""]
    (root / "all_schema.sql").write_text("\n".join(all_ddl), encoding="utf-8")

    lines = [
        "# 商家 DEMO 数据字典（阶段 3）", "",
        "> 数据库：`taotian_demo`（全部 14 张表同库，通过 `seller_id` 索引与多表 JOIN）；"
        "DDL 与 CSV 分类存放于 `data/mysql/<分类目录>/`，本地 SQLite 镜像 `data/taotian_demo.db`。", "",
        "## 稀疏性约定", "",
        "| 类型 | 表 | 说明 |", "|---|---|---|",
        "| 全量表（300 家均有） | " + "、".join(f"`{t}`" for t, s in SCHEMA.items() if not s["sparse"] and not s.get("system")) + " | 商家基础经营数据 |",
        "| 稀疏表（按业务是否存在） | " + "、".join(f"`{t}`" for t, s in SCHEMA.items() if s["sparse"]) + " | 无该业务时表中无该商家记录，CLI 返回 `available:false`，不补 0、不推断 |",
        "| 系统表 | `wiki_gap_log` | 知识缺口脱敏上报与审核 |", "",
        "## 分类与表清单", "",
        "| 分类目录 | 表名 | 中文名 | 主键 | 稀疏 |", "|---|---|---|---|---|",
    ]
    for t, s in SCHEMA.items():
        lines.append(f"| `{s['dir']}/` | `{t}` | {s['cn']} | {', '.join(s['pk'])} | "
                     f"{'是' if s['sparse'] else '否'} |")
    lines += ["", "## 字段明细", ""]
    for t, s in SCHEMA.items():
        lines += [f"### `{t}` — {s['cn']}", "",
                  "| 字段 | 类型 | 口径说明 | Wiki 依据 / 来源 |", "|---|---|---|---|"]
        for name, typ, desc, src in s["fields"]:
            lines.append(f"| `{name}` | `{typ}` | {desc} | `{src}` |")
        lines.append("")
    lines += ["## 用户点名新增的 Demo 扩展字段", "",
              "以下字段在现有 169 篇 Wiki 中无独立定义，按需求补入并标注 `Demo扩展`：",
              "`mch_sellers.register_date`（商家注册时间）、`mch_sellers.shop_total_sales_30d`（店铺总销量）、"
              "`sku_master.sku_sales_30d`（单品销量）、`sku_master.history_max_price`（历史最高单价）、"
              "`shop_uv_30d` / `sku_uv_30d` / `trf_traffic_daily.uv`（人流量/访客数）、`ctr_30d`（点击率）。", "",
              "## 取数契约", "",
              "1. `mysql_cli.py --seller-id <ID> --metric <metric>` 强制注入 `WHERE seller_id = ?`，参数化 SQL、只读账号、表白名单。",
              "2. 稀疏表缺失时返回 `available:false` + `reason` + `handling`，禁止生成 0 值结论。",
              "3. 每条输出附 `sql` 与 `source_tables`，回答须挂 `[SQL:table]` 溯源。", ""]
    (ROOT / "docs" / "DATA_DICTIONARY.md").write_text("\n".join(lines), encoding="utf-8")


if __name__ == "__main__":
    emit_schema_files()
    print("schema files:", len(TABLES), "tables")
