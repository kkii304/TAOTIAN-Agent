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
