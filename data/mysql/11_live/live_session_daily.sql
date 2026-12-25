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
