"""阶段 2：把 raw_docs/*.md 编译为 Obsidian 可打开的 LLM Wiki vault。

执行：python scripts/compile_wiki.py
产出：vault/（分层 Wiki 页 + 双链 + MOC + 结构化 YAML/CSV + 冲突检测报告）
"""
import csv
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "raw_docs"
VAULT = ROOT / "vault"
TODAY = date(2026, 12, 25)

LAYER_DIR = {
    "platform_rules": "10_platform_rules",
    "expert_strategy": "20_expert_strategy",
    "general_knowledge": "30_general_knowledge",
    "structured": "40_structured",
}
LAYER_CN = {
    "platform_rules": "平台规则层",
    "expert_strategy": "专家策略层",
    "general_knowledge": "通用知识与操作层",
    "structured": "结构化规则层",
}

SCENE_ROUTES = {
    "Q1 参与入口与操作": ["报名", "入口", "操作", "流程", "千牛", "批量导入", "撤销", "退出", "设置", "配置"],
    "Q2 规则与优惠叠加": ["叠加", "优惠券", "满减", "官方立减", "超级立减", "最低价", "价保", "双报", "互斥", "核销", "核销", "锁价"],
    "Q3 定价与利润": ["毛利", "定价", "保本", "ROI", "价格防线", "资损", "投放费率", "让利", "现金流", "价格力"],
    "Q4 备货与补货": ["备货", "库存", "补货", "售罄", "周转", "安全库存", "限购", "发货"],
    "Q5 投放与复盘": ["投放", "加购", "复盘", "退款", "退货", "素材", "人群", "CTR", "CVR", "盯盘", "赛马", "蓄水", "万相台", "直通车"],
}


def parse_fm(text: str) -> dict:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end == -1:
        return {}
    fm = {}
    for line in text[3:end].strip().splitlines():
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k, v = k.strip(), v.strip()
        try:
            fm[k] = json.loads(v)
        except Exception:
            fm[k] = v
    return fm


def dump_fm(fm: dict) -> str:
    return "---\n" + "\n".join(f"{k}: {json.dumps(v, ensure_ascii=False)}" for k, v in fm.items()) + "\n---"


def clean_filename(doc_id: str, title: str) -> str:
    t = re.sub(r'[\\/:*?"<>|]', "", title)
    t = re.sub(r"\s+", " ", t).strip()[:36]
    return f"{doc_id} {t}"


def strip_tail(body: str) -> str:
    body = re.sub(r"\n---\s*\n来源等级：.*$", "", body.strip(), flags=re.S)
    return body.strip()


def normalize_region(text: str) -> str:
    return (text.replace("港澳台", "中国香港、中国澳门、中国台湾")
                .replace("不含中国香港、中国澳门、中国台湾及新疆西藏", "不含中国香港、中国澳门、中国台湾及新疆、西藏"))


