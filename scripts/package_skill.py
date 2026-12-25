"""生成可直接放入千问办公 ~/.qwenworkcn/skills/ 的自包含 Skill 包。

用法：python scripts/package_skill.py
产出：dist/merchant-marketing-agent/ 与 dist/merchant-marketing-agent.zip
"""
from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "skills" / "merchant-marketing-agent"
DIST = ROOT / "dist" / "merchant-marketing-agent"
ZIP = ROOT / "dist" / "merchant-marketing-agent.zip"

SCRIPTS = [
    "agent_orchestrator.py", "context_resolver.py", "wiki_retrieve.py",
    "wiki_glossary.py", "merchant_reply.py", "mysql_cli.py",
    "phase3_schema.py", "pricing_calc.py",
]

# 打包副本中的路径补丁：指向 Skill 自身的 assets/ 目录
PATCHES = {
    "agent_orchestrator.py": [
        ('ROOT = Path(__file__).resolve().parents[3]',
         'ROOT = Path(__file__).resolve().parents[1]'),
        ('GAP_DIR = ROOT / "vault" / "90_gap_log"',
         'GAP_DIR = ROOT / "assets" / "vault" / "90_gap_log"'),
    ],
    "wiki_retrieve.py": [
        ('ROOT = Path(__file__).resolve().parents[3]',
         'ROOT = Path(__file__).resolve().parents[1]'),
        ('VAULT = ROOT / "vault"',
         'VAULT = ROOT / "assets" / "vault"'),
    ],
    "wiki_glossary.py": [
        ('ROOT = Path(__file__).resolve().parents[3]',
         'ROOT = Path(__file__).resolve().parents[1]'),
        ('CONCEPT_DIR = ROOT / "vault" / "50_concepts"',
         'CONCEPT_DIR = ROOT / "assets" / "vault" / "50_concepts"'),
        ('(ROOT / "vault").rglob("*.md")',
         '(ROOT / "assets" / "vault").rglob("*.md")'),
    ],
    "mysql_cli.py": [
        ('ROOT / "data" / "taotian_demo.db"',
         'ROOT / "assets" / "data" / "taotian_demo.db"'),
    ],
}


def main():
    if DIST.exists():
        shutil.rmtree(DIST)
    (DIST / "scripts").mkdir(parents=True)
    (DIST / "references").mkdir(parents=True)
    (DIST / "assets" / "data").mkdir(parents=True)

    shutil.copy2(SRC / "SKILL.md", DIST / "SKILL.md")
    for p in sorted((SRC / "references").glob("*.md")):
        shutil.copy2(p, DIST / "references" / p.name)

    for name in SCRIPTS:
        src = (SRC / "scripts" / name) if (SRC / "scripts" / name).exists() else (ROOT / "scripts" / name)
        text = src.read_text(encoding="utf-8")
        for old, new in PATCHES.get(name, []):
            assert old in text, f"路径补丁未命中：{name} :: {old}"
            text = text.replace(old, new)
        (DIST / "scripts" / name).write_text(text, encoding="utf-8")

    # 编译后的 Wiki（排除 Obsidian 工作区与增量编译状态）
    shutil.copytree(ROOT / "vault", DIST / "assets" / "vault",
                    ignore=shutil.ignore_patterns(".obsidian", ".compile_state.json"))
    shutil.copy2(ROOT / "data" / "taotian_demo.db", DIST / "assets" / "data" / "taotian_demo.db")
    (DIST / "assets" / "data" / "seller_binding.json").write_text(
        json.dumps({"seller_id": "S0001",
                    "_note": "演示绑定，便于无账号授权时直接体验；正式多租户场景请删除本文件并由账号授权注入"},
                   ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    with zipfile.ZipFile(ZIP, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for p in sorted(DIST.rglob("*")):
            if p.is_file():
                z.write(p, p.relative_to(DIST.parent).as_posix())

    files = [p for p in DIST.rglob("*") if p.is_file()]
    print(f"打包完成：{DIST}")
    print(f"  文件数 {len(files)}｜目录大小 {sum(p.stat().st_size for p in files) / 1024 / 1024:.1f} MB")
    print(f"  压缩包：{ZIP}（{ZIP.stat().st_size / 1024 / 1024:.1f} MB）")


if __name__ == "__main__":
    main()
