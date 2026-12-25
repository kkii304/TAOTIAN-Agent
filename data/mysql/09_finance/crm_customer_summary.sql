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
