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
