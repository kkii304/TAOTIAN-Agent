"""商家回答术语口语化解释模块（释义全部来自 vault/50_concepts 概念页）。

设计原则：
- 解释不写入商家可见正文的溯源标签，但每条解释的 concept_doc_id 与 source_doc_ids
  一并写入 JSON 的 developer.glossary，供开发者核验「解释确实来自 Wiki」。
- 只解释本次回答中实际出现、且商家容易看不懂的术语；最多 max_terms 条。
"""
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONCEPT_DIR = ROOT / "vault" / "50_concepts"

# 商家回复中常见、需要附一句解释的术语（按重要度排序）
MERCHANT_TERMS = [
    "真实毛利率", "保本ROI", "保本单量", "平行优惠", "官方立减", "店铺券", "商品券",
    "跨店满减", "普惠券后价", "最低标价", "最低价校验", "锁价", "叠加互斥", "核销",
    "周转天数", "安全库存", "补货触发点", "备货系数", "动销率", "售罄率",
    "有效订单", "净成交", "GMV", "退款率", "退货损耗", "履约成本", "平台服务费",
    "优惠分摊", "ROI", "有效ROI", "CTR", "CVR", "UV价值", "UV",
    "CLV", "ARPU", "RFM", "SKU", "资损", "价保", "商品体验分", "违规积分", "一键报名",
]

# 英文缩写等术语的大小写/别名归一
ALIASES = {
    "有效ROI": "ROI", "保本投产比": "保本ROI", "投产比": "ROI", "投产": "ROI",
    "毛利": "真实毛利率", "毛利率": "真实毛利率", "券后价": "普惠券后价",
    "最低券后价": "普惠券后价", "补货触发线": "补货触发点",
    "商品编号": "SKU",
}

# 概念页未单列、但在策略 Wiki 中有明确口径的术语：doc_id + 定义句定位词
SUPPLEMENT_FROM_WIKI = {
    "CLV": ("SIM-STRAT-040", "CLV（客户生命周期价值）"),
    "ARPU": ("SIM-STRAT-040", "ARPU ="),
    "RFM": ("SIM-STRAT-040", "RFM 分层"),
    "违规积分": ("SIM-STRAT-041", "违规积分是平台"),
}


@lru_cache(maxsize=1)
def load_concepts() -> dict:
    """读取 50_concepts 概念页 + 策略 Wiki 口径句，返回 术语 -> 定义与 Wiki 依据。"""
    out = {}
    if CONCEPT_DIR.exists():
        for p in sorted(CONCEPT_DIR.glob("concept-*.md")):
            text = p.read_text(encoding="utf-8", errors="replace")
            fm = {}
            m_fm = re.match(r"^---\n(.*?)\n---", text, re.S)
            if m_fm:
                for line in m_fm.group(1).splitlines():
                    m = re.match(r"^([A-Za-z0-9_]+):\s*(.*)$", line.strip())
                    if not m:
                        continue
                    k, v = m.group(1), m.group(2).strip().strip('"').strip("'")
                    if v.startswith("[") and v.endswith("]"):
                        fm[k] = [x.strip().strip('"').strip("'") for x in v[1:-1].split(",") if x.strip()]
                    else:
                        fm[k] = v
            m_def = re.search(r"##\s*定义\s*\n+\s*([^\n]+)", text)
            if not m_def:
                continue
            definition = re.sub(r"[`*\[\]]", "", m_def.group(1)).strip()
            definition = re.sub(r"\[\[([^\]|]+)\|?[^\]]*\]\]", r"\1", definition)
            title = fm.get("title") or p.stem.replace("concept-", "")
            entry = {
                "term": title, "definition": definition,
                "concept_doc_id": p.stem,
                "source_doc_ids": fm.get("source_doc_ids") or [],
                "aliases": fm.get("aliases") or [],
            }
            out[title] = entry
            for a in [title] + entry["aliases"]:
                out[a] = entry

    # 策略 Wiki 中的口径句（同样逐字取自 vault，不自行编造）
    by_doc = {}
    for p in sorted((ROOT / "vault").rglob("*.md")):
        if "90_gap_log" in p.parts:
            continue
        text = p.read_text(encoding="utf-8", errors="replace")
        m = re.search(r'^doc_id:\s*"?([A-Za-z0-9_\-]+)"?', text, re.M)
        if m:
            by_doc[m.group(1)] = text
    for term, (doc_id, anchor) in SUPPLEMENT_FROM_WIKI.items():
        text = by_doc.get(doc_id)
        if not text:
            continue
        sentence = next((s.strip() for s in re.split(r"[。；\n]", text)
                         if anchor in s and len(s.strip()) >= 12), None)
        if not sentence:
            continue
        sentence = re.sub(r"^(?:summary:\s*|[-*]\s*|\d+[.)]\s*)", "", sentence).strip('"').strip()
        out[term] = {
            "term": term, "definition": sentence.rstrip("。") + "。",
            "concept_doc_id": doc_id, "source_doc_ids": [doc_id], "aliases": [],
        }
    return out


def explain_terms(text: str, max_terms: int = 4) -> list[dict]:
    """扫描商家回答文本，返回需要附一句解释的术语及 Wiki 定义。"""
    concepts = load_concepts()
    found, used_docs = [], set()
    upper = text.upper()
    for term in MERCHANT_TERMS:
        if len(found) >= max_terms:
            break
        key = ALIASES.get(term, term)
        entry = concepts.get(term) or concepts.get(key)
        if not entry:
            continue
        # 需在正文实际出现（英文缩写忽略大小写，兼容中英文之间的空格与别名）
        variants = {term, key, term.replace(" ", ""), key.replace(" ", "")}
        if not any((v.upper() if v.isascii() else v) in upper for v in variants if v):
            continue
        if entry["concept_doc_id"] in used_docs:
            continue
        used_docs.add(entry["concept_doc_id"])
        # 一句话长度控制，保证「简单附带解释」且不改写出 Wiki 原意
        definition = entry["definition"]
        # 商家可见释义里不出现内部 doc_id 与代码表名
        definition = re.sub(r"（以\s*[A-Z0-9\-_]+\s*为准）", "", definition)
        definition = re.sub(r"`[^`]+`", "", definition)
        definition = re.sub(r"\s*（\s*L3\s*模拟经验\s*）", "（经验参考，非平台官方规定）", definition)
        if len(definition) > 110:
            cut = definition[:110].rfind("。")
            definition = definition[:cut + 1] if cut > 40 else definition[:110] + "…"
        found.append({
            "term": term,
            "definition": definition,
            "concept_doc_id": entry["concept_doc_id"],
            "source_doc_ids": entry["source_doc_ids"][:3],
        })
    return found


def render_glossary(terms: list[dict]) -> list[str]:
    """渲染成商家易读的「名词小注」短段（无溯源标签）。"""
    if not terms:
        return []
    lines = ["怕有些词不太好懂，顺带说明一下："]
    for t in terms:
        lines.append(f"- **{t['term']}**：{t['definition']}")
    return lines
