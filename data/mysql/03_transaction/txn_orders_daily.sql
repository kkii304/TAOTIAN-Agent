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
