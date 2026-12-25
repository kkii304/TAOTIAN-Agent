"""增量更新 prm_promo_config 演示数据（不重建整库、不删除 SQLite 文件）。

背景：原券有效期 2026-12-01~12-12 与演示日期窗口 2026-11-26~12-25 不匹配，
且每家券类型随机导致部分商家缺少「店铺券 + 跨店满减」合法可叠加组合。
本脚本只更新 prm_promo_config：
  1. 有效期对齐 2026-11-26 ~ 2026-12-31；
  2. 非异常商家券类型按 [店铺券, 跨店满减, 商品券, 品类券] 轮转；
  3. 券圈品冲突异常商家（S0001~S0005）保留原有冲突样本，另补 1 条
     「全店 / 跨店满减 / 满299减50」券，使合法叠加组合可算；
  4. 不动其余 13 张表，同步 CSV 与 SQLite 镜像。
"""
import csv
import sqlite3
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSV = ROOT / "data" / "mysql" / "05_promo" / "prm_promo_config.csv"
DB = ROOT / "data" / "taotian_demo.db"
COUPON_CYCLE = ["店铺券", "跨店满减", "商品券", "品类券"]
CONFLICT_SELLERS = {f"S{i:04d}" for i in range(1, 6)}  # 与 gen_phase3_data.py ANOMALY 一致


def main():
    with CSV.open("r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        fields = reader.fieldnames
        rows = list(reader)
    by_seller = defaultdict(list)
    for r in rows:
        by_seller[r["seller_id"]].append(r)
    updated = []
    for sid, srows in by_seller.items():
        for k, r in enumerate(srows):
            r = dict(r)
            r["valid_from"] = "2026-11-26"
            r["valid_to"] = "2026-12-31"
            if sid not in CONFLICT_SELLERS:
                r["coupon_type"] = COUPON_CYCLE[k % len(COUPON_CYCLE)]
                r["stackable"] = "0" if r["coupon_type"] in ("店铺券", "商品券") else "1"
            updated.append(r)
        if sid in CONFLICT_SELLERS:
            extra = dict(srows[0])
            extra.update({
                "promo_id": f"{sid}-P99",
                "activity_name": "双12",
                "activity_type": "平台特大型",
                "coupon_type": "跨店满减",
                "face_value": "50",
                "threshold": "299",
                "sku_scope": "全店",
                "stackable": "1",
                "valid_from": "2026-11-26",
                "valid_to": "2026-12-31",
                "official_discount_rate": "0.05",
                "is_locked": "0",
                "registration_status": "已报",
                "cover_full_campaign": "1",
            })
            updated.append(extra)
    with CSV.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(updated)

    con = sqlite3.connect(str(DB))
    con.execute("UPDATE prm_promo_config SET valid_from='2026-11-26', valid_to='2026-12-31'")
    for sid, srows in by_seller.items():
        if sid not in CONFLICT_SELLERS:
            for k, r in enumerate(srows):
                ct = COUPON_CYCLE[k % len(COUPON_CYCLE)]
                st = 0 if ct in ("店铺券", "商品券") else 1
                con.execute(
                    "UPDATE prm_promo_config SET coupon_type=?, stackable=? WHERE promo_id=?",
                    (ct, st, r["promo_id"]),
                )
        else:
            con.execute(
                """INSERT OR REPLACE INTO prm_promo_config VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (f"{sid}-P99", sid, "双12", "平台特大型", "跨店满减", 50.0, 299.0, "全店", 1,
                 "2026-11-26", "2026-12-31", 0.05, None, 0, "已报", 1, 1),
            )
    con.commit()
    con.close()
    print(f"已增量更新 prm_promo_config：{len(updated)} 行（CSV + SQLite 同步）")


if __name__ == "__main__":
    main()
