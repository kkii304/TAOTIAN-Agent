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
