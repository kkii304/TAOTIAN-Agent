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
  `budget_capped` TINYINT COMMENT '是否预算撞线'
  PRIMARY KEY (`seller_id`, `sku_id`, `plan_id`, `stat_date`),
  KEY `idx_ad_campaign_daily_seller_date` (`seller_id`, `stat_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='推广投放日表（稀疏）（稀疏表，仅部分商家有数据）';
