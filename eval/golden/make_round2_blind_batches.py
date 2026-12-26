"""解析第二次评测临时中止前回收的答卷，生成 v2 盲评材料批次。

答卷来源：C:/Users/KIKI/.qwenworkcn/workspace/my4cpvenix7gkvvw/outputs/
题面来源：eval/golden/qwen_eval_questions.jsonl（逐字一致）
金标来源：docs/GOLDEN_SEED_10.md、docs/GOLDEN_REST_90.md（仅取题面/金标答案/判定锚点）
只输出题面、金标与实答，不输出任何机判分数或关键词命中。
"""
import hashlib
import json
import re
from pathlib import Path

from make_blind_review_batches import parse_anchor

ROOT = Path(__file__).resolve().parents[2]
OUT_DIR = Path(r"C:\Users\KIKI\.qwenworkcn\workspace\my4cpvenix7gkvvw\outputs")
ANSWER_FILES = [
    OUT_DIR / "S01-S10商家营销答卷.md",
    OUT_DIR / "A01-A10商家营销答卷.md",
    OUT_DIR / "Q1批商家营销答卷.md",
]
CANON_Q = ROOT / "eval" / "golden" / "qwen_eval_questions.jsonl"
BATCH_DIR = ROOT / "eval" / "golden" / "round2_blind_batches"
PARTIAL = ROOT / "eval" / "golden" / "qwen_round2_partial_answers.jsonl"
META = ROOT / "eval" / "golden" / "round2_blind_review_inputs.json"
BATCH_SIZE = 7


def parse_outputs():
    out = {}
    for f in ANSWER_FILES:
        text = f.read_text(encoding="utf-8").replace("\r\n", "\n")
        blocks = re.split(r"(?=^## )", text, flags=re.M)
        for b in blocks:
            m = re.match(r"^## ([A-Z0-9-]+)\s*·", b)
            if not m:
                continue
            qid = m.group(1)
            body = b.split("\n", 1)[1] if "\n" in b else ""
            # 去掉文件末尾的「一批速览」等汇总段，只保留本题回答
            body = re.split(r"^---\s*\n+\s*### ", body, maxsplit=1, flags=re.M)[0]
            body = re.sub(r"\n---\s*$", "", body).strip()
            assert qid not in out, qid
            out[qid] = body
    return out


def md5(path):
    return hashlib.md5(path.read_bytes()).hexdigest()


def main():
    answers = parse_outputs()
    questions = {}
    for line in CANON_Q.read_text(encoding="utf-8").splitlines():
        if line.strip():
            d = json.loads(line)
            questions[d["id"]] = d["input"]
    gold = parse_anchor()

    missing = set(answers) - set(questions)
    assert not missing, missing
    order = [qid for qid in questions if qid in answers]
    assert len(order) == 28, len(order)

    BATCH_DIR.mkdir(parents=True, exist_ok=True)
    with PARTIAL.open("w", encoding="utf-8") as fh:
        for qid in order:
            fh.write(json.dumps({
                "id": qid,
                "input": questions[qid],
                "reply": answers[qid],
                "source": "outputs",
            }, ensure_ascii=False) + "\n")

    def snap_path(p):
        try:
            return str(p.relative_to(ROOT)).replace("\\", "/")
        except ValueError:
            return str(p)

    snapshots = [
        {"path": snap_path(p), "md5": md5(p)}
        for p in [*ANSWER_FILES,
                  ROOT / "docs" / "GOLDEN_SEED_10.md",
                  ROOT / "docs" / "GOLDEN_REST_90.md",
                  ROOT / "docs" / "QWEN_EVAL_SCORING_RUBRIC.md"]
    ]
    META.write_text(json.dumps({
        "inputs": snapshots, "question_count": len(order),
        "batch_size": BATCH_SIZE, "order": order,
    }, ensure_ascii=False, indent=2), encoding="utf-8")

    for i in range(0, len(order), BATCH_SIZE):
        chunk = order[i:i + BATCH_SIZE]
        lines = [
            f"# 第二轮盲评材料批次 {i // BATCH_SIZE + 1:02d}（{chunk[0]} – {chunk[-1]}）",
            "",
            "> 盲评边界：逐题独立判断，只看本题的题面、金标答案与判定锚点、实际回答。",
            "> 不参考其他题目、机判分数、模型名称、回答长度或外部资料；不输出加权综合分。",
            "",
        ]
        for qid in chunk:
            g = gold[qid]
            lines += [
                f"## {qid}（原编号 {g['orig_id']}｜商家 {g['seller']}｜金标行为 {g['behavior']}）",
                "",
                "### 题面",
                "",
                questions[qid],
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
                answers[qid],
                "",
                "---",
                "",
            ]
        out = BATCH_DIR / f"batch_{i // BATCH_SIZE + 1:02d}.md"
        out.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
        print(out.name, len(chunk), "题", out.stat().st_size, "bytes")
    print("partial answers:", PARTIAL, len(order), "题")
    print("meta:", META)
    print("order:", ",".join(order))


if __name__ == "__main__":
    main()
