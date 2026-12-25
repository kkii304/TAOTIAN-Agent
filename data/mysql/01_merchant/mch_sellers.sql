USE `taotian_demo`;
DROP TABLE IF EXISTS `mch_sellers`;
CREATE TABLE `mch_sellers` (
  `seller_id` CHAR(8) NOT NULL COMMENT '商家唯一ID，全库租户隔离主键',
  `seller_name` VARCHAR(64) COMMENT '店铺名称',
  `shop_type` VARCHAR(16) COMMENT '店型：天猫/淘宝/天猫国际',
  `segment` VARCHAR(8) COMMENT '规模档位：小/中/大',
  `main_category` VARCHAR(32) COMMENT '主营类目',
  `register_date` DATE COMMENT '商家注册时间',
  `star_level` VARCHAR(16) COMMENT '淘宝商家星级（1钻以上可报秒杀）',
  `pxi_score` DECIMAL(5,1) COMMENT '商品体验分 PXI（天猫准入≥60）',
  `response_rate_3min` DECIMAL(5,2) COMMENT '3分钟人工响应率（淘宝准入≥60%）',
  `return_refund_rate` DECIMAL(5,2) COMMENT '品退率（秒杀准入<4%）',
  `bad_review_rate` DECIMAL(5,2) COMMENT '差评率（秒杀准入<4%）',
  `active_sku_60d` TINYINT COMMENT '60天内是否有动销（1/0）',
  `shop_total_sales_30d` INT COMMENT '店铺总销量（近30天）',
  `shop_gmv_30d` DECIMAL(12,2) COMMENT '店铺总GMV（近30天）',
  `shop_uv_30d` INT COMMENT '店铺访客数/人流量（近30天去重UV）',
  `shop_dau_30d_avg` INT COMMENT '店铺日均活跃用户数 DAU',
  `target_net_margin` DECIMAL(6,4) COMMENT '商家目标净利率',
  `cash_balance` DECIMAL(12,2) COMMENT '可用资金余额',
  `enabled_services` VARCHAR(128) COMMENT '开通服务：运费险/退货宝/价保/货品全站推',
  `accessibility_pref` VARCHAR(32) COMMENT '操作偏好：常规/简化/语音/无障碍',
  PRIMARY KEY (`seller_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='商家主表';
