-- 商家营销Agent DEMO 数据库：一键建库建表（14 张表）
-- 在 Navicat 中打开本文件，点击「运行」即可；随后按 CSV 导入数据

-- 商家营销Agent DEMO 数据库（统一库，14 张表按业务分类存放）
CREATE DATABASE IF NOT EXISTS `taotian_demo` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE `taotian_demo`;
-- 所有表通过 seller_id 索引与多表 JOIN；稀疏表仅部分商家有数据。

-- 01_merchant/mch_sellers — 商家主表
USE `taotian_demo`;
DROP TABLE IF EXISTS `mch_sellers`;
CREATE TABLE `mch_sellers` (
  `seller_id` CHAR(8) NOT NULL COMMENT '商家唯一ID，全库租户隔离主键',
  `seller_name` VARCHAR(64) COMMENT '店铺名称',
  `shop_type` VARCHAR(16) COMMENT '店型：天猫/淘宝/天猫国际',
  `segment` VARCHAR(8) COMMENT '规模档位：小/中/大',
  `main_category` VARCHAR(32) COMMENT '主营类目',
  `register_date` DATE COMMENT '商家注册时间',
  `star_level` VARCHAR(16) COMMENT '淘宝商家星级（1钻以上可报秒杀）',
  `pxi_score` DECIMAL(5,1) COMMENT '商品体验分 PXI（天猫准入≥60）',
  `response_rate_3min` DECIMAL(5,2) COMMENT '3分钟人工响应率（淘宝准入≥60%）',
  `return_refund_rate` DECIMAL(5,2) COMMENT '品退率（秒杀准入<4%）',
  `bad_review_rate` DECIMAL(5,2) COMMENT '差评率（秒杀准入<4%）',
  `active_sku_60d` TINYINT COMMENT '60天内是否有动销（1/0）',
  `shop_total_sales_30d` INT COMMENT '店铺总销量（近30天）',
  `shop_gmv_30d` DECIMAL(12,2) COMMENT '店铺总GMV（近30天）',
  `shop_uv_30d` INT COMMENT '店铺访客数/人流量（近30天去重UV）',
  `shop_dau_30d_avg` INT COMMENT '店铺日均活跃用户数 DAU',
  `target_net_margin` DECIMAL(6,4) COMMENT '商家目标净利率',
  `cash_balance` DECIMAL(12,2) COMMENT '可用资金余额',
  `enabled_services` VARCHAR(128) COMMENT '开通服务：运费险/退货宝/价保/货品全站推',
  `accessibility_pref` VARCHAR(32) COMMENT '操作偏好：常规/简化/语音/无障碍',
  PRIMARY KEY (`seller_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='商家主表';

-- 02_product/sku_master — 商品(SKU)主表
USE `taotian_demo`;
DROP TABLE IF EXISTS `sku_master`;
CREATE TABLE `sku_master` (
  `sku_id` VARCHAR(24) NOT NULL COMMENT 'SKU唯一ID',
  `seller_id` CHAR(8) NOT NULL COMMENT '所属商家ID（JOIN键）',
  `spu_id` VARCHAR(20) COMMENT '所属SPU ID',
  `title` VARCHAR(128) COMMENT '商品标题',
  `category` VARCHAR(32) COMMENT '商品类目',
  `list_price` DECIMAL(10,2) COMMENT '当前页面标价',
  `cost_price` DECIMAL(10,2) COMMENT '商品采购/生产成本',
  `history_max_price` DECIMAL(10,2) COMMENT '历史最高单价',
  `history_min_price` DECIMAL(10,2) COMMENT '历史最低单价',
  `min_list_price_15d` DECIMAL(10,2) COMMENT '近15天最低标价（超级立减校验）',
  `min_list_price_30d` DECIMAL(10,2) COMMENT '近30天最低标价（大促双线校验）',
  `min_coupon_price_30d` DECIMAL(10,2) COMMENT '近30天最低普惠券后价',
  `sku_sales_30d` INT COMMENT '单品销量（近30天）',
  `sku_gmv_30d` DECIMAL(12,2) COMMENT '单品GMV（近30天）',
  `sku_uv_30d` INT COMMENT '单品访客数（近30天）',
  `ctr_30d` DECIMAL(6,4) COMMENT '近30天点击率 CTR',
  `cvr_30d` DECIMAL(6,4) COMMENT '近30天转化率 CVR',
  `cart_rate_30d` DECIMAL(6,4) COMMENT '近30天加购率',
  `refund_rate_30d` DECIMAL(6,4) COMMENT '近30天退款率',
  `stock_available` INT COMMENT '可用库存',
  `stock_occupied` INT COMMENT '占用库存（已付款未发货/售后锁定）',
  `stock_in_transit` INT COMMENT '在途库存',
  `replenish_lead_days` INT COMMENT '补货提前期（天）',
  `moq` INT COMMENT '最小起订量 MOQ',
  `activity_stock` INT COMMENT '已报活动库存',
  `purchase_limit` INT COMMENT '单买家限购件数（0=不限）',
  `platform_fee_rate` DECIMAL(6,4) COMMENT '平台服务费率',
  `commission_rate` DECIMAL(6,4) COMMENT '淘宝客/达人佣金率',
  `fulfillment_cost` DECIMAL(8,2) COMMENT '单均履约成本（快递+包装+运费险）',
  `return_loss_per_order` DECIMAL(8,2) COMMENT '单均退货损耗',
  `discount_tier` VARCHAR(8) COMMENT '类目官方立减档位 T1/T2/T3',
  `price_force_score` DECIMAL(5,2) COMMENT '价格力得分（与竞品价差%）',
  `is_new_sku` TINYINT COMMENT '是否新品（冷启动标记）',
  `is_slow_moving` TINYINT COMMENT '是否滞销/死货',
  `turnover_days` DECIMAL(6,1) COMMENT '库存周转天数',
  PRIMARY KEY (`sku_id`),
  KEY `idx_sku_master_seller` (`seller_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='商品(SKU)主表';

-- 02_product/price_history_daily — 价格历史日快照
USE `taotian_demo`;
DROP TABLE IF EXISTS `price_history_daily`;
CREATE TABLE `price_history_daily` (
  `stat_date` DATE NOT NULL COMMENT '统计日期',
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `sku_id` VARCHAR(24) NOT NULL COMMENT 'SKU ID',
  `list_price` DECIMAL(10,2) COMMENT '当日页面标价',
  `universal_coupon_price` DECIMAL(10,2) COMMENT '当日普惠券后价',
  `is_universal_coupon` TINYINT COMMENT '是否为面向普通消费者的普惠券',
  `cover_full_campaign` TINYINT COMMENT '优惠是否完整覆盖活动周期（资损陷阱判定）',
  `campaign_name` VARCHAR(32) COMMENT '关联活动名',
  PRIMARY KEY (`seller_id`, `sku_id`, `stat_date`),
  KEY `idx_price_history_daily_seller_date` (`seller_id`, `stat_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='价格历史日快照';

-- 03_transaction/txn_orders_daily — 订单日汇总
USE `taotian_demo`;
DROP TABLE IF EXISTS `txn_orders_daily`;
CREATE TABLE `txn_orders_daily` (
  `stat_date` DATE NOT NULL COMMENT '统计日期',
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `sku_id` VARCHAR(24) NOT NULL COMMENT 'SKU ID',
  `pay_orders` INT COMMENT '支付订单数',
  `pay_amount` DECIMAL(12,2) COMMENT '支付金额',
  `cancel_orders` INT COMMENT '取消订单数',
  `cancel_amount` DECIMAL(12,2) COMMENT '取消订单金额（计入GMV）',
  `reject_orders` INT COMMENT '拒收订单数',
  `refund_orders` INT COMMENT '退款订单数',
  `refund_amount` DECIMAL(12,2) COMMENT '退款金额',
  `abnormal_orders` INT COMMENT '异常单数',
  `effective_orders` INT COMMENT '有效订单=支付−退款−异常',
  `effective_amount` DECIMAL(12,2) COMMENT '有效成交额=支付金额×(1−退款率)',
  `gmv_amount` DECIMAL(12,2) COMMENT 'GMV=支付+取消+拒收+退货金额',
  `net_transaction_amount` DECIMAL(12,2) COMMENT '净成交=支付金额−退款−异常单金额',
  `aov` DECIMAL(10,2) COMMENT '客单价=成交金额÷订单数',
  `new_buyer_orders` INT COMMENT '新客订单数',
  `repeat_buyer_orders` INT COMMENT '老客复购订单数',
  `influencer_commission` DECIMAL(10,2) COMMENT '达人/分销佣金',
  `cart_count` INT COMMENT '加购次数',
  `favorite_count` INT COMMENT '收藏次数',
  PRIMARY KEY (`seller_id`, `sku_id`, `stat_date`),
  KEY `idx_txn_orders_daily_seller_date` (`seller_id`, `stat_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='订单日汇总';

-- 04_traffic/trf_traffic_daily — 流量与漏斗日表
USE `taotian_demo`;
DROP TABLE IF EXISTS `trf_traffic_daily`;
CREATE TABLE `trf_traffic_daily` (
  `stat_date` DATE NOT NULL COMMENT '统计日期',
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `sku_id` VARCHAR(24) NOT NULL COMMENT 'SKU ID',
  `impression` INT COMMENT '曝光量',
  `click` INT COMMENT '点击量',
  `uv` INT COMMENT '独立访客数 UV（人流量）',
  `pv` INT COMMENT '页面浏览量 PV',
  `visit_count` INT COMMENT '访问次数 Visit（30分钟会话窗口）',
  `bounce_rate` DECIMAL(6,4) COMMENT '跳出率',
  `visit_depth` DECIMAL(6,2) COMMENT '访问深度=PV÷Visit',
  `cart_count` INT COMMENT '加购次数',
  `favorite_count` INT COMMENT '收藏次数',
  `public_uv` INT COMMENT '公域访客数（搜索/推荐/信息流）',
  `private_uv` INT COMMENT '私域访客数（粉丝/群/老客）',
  `add_cart_cost` DECIMAL(10,2) COMMENT '加购成本=流量花费÷加购数',
  `ctr` DECIMAL(6,4) COMMENT '点击率=点击÷曝光',
  `cvr` DECIMAL(6,4) COMMENT '转化率=支付订单÷访客',
  `uv_value` DECIMAL(10,2) COMMENT 'UV价值=支付金额÷访客=CVR×客单价',
  `dau` INT COMMENT '店铺日活跃用户数 DAU（店铺级日活，同店同日各SKU行同值，汇总取按日MAX不可相加）',
  PRIMARY KEY (`seller_id`, `sku_id`, `stat_date`),
  KEY `idx_trf_traffic_daily_seller_date` (`seller_id`, `stat_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='流量与漏斗日表';

-- 05_promo/prm_promo_config — 优惠与活动配置
USE `taotian_demo`;
DROP TABLE IF EXISTS `prm_promo_config`;
CREATE TABLE `prm_promo_config` (
  `promo_id` VARCHAR(24) NOT NULL COMMENT '优惠/报名记录ID',
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `activity_name` VARCHAR(48) COMMENT '活动名（双12/超级立减/淘宝秒杀等）',
  `activity_type` VARCHAR(24) COMMENT '活动类型（平台特大型/店铺级/单品级）',
  `coupon_type` VARCHAR(24) COMMENT '券类型（店铺券/商品券/跨店满减/品类券）',
  `face_value` DECIMAL(10,2) COMMENT '券面额',
  `threshold` DECIMAL(10,2) COMMENT '使用门槛',
  `sku_scope` VARCHAR(64) COMMENT '圈品范围（SKU列表或全店）',
  `stackable` TINYINT COMMENT '是否可与其他同级券叠加',
  `valid_from` DATE COMMENT '生效开始日',
  `valid_to` DATE COMMENT '生效结束日',
  `official_discount_rate` DECIMAL(6,4) COMMENT '官方立减比例',
  `activity_price` DECIMAL(10,2) COMMENT '报名活动价',
  `is_locked` TINYINT COMMENT '是否已锁价',
  `registration_status` VARCHAR(16) COMMENT '报名状态（未报/已报/已锁定/已退出）',
  `limit_per_buyer` INT COMMENT '单买家限领张数',
  `cover_full_campaign` TINYINT COMMENT '是否完整覆盖活动周期',
  PRIMARY KEY (`promo_id`),
  KEY `idx_prm_promo_config_seller` (`seller_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='优惠与活动配置';

-- 06_inventory/inv_inventory_daily — 库存日快照
USE `taotian_demo`;
DROP TABLE IF EXISTS `inv_inventory_daily`;
CREATE TABLE `inv_inventory_daily` (
  `stat_date` DATE NOT NULL COMMENT '统计日期',
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `sku_id` VARCHAR(24) NOT NULL COMMENT 'SKU ID',
  `available_stock` INT COMMENT '可用库存',
  `activity_stock` INT COMMENT '活动库存',
  `occupied_stock` INT COMMENT '占用库存',
  `in_transit_stock` INT COMMENT '在途库存',
  `sold_qty` INT COMMENT '当日售出件数',
  `sell_through_rate` DECIMAL(6,4) COMMENT '售罄率=售出÷备货总量',
  `stock_days` DECIMAL(6,1) COMMENT '可用库存天数',
  PRIMARY KEY (`seller_id`, `sku_id`, `stat_date`),
  KEY `idx_inv_inventory_daily_seller_date` (`seller_id`, `stat_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='库存日快照';

-- 07_ad/ad_campaign_daily — 推广投放日表（稀疏）
USE `taotian_demo`;
DROP TABLE IF EXISTS `ad_campaign_daily`;
CREATE TABLE `ad_campaign_daily` (
  `stat_date` DATE NOT NULL COMMENT '统计日期',
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `sku_id` VARCHAR(24) NOT NULL COMMENT 'SKU ID',
  `plan_id` VARCHAR(24) NOT NULL COMMENT '推广计划ID',
  `plan_type` VARCHAR(24) COMMENT '计划类型：直通车/万相台/全站推广/引力魔方',
  `stage` VARCHAR(16) COMMENT '活动阶段：日常/蓄水/爆发/返场',
  `spend` DECIMAL(10,2) COMMENT '广告消耗',
  `impression` INT COMMENT '广告曝光',
  `click` INT COMMENT '广告点击',
  `cpc` DECIMAL(8,2) COMMENT '单次点击成本 CPC',
  `cpm` DECIMAL(8,2) COMMENT '千次曝光成本 CPM',
  `cpa` DECIMAL(8,2) COMMENT '单次行动成本 CPA',
  `cart_count` INT COMMENT '广告加购数',
  `pay_orders` INT COMMENT '广告支付订单数',
  `pay_amount` DECIMAL(12,2) COMMENT '广告归因支付金额（报表口径）',
  `natural_pay_amount` DECIMAL(12,2) COMMENT '同SKU自然流量支付金额（算TACOS）',
  `roi_reported` DECIMAL(8,2) COMMENT '报表ROI=归因支付金额÷消耗',
  `roi_effective` DECIMAL(8,2) COMMENT '有效ROI=有效成交额÷消耗（剔退）',
  `acos` DECIMAL(6,4) COMMENT 'ACOS=广告消耗÷广告销售额',
  `tacos` DECIMAL(6,4) COMMENT 'TACOS=广告消耗÷(广告+自然)销售额',
  `budget` DECIMAL(10,2) COMMENT '日预算',
  `bid_type` VARCHAR(24) COMMENT '出价方式：CPC/oCPM/控投产/最大化',
  `targeting` VARCHAR(64) COMMENT '定向人群/关键词',
  `budget_capped` TINYINT COMMENT '是否预算撞线',
  PRIMARY KEY (`seller_id`, `sku_id`, `plan_id`, `stat_date`),
  KEY `idx_ad_campaign_daily_seller_date` (`seller_id`, `stat_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='推广投放日表（稀疏）（稀疏表，仅部分商家有数据）';

-- 08_content/cnt_content_daily — 内容素材日表（稀疏）
USE `taotian_demo`;
DROP TABLE IF EXISTS `cnt_content_daily`;
CREATE TABLE `cnt_content_daily` (
  `stat_date` DATE NOT NULL COMMENT '统计日期',
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `sku_id` VARCHAR(24) NOT NULL COMMENT 'SKU ID',
  `material_id` VARCHAR(24) NOT NULL COMMENT '素材ID',
  `material_type` VARCHAR(24) COMMENT '素材类型：短视频/图文/直播切片',
  `publish_date` DATE COMMENT '上线日期',
  `age_days` INT COMMENT '素材上线天数（3–5天生命周期）',
  `impression` INT COMMENT '素材曝光（3000次决策门槛）',
  `click` INT COMMENT '素材点击（100次决策门槛）',
  `ctr` DECIMAL(6,4) COMMENT '素材点击率（连续48h下滑判疲劳）',
  `cart_count` INT COMMENT '加购数',
  `pay_orders` INT COMMENT '有效订单数',
  `pay_amount` DECIMAL(12,2) COMMENT '成交金额（含延迟/搜索回流）',
  `content_cost` DECIMAL(10,2) COMMENT '内容制作/加热成本',
  `cpa_effective` DECIMAL(10,2) COMMENT '有效获客成本=内容成本÷有效订单',
  PRIMARY KEY (`seller_id`, `sku_id`, `material_id`, `stat_date`),
  KEY `idx_cnt_content_daily_seller_date` (`seller_id`, `stat_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='内容素材日表（稀疏）（稀疏表，仅部分商家有数据）';

-- 09_finance/fin_cashflow_daily — 结算与现金流日表
USE `taotian_demo`;
DROP TABLE IF EXISTS `fin_cashflow_daily`;
CREATE TABLE `fin_cashflow_daily` (
  `stat_date` DATE NOT NULL COMMENT '统计日期',
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `settlement_amount` DECIMAL(12,2) COMMENT '当日结算回款',
  `cash_balance` DECIMAL(12,2) COMMENT '日末可用资金',
  `receivable_in_transit` DECIMAL(12,2) COMMENT '担保支付在途货款',
  `settlement_cycle_days` INT COMMENT '结算账期（天）',
  `ad_spend` DECIMAL(10,2) COMMENT '当日广告总消耗',
  `return_loss_amount` DECIMAL(10,2) COMMENT '当日退货损耗与运费险',
  `fulfillment_amount` DECIMAL(10,2) COMMENT '当日履约支出',
  PRIMARY KEY (`seller_id`, `stat_date`),
  KEY `idx_fin_cashflow_daily_seller_date` (`seller_id`, `stat_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='结算与现金流日表';

-- 09_finance/crm_customer_summary — 客户资产与复购汇总（稀疏）
USE `taotian_demo`;
DROP TABLE IF EXISTS `crm_customer_summary`;
CREATE TABLE `crm_customer_summary` (
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `buyer_count_30d` INT COMMENT '近30天购买人数',
  `new_buyer_count_30d` INT COMMENT '近30天新客数',
  `repeat_buyer_count_30d` INT COMMENT '近30天复购人数',
  `repeat_rate_30d` DECIMAL(6,4) COMMENT '复购率',
  `clv` DECIMAL(10,2) COMMENT '客户生命周期价值 CLV/LTV',
  `arpu` DECIMAL(10,2) COMMENT '每用户平均收入 ARPU',
  `arppu` DECIMAL(10,2) COMMENT '每付费用户平均收入 ARPPU',
  `rfm_recency_days` INT COMMENT 'RFM-最近一次消费距今天数',
  `rfm_frequency_90d` INT COMMENT 'RFM-90天消费频次',
  `rfm_monetary_90d` DECIMAL(10,2) COMMENT 'RFM-90天消费金额',
  `segment_rfm` VARCHAR(24) COMMENT 'RFM分层标签',
  PRIMARY KEY (`seller_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='客户资产与复购汇总（稀疏）（稀疏表，仅部分商家有数据）';

-- 10_risk/rsk_compliance — 风控与异常商品记录（稀疏）
USE `taotian_demo`;
DROP TABLE IF EXISTS `rsk_compliance`;
CREATE TABLE `rsk_compliance` (
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `violation_points` INT COMMENT '违规积分',
  `abnormal_sku_count` INT COMMENT '被置为异常商品数（券后价异常过低）',
  `penalty_count` INT COMMENT '处罚次数',
  `last_penalty_date` DATE COMMENT '最近处罚日期',
  `status` VARCHAR(16) COMMENT '状态：正常/整改中/受限',
  `rectification_note` VARCHAR(128) COMMENT '整改说明',
  PRIMARY KEY (`seller_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='风控与异常商品记录（稀疏）（稀疏表，仅部分商家有数据）';

-- 10_risk/wiki_gap_log — 知识缺口脱敏上报日志
USE `taotian_demo`;
DROP TABLE IF EXISTS `wiki_gap_log`;
CREATE TABLE `wiki_gap_log` (
  `gap_id` VARCHAR(24) NOT NULL COMMENT '缺口ID',
  `seller_id` CHAR(8) NOT NULL COMMENT '来源商家ID（仅内部脱敏存储，不回传原文）',
  `query_abstract` VARCHAR(256) COMMENT '脱敏query抽象（不含经营数据）',
  `gap_tags` VARCHAR(128) COMMENT '缺口标签',
  `miss_doc_ids` VARCHAR(128) COMMENT '未命中doc_id列表',
  `created_at` DATE COMMENT '上报日期',
  `review_status` VARCHAR(16) COMMENT '审核状态：待审/已采纳/已驳回',
  `reviewer` VARCHAR(32) COMMENT '审核人',
  `reviewed_at` DATE COMMENT '审核日期',
  PRIMARY KEY (`gap_id`),
  KEY `idx_wiki_gap_log_seller` (`seller_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='知识缺口脱敏上报日志';

-- 11_live/live_session_daily — 直播场次日表（稀疏）
USE `taotian_demo`;
DROP TABLE IF EXISTS `live_session_daily`;
CREATE TABLE `live_session_daily` (
  `stat_date` DATE NOT NULL COMMENT '统计日期',
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `sku_id` VARCHAR(24) NOT NULL COMMENT 'SKU ID',
  `session_id` VARCHAR(24) NOT NULL COMMENT '直播场次ID',
  `pcu` INT COMMENT '直播间同时在线峰值 PCU',
  `watch_count` INT COMMENT '累计观看人次',
  `gpm_live` DECIMAL(10,2) COMMENT '每千次观看销售额 GPM',
  `cart_click_count` INT COMMENT '小黄车点击次数',
  `pay_orders` INT COMMENT '直播支付订单数',
  `pay_amount` DECIMAL(12,2) COMMENT '直播成交金额',
  `live_ad_spend` DECIMAL(10,2) COMMENT '直播投流/引流消耗',
  `return_rate_live` DECIMAL(6,4) COMMENT '直播口径退货率',
  `duration_minutes` INT COMMENT '直播时长（分钟）',
  PRIMARY KEY (`seller_id`, `sku_id`, `session_id`, `stat_date`),
  KEY `idx_live_session_daily_seller_date` (`seller_id`, `stat_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='直播场次日表（稀疏）（稀疏表，仅部分商家有数据）';
