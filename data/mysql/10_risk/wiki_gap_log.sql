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
  `reviewed_at` DATE COMMENT '审核日期'
  PRIMARY KEY (`gap_id`),
  KEY `idx_wiki_gap_log_seller` (`seller_id`),
  KEY `idx_wiki_gap_log_seller_id` (`seller_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='知识缺口脱敏上报日志';
