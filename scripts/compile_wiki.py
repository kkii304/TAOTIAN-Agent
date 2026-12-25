"""阶段 2：把 raw_docs/*.md 增量编译为 Obsidian 可打开的 LLM Wiki vault。

执行：
  python scripts/compile_wiki.py                 # 默认增量：只处理新增/变化文件
  python scripts/compile_wiki.py --full          # 全量重建
  python scripts/compile_wiki.py --lint          # 每周健康检查(Linting)+增量编译
  python scripts/compile_wiki.py --check-only    # 试运行，仅输出变更清单
  python scripts/compile_wiki.py --scope 毛利率   # 定向编译某主题

产出：vault/（分层 Wiki 页 + 摘要/核心概念 + concept 概念页 + 实体聚合页 + 预设问题页
      + 双向链接/backlinks + INDEX.md/MOC + 图片描述页 + 结构化 YAML/CSV
      + 冲突检测 + Lint 报告 + 变更清单）
"""
import argparse
import csv
import difflib
import hashlib
import json
import re
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

from wiki_concepts import CONCEPTS, concept_filename
from wiki_entities_faq import ENTITIES, FAQ_ITEMS

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "raw_docs"
VAULT = ROOT / "vault"
TODAY = date(2026, 12, 25)
STATE_PATH = VAULT / ".compile_state.json"
COMPILER_VERSION = "v3.0"
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}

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
STATIC_STEMS = {"00_MOC", "01_导航_按场景", "02_来源分级与冲突裁决", "conflicts",
                "compile_changelog", "lint_report", "INDEX", "90_gap_log/README"}

SCENE_ROUTES = {
    "Q1 参与入口与操作": ["报名", "入口", "操作", "流程", "千牛", "批量导入", "撤销", "退出", "设置", "配置"],
    "Q2 规则与优惠叠加": ["叠加", "优惠券", "满减", "官方立减", "超级立减", "最低价", "价保", "双报", "互斥", "核销", "锁价"],
    "Q3 定价与利润": ["毛利", "定价", "保本", "ROI", "价格防线", "资损", "投放费率", "让利", "现金流", "价格力"],
    "Q4 备货与补货": ["备货", "库存", "补货", "售罄", "周转", "安全库存", "限购", "发货"],
    "Q5 投放与复盘": ["投放", "加购", "复盘", "退款", "退货", "素材", "人群", "CTR", "CVR", "盯盘", "赛马", "蓄水", "万相台", "直通车"],
}

# 概念匹配：中文词直接包含，英文/缩写加词边界避免误伤
CONCEPT_INDEX = []
for _c in CONCEPTS:
    kws = sorted(set([_c["name"]] + list(_c.get("aliases", [])) + list(_c.get("keywords", []))),
                 key=len, reverse=True)
    CONCEPT_INDEX.append((_c, kws))

# 未在概念词典中、但建议监测的候选术语（供 Linting 第 3 步）
CANDIDATE_TERMS = ["建议价", "让利档位", "价保期", "退差", "满减档位", "凑单", "活动价", "活动库存",
                   "报名门槛", "招商规则", "考核指标", "流量池", "冷启动", "人群包", "会员券", "货盘"]


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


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


def extract_summary(body: str, max_len: int = 160) -> str:
    """从正文抽取 1–3 条要点作为摘要，清理列表符号，不引入原文外结论。"""
    lines = []
    for raw_line in body.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("---"):
            continue
        line = re.sub(r"^[-*+]\s+", "", line)
        line = re.sub(r"^\d+[.、)]\s*", "", line)
        line = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", line)
        line = re.sub(r"\[\[([^\]]+)\]\]", r"\1", line)
        line = re.sub(r"!\[.*?\]\(.*?\)", "", line)
        line = re.sub(r"[`*_>]", "", line).strip()
        if len(line) >= 6:
            lines.append(line.rstrip("。；;"))
        if sum(len(x) for x in lines) >= max_len:
            break
    summary = "；".join(lines[:3]).strip()
    summary = re.sub(r"\s+", " ", summary).strip()
    if len(summary) > max_len:
        summary = summary[:max_len].rstrip("，。、；：,.;: ") + "。"
    elif summary:
        summary += "。"
    return summary or "（摘要待补充）"


def extract_concepts(text: str, limit: int = 8) -> list:
    """按关键词匹配概念词典，返回概念名列表（长词优先，避免子串误匹配）。"""
    hits = []
    lower = text.lower()
    for concept, kws in CONCEPT_INDEX:
        found = False
        for kw in kws:
            if re.fullmatch(r"[A-Za-z0-9/+.\-]+", kw):
                if re.search(r"(?<![A-Za-z0-9])" + re.escape(kw) + r"(?![A-Za-z0-9])", lower):
                    found = True
                    break
            elif kw.lower() in lower:
                found = True
                break
        if found:
            hits.append(concept["name"])
    return hits[:limit]


