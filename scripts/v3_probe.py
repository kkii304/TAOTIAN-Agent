"""v3.0 端到端探针：验证加载的是 v3 且走了正确调用流程（非 S001）。

用法：
  python scripts/v3_probe.py
  python scripts/v3_probe.py --skill-dir "<千问办公 v3 技能目录>"

探针题面使用 S0204（滞销清仓款价），覆盖：
  槽位路由 -> Wiki 口径合同 -> 只读 SQL -> 确定性计算 -> 输出守卫 -> 双通道输出
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

DEFAULT_SKILL = Path(
    r"C:\Users\KIKI\AppData\Roaming\QwenWorkCN\agent-runtime\opencode-plugin-artifacts"
    r"\v1\objects\6f197c9ba60cf9de5c62ee01a9aa0ba57d8aba04669db06bead9873eea26b647"
    r"\root\skills\merchant-marketing-agent-v3"
)
QUERY = "我的商家 ID 是 S0204。滞销清仓款价该定多少，会跌破保本线吗"
SELLER = "S0204"

REPLY_ANCHORS = [
    "S0204-SKU10", "¥2200.05", "¥2060.05", "¥2229.79",
    "¥1697.36", "¥1938.31", "-1.31%", "最低价双线", "退出",
]
WIKI_CONTRACTS = ["SIM-STRUCT-010", "SIM-STRUCT-011", "SIM-STRUCT-012"]
SQL_TABLES = ["sku_master", "prm_promo_config", "price_history_daily", "mch_sellers"]
EXPECTED_METRICS = ["price_history", "promo_config", "seller_profile", "sku_list", "sku_profit"]
LEAK_RE = re.compile(r"\[(WIKI|SQL|CALC):|RAW-L[123]-\d{3}|SIM-[A-Z]+-\d{3}|mysql_cli\.py|pricing_calc\.py|sku_master|prm_promo_config|未通过口径守卫", re.I)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skill-dir", type=Path, default=DEFAULT_SKILL)
    args = ap.parse_args()
    skill = args.skill_dir.resolve()
    orch = skill / "scripts" / "agent_orchestrator.py"
    assert orch.exists(), f"未找到 v3 入口：{orch}"

    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "probe.json"
        cmd = [sys.executable, str(orch), "--query", QUERY,
               "--seller-id", SELLER, "--out", "json"]
        r = subprocess.run(cmd, cwd=skill, capture_output=True, text=True, encoding="utf-8")
        if r.returncode != 0:
            print("FAIL 执行异常：", r.stderr[-800:])
            return 1
        out.write_text(r.stdout, encoding="utf-8")
        data = json.loads(out.read_text(encoding="utf-8"))

    dev = data["developer"]
    reply = data["reply"]
    plan = dev["plan"]
    cites = dev["citations"]
    checks: list[tuple[str, bool, str]] = []

    def ck(label: str, ok: bool, detail: str = "") -> None:
        checks.append((label, bool(ok), detail))

    ck("v3 身份：skill_name", dev.get("skill_name") == "merchant-marketing-agent-v3",
       str(dev.get("skill_name")))
    ck("v3 身份：skill_version", dev.get("skill_version") == "v3.0",
       str(dev.get("skill_version")))
    ck("SKILL.md 版本标记 v3.0", "版本：v3.0" in (skill / "SKILL.md").read_text(encoding="utf-8"))
    ck("路由：Q4 / clearance_price_check",
       dev["slots"]["scenes"] == ["Q4"] and dev["slots"]["sub_intents"] == ["clearance_price_check"],
       f"{dev['slots']['scenes']} / {dev['slots']['sub_intents']}")
    ck("取数合同：精确白名单 5 表", not plan["no_sql"] and not plan["fallback_metrics"]
       and sorted(plan["metrics"]) == sorted(EXPECTED_METRICS), str(plan["metrics"]))
    ck("调用链：只读 mysql_cli + pricing_calc",
       any("mysql_cli.py" in " ".join(c) and "--seller-id" in c and SELLER in c for c in plan["calls"])
       and any("pricing_calc.py" in " ".join(c) for c in plan["calls"]))
    ck("Wiki 口径合同 SIM-STRUCT-010/011/012",
       all(w in cites["wiki"] for w in WIKI_CONTRACTS), str(cites["wiki"]))
    ck("SQL 溯源 4 张表", all(t in cites["sql"] for t in SQL_TABLES), str(cites["sql"]))
    ck("计算溯源 pricing_calc.run_case", "pricing_calc.run_case" in cites["calc"])
    ck("商家可见正文无内部标签/表名", not LEAK_RE.search(reply))
    misses = [a for a in REPLY_ANCHORS if a not in reply]
    ck("v3 专属数值锚点齐全", not misses, "缺失：" + ",".join(misses) if misses else "9/9")

    print("探针路径：", skill)
    print("探针题面：", QUERY)
    for label, ok, detail in checks:
        print(("PASS " if ok else "FAIL ") + label + ((" | " + detail) if detail and not ok else ""))
    failed = [c for c in checks if not c[1]]
    print(f"结果：{len(checks) - len(failed)}/{len(checks)} 通过")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