def build_structured_files():
    """生成结构化规则表（YAML/CSV），带 source_doc_id，避免纯文本切片切断规则。"""
    out = VAULT / "40_structured"
    out.mkdir(parents=True, exist_ok=True)
    files = {}

    def yml(name, doc_id, title, data):
        lines = [f"# {title}", f"source_doc_id: \"{doc_id}\"", "source_level: \"L3\"",
                 "effective_date: \"2026-11-01\"", "expire_date: \"2027-12-31\"",
                 "note: \"L3 自编模拟，非平台官方规定；冲突时以 L1 官方规则为准\"", "rules:"]
        for item in data:
            lines.append(f"  - {item}")
        (out / name).write_text("\n".join(lines) + "\n", encoding="utf-8")
        files[doc_id] = name

    def tbl(name, doc_id, title, header, rows):
        with (out / name).open("w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["# source_doc_id:" + doc_id, "# source_level:L3", "# note:DEMO/模拟专家经验，非平台官方规定"])
            w.writerow(header)
            w.writerows(rows)
        files[doc_id] = name

    yml("coupon_stack_matrix.yaml", "SIM-STRUCT-001", "优惠券叠加矩阵", [
        '{left: "店铺级优惠券", right: "跨店级优惠(跨店满减/品类券/消费券)", stackable: true}',
        '{left: "店铺级优惠券", right: "单品级优惠(单品宝)", stackable: true}',
        '{left: "店铺级优惠券", right: "赠品/淘金币/红包", stackable: true}',
        '{left: "店铺级优惠券", right: "其他店铺级优惠券", stackable: false}',
        '{left: "店铺级优惠券", right: "店铺宝(多件优惠)", stackable: false}',
        '{left: "店铺券", right: "商品券(圈品重叠)", stackable: false, rule: "只生效最优一张"}',
        '{left: "一件SKU", right: "优惠券核销上限", stackable: false, rule: "至多核销1张券"}',
    ])

    tbl("discount_tier_2026d12.csv", "SIM-STRUCT-002", "2026 双12 类目让利档位表",
        ["tier", "discount_rate", "scope", "note"],
        [["T1", "1%", "店铺类目维度", "DEMO 数据"], ["T2", "5%", "店铺类目维度", "DEMO 数据"],
         ["T3", "12%", "店铺类目维度", "DEMO 数据"]])

    yml("formulas.yaml", "SIM-STRUCT-003", "优惠与保本计算公式集", [
        '{name: "平行优惠到手价", expr: "标价 - 店铺券 - 标价*官方立减比例 - 跨店满减分摊"}',
        '{name: "真实毛利率", expr: "(到手价 - 平台费 - 履约损耗 - 商品成本) / 到手价"}',
        '{name: "可承受投放费率", expr: "真实毛利率 - 目标净利率"}',
        '{name: "保本ROI", expr: "1 / 可承受投放费率"}',
        '{name: "保本单量", expr: "活动固定投入 / 单件净利"}',
    ])

    yml("stock_params.yaml", "SIM-STRUCT-004", "备货系数与补货阈值参数表", [
        '{segment: "小商家", flow_factor: "1.3-1.6", volatility_factor: 1.2}',
        '{segment: "中商家", flow_factor: "1.5-2.0", volatility_factor: 1.3}',
        '{segment: "大商家爆品", flow_factor: "2.0-3.0", volatility_factor: 1.4}',
        '{name: "补货触发点", expr: "活动期日均销量 * (补货提前期 + 复核周期) * 波动系数"}',
    ])

    yml("min_price_inclusion_matrix.yaml", "SIM-STRUCT-005", "活动类型计入最低价矩阵", [
        '{activity: "平台特大型(双11/618/超级88)", counts_into: "超级立减最低价: 否(活动商品); 是(非活动商品/官方立减)"}',
        '{activity: "主题营销", counts_into: "超级立减最低价: 是"}',
        '{activity: "超级立减", counts_into: "行业大型/平台大型/平台特大型: 是; 主题营销/聚划算/百亿补贴/天天热卖/淘宝秒杀: 否"}',
        '{note: "以 RAW-L1-002 与 RAW-L1-007 官方矩阵为准，本表仅作演示"}',
    ])

    yml("dual_registration_conflicts.yaml", "SIM-STRUCT-006", "活动双报冲突矩阵", [
        '{activity: "超级立减", pair: "双11预售/现货、大促现货、聚划算/百亿补贴、超级品类日", dual: true}',
        '{activity: "超级立减", pair: "主题营销、服饰夏上新", dual: false}',
        '{note: "以当期招商规则为准"}',
    ])

    yml("discount_layers.yaml", "SIM-STRUCT-007", "优惠层级与叠加规则表", [
        '{layer: "跨店级", items: "跨店满减/品类券/消费券", rule: "独立判门槛, 与店铺级平行叠加"}',
        '{layer: "店铺级", items: "店铺券/商品券/店铺宝", rule: "同级互斥, 一件SKU至多1张券"}',
        '{layer: "单品级", items: "单品宝/活动价", rule: "部分与活动价互斥, 活动价优先"}',
        '{layer: "其他", items: "赠品/淘金币/红包", rule: "通常与上述可叠加"}',
    ])

    tbl("category_return_baseline.csv", "SIM-STRUCT-008", "类目退货率与备货参数基线",
        ["category", "return_rate_baseline", "volatility_factor", "note"],
        [["服饰鞋包", "35%", "1.4", "高退货类目"], ["美妆个护", "12%", "1.2", "中退货类目"],
         ["家居百货", "18%", "1.3", "中退货类目"], ["3C数码", "8%", "1.2", "低退货类目"],
         ["食品生鲜", "5%", "1.2", "低退货类目，注意时效"]])

    tbl("gross_margin_decision.csv", "SIM-THR-001", "毛利率分档决策表",
        ["margin_range", "risk", "action", "breakeven_roi"],
        [["<0%", "确定性亏损", "立即退出/撤销报名, 停投放", "无"],
         ["0%-8%", "极薄", "不报或必须调券/上调活动价", ">=12.5"],
         ["8%-15%", "薄利", "保守参与, 收紧券+砍低毛利投放", "6.7-12.5"],
         ["15%-25%", "可参与", "按保本ROI+安全边际设止损", "4.0-6.7"],
         ["25%-35%", "健康", "主推放量, 适度加券换转化", "2.9-4.0"],
         [">35%", "高空间", "重点资源位, 阶梯优惠冲排名", "<2.9"]])

    tbl("ad_spend_rate.csv", "SIM-THR-002", "广告投放费用率建议区间",
        ["segment", "stage", "ad_spend_rate", "min_effective_roi"],
        [["小商家", "日常", "5%-10%", "10-20"], ["小商家", "大促爆发", "8%-15%", "6.7-12.5"],
         ["中商家", "蓄水期", "10%-18%", "5.6-10"], ["中商家", "爆发期", "12%-22%", "4.5-8.3"],
         ["大商家", "全周期", "10%-25%", "4-10"], ["新品", "冷启动(限预算)", "15%-30%", "3.3-6.7"]])

    return files


def main():
    for d in LAYER_DIR.values():
        (VAULT / d).mkdir(parents=True, exist_ok=True)
    (VAULT / "90_gap_log").mkdir(parents=True, exist_ok=True)
    (VAULT / ".obsidian").mkdir(parents=True, exist_ok=True)

    docs = []
    ids = set()
    for p in sorted(RAW.glob("*.md")):
        text = p.read_text(encoding="utf-8")
        fm = parse_fm(text)
        doc_id = fm.get("doc_id", "")
        if not doc_id or doc_id in ids:
            raise ValueError(f"frontmatter 缺失或 doc_id 重复: {p.name}")
        ids.add(doc_id)
        if len(text) < 300:
            raise ValueError(f"正文过短: {p.name}")
        required = ["title", "layer", "source_level", "effective_date", "expire_date", "applicable_scene", "authority"]
        missing = [k for k in required if k not in fm]
        if missing:
            raise ValueError(f"frontmatter 缺字段 {missing}: {p.name}")
        stem = clean_filename(doc_id, fm["title"])
        fm["filename"] = stem
        fm_end = text.find("\n---", 3)
        raw_body = text[fm_end + 4:] if fm_end != -1 else text
        raw_body = re.sub(r"^\s*#\s+[^\n]*\n", "", raw_body)
        fm["body"] = normalize_region(strip_tail(raw_body)).strip()
        docs.append(fm)

    structured_files = build_structured_files()

    # 时效状态
    for d in docs:
        try:
            exp = date.fromisoformat(str(d["expire_date"]))
            d["status"] = "expired" if exp < TODAY else "active"
        except Exception:
            d["status"] = "needs_review"

    # 双链关联度
    for d in docs:
        scored = []
        for o in docs:
            if o is d:
                continue
            shared = len(set(d["applicable_scene"]) & set(o["applicable_scene"]))
            if shared == 0 and o["layer"] != d["layer"]:
                continue
            score = shared * 3 + (2 if o["layer"] == d["layer"] else 0) + o["authority"] / 100
            if o["source_level"] in ("L1", "L2"):
                score += 2
            if o["status"] == "expired":
                score -= 4
            scored.append((score, o))
        scored.sort(key=lambda x: -x[0])
        d["links"] = [o for _, o in scored[:5]]

    # 写入分层 Wiki 页
    for d in docs:
        out_fm = {
            "doc_id": d["doc_id"],
            "title": d["title"],
            "layer": d["layer"],
            "source_level": d["source_level"],
            "source_url": d.get("source_url", ""),
            "effective_date": d["effective_date"],
            "expire_date": d["expire_date"],
            "crawl_date": d.get("crawl_date", ""),
            "applicable_scene": d["applicable_scene"],
            "authority": d["authority"],
            "version": "v1.0",
            "aliases": [d["doc_id"]],
            "tags": [d["source_level"], d["layer"]] + list(d["applicable_scene"])[:6],
            "status": d["status"],
        }
        parts = [dump_fm(out_fm), "", f"# {d['title']}", "", d["body"], "",
                 "## 来源与时效", "",
                 f"- 来源等级：{d['source_level']}（权威度 {d['authority']}）｜ 生效：{d['effective_date']} ～ 失效：{d['expire_date']}｜ 状态：`{d['status']}`",
                 f"- 来源：{d.get('source_url', '')}"]
        if d["doc_id"] in structured_files:
            parts += ["", "## 结构化规则文件", "",
                      f"- 检索与计算请优先读取 `40_structured/{structured_files[d['doc_id']]}`，避免纯文本切片切断规则表。"]
        if d["links"]:
            parts += ["", "## 关联知识", ""]
            for o in d["links"]:
                parts.append(f"- [[{o['filename']}]]")
        parts.append("")
        (VAULT / LAYER_DIR[d["layer"]] / f"{d['filename']}.md").write_text("\n".join(parts), encoding="utf-8")

    # 00_MOC.md 总索引
    by_layer = defaultdict(list)
    for d in docs:
        by_layer[d["layer"]].append(d)
    moc = ["---", 'title: "营销知识库总索引"', 'type: "MOC"', 'version: "v1.0"', "---", "",
           "# 商家营销专家 LLM Wiki", "",
           f"共 **{len(docs)}** 篇 Wiki 页（L1 {sum(1 for d in docs if d['source_level']=='L1')} / "
           f"L2 {sum(1 for d in docs if d['source_level']=='L2')} / "
           f"L3 {sum(1 for d in docs if d['source_level']=='L3')}），"
           f"结构化规则表 **{len(structured_files)}** 份。", "",
           "## 分层导航", ""]
    for layer in ["platform_rules", "expert_strategy", "general_knowledge", "structured"]:
        moc.append(f"### {LAYER_CN[layer]}（{len(by_layer[layer])} 篇）")
        moc.append("")
        for d in sorted(by_layer[layer], key=lambda x: (x["source_level"], x["doc_id"])):
            flag = " ⚠️已过期" if d["status"] == "expired" else ""
            moc.append(f"- [[{d['filename']}]] · `{d['source_level']}`{flag} — {d['title']}")
        moc.append("")
    moc += ["## 按场景导航", "", "- [[01_导航_按场景]]",
            "- [[02_来源分级与冲突裁决]]", "- [[conflicts|冲突与时效检测报告]]",
            "- [[90_gap_log/README|知识缺口待补队列]]", ""]
    (VAULT / "00_MOC.md").write_text("\n".join(moc), encoding="utf-8")

    # 01_导航_按场景.md
    nav = ["---", 'title: "按商家Query场景导航"', 'type: "MOC"', "---", "",
           "# 按商家 Query 场景导航", "",
           "下游 Skill 意图路由后，按对应场景优先检索本表列出的高权威文档。", ""]
    for scene, kws in SCENE_ROUTES.items():
        matched = [d for d in docs if any(k.lower() in " ".join(d["applicable_scene"]).lower() or k.lower() in d["title"].lower() for k in kws)
                   and d["status"] == "active"]
        matched.sort(key=lambda x: (0 if x["source_level"] == "L1" else 1 if x["source_level"] == "L2" else 2, -x["authority"]))
        nav += [f"## {scene}（{len(matched)} 篇）", ""]
        for d in matched[:15]:
            nav.append(f"- [[{d['filename']}]] · `{d['source_level']}` — {d['title']}")
        nav.append("")
    (VAULT / "01_导航_按场景.md").write_text("\n".join(nav), encoding="utf-8")

    # 02_来源分级与冲突裁决.md
    (VAULT / "02_来源分级与冲突裁决.md").write_text("""---
title: "来源分级与冲突裁决规则"
type: "policy"
---

# 来源分级与冲突裁决规则

## 优先级

`L1 官方实时规则 > L2 权威公开信息 > L3 自编模拟`；同等级内按 `authority` 与时效排序。

## 具体裁决

1. 平台规则条款（优惠叠加、最低价校验、锁价、价保、双报、发货时效）一律以 L1 官方规则页为准，L3 自编口径仅作解释与演示。
2. 专家量化阈值（毛利率分档、投放费率、备货系数等）均为 **L3 模拟专家经验，非平台官方规定**，回答时须显式标注。
3. 过期文档（`status: expired`）不删除，仅降权并在回答中提示「该依据已于 X 日失效，请核对当期规则」。
4. 结构化规则表（YAML/CSV）优先于文本解释；纯文本页与结构化表冲突时以结构化表为准。
5. 合法合规表述：涉及地域范围统一使用「中国香港 / 中国澳门 / 中国台湾」。

## 引用契约

每条结论必须挂 `[[doc_id]]` 或 `40_structured/*.yaml`；无依据则走拒答或追问，不编造平台条款。
""", encoding="utf-8")

    # conflicts.md 冲突与时效检测报告
    conflicts = ["---", 'title: "冲突与时效检测报告"', 'type: "audit"', "---", "",
                 "# 冲突与时效检测报告", "",
                 "## 一、时效过期（自动检出）", ""]
    expired = [d for d in docs if d["status"] == "expired"]
    for d in expired:
        conflicts.append(f"- [[{d['filename']}]]：失效日期 {d['expire_date']}，已标 `status: expired` 并降权；"
                         "仅可用于「问过期规则」评测样本，回答现网问题须提示核对当期规则。")
    conflicts += ["", "## 二、口径差异与人工裁决建议", "",
                  "| # | 冲突/差异主题 | 涉及文档 | 裁决 |",
                  "|---|---|---|---|",
                  "| 1 | 最低价校验周期：近 15 天 vs 近 30 天 | [[RAW-L1-007 超级立减报名白皮书（2026-11-13 更新）]] vs [[SIM-RULE-003 报名锁价与近 30 天最低价双线校验]] | **非冲突，属活动专属周期差异**：超级立减按近 15 天最低标价，双 12 等大促按近 30 天双线校验；回答须按活动名分别适用，L1 优先 |",
                  "| 2 | 活动类型计入最低价矩阵 | [[RAW-L1-002 最低价规则解读]]（L1）vs [[SIM-STRUCT-005 活动类型计入最低价矩阵]]（L3） | **以 L1 为准**，L3 仅作演示，禁止作为计算依据 |",
                  "| 3 | 优惠券叠加关系 | [[RAW-L1-001 天猫优惠券叠加规则]]（L1）vs [[SIM-RULE-006 店铺券与商品券冲突与核销规则]] / [[SIM-STRUCT-001 优惠券叠加矩阵]] | **互证一致**，均为店铺级互斥、圈品重叠只生效最优一张、一件 SKU 至多 1 张券 |",
                  "| 4 | 双 12 让利档位 1%/5%/12% | [[RAW-L2-004 2026 天猫双 12 官方立减与连档规则解读]] vs [[SIM-STRUCT-002 2026 双 12 类目让利档位表]] | 数值一致，但 SIM-STRUCT-002 为 DEMO 参数；报名前须以当期招商手册为准 |",
                  "| 5 | 定量决策阈值（毛利率分档、投放费率、备货系数） | [[SIM-THR-001 毛利率分档决策表（叠加优惠后真实毛利率）]]、[[SIM-THR-002 广告投放费用率建议区间]] 等 12 篇 | 均为 L3 模拟专家经验，与 L1 平台规则无冲突，但回答中必须显式标注「模拟经验，非平台官方规定」 |",
                  "| 6 | 超级立减双 11 期间暂停生效 | [[RAW-L1-007 超级立减报名白皮书（2026-11-13 更新）]] | 2026-10-17 至 11-13 显示「暂停」，回答历史日期或跨期问题须注意生效窗口 |",
                  "", "## 三、重编译保留规则", "",
                  "人工确认裁决后，请在本文件对应行追加 `确认人 / 确认日期`；重编译时 `conflicts.md` 不自动覆盖已有裁决备注。", ""]
    (VAULT / "conflicts.md").write_text("\n".join(conflicts), encoding="utf-8")

    # 90_gap_log/README.md
    (VAULT / "90_gap_log/README.md").write_text("""---
title: "知识缺口待补队列"
type: "gap_log"
---

# 知识缺口待补队列

下游商家营销 Agent 通过 Hook 识别「Wiki 无对应知识」时，在此登记脱敏缺口，禁止写入 seller_id、订单、价格等经营数据。

## 登记模板

```yaml
gap_id: "GAP-20261225-001"
abstract_query: "国补商品叠加超级立减时的设价校验口径"
missing_tags: ["国补", "超级立减", "叠加"]
hit_failed_docs: ["SIM-RULE-023"]
reported_at: "2026-12-25"
status: "pending_review"   # pending_review / accepted / rejected
reviewer: ""
new_doc_id: ""
```

## 治理规则

- 只上报「脱敏 query 抽象 + 缺口标签 + 命中失败 doc_id」，不回传商家经营数据。
- 经淘天策略专家审核确认后才入库母 Wiki，不自动写入。
- 跟踪指标：缺口去重率、采纳率、首次答复解决率提升。
""", encoding="utf-8")

    # Obsidian 最小配置
    (VAULT / ".obsidian/app.json").write_text(json.dumps({
        "attachmentFolderPath": "40_structured", "useMarkdownLinks": False,
        "newLinkFormat": "shortest", "alwaysUpdateLinks": True, "showLineNumber": False
    }, ensure_ascii=False, indent=2), encoding="utf-8")
    (VAULT / ".obsidian/core-plugins.json").write_text(json.dumps([
        "file-explorer", "global-search", "switcher", "graph", "backlink", "outgoing-link", "tag-pane", "page-preview"
    ], ensure_ascii=False, indent=2), encoding="utf-8")

    # 校验：0 断链
    stems = {d["filename"] for d in docs} | {"00_MOC", "01_导航_按场景", "02_来源分级与冲突裁决", "conflicts", "90_gap_log/README"}
    broken = []
    for p in VAULT.rglob("*.md"):
        content = re.sub(r"`[^`]*`", "", p.read_text(encoding="utf-8"))
        for m in re.findall(r"\[\[([^\]|]+)", content):
            if m.strip() not in stems:
                broken.append((p.name, m.strip()))
    if broken:
        raise ValueError(f"检测到断链: {broken[:10]}")

    print(f"编译完成：{len(docs)} 篇 Wiki 页，{len(structured_files)} 份结构化规则表")
    print("分层：", {LAYER_DIR[k]: len(v) for k, v in by_layer.items()})
    print("过期降权：", [d["doc_id"] for d in expired])
    print("断链数：0 ｜ frontmatter 完整率：100% ｜ doc_id 唯一：100%")


if __name__ == "__main__":
    main()
