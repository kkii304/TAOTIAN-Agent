USE `taotian_demo`;
DROP TABLE IF EXISTS `trf_traffic_daily`;
CREATE TABLE `trf_traffic_daily` (
  `stat_date` DATE NOT NULL COMMENT '统计日期',
  `seller_id` CHAR(8) NOT NULL COMMENT '商家ID',
  `sku_id` VARCHAR(24) NOT NULL COMMENT 'SKU ID',
  `impression` INT COMMENT '曝光量',
  `click` INT COMMENT '点击量',
  `uv` INT COMMENT '独立访客数 UV（人流量）',
  `pv` INT COMMENT '页面浏览量 PV',
  `visit_count` INT COMMENT '访问次数 Visit（30分钟会话窗口）',
  `bounce_rate` DECIMAL(6,4) COMMENT '跳出率',
  `visit_depth` DECIMAL(6,2) COMMENT '访问深度=PV÷Visit',
  `cart_count` INT COMMENT '加购次数',
  `favorite_count` INT COMMENT '收藏次数',
  `public_uv` INT COMMENT '公域访客数（搜索/推荐/信息流）',
  `private_uv` INT COMMENT '私域访客数（粉丝/群/老客）',
  `add_cart_cost` DECIMAL(10,2) COMMENT '加购成本=流量花费÷加购数',
  `ctr` DECIMAL(6,4) COMMENT '点击率=点击÷曝光',
  `cvr` DECIMAL(6,4) COMMENT '转化率=支付订单÷访客',
  `uv_value` DECIMAL(10,2) COMMENT 'UV价值=支付金额÷访客=CVR×客单价',
  `dau` INT COMMENT '店铺日活跃用户数 DAU（店铺级日活，同店同日各SKU行同值，汇总取按日MAX不可相加）',
  PRIMARY KEY (`seller_id`, `sku_id`, `stat_date`),
  KEY `idx_trf_traffic_daily_seller_date` (`seller_id`, `stat_date`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COMMENT='流量与漏斗日表';
