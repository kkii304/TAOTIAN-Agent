"""把 100 道隔离题目切成 20 块（每块 5 题），输出到 D:/TAOTIAN评测v1。

只读取 eval/golden/qwen_eval_questions.jsonl（纯题目），不接触任何金标答案与判定标准。
每块配一个答案文件模板，供千问办公生成答案后落到同一目录。
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
QUESTIONS = ROOT / "eval" / "golden" / "qwen_eval_questions.jsonl"
OUT = Path(r"D:\TAOTIAN评测v1")
QDIR = OUT / "题目"
ADIR = OUT / "答案"
CHUNK_SIZE = 5


def main():
    rows = [json.loads(l) for l in QUESTIONS.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(rows) == 100
    QDIR.mkdir(parents=True, exist_ok=True)
    ADIR.mkdir(parents=True, exist_ok=True)

    chunks = [rows[i:i + CHUNK_SIZE] for i in range(0, len(rows), CHUNK_SIZE)]
    for idx, ch in enumerate(chunks, 1):
        first, last = ch[0]["id"], ch[-1]["id"]
        stem = f"块{idx:02d}_{first}-{last}"
        qfile = QDIR / f"{stem}.md"
        afile = ADIR / f"{stem}_答案.md"

        qlines = [
            f"# 商家问题（{stem}｜本块 {len(ch)} 题）",
            "",
            "请逐题独立作答，每题只回答本题，不要参考其他题目，也不要把多题合并成一段。",
            f"作答完成后，请把完整结果写入：`D:\\TAOTIAN评测v1\\答案\\{stem}_答案.md`",
            "文件格式：每题以 `## 题号` 开头，下一行起为该题的完整回答原文，不增删、不改写。",
            "",
            "---",
            "",
        ]
        for r in ch:
            qlines += [f"## {r['id']}", "", r["input"], ""]
        qfile.write_text("\n".join(qlines).rstrip() + "\n", encoding="utf-8")

        alines = [
            f"# 答案记录（{stem}）",
            "",
            "> 由千问办公作答后写入；每题以 `## 题号` 开头，后接该题完整回答原文。",
            "",
            "---",
            "",
        ]
        for r in ch:
            alines += [f"## {r['id']}", "", "（待作答）", ""]
        # 已跑评测的答案文件一律不覆盖，避免丢失千问办公的真实回答
        if not afile.exists():
            afile.write_text("\n".join(alines).rstrip() + "\n", encoding="utf-8")

    print("chunks", len(chunks), "size", CHUNK_SIZE)
    print("question dir", QDIR)
    print("answer dir", ADIR)
    for idx, ch in enumerate(chunks, 1):
        print(f"  块{idx:02d}: {ch[0]['id']} ~ {ch[-1]['id']} ({len(ch)} 题)")


if __name__ == "__main__":
    main()
