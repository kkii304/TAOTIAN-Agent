"""多轮对话与分类预设回归测试（不改动生产数据）。

运行：python eval/test_conversation.py
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "demo"))
sys.path.insert(0, str(ROOT / "skills" / "merchant-marketing-agent" / "scripts"))
sys.path.insert(0, str(ROOT / "scripts"))

import web_demo
from conversation import STORE

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    print(f"[{'PASS' if cond else 'FAIL'}] {name}" + (f" — {detail}" if detail else ""))


def main():
    s = STORE.create("S0001")
    def ask(q):
        return web_demo.handle_chat({"session_id": s.session_id, "seller_id": "S0001", "query": q})

    # 1. 多轮指代记忆：选品 → 那它报活动会不会亏
    r1 = ask("老板，我这次双12该主推哪几款货？")
    r2 = ask("那它报活动会不会亏？")
    c2 = r2["developer"]["conversation"]
    check("多轮指代记忆（沿用上一轮商品与活动）",
          c2["is_followup"] and any("沿用上一轮商品编号" in x for x in c2["context_used"])
          and "S0001-SKU02" in c2["resolved_query"],
          "; ".join(c2["context_used"]))

    # 2. 确认追加指引（不重复跑新意图）
    r3 = ask("需要，发给我")
    check("确认后追加指引与风险提示",
          r3["developer"].get("guidance_shown") is True and "**活动参加指引**" in r3["reply"]
          and "**风险提示**" in r3["reply"])

    # 3. 明确新话题不串上下文
    r4 = ask("今年双十二活动的规则是什么？一共有哪些活动？")
    c4 = r4["developer"]["conversation"]
    check("新话题不串上一轮上下文",
          not c4["is_followup"] and not c4["context_used"] and "双12狂欢节" in r4["reply"])

    # 4. 无资料/不可预测话术
    r5 = ask("今年活动给商家增加多少曝光率？")
    check("无资料话术 + 您是不是想问 + 相关建议",
          r5["reply"].startswith("您好！这个问题我暂时没有搜索到")
          and "您是不是想问：" in r5["reply"]
          and len(r5.get("suggestions", [])) >= 3
          and "意图不明确" not in r5["reply"])

    # 5. 建议问法均可正常路由
    all_sugg = r5.get("suggestions", []) + web_demo.orch.NO_DATA_SUGGESTIONS["no_intent"]
    bad = []
    for q in all_sugg:
        sl = web_demo.orch.parse_slots(q, "S0001", None)
        if sl["missing_slots"] or sl["no_data_kind"]:
            bad.append(q)
    check("所有「您是不是想问」建议均可正常作答", not bad, str(bad))

    # 6. 商家常问抽象化 + 分类完整
    concrete = re.compile(r"S\d{4}|299|12%|30元|SKU04")
    bad_labels = [p["label"] for p in web_demo.PRESETS
                  if concrete.search(p["label"]) or concrete.search(p["query"])]
    cats = {c["id"] for c in web_demo.CATEGORIES}
    used_cats = {p["category"] for p in web_demo.PRESETS}
    check("商家常问（展示与实际提问）无具体商家编号/数字，且分类齐全",
          not bad_labels and used_cats == cats and len(web_demo.PRESETS) >= 20,
          f"分类 {len(cats)} 个，预设 {len(web_demo.PRESETS)} 条，违规 {bad_labels}")

    # 7. 会话绑定店铺下跨商家仍被拦截
    blocked_preset = next(p for p in web_demo.PRESETS if p["id"] == "blocked")
    r6 = ask(blocked_preset["query"])
    check("多轮会话内租户隔离仍生效", r6.get("blocked") is True)

    # 8. 新会话清空历史
    s2 = STORE.reset(s.session_id, "S0001")
    check("新会话清空历史记忆", len(s2.turns) == 0 and s2.last_query == "")

    passed = sum(1 for _, ok, _ in RESULTS if ok)
    print(f"\n多轮对话测试：{passed}/{len(RESULTS)} 通过")
    return 0 if passed == len(RESULTS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
