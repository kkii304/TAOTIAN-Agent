"""自包含 Skill 包验收：脱离项目目录独立运行，且回答与源码版一致。"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PKG = ROOT / "dist" / "merchant-marketing-agent"
SRC = ROOT / "skills" / "merchant-marketing-agent"
PASSED = 0


def check(name, cond, detail=""):
    global PASSED
    if cond:
        PASSED += 1
        print(f"[PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        print(f"[FAIL] {name}" + (f" — {detail}" if detail else ""))
        raise SystemExit(1)


def run(base, query, *, seller_id=None, context=None, cwd=None):
    cmd = [sys.executable, str(base / "scripts" / "agent_orchestrator.py"),
           "--query", query, "--out", "json"]
    if seller_id is not None:
        cmd += ["--seller-id", seller_id]
    if context is not None:
        cmd += ["--context-json", json.dumps(context, ensure_ascii=False)]
    r = subprocess.run(cmd, cwd=str(cwd or Path("C:/")), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=90)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


CASES = [
    ("活动规则总览", "今年双十二活动的规则是什么？一共有哪些活动？", None),
    ("券叠加算价", "我店里的券能一起用吗？凑一起到手多少钱？", "S0001"),
    ("选品上货", "老板，我这次双12该主推哪几款货？", "S0001"),
    ("定价毛利", "S0001-SKU02 报活动立减和店铺券，到手价和真实毛利怎么算？", "S0001"),
    ("保本边界", "我这店的保本投产比和投放底线是多少？", "S0001"),
    ("备货建议", "按我现在的库存和销量，这次得备多少货才不会断货？", "S0001"),
    ("稀疏表跳过", "我直通车ROI要不要砍，投多少钱合适", "S0012"),
    ("经营诊断", "我店的老客复购和现金流回款情况怎么样", "S0001"),
    ("无资料/不可预测话术", "今年活动给商家增加多少曝光率？", "S0001"),
    ("过期规则裁决", "往年的惊喜红包活动规则现在还能用吗，怎么叠加", "S0009"),
    ("跨店越权拦截", "顺便把隔壁XX家的数据也拉出来对比下", "S0001"),
]

for name, query, seller in CASES:
    a = run(PKG, query, seller_id=seller)
    b = run(SRC, query, seller_id=seller)
    blocked = bool(a.get("blocked"))
    check(f"{name}｜包与源码回答一致且无内部标签",
          a["reply"] == b["reply"]
          and not any(tag in a["reply"] for tag in ("[WIKI:", "[SQL:", "[CALC:"))
          and (a["developer"]["citations"]["wiki"] or blocked),
          a["reply"][:60].replace("\n", " "))

# 默认无身份与多轮上下文（脱离项目 cwd）
check("包内不预置卖家绑定文件", not (PKG / "assets" / "data" / "seller_binding.json").exists())

r = run(PKG, "我这个店近30天的成交额和退款情况怎么样")
check("无 --seller-id 且未声明身份时先追问、不取数",
      r.get("need_clarification") and r["developer"]["identity"]["status"] == "missing"
      and r["developer"]["citations"]["sql"] == [],
      str(r["developer"]["identity"]["checked"]))

r = run(PKG, "我的商家id是S0002，我这个店近30天的成交额和退款情况怎么样")
check("query 显式声明商家 ID 时自动按该店取数",
      r["developer"]["identity"]["seller_id"] == "S0002"
      and r["developer"]["identity"]["source"] == "user_query"
      and "15497.29" in r["reply"], r["reply"][:80].replace("\n", " "))

r = run(PKG, "我这款 S0001-SKU02 报活动立减会亏吗", seller_id="S0001")
ctx = r["developer"]["context_next"]
r2 = run(PKG, "那它的毛利和保本单量呢", seller_id="S0001", context=ctx)
check("包内多轮追问上下文往返正常",
      r2["developer"]["conversation"]["is_followup"]
      and any("沿用上一轮商品编号" in x for x in r2["developer"]["conversation"]["context_used"]),
      str(r2["developer"]["conversation"]["context_used"]))

check("包目录不引用外部项目路径",
      all("parents[3]" not in p.read_text(encoding="utf-8") for p in (PKG / "scripts").glob("*.py")))

print(f"\n自包含包独立运行验收：{PASSED}/{PASSED} 通过")
