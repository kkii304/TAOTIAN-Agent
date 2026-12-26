"""LLM Wiki 混合检索器（vault/）：场景/概念/别名召回 + 层级与时效过滤。

原则：
- 结构化 YAML/CSV 规则表整表返回，禁止文本切片；
- 知识重组层（80_faq / 70_entities / 50_concepts）优先命中，再回溯 10~40 保真层原文；
- L1 > L2 > L3 加权；expired 文档降权并显式标记，不得作为当期依据。

用法：
  python skills/merchant-marketing-agent-v3/scripts/wiki_retrieve.py --query "官方立减和店铺券能叠加吗" --scene Q2
  python skills/merchant-marketing-agent-v3/scripts/wiki_retrieve.py --query "备货" --layer 20_expert_strategy --format text
"""
import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
VAULT = ROOT / "vault"
TODAY = date.today().isoformat()

SKIP_NAMES = {
    "INDEX.md", "00_MOC.md", "01_导航_按场景.md", "02_来源分级与冲突裁决.md",
    "conflicts.md", "compile_changelog.md", "lint_report.md", "README.md",
    "00_实体索引.md", "00_预设问题索引.md",
}
LAYER_BONUS = {"80_faq": 2.2, "70_entities": 1.8, "50_concepts": 1.5, "40_structured": 1.2}
LEVEL_BONUS = {"L1": 2.5, "L2": 1.5, "L3": 0.4}
SCENE_MAP = {
    "Q1": "Q1 参与入口与操作", "Q2": "Q2 规则与优惠叠加", "Q3": "Q3 定价与利润",
    "Q4": "Q4 备货与补货", "Q5": "Q5 投放与复盘", "Q6": "Q6 选品与上货",
    "Q7": "Q7 经营诊断与风控",
}


def parse_frontmatter(text: str):
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text
    fm, body = {}, parts[2]
    for line in parts[1].splitlines():
        m = re.match(r"^([A-Za-z0-9_]+):\s*(.*)$", line.strip())
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip().strip('"').strip("'")
        if v.startswith("[") and v.endswith("]"):
            fm[k] = [x.strip().strip('"').strip("'") for x in v[1:-1].split(",") if x.strip()]
        else:
            fm[k] = v
    return fm, body


def tokenize(text: str):
    """中文 2-gram + 英文/数字词，零依赖，适合规则类短查询。"""
    t = re.sub(r"[`\[\]]", " ", text.lower())
    words = set(re.findall(r"[a-z0-9]{2,}", t))
    zh = re.findall(r"[\u4e00-\u9fff]+", t)
    grams = set()
    for seg in zh:
        if len(seg) < 2:
            continue
        grams.update(seg[i:i + 2] for i in range(len(seg) - 1))
        if len(seg) <= 6:
            grams.add(seg)
    return words | grams


def extract_summary(body: str, limit: int = 150) -> str:
    """FAQ/概念页无 frontmatter summary 时，抽取回答要点首条作为摘要。"""
    lines = body.splitlines()
    start = 0
    for i, ln in enumerate(lines):
        if ln.startswith("## ") and any(k in ln for k in ("回答要点", "摘要", "核心结论", "定义")):
            start = i + 1
            break
    for ln in lines[start:]:
        s = re.sub(r"^\s*(?:[-*]|\d+[.)])\s*", "", ln).strip()
        s = re.sub(r"\[\[([^\]|]+)\|?[^\]]*\]\]", r"\1", s)
        s = re.sub(r"[`*#>]", "", s).strip()
        if len(s) >= 8:
            return s[:limit] + ("…" if len(s) > limit else "")
    return ""


def load_docs():
    docs = []
    for p in sorted(VAULT.rglob("*")):
        if not p.is_file() or p.suffix.lower() not in {".md", ".yaml", ".csv"}:
            continue
        if p.name in SKIP_NAMES or ".obsidian" in p.parts or "90_gap_log" in p.parts:
            continue
        rel = p.relative_to(VAULT)
        layer = rel.parts[0] if len(rel.parts) > 1 else "root"
        text = p.read_text(encoding="utf-8", errors="replace")
        if p.suffix.lower() == ".md":
            fm, body = parse_frontmatter(text)
            doc_id = fm.get("doc_id", p.stem)
            structured = False
        else:
            m_lvl = re.search(r"source_level:\s*[\"']?(L[123])", text[:600])
            fm = {"doc_id": p.stem, "title": p.stem, "status": "active",
                  "source_level": m_lvl.group(1) if m_lvl else "L3"}
            body = text
            doc_id = p.stem
            structured = True
        docs.append({
            "doc_id": doc_id, "path": str(rel).replace("\\", "/"), "layer": layer,
            "title": fm.get("title", doc_id),
            "source_level": fm.get("source_level", "L3"),
            "status": fm.get("status", "active"),
            "effective_date": fm.get("effective_date", ""),
            "expire_date": fm.get("expire_date", ""),
            "authority": float(fm.get("authority", 0) or 0),
            "summary": (fm.get("summary", "") or
                        (extract_summary(body) if not structured else body[:200].replace("\n", " "))),
            "core_concepts": fm.get("core_concepts", []) or [],
            "applicable_scene": fm.get("applicable_scene", []) or [],
            "aliases": fm.get("aliases", []) or [],
            "scene": fm.get("scene", ""),
            "hit_doc_ids": fm.get("hit_doc_ids", []) or [],
            "needs_sql": fm.get("needs_sql", False),
            "needs_calc": fm.get("needs_calc", False),
            "structured": structured,
            "body": body,
        })
    return docs


