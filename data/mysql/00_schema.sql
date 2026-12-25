-- 商家营销Agent DEMO 数据库（统一库，14 张表按业务分类存放）
CREATE DATABASE IF NOT EXISTS `taotian_demo` DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
USE `taotian_demo`;
-- 所有表通过 seller_id 索引与多表 JOIN；稀疏表仅部分商家有数据。
