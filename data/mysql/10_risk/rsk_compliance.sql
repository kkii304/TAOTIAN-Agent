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