def score_doc(doc: dict, q_raw: str, q_tokens: set, scene: str | None) -> tuple:
    q = q_raw.lower()
    title = doc["title"].lower()
    alias_text = " ".join(doc["aliases"]).lower()
    concept_text = " ".join(doc["core_concepts"] + doc["applicable_scene"] + doc["hit_doc_ids"]).lower()
    summary = doc["summary"].lower()
    body = doc["body"].lower()

    s = 0.0
    if q and (q in title or q in alias_text or q.lower() in doc["doc_id"].lower()):
        s += 7.0
    for tok in q_tokens:
        if tok in title or tok in alias_text:
            s += 2.5
        elif tok in concept_text:
            s += 1.4
        elif tok in summary:
            s += 1.1
        elif tok in body:
            s += 0.35
    s += min(len(q_tokens & tokenize(title)) * 1.2, 8.0)
    if scene:
        target = SCENE_MAP.get(scene, scene)
        if doc["scene"] == target or target in doc["applicable_scene"]:
            s += 3.5
        elif target[:2] in doc["path"]:
            s += 1.0
    s += LAYER_BONUS.get(doc["layer"], 0.0) if not doc["structured"] else 2.6
    s += LEVEL_BONUS.get(doc["source_level"], 0.4) + doc["authority"] / 100.0
    if doc["status"] == "active" and (not doc["expire_date"] or doc["expire_date"] >= TODAY):
        pass
    else:
        s *= 0.3
    expired = bool(doc["status"] != "active" or (doc["expire_date"] and doc["expire_date"] < TODAY))
    return round(s, 2), expired


def snippet(body: str, q_tokens: set, limit: int = 260) -> str:
    clean = re.sub(r"^#+\s*", "", body, flags=re.M)
    clean = re.sub(r"\[\[([^\]|]+)\|?[^\]]*\]\]", r"\1", clean)
    clean = re.sub(r"\s+", " ", clean).strip()
    lines = [ln.strip() for ln in clean.split(" ") if ln.strip()]
    best = 0
    for i, ln in enumerate(lines[:120]):
        if q_tokens & tokenize(ln):
            best = i
            break
    out = " ".join(lines[best:best + 32])
    return out[:limit] + ("…" if len(out) > limit else "")


def retrieve(query: str, scene: str | None = None, layer: str | None = None,
             top_k: int = 6, include_expired: bool = False):
    q_tokens = tokenize(query)
    hits = []
    for doc in load_docs():
        if layer and doc["layer"] != layer:
            continue
        score, expired = score_doc(doc, query, q_tokens, scene)
        if score < 2.0:
            continue
        if expired and not include_expired:
            continue
        hits.append({
            "doc_id": doc["doc_id"], "title": doc["title"], "path": doc["path"],
            "layer": doc["layer"], "source_level": doc["source_level"],
            "status": doc["status"], "expired": expired,
            "effective_date": doc["effective_date"], "expire_date": doc["expire_date"],
            "structured": doc["structured"], "score": score,
            "summary": doc["summary"][:180], "snippet": snippet(doc["body"], q_tokens),
            "hit_doc_ids": doc["hit_doc_ids"], "needs_sql": doc["needs_sql"],
            "needs_calc": doc["needs_calc"],
        })
    hits.sort(key=lambda x: (-x["score"], x["doc_id"]))
    selected = balance_layers(hits, top_k)
    return {"query": query, "scene": scene, "layer": layer, "top_k": top_k,
            "total_candidates": len(hits), "results": selected}


def balance_layers(hits: list, top_k: int) -> list:
    """层级配额：重组层最多占一半，保真原文与结构化表必须进入证据链。"""
    recombinant = {"80_faq", "70_entities", "50_concepts"}
    faithful = {"10_platform_rules", "20_expert_strategy", "30_general_knowledge"}
    reco = [h for h in hits if h["layer"] in recombinant]
    struct = [h for h in hits if h["structured"]]
    raw = [h for h in hits if h["layer"] in faithful]
    chosen, used = [], set()

    def take(items, quota):
        for h in items:
            if len(chosen) >= top_k or quota <= 0:
                break
            if h["path"] not in used:
                chosen.append(h)
                used.add(h["path"])
                quota -= 1

    take(reco, max(1, top_k // 2))
    take(struct, 1)
    raw_ranked = sorted(raw, key=lambda h: (-h["score"], 0 if h["source_level"] == "L1" else 1))
    take(raw_ranked, max(1, top_k - len(chosen)))
    take(hits, top_k)
    return sorted(chosen, key=lambda x: -x["score"])


def main():
    p = argparse.ArgumentParser(description="LLM Wiki 混合检索（vault/）")
    p.add_argument("--query", required=True)
    p.add_argument("--scene", choices=list(SCENE_MAP))
    p.add_argument("--layer")
    p.add_argument("--top-k", type=int, default=6)
    p.add_argument("--include-expired", action="store_true")
    p.add_argument("--format", choices=["json", "text"], default="json")
    a = p.parse_args()
    out = retrieve(a.query, a.scene, a.layer, a.top_k, a.include_expired)
    if a.format == "text":
        print(f"Query: {out['query']} | scene={a.scene} | 命中 {len(out['results'])} 条")
        for i, r in enumerate(out["results"], 1):
            print(f"{i}. [{r['source_level']}] {r['doc_id']} {r['title']} "
                  f"(score={r['score']}, layer={r['layer']}, expired={r['expired']})")
            print(f"   {r['summary'][:120]}")
    else:
        print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
