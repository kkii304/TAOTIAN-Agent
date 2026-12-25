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
