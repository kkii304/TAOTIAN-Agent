"""扫描 raw_docs/*.md 的 frontmatter，重建 docs/source_manifest.csv。"""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "raw_docs"
OUT = ROOT / "docs" / "source_manifest.csv"
FIELDS = ["doc_id", "title", "layer", "source_level", "source_url", "effective_date",
          "expire_date", "applicable_scene", "authority", "crawl_date", "file", "note"]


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


def main():
    rows = []
    for p in sorted(RAW.glob("*.md")):
        fm = parse_fm(p.read_text(encoding="utf-8"))
        if not fm.get("doc_id"):
            continue
        row = {k: fm.get(k, "") for k in FIELDS if k not in ("file", "note")}
        if isinstance(row.get("applicable_scene"), list):
            row["applicable_scene"] = ";".join(row["applicable_scene"])
        row["file"] = p.name
        note = ""
        body = p.read_text(encoding="utf-8")
        if "来源等级：" in body:
            tail = body.rsplit("来源等级：", 1)[-1].strip()
            note = tail.split("｜", 1)[-1].strip() if "｜" in tail else ""
        row["note"] = note
        rows.append(row)

    counts = {}
    for r in rows:
        counts[r["source_level"]] = counts.get(r["source_level"], 0) + 1
    layers = {}
    for r in rows:
        layers[r["layer"]] = layers.get(r["layer"], 0) + 1

    with OUT.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)

    print(f"清单重建完成：共 {len(rows)} 篇")
    print("按来源等级：", counts)
    print("按知识层级：", layers)


if __name__ == "__main__":
    main()
