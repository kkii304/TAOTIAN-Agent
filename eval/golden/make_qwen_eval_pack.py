"""生成千问办公隔离评测输入：只含题目与必要身份声明，绝不含答案/判定锚点/依据/自检表。

输入：docs/GOLDEN_SEED_10.md、docs/GOLDEN_REST_90.md（仅提取 ## 标题与 **题目** 行）
输出：
  - docs/QWEN_EVAL_QUESTIONS.md（人类可读，直接给千问办公）
  - eval/golden/qwen_eval_questions.jsonl（机器可读，逐题发送与答案回收对齐）
"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEED = ROOT / "docs" / "GOLDEN_SEED_10.md"
REST = ROOT / "docs" / "GOLDEN_REST_90.md"
OUT_MD = ROOT / "docs" / "QWEN_EVAL_QUESTIONS.md"
OUT_JSONL = ROOT / "eval" / "golden" / "qwen_eval_questions.jsonl"


def extract(path: Path):
    text = path.read_text(encoding="utf-8")
    blocks = re.split(r"(?=^## [A-Z0-9-]+｜)", text, flags=re.M)
    out = []
    for b in blocks:
        # 只切到「### 金标答案」之前，确保不读取任何答案或锚点内容
        body = b.split("### 金标答案", 1)[0]
        m = re.match(r"^## ([A-Z0-9-]+)｜([A-Z0-9-]+)（([^｜]+)｜([a-z_]+)）", body)
        q = re.search(r"^\*\*题目\*\*：(.*)$", body, re.M)
        if m and q:
            out.append({"id": m.group(1), "seller": m.group(3).strip(), "question": q.group(1).strip()})
    return out


def build_input(x: dict) -> str:
    """身份是输入条件而非答案：仅当该题绑定了具体商家且题面未出现该 ID 时，附加显式声明。"""
    seller = x["seller"]
    if seller != "免身份" and re.fullmatch(r"S\d{4}", seller) and seller not in x["question"]:
        return f"我的商家 ID 是 {seller}。\n{x['question']}"
    return x["question"]


def main():
    seed = extract(SEED)
    rest = extract(REST)
    items = seed + rest
    assert len(seed) == 10 and len(rest) == 90, (len(seed), len(rest))
    assert len({x["id"] for x in items}) == 100

    rows = []
    for x in items:
        rows.append({"id": x["id"], "input": build_input(x)})

    OUT_JSONL.write_text(
        "\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n",
        encoding="utf-8",
    )

    lines = [
        "# 商家问题清单（100 题）",
        "",
        "> 以下问题均为商家真实提问；部分题目开头的「我的商家 ID 是 Sxxxx。」是提问人自带的身份声明，属于问题内容的一部分。",
        "",
        "---",
        "",
        "## 一、S01–S10",
        "",
    ]
    for r in rows[:10]:
        lines += [f"### {r['id']}", "", r["input"], ""]
    lines += ["---", "", "## 二、A01–Q7", ""]
    # 按题号前缀分组，便于逐题分发，不暴露任何判定信息
    groups = {}
    for r in rows[10:]:
        key = r["id"].split("-")[0]
        groups.setdefault(key, []).append(r)
    for key, grp in groups.items():
        lines += [f"### {key}（{len(grp)} 题）", ""]
        for r in grp:
            lines += [f"#### {r['id']}", "", r["input"], ""]
    OUT_MD.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")

    print("questions", len(rows), "with identity prefix", sum(1 for r in rows if r["input"].startswith("我的商家 ID")))
    print("wrote", OUT_MD, OUT_JSONL)


if __name__ == "__main__":
    main()
