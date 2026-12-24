"""轻量公开文档采集脚本（阶段 1）。

约束：
- 仅采集公开页面，遵守 robots.txt，限速 1 req/s，不触碰登录态与商家后台
- 输出带 source_url / crawl_date / source_level 的元数据，供 wiki-compiler 使用
- 本作业仅采集少量高价值文档；其余素材由 scripts/gen_phase1_materials.py 自编补齐
"""
import csv
import json
import time
import urllib.robotparser
from datetime import date
from pathlib import Path
from urllib.parse import urlparse

import requests

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "raw_docs"
MANIFEST = ROOT / "docs" / "source_manifest.csv"
HEADERS = {"User-Agent": "MerchantMarketingAgentResearch/0.1 (public docs only)"}

# 阶段 1 实际采集目标（少量、高价值）
TARGETS = [
    {
        "url": "https://helpcenter.tmall.com/servicehall/knowledge_detail?knowledgeId=6649173",
        "title": "天猫优惠券叠加规则",
        "layer": "platform_rules",
        "source_level": "L1",
    },
    {
        "url": "https://helpcenter.tmall.com/servicehall/knowledge_detail?knowledgeId=20791068",
        "title": "最低价规则解读",
        "layer": "platform_rules",
        "source_level": "L1",
    },
    {
        "url": "https://helpcenter.tmall.com/servicehall/knowledge_detail?knowledgeId=20513621",
        "title": "优惠券使用规则（多件核销升级）",
        "layer": "platform_rules",
        "source_level": "L1",
    },
    {
        "url": "https://helpcenter.tmall.com/servicehall/knowledge_detail?knowledgeId=1060286053",
        "title": "0元订单-平行满减优惠分摊计算逻辑",
        "layer": "platform_rules",
        "source_level": "L1",
    },
    {
        "url": "https://helpcenter.tmall.com/servicehall/knowledge_detail?knowledgeId=20238839",
        "title": "叠加互斥规则",
        "layer": "platform_rules",
        "source_level": "L1",
    },
    {
        "url": "https://helpcenter.tmall.com/servicehall/knowledge_detail?hcSessionId=ed6c53c9-155a-4e27-880b-34935eb769ec&kwdContentId=10235873435061254&searchKey=029d4efc086e4ebdaac83693fa97220e1&spm=service_hall.20348653.text_kfp0t7ic.10235873435061254",
        "title": "优惠叠加规则--平行式门槛计算规则",
        "layer": "platform_rules",
        "source_level": "L1",
    },
    {
        "url": "https://helpcenter.taobao.com/servicehall/extra_knowledge_ding_detail?spm=a21dvs.23580594.0.0.418c645eysOjl3&kwdContentId=650925838743891968&pointId=399385564309116353&isFormContentLayout=true",
        "title": "超级立减报名白皮书（2026-11-13 更新）",
        "layer": "platform_rules",
        "source_level": "L1",
    },
    {
        "url": "https://qn.taobao.com/headline/news/10717686/",
        "title": "天天满减营销场上线公告",
        "layer": "platform_rules",
        "source_level": "L1",
    },
    {
        "url": "https://t.cj.sina.cn/articles/view/1770735827/698b48d301901a22w",
        "title": "天猫一场大促16天，商家的利润表撑不住了",
        "layer": "expert_strategy",
        "source_level": "L2",
    },
    {
        "url": "https://www.cloudads.cn/archives/740.html",
        "title": "2026年做电商广告，为什么ROI越来越难打正",
        "layer": "expert_strategy",
        "source_level": "L2",
    },
    {
        "url": "https://c.sina.com.cn/article/5034901460/rocu8s9mjjs",
        "title": "天猫双12立减12个点，这笔钱全让卖家扛",
        "layer": "expert_strategy",
        "source_level": "L2",
    },
    {
        "url": "https://m.toutiao.com/article/7695709864143766052",
        "title": "2026天猫双11备战全攻略",
        "layer": "expert_strategy",
        "source_level": "L2",
    },
    {
        "url": "https://www.maijiaw.com/article/650782",
        "title": "天猫大促怎么报名才有效|蓄水期到爆发的完整节奏",
        "layer": "expert_strategy",
        "source_level": "L2",
    },
    {
        "url": "https://marketingtochina.com/zh-hant/tmall-618-double11-strategy",
        "title": "天猫618与双11大促2026备战手册与ROI预测",
        "layer": "expert_strategy",
        "source_level": "L2",
    },
]


def robots_allowed(url: str) -> bool:
    p = urlparse(url)
    rp = urllib.robotparser.RobotFileParser()
    rp.set_url(f"{p.scheme}://{p.netloc}/robots.txt")
    try:
        rp.read()
        return rp.can_fetch(HEADERS["User-Agent"], url)
    except Exception:
        return False  # 读取失败时保守跳过


def main():
    RAW.mkdir(parents=True, exist_ok=True)
    rows = []
    for item in TARGETS:
        url = item["url"]
        if not robots_allowed(url):
            print(f"[SKIP robots] {url}")
            continue
        try:
            resp = requests.get(url, headers=HEADERS, timeout=15, allow_redirects=True)
            resp.raise_for_status()
            if "login.taobao.com" in resp.url or "login.tmall.com" in resp.url:
                print(f"[SKIP login redirect] {url}")
                continue  # 合规红线：不触碰登录态
            resp.encoding = resp.apparent_encoding or "utf-8"
            doc_id = f"RAW-{item['source_level']}-{len(rows) + 1:03d}"
            out = RAW / f"{doc_id}.md"
            fm = {
                "doc_id": doc_id,
                "title": item["title"],
                "layer": item["layer"],
                "source_level": item["source_level"],
                "source_url": url,
                "crawl_date": date.today().isoformat(),
                "http_status": resp.status_code,
            }
            out.write_text(
                "---\n"
                + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in fm.items())
                + "\n---\n\n"
                + resp.text[:200000],
                encoding="utf-8",
            )
            rows.append({**fm, "file": out.name, "note": "公开页爬取"})
            print(f"[OK] {out.name} <- {url}")
        except Exception as e:
            print(f"[FAIL] {url}: {e}")
        time.sleep(1.0)  # 限速

    if rows:
        with MANIFEST.open("a", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=["doc_id", "title", "layer", "source_level", "source_url", "crawl_date", "http_status", "file", "note"])
            for r in rows:
                w.writerow(r)


if __name__ == "__main__":
    main()
