USE `taotian_demo`;
DROP TABLE IF EXISTS `prm_promo_config`;
CREATE TABLE `prm_promo_config` (
  `promo_id` VARCHAR(24) NOT NULL COMMENT '优惠/报名记录ID',
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `activity_name` VARCHAR(48) COMMENT '活动名（双12/超级立减/淘宝秒杀等）',
  `activity_type` VARCHAR(24) COMMENT '活动类型（平台特大型/店铺级/单品级）',
  `coupon_type` VARCHAR(24) COMMENT '券类型（店铺券/商品券/跨店满减/品类券）',
  `face_value` DECIMAL(10,2) COMMENT '券面额',
  `threshold` DECIMAL(10,2) COMMENT '使用门槛',
  `sku_scope` VARCHAR(64) COMMENT '圈品范围（SKU列表或全店）',
  `stackable` TINYINT COMMENT '是否可与其他同级券叠加',
  `valid_from` DATE COMMENT '生效开始日',
  `valid_to` DATE COMMENT '生效结束日',
  `official_discount_rate` DECIMAL(6,4) COMMENT '官方立减比例',
  `activity_price` DECIMAL(10,2) COMMENT '报名活动价',
  `is_locked` TINYINT COMMENT '是否已锁价',
  `registration_status` VARCHAR(16) COMMENT '报名状态（未报/已报/已锁定/已退出）',
  `limit_per_buyer` INT COMMENT '单买家限领张数',
  `cover_full_campaign` TINYINT COMMENT '是否完整覆盖活动周期'
  PRIMARY KEY (`promo_id`),
  KEY `idx_prm_promo_config_seller` (`seller_id`),
  KEY `idx_prm_promo_config_seller_id` (`seller_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='优惠与活动配置';