def write_if_changed(path: Path, content: str, changelog: list, action_label: str, reason: str,
                     check_only: bool = False) -> bool:
    """仅当内容实际变化才写盘；记录新增/更新/跳过。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and sha256_text(path.read_bytes().decode("utf-8")) == sha256_text(content):
        return False
    if not check_only:
        path.write_bytes(content.encode("utf-8"))
    action = "新增" if not path.exists() else "更新"
    changelog.append({"path": str(path.relative_to(VAULT)).replace("\\", "/"),
                      "action": action, "type": action_label, "reason": reason})
    return True


def build_structured_files(changelog: list, check_only: bool = False) -> dict:
    """生成结构化规则表（YAML/CSV），带 source_doc_id，避免纯文本切片切断规则。"""
    out = VAULT / "40_structured"
    files = {}

    def yml(name, doc_id, title, data, source_level="L3"):
        note = ("L3 自编模拟，非平台官方规定；冲突时以 L1 官方规则为准" if source_level == "L3"
                else "L2 公开真实数据整理，非平台官方统计承诺；引用须标注来源与口径")
        lines = [f"# {title}", f"source_doc_id: \"{doc_id}\"", f"source_level: \"{source_level}\"",
                 "effective_date: \"2026-11-01\"", "expire_date: \"2027-12-31\"",
                 f"note: \"{note}\"", "rules:"]
        for item in data:
            lines.append(f"  - {item}")
        write_if_changed(out / name, "\n".join(lines) + "\n", changelog, "结构化表", doc_id, check_only)
        files[doc_id] = name

    def tbl(name, doc_id, title, header, rows, source_level="L3"):
        import io
        note = "DEMO/模拟专家经验，非平台官方规定" if source_level == "L3" else "L2 公开真实数据整理，非平台官方统计承诺"
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["# source_doc_id:" + doc_id, "# source_level:" + source_level, "# note:" + note])
        w.writerow(header)
        w.writerows(rows)
        write_if_changed(out / name, buf.getvalue().replace("\r\n", "\n"), changelog, "结构化表", doc_id, check_only)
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

    tbl("campaign_2026d12_catalog.csv", "SIM-STRUCT-009", "2026 双12 活动清单与节奏表",
        ["activity_id", "activity_name", "phase", "start_time", "end_time", "main_play",
         "discount_tier", "cost_bearer", "registration_window", "source_doc_id", "note"],
        [["D12-01", "双12狂欢节", "官方大型活动·第一段", "2026-12-04 20:00", "2026-12-14 23:59",
          "官方立减（单件直降、无需凑单、店铺维度生效）", "1% / 5% / 12%", "商家承担",
          "2026-11-23 12:00 ~ 2026-12-06 19:59（11-25 变更为 12-04 开卖）", "RAW-L1-020", "官方招商规则"],
         ["D12-02", "双旦礼遇季", "官方大型活动·第二段（连档）", "2026-12-15 00:00", "2026-12-25 23:59",
          "官方立减（与双12共享招商规则）", "1% / 5% / 12%", "商家承担",
          "同双12狂欢节", "RAW-L1-020", "与双12无缝连档，合计22天"],
         ["D12-03", "聚划算", "同期可并行活动", "以报名页为准", "以报名页为准",
          "现货开卖时间与销售价格须与双12一致", "以报名页为准", "商家承担",
          "以报名页为准", "RAW-L1-020", "价格不一致系统取消发布"],
         ["D12-04", "超级立减", "同期可并行活动", "长期有效", "以规则为准",
          "单品立减，售卖期按双12规则生效，异常时回落", "单品立减≥活动价10%且<50%", "商家承担",
          "以报名页为准", "RAW-L1-020", "计入本期最低价校验期基准"],
         ["D12-05", "百亿补贴 / 淘宝秒杀 / 天天热卖 / 天天特价", "同期禁止重复报名", "—", "—",
          "与双12活动商品互斥", "—", "—", "不可同报", "RAW-L1-020", "已报入则无法报名或被清退"],
         ["D12-06", "店铺券/商品券/品类券/88VIP券/超级红包/淘金币/淘礼金/国补", "并行权益（非独立招商活动）",
          "部分12-09 10:00起", "国补12-31截止", "与官方立减按平行优惠叠加，券同级互斥",
          "券面额/红包随机/国补15%", "商家或平台按权益不同", "以权益页为准", "RAW-L2-028",
          "跨店满减与抵扣顺序属第三方攻略口径，以结算页为准"]])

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

    # L2 公开真实数据整理（非平台官方统计承诺）
    tbl("category_ad_benchmark.csv", "RAW-L2-023", "淘宝天猫类目投放基准参考（第三方整理，非官方）",
        ["category", "metric", "low", "mean", "high", "excellent", "note"],
        [["服饰鞋包", "CVR", "1.0%", "2.5%", "4.0%", "6.0%", "易通整理，非平台官方"],
         ["服饰鞋包", "CTR", "3.0%", "5.0%", "8.0%", "12.0%", "CTR 提升降低 CPC"],
         ["服饰鞋包", "加购率", "8.0%", "12.0%", "18.0%", "25.0%", "高加购低转化=等大促"],
         ["服饰鞋包", "CPC", "0.3元", "0.8元", "1.8元", "3.0元", "越低越好"],
         ["服饰鞋包", "ROAS", "1.5", "3.0", "5.0", "8.0", "盈亏平衡ROAS=1÷毛利率"],
         ["服饰鞋包", "毛利率", "40%", "55%", "65%", "75%", "非平台官方"],
         ["数码3C", "CVR", "0.5%", "1.5%", "3.0%", "5.0%", "易通整理，非平台官方"],
         ["数码3C", "CTR", "1.5%", "3.0%", "5.0%", "7.0%", "非平台官方"],
         ["数码3C", "加购率", "3.0%", "6.0%", "10.0%", "15.0%", "非平台官方"],
         ["数码3C", "CPC", "0.8元", "2.0元", "4.0元", "8.0元", "参数比价决策链长"],
         ["数码3C", "ROAS", "2.0", "4.0", "6.0", "10.0", "盈亏平衡ROAS=1÷毛利率"],
         ["数码3C", "毛利率", "5%", "15%", "25%", "40%", "非平台官方"]],
        source_level="L2")

    tbl("real_2026_campaign_metrics.csv", "RAW-L2-018", "2026 天猫大促与阿里妈妈真实公开数据汇总",
        ["source_doc_id", "event", "metric", "value", "caveat"],
        [["RAW-L2-016", "2026双11", "参与规模", "100万品牌/7200万款商品/6万新商家", "天猫发布会，初步统计"],
         ["RAW-L2-016", "2026双11", "88VIP会员", "约6400万（截至2026年6月）", "同比双位数增长"],
         ["RAW-L2-016", "2026双11", "开卖4小时", "124品牌破亿/27681品牌超去年全天", "阶段数据"],
         ["RAW-L2-017", "2026 618", "第一阶段", "4万+品牌翻倍/破亿品牌+40%/千万新品+60%", "天猫披露，非全周期"],
         ["RAW-L2-017", "2026 618", "复购率", "美妆、服饰均突破40%", "核心消费品类"],
         ["RAW-L2-018", "2026 618", "AI万相", "30亿次决策/超百万商家/整体ROI同比+20%", "含大促水位抬升，非全归因AI"],
         ["RAW-L2-018", "2026 618", "分工具ROI", "关键词+30%/货品全站+20%/人群+27%", "同比提升"],
         ["RAW-L2-018", "2026 618", "无界智惠券", "超10亿补贴/日均增量成交超3亿/惠及20万商家", "平台披露"],
         ["RAW-L2-018", "2026 618", "内容场", "超级短视频成交+110%新客>80%/店播商家+25% ROI+25%", "平台披露"],
         ["RAW-L2-019", "2026双11", "大盘增速", "首轮综合电商10263亿同比+2.4%（星图）", "花旗口径>4%，含即时零售约10%"],
         ["RAW-L2-019", "2026双11", "商家现实", "AI效率约3倍，但天猫店首周成交仅+15%~20%", "单个多平台商家访谈"],
         ["RAW-L2-020", "2026双11", "生意管家", "累计帮500万商家省千亿级成本/效率+80%/增量+30%", "截至2026财年，平台披露"],
         ["RAW-L2-022", "2026", "快消市场", "1-8月销售额+0.1%/户均花费-1%/频次+4.2%", "CTR报告"],
         ["RAW-L2-022", "2026", "新品存活率", "2022年31%→2024年22%", "CTR演讲"],
         ["RAW-L2-022", "2026", "货架vs直播复购", "营养保健品30天：货架15%-20%，直播<5%", "行业调研"],
         ["RAW-L2-024", "2026双11", "万相点睛案例", "珀莱雅支付ROI>13占GMV45%；桂格新客近60%", "平台遴选头部样本，不可外推"],
         ["RAW-L2-026", "2026 618", "类目格局", "天猫宠物份额64%/成交+60%；淘天美妆44.8%", "网经社/易观口径"]],
        source_level="L2")

    return files


def load_docs() -> list:
    docs, ids = [], set()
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
        fm_end = text.find("\n---", 3)
        raw_body = text[fm_end + 4:] if fm_end != -1 else text
        raw_body = re.sub(r"^\s*#\s+[^\n]*\n", "", raw_body)
        body = normalize_region(strip_tail(raw_body)).strip()
        fm["filename"] = stem
        fm["body"] = body
        fm["summary"] = extract_summary(body)
        fm["core_concepts"] = extract_concepts(body + " " + fm["title"])
        fm["sha256"] = sha256_text(text)
        fm["raw_name"] = p.name
        try:
            exp = date.fromisoformat(str(fm["expire_date"]))
            fm["status"] = "expired" if exp < TODAY else "active"
        except Exception:
            fm["status"] = "needs_review"
        docs.append(fm)
    return docs


def compute_links(docs: list) -> None:
    """按场景重合度、来源等级与概念共现计算每篇的关联页（4–6 条）。"""
    for d in docs:
        scored = []
        for o in docs:
            if o is d:
                continue
            shared = len(set(d["applicable_scene"]) & set(o["applicable_scene"]))
            shared_c = len(set(d["core_concepts"]) & set(o["core_concepts"]))
            if shared == 0 and o["layer"] != d["layer"] and shared_c == 0:
                continue
            score = shared * 3 + shared_c * 1.5 + (2 if o["layer"] == d["layer"] else 0) + o["authority"] / 100
            if o["source_level"] in ("L1", "L2"):
                score += 2
            if o["status"] == "expired":
                score -= 4
            scored.append((score, o))
        scored.sort(key=lambda x: -x[0])
        d["links"] = [o for _, o in scored[:5]]


def build_concept_pages(docs: list, changelog: list, check_only: bool,
                        applied_links: dict = None, apply_links: bool = False) -> dict:
    """生成百科式 concept-*.md：定义、口径/误区、双向链接、backlinks。"""
    applied_links = applied_links or {}
    name_to_doc = {c["name"]: c for c in CONCEPTS}
    concept_to_docs = defaultdict(list)
    for d in docs:
        for cname in d["core_concepts"]:
            concept_to_docs[cname].append(d)

    # 概念共现图
    cooccur = defaultdict(Counter)
    for d in docs:
        cs = d["core_concepts"]
        for i, a in enumerate(cs):
            for b in cs[i + 1:]:
                cooccur[a][b] += 1
                cooccur[b][a] += 1

    # 已有关联（用于 Linting 第 2 步）
    existing_links = defaultdict(set)
    for c in CONCEPTS:
        p = VAULT / "50_concepts" / f"{concept_filename(c['name'])}.md"
        if p.exists():
            for m in re.findall(r"\[\[(concept-[^\]|]+)", p.read_text(encoding="utf-8")):
                existing_links[c["name"]].add(m)

    # --apply-links：把高频共现但缺失的互链记入持久化集合，后续运行保持不回退
    if apply_links:
        for name, info in cooccur.items():
            for other, cnt in info.most_common(20):
                if cnt >= 3 and concept_filename(other) not in existing_links.get(name, set()):
                    applied_links.setdefault(name, set()).add(other)
                    applied_links.setdefault(other, set()).add(name)
        existing_links = defaultdict(set)
        for c in CONCEPTS:
            existing_links[c["name"]].update(concept_filename(x) for x in applied_links.get(c["name"], set()))

    generated = {}
    for c in CONCEPTS:
        name = c["name"]
        fname = concept_filename(name)
        refs = concept_to_docs.get(name, [])
        base = [(cnt, other) for other, cnt in cooccur[name].most_common(5)]
        extra = [(cooccur[name].get(o, 0), o) for o in applied_links.get(name, set()) if o != name]
        merged = {}
        for cnt, other in base + extra:
            merged[other] = max(merged.get(other, 0), cnt)
        related = sorted(((cnt, o) for o, cnt in merged.items()), key=lambda x: (-x[0], x[1]))[:20]
        related_lines = [f"- [[{concept_filename(other)}|{other}]]（共现 {cnt} 篇）" for cnt, other in related]
        backlinks = [f"- [[{d['filename']}]] · `{d['source_level']}` — {d['title']}"
                     for d in sorted(refs, key=lambda x: (0 if x["source_level"] == "L1" else 1, x["doc_id"]))[:20]]
        fm = {
            "title": name, "type": "concept", "category": c["category"],
            "aliases": [name] + list(c.get("aliases", [])),
            "related_concepts": [o for _, o in related],
            "source_doc_ids": [d["doc_id"] for d in refs[:12]],
            "updated_at": TODAY.isoformat(),
        }
        parts = [dump_fm(fm), "", f"# {name}", "",
                 "> 百科式概念页：口径解释与常见误区；平台规则以 L1 官方文档为准，L3 量化经验须显式标注。", "",
                 "## 定义", "", c["definition"], "",
                 "## 口径与常见误区", "", c["pitfall"], "",
                 "## 相关概念（双向链接）", ""]
        parts += related_lines or ["- （暂无共现概念）"]
        parts += ["", "## 反向链接（Backlinks）", ""]
        parts += backlinks or ["- （暂无引用该概念的 Wiki 页）"]
        parts += ["", "## 引用来源", "",
                  f"共 **{len(refs)}** 篇文档涉及本概念；按 [[02_来源分级与冲突裁决]] 裁决口径。", ""]
        content = "\n".join(parts)
        path = VAULT / "50_concepts" / f"{fname}.md"
        changed = write_if_changed(path, content, changelog, "概念页", f"共现{len(refs)}篇", check_only)
        generated[name] = {"path": f"50_concepts/{fname}.md", "changed": changed,
                           "related": {o for _, o in related}, "existing": existing_links.get(name, set()),
                           "cooccur": cooccur[name]}
    return {"by_name": generated, "name_to_doc": name_to_doc, "cooccur": cooccur,
            "applied_links": applied_links}


def build_asset_pages(changelog: list, check_only: bool, doc_assets: dict) -> int:
    """扫描 raw_docs 中的图片，生成图片描述页并链接到对应文章。"""
    images = sorted(p for p in RAW.rglob("*") if p.suffix.lower() in IMAGE_EXTS)
    for img in images:
        stem = img.stem
        asset_name = f"asset-{re.sub(r'[\\/:*?\"<>|\\s]+', '', stem)}"
        desc = ""
        for candidate in [img.with_suffix(".md"), img.parent / f"{stem}.md", img.parent / "README.md"]:
            if candidate.exists():
                for line in candidate.read_text(encoding="utf-8").splitlines():
                    if line.strip().startswith(("图：", "图片说明：", "描述：")):
                        desc = line.split("：", 1)[1].strip()
                        break
        if not desc:
            desc = "（图片内容描述待人工补充；请核对原图与对应规则条文）"
        related = doc_assets.get(stem, [])
        parts = ["---", f'title: "{stem}"', 'type: "asset"', f"source_file: \"{img.relative_to(ROOT).as_posix()}\"", "---", "",
                 f"# 图片资料：{stem}", "", "## 图片内容描述", "", desc, "",
                 "## 原图", "", f"![[{img.name}]]", "", "## 对应文章", ""]
        parts += [f"- [[{r}]]" for r in related] or ["- （待关联到对应规则/策略文章）"]
        parts.append("")
        write_if_changed(VAULT / "60_assets" / f"{asset_name}.md", "\n".join(parts),
                         changelog, "图片页", img.name, check_only)
    return len(images)


def _plain(text: str) -> str:
    """清理可能误触发双链检查的标记。"""
    text = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", text)
    return re.sub(r"\[\[([^\]]+)\]\]", r"\1", text).replace("\n", " ")


def _evidence_lines(ref_ids: list, by_id: dict, limit: int = 10) -> list:
    """按 L1 > L2 > L3 与 doc_id 排序，自动聚合命中原文摘要作为证据。"""
    level_order = {"L1": 0, "L2": 1, "L3": 2}
    refs = [by_id[i] for i in ref_ids if i in by_id]
    refs.sort(key=lambda d: (level_order.get(d["source_level"], 9), d["doc_id"]))
    return [f"- [[{d['filename']}]] · `{d['source_level']}` — **{d['title']}**：{_plain(d['summary'])}"
            for d in refs[:limit]], refs


def build_entity_pages(docs: list, changelog: list, check_only: bool) -> dict:
    """70_entities/：按实体聚合散落在多篇原文中的规则、口径与数据（不引入原文外结论）。"""
    by_id = {d["doc_id"]: d for d in docs}
    faq_by_entity = defaultdict(list)
    faq_names = {q["q_id"]: clean_filename(q["q_id"], q["question"]) for q in FAQ_ITEMS}
    for q in FAQ_ITEMS:
        for e in ENTITIES:
            overlap = set(q["doc_ids"]) & set(e["doc_ids"])
            if overlap:
                faq_by_entity[e["id"]].append(q["q_id"])

    names, result = {}, {}
    for e in ENTITIES:
        missing = [i for i in e["doc_ids"] if i not in by_id]
        if missing:
            raise ValueError(f"实体 {e['id']} 引用了不存在的 doc_id：{missing}")
        fname = f"entity-{e['name']}"
        names[e["id"]] = fname
        lines, refs = _evidence_lines(e["doc_ids"], by_id, limit=10)
        direct = extract_concepts(" ".join([e["name"]] + list(e.get("aliases", [])) +
                                            list(e.get("keywords", []))), limit=8)
        doc_freq = Counter(c for d in refs for c in d["core_concepts"])
        concepts = list(dict.fromkeys(direct + [c for c, _ in doc_freq.most_common(10)]))[:6]
        lv = Counter(d["source_level"] for d in refs)
        related_faqs = faq_by_entity.get(e["id"], [])[:8]
        fm = {"doc_id": e["id"], "title": e["name"], "type": "entity", "category": e["category"],
              "aliases": list(e.get("aliases", [])), "source_doc_ids": e["doc_ids"],
              "related_concepts": concepts, "related_faq_ids": related_faqs,
              "version": COMPILER_VERSION, "updated_at": TODAY.isoformat(), "status": "active"}
        parts = [dump_fm(fm), "", f"# {e['name']}", "",
                 "> 实体聚合页：从已有原文按实体重组，证据全部来自 `source_doc_ids`，不引入原文外规则。", "",
                 "## 定义", "", e["definition"], "",
                 f"## 关键口径与证据（自动聚合自 {len(refs)} 篇原文，按 L1 > L2 > L3 排序）", ""]
        parts += lines or ["- （暂无关联原文）"]
        parts += ["", "## 关联概念", ""]
        parts += [f"- [[{concept_filename(c)}|{c}]]" for c in concepts] or ["- —"]
        parts += ["", "## 关联预设问题", ""]
        parts += [f"- [[{faq_names[q]}|{q}]]" for q in related_faqs] or ["- （暂无关联问题）"]
        parts += ["", "## 引用与时效", "",
                  f"- 涉及原文 **{len(refs)}** 篇（L1 {lv['L1']} / L2 {lv['L2']} / L3 {lv['L3']}）；"
                  "冲突与时效按 [[02_来源分级与冲突裁决]] 处理。",
                  "- L3 量化阈值为「L3 模拟专家经验，非平台官方规定」，不得作为平台条款引用。", ""]
        write_if_changed(VAULT / "70_entities" / f"{fname}.md", "\n".join(parts),
                         changelog, "实体页", f"实体聚合:{e['id']}", check_only)
        result[e["id"]] = {"path": f"70_entities/{fname}.md", "filename": fname,
                           "title": e["name"], "refs": refs, "concepts": concepts}
    return result


def build_faq_pages(docs: list, changelog: list, check_only: bool) -> dict:
    """80_faq/：按 5 类商家 Query × 三档画像生成预设问题页，挂接原文证据与工具依赖。"""
    by_id = {d["doc_id"]: d for d in docs}
    result = {}
    for q in FAQ_ITEMS:
        missing = [i for i in q["doc_ids"] if i not in by_id]
        if missing:
            raise ValueError(f"预设问题 {q['q_id']} 引用了不存在的 doc_id：{missing}")
        fname = clean_filename(q["q_id"], q["question"])
        lines, refs = _evidence_lines(q["doc_ids"], by_id, limit=8)
        expired = [d["doc_id"] for d in refs if d["status"] == "expired"]
        direct = extract_concepts(q["question"] + " " + " ".join(q["aliases"]), limit=6)
        doc_freq = Counter(c for d in refs for c in d["core_concepts"])
        concepts = list(dict.fromkeys(direct + [c for c, _ in doc_freq.most_common(8)]))[:5]
        fm = {"doc_id": q["q_id"], "title": q["question"], "type": "faq", "scene": q["scene"],
              "segment": q["segment"], "aliases": list(q.get("aliases", [])),
              "hit_doc_ids": q["doc_ids"], "related_concepts": concepts,
              "needs_sql": bool(q.get("needs_sql")), "needs_calc": bool(q.get("needs_calc")),
              "version": COMPILER_VERSION, "updated_at": TODAY.isoformat(),
              "status": "needs_review" if expired else "active"}
        parts = [dump_fm(fm), "", f"# {q['question']}", "",
                 f"适用场景：{q['scene']}｜适用商家档位：{q['segment']}", "",
                 "## 商家常见问法", ""]
        parts += [f"- {a}" for a in q.get("aliases", [])] or ["- （同上）"]
        parts += ["", "## 回答要点（编译骨架）", ""]
        parts += [f"{i}. {p}" for i, p in enumerate(q["outline"], 1)]
        parts += ["", f"## 必查原文（自动聚合，按 L1 > L2 > L3，共 {len(refs)} 篇）", ""]
        parts += lines or ["- （暂无关联原文）"]
        parts += ["", "## 数据与计算依赖", ""]
        parts.append("- 需通过 `mysql_cli.py` 取本店数据（强制 `--seller-id` 租户隔离）" if q.get("needs_sql")
                     else "- 无需取本店库表，按规则与公开口径回答")
        parts.append("- 需通过 `pricing_calc.py` 确定性计算，禁止大模型心算" if q.get("needs_calc")
                     else "- 无需确定性数值计算")
        parts += ["", "## 溯源与兜底", ""]
        parts.append("- ⚠️ 命中原文含已过期文档（" + "、".join(expired) + "），禁止作为现行规则依据，须提示核对当期规则。"
                     if expired else "- 命中原文均在有效期内；回答须逐条挂 `[WIKI:doc_id]` 溯源。")
        parts += ["- 缺必需字段先追问，不得默认填充或编造平台条款；规则未覆盖时标注不确定并给人工复核入口。",
                  "- 涉及 L3 量化阈值时须显式标注「L3 模拟专家经验，非平台官方规定」；涉及操作类问题须追加「最简做法 / 语音或无障碍替代 / 人工兜底」。",
                  "- 相关概念：" + "、".join(f"[[{concept_filename(c)}|{c}]]" for c in concepts) + "。", ""]
        write_if_changed(VAULT / "80_faq" / f"{fname}.md", "\n".join(parts),
                         changelog, "预设问题页", f"预设问题:{q['q_id']}", check_only)
        result[q["q_id"]] = {"path": f"80_faq/{fname}.md", "filename": fname,
                             "title": q["question"], "scene": q["scene"], "segment": q["segment"],
                             "refs": refs, "expired": expired, "needs_sql": bool(q.get("needs_sql")),
                             "needs_calc": bool(q.get("needs_calc"))}
    return result


def build_entity_faq_index(entity_info: dict, faq_info: dict, changelog: list, check_only: bool) -> None:
    """生成实体索引与预设问题索引（按场景分组）。"""
    ent_lines = ["---", 'title: "实体聚合页索引"', 'type: "INDEX"', "---", "",
                 "# 实体聚合页索引", "",
                 f"共 **{len(entity_info)}** 个实体，按营销活动 / 平台工具 / 指标口径 / 权益服务重组 169 篇原文。", ""]
    by_cat = defaultdict(list)
    for e in ENTITIES:
        by_cat[e["category"]].append(entity_info[e["id"]])
    for cat, items in by_cat.items():
        ent_lines += [f"## {cat}（{len(items)}）", ""]
        for it in items:
            ent_lines.append(f"- [[{it['filename']}]] — {it['title']}（关联 {len(it['refs'])} 篇原文）")
        ent_lines.append("")
    write_if_changed(VAULT / "70_entities" / "00_实体索引.md", "\n".join(ent_lines),
                     changelog, "索引页", "实体索引", check_only)

    faq_lines = ["---", 'title: "预设问题索引"', 'type: "INDEX"', "---", "",
                 "# 预设问题索引（商家 Query 候选池）", "",
                 f"共 **{len(faq_info)}** 条预设问题，覆盖 5 类 Query × 三档商家画像；"
                 "可直接作为阶段 5 评测集与下游 Agent 意图路由的候选样本。", ""]
    for scene in SCENE_ROUTES:
        group = [v for v in faq_info.values() if v["scene"] == scene]
        faq_lines += [f"## {scene}（{len(group)} 条）", ""]
        for it in group:
            flags = []
            if it["needs_sql"]: flags.append("需取数")
            if it["needs_calc"]: flags.append("需计算")
            if it["expired"]: flags.append("含过期引用")
            tag = " · " + "/".join(flags) if flags else ""
            faq_lines.append(f"- [[{it['filename']}]] · `{it['segment']}`{tag} — {it['title']}")
        faq_lines.append("")
    write_if_changed(VAULT / "80_faq" / "00_预设问题索引.md", "\n".join(faq_lines),
                     changelog, "索引页", "预设问题索引", check_only)


def build_index_md(docs: list, concept_info: dict, structured_files: dict, changelog: list, check_only: bool,
                   entity_info: dict = None, faq_info: dict = None) -> None:
    """INDEX.md：列出所有文档与概念页的标题、摘要和链接。"""
    lines = ["---", 'title: "LLM Wiki 全量索引"', 'type: "INDEX"', f"version: \"{COMPILER_VERSION}\"",
             f"updated_at: \"{TODAY.isoformat()}\"", "---", "",
             "# INDEX · 商家营销知识库全量索引", "",
             f"共 **{len(docs)}** 篇 Wiki 页（保真层）、**{len(concept_info['by_name'])}** 篇概念页、"
             f"**{len(entity_info or {})}** 篇实体聚合页、**{len(faq_info or {})}** 条预设问题、"
             f"**{len(structured_files)}** 份结构化规则表。",
             "入口：[[00_MOC|分层导航]] · [[01_导航_按场景|按场景导航]] · [[70_entities/00_实体索引|实体索引]] · "
             "[[80_faq/00_预设问题索引|预设问题索引]] · [[50_concepts/concept-平行优惠|概念示例]] · "
             "[[conflicts|冲突裁决]] · [[lint_report|健康检查]]", ""]
    for layer in ["platform_rules", "expert_strategy", "general_knowledge", "structured"]:
        group = sorted([d for d in docs if d["layer"] == layer], key=lambda x: (x["source_level"], x["doc_id"]))
        lines += [f"## {LAYER_CN[layer]}（{len(group)} 篇）", ""]
        for d in group:
            flag = " ⚠️已过期" if d["status"] == "expired" else ""
            lines.append(f"- [[{d['filename']}]] · `{d['source_level']}`{flag} — **{d['title']}**")
            lines.append(f"  - 摘要：{d['summary']}")
            lines.append(f"  - 核心概念：{'、'.join(f'[[{concept_filename(c)}|{c}]]' for c in d['core_concepts'][:6]) or '—'}")
        lines.append("")
    lines += [f"## 概念百科页（{len(concept_info['by_name'])} 篇）", ""]
    by_cat = defaultdict(list)
    for c in CONCEPTS:
        by_cat[c["category"]].append(c)
    for cat, cs in by_cat.items():
        lines.append(f"### {cat}（{len(cs)}）")
        for c in cs:
            lines.append(f"- [[{concept_filename(c['name'])}]] — {c['name']}：{c['definition'][:70]}")
        lines.append("")
    lines += ["## 结构化规则表（优先于文本切片）", ""]
    for doc_id, name in sorted(structured_files.items()):
        lines.append(f"- `40_structured/{name}` ← `{doc_id}`")
    lines.append("")
    if entity_info:
        lines += [f"## 实体聚合页（{len(entity_info)} 篇）", ""]
        for e in ENTITIES:
            it = entity_info[e["id"]]
            lines.append(f"- [[{it['filename']}]] — **{it['title']}**（{e['category']}，聚合 {len(it['refs'])} 篇原文）：{_plain(e['definition'])[:90]}")
        lines.append("")
    if faq_info:
        lines += [f"## 预设问题页（{len(faq_info)} 条）", ""]
        for q in FAQ_ITEMS:
            it = faq_info[q["q_id"]]
            lines.append(f"- [[{it['filename']}]] · `{it['scene']}` / `{it['segment']}` — **{it['title']}**（命中 {len(it['refs'])} 篇原文）")
        lines.append("")
    write_if_changed(VAULT / "INDEX.md", "\n".join(lines), changelog, "总索引", "INDEX.md 全量摘要", check_only)


def build_moc(docs: list, concept_count: int, structured_count: int, changelog: list, check_only: bool,
              entity_count: int = 0, faq_count: int = 0) -> None:
    by_layer = defaultdict(list)
    for d in docs:
        by_layer[d["layer"]].append(d)
    moc = ["---", 'title: "营销知识库总索引"', 'type: "MOC"', f"version: \"{COMPILER_VERSION}\"", "---", "",
           "# 商家营销专家 LLM Wiki", "",
           f"共 **{len(docs)}** 篇 Wiki 页（L1 {sum(1 for d in docs if d['source_level']=='L1')} / "
           f"L2 {sum(1 for d in docs if d['source_level']=='L2')} / "
           f"L3 {sum(1 for d in docs if d['source_level']=='L3')}），"
           f"**{concept_count}** 篇概念百科页，**{entity_count}** 篇实体聚合页，"
           f"**{faq_count}** 条预设问题，结构化规则表 **{structured_count}** 份。", "",
           "## 分层导航（保真层：原文结构化镜像）", ""]
    for layer in ["platform_rules", "expert_strategy", "general_knowledge", "structured"]:
        moc.append(f"### {LAYER_CN[layer]}（{len(by_layer[layer])} 篇）")
        moc.append("")
        for d in sorted(by_layer[layer], key=lambda x: (x["source_level"], x["doc_id"])):
            flag = " ⚠️已过期" if d["status"] == "expired" else ""
            moc.append(f"- [[{d['filename']}]] · `{d['source_level']}`{flag} — {d['title']}")
        moc.append("")
    moc += ["## 知识重组层（按实体与商家问题聚合）", "",
            f"- [[70_entities/00_实体索引|实体聚合页索引]]（{entity_count} 个活动/工具/指标/权益实体）",
            f"- [[80_faq/00_预设问题索引|预设问题索引]]（{faq_count} 条 5 类 Query × 三档商家画像）",
            f"- [[INDEX|全量索引（含摘要与核心概念）]]", "",
            "## 快捷入口", "", "- [[01_导航_按场景]]", "- [[02_来源分级与冲突裁决]]",
            "- [[conflicts|冲突与时效检测报告]]", "- [[lint_report|每周健康检查报告]]",
            "- [[compile_changelog|编译变更清单]]", "- [[90_gap_log/README|知识缺口待补队列]]", ""]
    write_if_changed(VAULT / "00_MOC.md", "\n".join(moc), changelog, "导航页", "00_MOC.md", check_only)


def build_scene_nav(docs: list, changelog: list, check_only: bool) -> None:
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
    write_if_changed(VAULT / "01_导航_按场景.md", "\n".join(nav), changelog, "导航页", "场景路由", check_only)


def build_policy_and_gap(changelog: list, check_only: bool) -> None:
    write_if_changed(VAULT / "02_来源分级与冲突裁决.md", """---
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
""", changelog, "治理页", "来源分级", check_only)

    write_if_changed(VAULT / "90_gap_log/README.md", """---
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
- 经淘天策略专家审核确认后才入库母 Wiki；补充 raw 后运行 `python scripts/compile_wiki.py --lint` 增量编译。
- 跟踪指标：缺口去重率、采纳率、首次答复解决率提升。
""", changelog, "治理页", "缺口队列", check_only)


def build_conflicts(docs: list, changelog: list, check_only: bool) -> None:
    conflicts = ["---", 'title: "冲突与时效检测报告"', 'type: "audit"', "---", "",
                 "# 冲突与时效检测报告", "", "## 一、时效过期（自动检出）", ""]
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
    old = VAULT / "conflicts.md"
    if old.exists():
        text = old.read_text(encoding="utf-8")
        marker = "## 四、人工确认备注（重编译保留）"
        if marker in text:
            keep = [l for l in text.split(marker, 1)[1].splitlines()
                    if l.strip() and ("确认人" in l or "确认日期" in l) and "请在本文件" not in l]
            if keep:
                conflicts += ["", marker, ""] + keep + [""]
    write_if_changed(old, "\n".join(conflicts), changelog, "治理页", "冲突与时效", check_only)


def build_lint_report(docs: list, concept_info: dict, index_ok: bool, changelog: list, check_only: bool,
                      entity_info: dict = None, faq_info: dict = None) -> dict:
    """每周健康检查（Linting）6 步：重复/矛盾概念、缺失互链、建议新增页、INDEX 检查、增量编译、实体与预设问题层。"""
    report = ["---", 'title: "知识库每周健康检查报告"', 'type: "lint"',
              f"checked_at: \"{TODAY.isoformat()}\"", "---", "",
              "# 知识库健康检查（Linting）报告", "",
              "执行入口：`python scripts/compile_wiki.py --lint`；建议每周一次，人工确认后再应用到母 Wiki。", ""]

    # 1) 重复或矛盾概念
    report += ["## 1. 可能重复或矛盾的概念", ""]
    dup_titles = []
    for i, a in enumerate(docs):
        for b in docs[i + 1:]:
            r = difflib.SequenceMatcher(None, a["title"], b["title"]).ratio()
            if r >= 0.82:
                dup_titles.append((r, a, b))
    alias_owner = defaultdict(list)
    for c in CONCEPTS:
        for a in [c["name"]] + list(c.get("aliases", [])):
            alias_owner[a].append(c["name"])
    dup_alias = {k: v for k, v in alias_owner.items() if len(v) > 1}
    report.append(f"- 高相似标题候选：**{len(dup_titles)}** 组（≥0.82 相似度，需人工确认是否同概念重复）")
    for r, a, b in dup_titles[:8]:
        report.append(f"  - `{r:.2f}` [[{a['filename']}]] ↔ [[{b['filename']}]]")
    report.append(f"- 概念别名冲突：**{len(dup_alias)}** 处" + (f"（{dup_alias}）" if dup_alias else "（0，通过）"))
    report.append("- 数值/周期口径差异：详见 [[conflicts]] 已裁决 6 条（近15天 vs 近30天、L1 vs L3 矩阵等）；"
                  "新增 raw 若引入新周期/档位，需在此追加裁决。")
    report.append("")

    # 2) 应互链但未连的概念
    missing_links = []
    for name, info in concept_info["by_name"].items():
        for other, cnt in info["cooccur"].most_common(12):
            if cnt >= 3 and other not in info["related"]:
                missing_links.append((cnt, name, other))
    missing_links = sorted(set(missing_links), reverse=True)[:20]
    report += [f"## 2. 应该互相链接但尚未互链的概念（Top {len(missing_links)}）", ""]
    if missing_links:
        report.append("| 共现篇数 | 概念 A | 建议链接概念 B | 建议操作 |")
        report.append("|---|---|---|---|")
        for cnt, a, b in missing_links:
            report.append(f"| {cnt} | [[{concept_filename(a)}|{a}]] | [[{concept_filename(b)}|{b}]] | "
                          f"在 `50_concepts/{concept_filename(a)}.md` 追加 `[[{concept_filename(b)}|{b}]]` |")
    else:
        report.append("- 无（通过）")
    report.append("")

    # 3) 建议新增/补充的概念页
    full_text = "\n".join(d["body"] for d in docs)
    existing_terms = {c["name"] for c in CONCEPTS}
    suggested = [(t, sum(1 for d in docs if t in d["body"])) for t in CANDIDATE_TERMS if t not in existing_terms]
    suggested = [(t, n) for t, n in suggested if n >= 3]
    report += [f"## 3. 建议新增或补充的概念页面（{len(suggested)}）", ""]
    if suggested:
        for t, n in sorted(suggested, key=lambda x: -x[1]):
            exemplar = next((d for d in docs if t in d["body"]), None)
            report.append(f"- `50_concepts/concept-{t}.md` — 「{t}」在 {n} 篇文档中出现；"
                          f"建议引用 `[[{exemplar['filename']}]]` 等来源（L3 模拟经验须标注）")
    else:
        report.append("- 无（通过）")
    report.append("")

    # 4) INDEX.md 检查
    report += ["## 4. INDEX.md 检查与更新", "",
               f"- 索引与实际文件一致性：{'一致（已自动更新）' if index_ok else '已发现差异并自动更新'}",
               "- 检查内容：所有 Wiki 页与概念页的标题、摘要、链接、核心概念双链", ""]

    # 5) raw 增量编译
    report += ["## 5. raw/ 增量编译", "",
               "- 规则：仅处理新增或 SHA-256 变化的 raw 文件，不重写整个 wiki。",
               "- 本次编译结果见 [[compile_changelog|编译变更清单]]。", ""]

    # 6) 实体与预设问题层健康检查
    entity_info = entity_info or {}
    faq_info = faq_info or {}
    by_id = {d["doc_id"]: d for d in docs}
    covered = set()
    for e in ENTITIES:
        covered.update(e["doc_ids"])
    for q in FAQ_ITEMS:
        covered.update(q["doc_ids"])
    uncovered = sorted(set(by_id) - covered)
    expired_refs = [f"{q['q_id']}→{d}" for q in FAQ_ITEMS for d in q["doc_ids"]
                    if d in by_id and by_id[d]["status"] == "expired"]
    scene_dist = Counter(v["scene"] for v in faq_info.values())
    seg_dist = Counter(v["segment"] for v in faq_info.values())
    report += ["## 6. 实体聚合页与预设问题层健康检查", "",
               f"- 实体页：**{len(entity_info)}** 篇｜预设问题：**{len(faq_info)}** 条；"
               f"覆盖原文 **{len(covered)}/{len(docs)}** 篇（{len(covered)/max(len(docs),1)*100:.1f}%）。",
               f"- 场景分布：{' / '.join(f'{k} {v}' for k, v in scene_dist.items())}",
               f"- 商家档位分布：{' / '.join(f'{k} {v}' for k, v in seg_dist.items())}",
               f"- 需取数 CLI 的问题：**{sum(1 for v in faq_info.values() if v['needs_sql'])}** 条；"
               f"需确定性计算脚本：**{sum(1 for v in faq_info.values() if v['needs_calc'])}** 条。",
               f"- 引用已过期原文的风险项：**{len(expired_refs)}** 处"
               + (f"（{', '.join(expired_refs)}，对应页已标 `needs_review`）" if expired_refs else "（0，通过）"),
               "- 未被实体/FAQ 直接引用的原文（多为术语词典与补充策略，已由概念页与分层索引覆盖，可按评测缺口补充挂接）："]
    for did in uncovered:
        report.append(f"  - `{did}` — {by_id[did]['title']}")
    report.append("")

    write_if_changed(VAULT / "lint_report.md", "\n".join(report), changelog, "治理页", "每周Linting", check_only)
    return {"dup_titles": len(dup_titles), "dup_alias": len(dup_alias), "missing_links": len(missing_links),
            "suggested_concepts": len(suggested), "entities": len(entity_info), "faqs": len(faq_info),
            "doc_coverage": f"{len(covered)}/{len(docs)}", "expired_refs": len(expired_refs)}


def verify(docs: list, concept_info: dict, structured_files: dict, changelog: list, check_only: bool,
           entity_info: dict = None, faq_info: dict = None) -> None:
    stems = ({d["filename"] for d in docs} | set(STATIC_STEMS) |
             {Path(v["path"]).stem for v in concept_info["by_name"].values()})
    for folder in ("60_assets", "70_entities", "80_faq"):
        if (VAULT / folder).exists():
            stems |= {"60_assets/" + p.stem for p in (VAULT / folder).glob("*.md")} if folder == "60_assets" else {p.stem for p in (VAULT / folder).glob("*.md")}
    broken, multi_h1, bad_fm = [], [], []
    for p in VAULT.rglob("*.md"):
        content = re.sub(r"`[^`]*`", "", p.read_text(encoding="utf-8"))
        for m in re.findall(r"\[\[([^\]|]+)", content):
            target = m.strip()
            if target.startswith("60_assets/"):
                continue
            if target not in stems and target.split("/")[-1] not in stems:
                broken.append((p.name, target))
        if len([l for l in p.read_text(encoding="utf-8").splitlines() if l.startswith("# ")]) != 1:
            multi_h1.append(p.name)
        if not p.read_text(encoding="utf-8").startswith("---\n"):
            bad_fm.append(p.name)
    if broken or multi_h1 or bad_fm:
        raise ValueError(f"校验失败：断链 {broken[:5]}，多/缺一级标题 {multi_h1[:5]}，缺 frontmatter {bad_fm[:5]}")

    # INDEX 一致性
    index_text = (VAULT / "INDEX.md").read_text(encoding="utf-8")
    idx_links = set(re.findall(r"\[\[([^\]|]+)", index_text))
    expected = ({d["filename"] for d in docs} |
                {Path(v["path"]).stem for v in concept_info["by_name"].values()} |
                {v["filename"] for v in (entity_info or {}).values()} |
                {v["filename"] for v in (faq_info or {}).values()})
    return {"broken": 0, "multi_h1": 0, "bad_fm": 0,
            "index_missing": len(expected - idx_links), "expected_links": len(expected)}


def write_changelog(changelog: list, stats: dict, check_only: bool) -> None:
    lines = ["---", 'title: "编译变更清单"', 'type: "changelog"',
             f"compiled_at: \"{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\"", "---", "",
             "# 编译变更清单（增量证据）", "",
             f"- 编译器版本：`{COMPILER_VERSION}`｜模式：`{stats['mode']}`｜范围：`{stats['scope']}`",
             f"- raw 输入：**{stats['raw_total']}** 篇｜本次需编译：**{stats['to_compile']}** 篇｜跳过未变化：**{stats['skipped']}** 篇",
             f"- 图片素材：**{stats['images']}** 张｜孤儿 raw：**{len(stats['orphaned'])}** 篇",
             f"- 实际写盘文件：**{len(changelog)}** 个（内容哈希变化才写入）", ""]
    changed = [c for c in changelog if c["action"] in ("新增", "更新")]
    lines += ["## 本次创建 / 更新的文件", ""]
    if changed:
        lines.append("| 文件路径 | 动作 | 类型 | 触发原因 |")
        lines.append("|---|---|---|---|")
        for c in changed:
            lines.append(f"| `{c['path']}` | {c['action']} | {c['type']} | {c['reason']} |")
    else:
        lines.append("- 无变更：所有 raw 文件与派生页均与上次编译一致（增量编译生效）。")
    lines.append("")
    if stats["orphaned"]:
        lines += ["## 孤儿 raw（原文件已删除，Wiki 页保留待人工确认）", ""]
        for o in stats["orphaned"]:
            lines.append(f"- `{o}`")
        lines.append("")
    lines += ["## 校验结果", "",
              f"- 断链：{stats['verify']['broken']}｜多/缺一级标题：{stats['verify']['multi_h1']}｜"
              f"缺 frontmatter：{stats['verify']['bad_fm']}｜INDEX 缺失链接：{stats['verify']['index_missing']}", ""]
    if not check_only and (changed or not (VAULT / "compile_changelog.md").exists()):
        (VAULT / "compile_changelog.md").write_text("\n".join(lines), encoding="utf-8")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--full", action="store_true", help="强制全量重建")
    ap.add_argument("--lint", action="store_true", help="执行每周健康检查并增量编译")
    ap.add_argument("--check-only", action="store_true", help="仅计算变更清单，不写盘")
    ap.add_argument("--scope", default="", help="定向编译：仅处理标题/正文/场景含该关键词的 raw")
    ap.add_argument("--apply-links", action="store_true", help="Linting 时自动补足高频概念互链")
    args = ap.parse_args()

    for d in LAYER_DIR.values():
        (VAULT / d).mkdir(parents=True, exist_ok=True)
    for d in ["50_concepts", "60_assets", "70_entities", "80_faq", "90_gap_log", ".obsidian"]:
        (VAULT / d).mkdir(parents=True, exist_ok=True)

    docs = load_docs()
    compute_links(docs)
    structured_files = build_structured_files([], True)  # 预取映射，不写盘

    state = {"version": COMPILER_VERSION, "files": {}}
    if STATE_PATH.exists():
        try:
            state = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    prev = state.get("files", {})
    current = {d["raw_name"]: d["sha256"] for d in docs}
    orphaned = sorted(set(prev) - set(current))

    mode = "全量" if (args.full or state.get("version") != COMPILER_VERSION or not prev) else "增量"
    if args.scope:
        mode = "定向"
    to_compile = [d for d in docs if mode == "全量" or prev.get(d["raw_name"], {}).get("sha256") != d["sha256"]]
    if args.scope:
        kw = args.scope.lower()
        to_compile = [d for d in to_compile if kw in (d["title"] + " " + d["body"] + " " + " ".join(d["applicable_scene"])).lower()]
    changed_names = {d["raw_name"] for d in to_compile}
    skipped = len(docs) - len(changed_names)

    changelog = []
    # 1) 仅写入新增/变化的 Wiki 页（增量核心）
    for d in to_compile:
        out_fm = {
            "doc_id": d["doc_id"], "title": d["title"], "layer": d["layer"],
            "source_level": d["source_level"], "source_url": d.get("source_url", ""),
            "effective_date": d["effective_date"], "expire_date": d["expire_date"],
            "crawl_date": d.get("crawl_date", ""), "applicable_scene": d["applicable_scene"],
            "authority": d["authority"], "summary": d["summary"], "core_concepts": d["core_concepts"],
            "version": COMPILER_VERSION, "aliases": [d["doc_id"]],
            "tags": [d["source_level"], d["layer"]] + list(d["applicable_scene"])[:6],
            "status": d["status"],
        }
        parts = [dump_fm(out_fm), "", f"# {d['title']}", "",
                 "## 摘要", "", d["summary"], "",
                 "## 核心概念", ""]
        parts += [f"- [[{concept_filename(c)}|{c}]]" for c in d["core_concepts"]] or ["- —"]
        parts += ["", d["body"], "", "## 来源与时效", "",
                  f"- 来源等级：{d['source_level']}（权威度 {d['authority']}）｜ 生效：{d['effective_date']} ～ 失效：{d['expire_date']}｜ 状态：`{d['status']}`",
                  f"- 来源：{d.get('source_url', '')}"]
        if d["doc_id"] in structured_files:
            parts += ["", "## 结构化规则文件", "",
                      f"- 检索与计算请优先读取 `40_structured/{structured_files[d['doc_id']]}`，避免纯文本切片切断规则表。"]
        if d["links"]:
            parts += ["", "## 关联知识", ""]
            for o in d["links"]:
                parts.append(f"- [[{o['filename']}]] · `{o['source_level']}` — {o['title']}")
        parts.append("")
        write_if_changed(VAULT / LAYER_DIR[d["layer"]] / f"{d['filename']}.md", "\n".join(parts),
                         changelog, "Wiki页", f"raw变更:{d['raw_name']}", args.check_only)

    # 2) 派生页：结构化表、概念页、索引与治理页（内容未变则不写盘）
    applied_links = {k: set(v) for k, v in state.get("applied_links", {}).items()}
    build_structured_files(changelog, args.check_only)
    concept_info = build_concept_pages(docs, changelog, args.check_only, applied_links, args.apply_links)
    doc_assets = {}
    for img in sorted(p for p in RAW.rglob("*") if p.suffix.lower() in IMAGE_EXTS):
        doc_assets[img.stem] = [d["filename"] for d in docs if img.stem in d["body"] or img.stem in d["title"]]
    image_count = build_asset_pages(changelog, args.check_only, doc_assets)
    entity_info = build_entity_pages(docs, changelog, args.check_only)
    faq_info = build_faq_pages(docs, changelog, args.check_only)
    build_entity_faq_index(entity_info, faq_info, changelog, args.check_only)
    build_index_md(docs, concept_info, structured_files, changelog, args.check_only, entity_info, faq_info)
    build_moc(docs, len(concept_info["by_name"]), len(structured_files), changelog, args.check_only,
              len(entity_info), len(faq_info))
    build_scene_nav(docs, changelog, args.check_only)
    build_policy_and_gap(changelog, args.check_only)
    build_conflicts(docs, changelog, args.check_only)

    # Obsidian 最小配置
    if not args.check_only:
        (VAULT / ".obsidian/app.json").write_bytes(json.dumps({
            "attachmentFolderPath": "60_assets", "useMarkdownLinks": False,
            "newLinkFormat": "shortest", "alwaysUpdateLinks": True, "showLineNumber": False
        }, ensure_ascii=False, indent=2).encode("utf-8"))
        (VAULT / ".obsidian/core-plugins.json").write_bytes(json.dumps([
            "file-explorer", "global-search", "switcher", "graph", "backlink", "outgoing-link", "tag-pane", "page-preview"
        ], ensure_ascii=False, indent=2).encode("utf-8"))

    verify_stats = verify(docs, concept_info, structured_files, changelog, args.check_only, entity_info, faq_info)
    stats = {"mode": mode, "scope": args.scope or "全部", "raw_total": len(docs),
             "to_compile": len(to_compile), "skipped": skipped, "images": image_count,
             "orphaned": orphaned, "verify": verify_stats}
    if args.lint:
        lint_stats = build_lint_report(docs, concept_info, verify_stats["index_missing"] == 0,
                                       changelog, args.check_only, entity_info, faq_info)
        stats["lint"] = lint_stats
    write_changelog(changelog, stats, args.check_only)

    if not args.check_only:
        new_state = {"version": COMPILER_VERSION,
                     "compiled_at": state.get("compiled_at") if not changelog else datetime.now().isoformat(timespec="seconds"),
                     "applied_links": {k: sorted(v) for k, v in concept_info["applied_links"].items()},
                     "files": {d["raw_name"]: {"sha256": d["sha256"], "doc_id": d["doc_id"],
                                               "output": f"{LAYER_DIR[d['layer']]}/{d['filename']}.md"} for d in docs}}
        STATE_PATH.write_bytes(json.dumps(new_state, ensure_ascii=False, indent=2).encode("utf-8"))

    print(f"编译完成 [{mode}]：raw {len(docs)} 篇，本次编译 {len(to_compile)} 篇，跳过 {skipped} 篇"
          f"（实际写盘 {len(changelog)} 个文件，其中 Wiki 页 {len(to_compile)} 个）")
    print(f"概念百科页 {len(concept_info['by_name'])} 篇｜实体聚合页 {len(entity_info)} 篇｜预设问题 {len(faq_info)} 条｜"
          f"结构化表 {len(structured_files)} 份｜图片 {image_count} 张｜孤儿 {len(orphaned)}")
    print(f"校验：断链 {verify_stats['broken']}｜INDEX 缺失 {verify_stats['index_missing']}｜frontmatter 100%")
    if args.lint:
        print("Linting：", stats["lint"])


if __name__ == "__main__":
    main()
