"""打包版 Skill 契约测试：会话无状态上下文 + 确定性商家身份解析。"""
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "merchant-marketing-agent" / "scripts"))
from context_resolver import resolve_seller_id  # noqa: E402

ORCH = ROOT / "skills" / "merchant-marketing-agent" / "scripts" / "agent_orchestrator.py"
PASSED = 0


def check(name, cond, detail=""):
    global PASSED
    if cond:
        PASSED += 1
        print(f"[PASS] {name}" + (f" — {detail}" if detail else ""))
    else:
        print(f"[FAIL] {name}" + (f" — {detail}" if detail else ""))
        raise SystemExit(1)


def run(query, *, seller_id=None, context=None, env_extra=None):
    cmd = [sys.executable, str(ORCH), "--query", query, "--out", "json"]
    if seller_id is not None:
        cmd += ["--seller-id", seller_id]
    if context is not None:
        cmd += ["--context-json", json.dumps(context, ensure_ascii=False)]
    import os
    env = dict(os.environ)
    env.pop("TAOTIAN_SELLER_ID", None)
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", env=env, timeout=90)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


# --- 1. 身份解析优先级与边界 ---
i = resolve_seller_id("我的店近30天成交额怎么样", host_seller_id="S0001",
                      context={"seller_id": "S0021"}, env={"TAOTIAN_SELLER_ID": "S0012"})
check("优先级：平台注入 > 显式声明 > 上下文", i["seller_id"] == "S0001" and i["source"] == "platform_injected", str(i["checked"]))

i = resolve_seller_id("我的店近30天成交额怎么样", host_seller_id=None,
                      context={"seller_id": "S0021"}, env={"TAOTIAN_SELLER_ID": "S0012"})
check("默认无绑定：会话上下文 > 环境变量绑定", i["seller_id"] == "S0021" and i["source"] == "context", str(i["checked"]))

i = resolve_seller_id("我的商家id是S0002，我店近30天成交额怎么样",
                      context={"seller_id": "S0021"}, env={})
check("显式声明优先于会话旧身份，支持换店", i["seller_id"] == "S0002"
      and i["source"] == "user_query" and i["explicit_declaration"], str(i["checked"]))

i = resolve_seller_id("我的商家ID是0003，帮我看看成交额", env={})
check("声明词后裸 4 位数字自动补 S 前缀", i["seller_id"] == "S0003"
      and i["source"] == "user_query", str(i["checked"]))

i = resolve_seller_id("我的商家id是S0002，我店成交怎么样", host_seller_id="S0001", env={})
check("平台注入身份与 query 声明冲突时拦截", i["status"] == "ok" and i["conflict"]
      and i["seller_id"] == "S0001", str(i["conflict"]))

i = resolve_seller_id("我的店近30天成交额怎么样", host_seller_id=None,
                      context={"seller_id": "S0021"}, env={})
check("优先级：会话上下文 > query", i["seller_id"] == "S0021" and i["source"] == "context", str(i["checked"]))

i = resolve_seller_id("帮我查一下 S0007 的近30天成交", env={})
check("query 显式单个 ID 可用", i["seller_id"] == "S0007" and i["source"] == "user_query", str(i["checked"]))

i = resolve_seller_id("S0001-SKU04 这款报活动会亏吗", env={})
check("SKU 编号前缀不被误判为商家 ID", i["seller_id"] is None and i["status"] == "missing", str(i["checked"]))

i = resolve_seller_id("对比 S0001 和 S0002 的数据", env={})
check("多商家编号判歧义、不任选其一", i["status"] == "ambiguous" and i["seller_id"] is None, str(i["checked"]))

i = resolve_seller_id("我的店近30天成交", host_seller_id="S999", env={})
check("非法身份格式拒绝", i["status"] == "invalid" and i["seller_id"] is None, str(i["checked"]))

# --- 2. 端到端：无身份时不猜、不拿示例 ID 兜底 ---
r = run("我这个店近30天的成交额和退款情况怎么样")
import re
check("无身份时店铺级提问进入追问，不拿示例 ID 兜底且不取数",
      r.get("need_clarification") and r["developer"]["identity"]["status"] == "missing"
      and "商家 ID" in r["reply"] and not re.search(r"S\d{4}", r["reply"])
      and r["developer"]["citations"]["sql"] == [], r["developer"]["identity"]["source"])

r = run("我的商家id是S0002，我店近30天成交额和退款情况怎么样")
check("query 显式声明商家 ID 时自动采用该 ID 取数",
      not r.get("need_clarification") and r["developer"]["identity"]["seller_id"] == "S0002"
      and "22069.54" in r["reply"], r["reply"][:80].replace("\n", " "))

r = run("今年双十二活动的规则是什么？一共有哪些活动？")
check("纯规则问题无需卖家身份，直接作答",
      not r.get("need_clarification") and r["developer"]["identity"]["status"] == "missing"
      and "双12" in r["reply"], r["developer"]["identity"]["source"])

r = run("我的店近30天成交", seller_id="S0001", env_extra={"TAOTIAN_SELLER_ID": "S0021"})
check("会话注入身份覆盖环境变量绑定",
      r["developer"]["identity"]["source"] == "platform_injected"
      and r["developer"]["slots"]["seller_id"] == "S0001",
      str(r["developer"]["identity"]["checked"]))

# --- 3. 会话无状态上下文往返 ---
r1 = run("我这款 S0001-SKU02 报活动立减会亏吗", seller_id="S0001")
ctx1 = r1["developer"]["context_next"]
check("第 1 轮输出 context_next 锚点", bool(ctx1) and ctx1.get("last_sku_ids") == ["S0001-SKU02"]
      and ctx1.get("seller_id") == "S0001", str(ctx1.get("last_sku_ids")))

r2 = run("那它的毛利和保本单量呢", seller_id="S0001", context=ctx1)
check("第 2 轮消费会话上下文并消解指代",
      r2["developer"]["conversation"]["is_followup"]
      and any("沿用上一轮商品编号" in x for x in r2["developer"]["conversation"]["context_used"]),
      str(r2["developer"]["conversation"]["context_used"]))

r3 = run("需要，发给我", seller_id="S0001", context=r2["developer"]["context_next"])
check("确认后追加指引与风险提示", r3["developer"]["guidance_shown"], r3["reply"][:60])

r4 = run("今年双十二一共有哪些活动？", seller_id="S0001", context=r1["developer"]["context_next"])
check("新话题不串上一轮商品上下文", not r4["developer"]["conversation"]["is_followup"],
      str(r4["developer"]["conversation"]["context_used"]))

r5 = run("那这个价会不会亏", context=ctx1)
check("仅靠上下文即可解析店铺身份",
      r5["developer"]["identity"]["source"] == "context"
      and r5["developer"]["slots"]["seller_id"] == "S0001",
      str(r5["developer"]["identity"]["checked"]))

print(f"\n会话上下文与身份契约测试：{PASSED}/{PASSED} 通过")
