"""按 v2 盲评标准准备 100 题材料批次。

只读取题面、金标答案、判定锚点与实答原文，不输出任何机判分数、关键词命中或 F1。
每批 10 题，写入 eval/golden/blind_batches/batch_01.md ... batch_10.md。
"""
import hashlib
import json
import re
from pathlib import Path

from score_qwen_round1 import ANSWERS, GOLD_FILES, load_answers, load_gold

ROOT = Path(__file__).resolve().parents[2]
BATCH_DIR = ROOT / "eval" / "golden" / "blind_batches"
META = ROOT / "eval" / "golden" / "blind_review_inputs.json"


def parse_anchor():
    """从金标 md 中按题号提取原始锚点段落（不含任何机判结果）。"""
    out = {}
    for f in GOLD_FILES:
        t = f.read_text(encoding="utf-8").replace("\r\n", "\n")
        for b in re.split(r"(?=^## (?:S\d\d｜)?[A-Z0-9-]+｜)", t, flags=re.M):
            m = re.match(r"^## (?:S\d\d｜)?([A-Z0-9-]+)｜([A-Z0-9-]+)（([^｜]+)｜([a-z_]+)）", b)
            if not m:
                continue
            qid = m.group(1)
            q = re.search(r"^\*\*题目\*\*：(.*)$", b, re.M)
            ans = re.search(r"### 金标答案\s*\n\n(.*?)(?=\n\n### |\n\n---|\Z)", b, re.S)
            anc = re.search(r"### 判定锚点（独立核验）\s*\n\n(.*?)(?=\n\n---|\Z)", b, re.S)
            out[qid] = {
                "id": qid,
                "orig_id": m.group(2),
                "seller": m.group(3).strip(),
                "behavior": m.group(4),
                "question": q.group(1).strip() if q else "",
                "gold_answer": ans.group(1).strip() if ans else "",
                "anchor": anc.group(1).strip() if anc else "",
            }
    return out


def md5(path):
    return hashlib.md5(path.read_bytes()).hexdigest()


def main():
    answers = load_answers()
    gold = parse_anchor()
    assert set(answers) == set(gold) and len(answers) == 100, (len(answers), len(gold))
    BATCH_DIR.mkdir(parents=True, exist_ok=True)

    ids = sorted(gold, key=lambda x: (
        0 if x.startswith("S") else 1 if x.startswith("A") else 2,
        int(re.search(r"\d+", x).group()) if x.startswith(("S", "A")) else 0,
        int(re.search(r"Q(\d+)-(\d+)", x).group(1)) if x.startswith("Q") else 0,
        int(re.search(r"Q(\d+)-(\d+)", x).group(2)) if x.startswith("Q") else 0,
    ))
    assert len(ids) == 100

    snapshots = [
        {"path": str(p.relative_to(ROOT)).replace("\\", "/"), "md5": md5(p)}
        for p in [ANSWERS, *GOLD_FILES, ROOT / "docs" / "QWEN_EVAL_SCORING_RUBRIC.md"]
    ]
    META.write_text(json.dumps({"inputs": snapshots, "question_count": len(ids),
                                "batch_size": 10, "order": ids}, ensure_ascii=False, indent=2),
                    encoding="utf-8")

    for bi in range(0, len(ids), 10):
        chunk = ids[bi:bi + 10]
        lines = [
            f"# 盲评材料批次 {bi // 10 + 1:02d}（{chunk[0]} – {chunk[-1]}）",
            "",
            "> 盲评边界：逐题独立判断，只看本题的题面、金标答案与判定锚点、实际回答。",
            "> 不参考其他题目、机判分数、模型名称、回答长度或外部资料；不输出加权综合分。",
            "",
        ]
        for qid in chunk:
            g, a = gold[qid], answers[qid]
            lines += [
                f"## {qid}（原编号 {g['orig_id']}｜商家 {g['seller']}｜金标行为 {g['behavior']}）",
                "",
                "### 题面",
                "",
                a["question"],
                "",
                "### 金标答案",
                "",
                g["gold_answer"],
                "",
                "### 判定锚点",
                "",
                g["anchor"],
                "",
                "### 实际回答",
                "",
                a["reply"],
                "",
                "---",
                "",
            ]
        out = BATCH_DIR / f"batch_{bi // 10 + 1:02d}.md"
        out.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        print(out.name, len(chunk), "题", out.stat().st_size, "bytes")
    print("meta", META)


if __name__ == "__main__":
    main()
