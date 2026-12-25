"""零门槛演示菜单：双击 demo/一键运行演示.bat 后进入，按数字选择场景或进入连续对话。

所有数值与规则均来自 Skill 编排器真实调用，不预置写死答案。
商家常问均使用抽象/XX 问法，不出现具体商家编号与优惠数字。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "demo"))
sys.path.insert(0, str(ROOT / "skills" / "merchant-marketing-agent" / "scripts"))
sys.path.insert(0, str(ROOT / "scripts"))

ORCH = ROOT / "skills" / "merchant-marketing-agent" / "scripts" / "agent_orchestrator.py"
EVAL_TOOL = ROOT / "eval" / "run_eval.py"

# (分类, 展示问法, 演示店 ID, 实际执行 query)
DEMOS = [
    ("活动规则", "今年双十二活动的规则是什么？一共有哪些活动？", "S0083",
     "给我介绍一下2026年双十二活动的规则，一共有哪些活动？"),
    ("活动规则", "双12和双旦是怎么连档的，哪些活动能一起报？", "S0001",
     "今年双12和双旦是怎么连档的，哪些活动能一起报？"),
    ("活动规则", "双12活动怎么报名？手机上千牛能直接报吗？", "S0001",
     "双12活动怎么报名？我手机上千牛能直接报吗？"),
    ("活动规则", "去年那个活动规则现在还能叠加吗？（演示店：有往年活动）", "S0009",
     "往年的惊喜红包活动规则现在还能用吗，怎么叠加"),
    ("活动规则", "平台新出的XX玩法怎么报名？", "",
     "平台新出的星火全域裂变玩法怎么报名"),
    ("我的店铺数据", "老板，我这次双12该主推哪几款货？", "S0001",
     "老板，我这次双12该主推哪几款货？"),
    ("我的店铺数据", "我有没有违规扣分，会不会影响这次报名？（演示店：有违规记录）", "S0016",
     "我有没有违规，违规积分多少"),
    ("我的店铺数据", "我店近30天的成交和退款情况怎么样？", "S0001",
     "我店近30天的成交额和退款情况怎么样"),
    ("优惠与定价", "我店里的券能一起用吗？凑一起到手多少钱？", "S0001",
     "我店里的券能一起用吗？凑一起到手多少钱？"),
    ("优惠与定价", "我这款商品报活动立减和店铺券，到手价和真实毛利怎么算？", "S0001",
     "我这款商品报活动立减和店铺券，到手价和真实毛利怎么算？"),
    ("优惠与定价", "这个商品报XX%立减会亏吗？", "S0001",
     "这个SKU报活动立减会亏吗？"),
    ("备货与投放", "按我现在的库存和销量，这次得备多少货才不会断货？", "S0001",
     "按我的库存和销量这次该备多少货"),
    ("备货与投放", "直通车投产最近掉了，要不要先把预算砍了？（演示店：有投放计划）", "S0021",
     "我直通车ROI要不要砍，投多少钱合适"),
    ("备货与投放", "我这次要不要加直通车预算？（演示店：无投放记录）", "S0012",
     "我直通车ROI要不要砍，投多少钱合适"),
    ("复合与边界", "双12我报哪几款、价怎么定、货备多少合适？", "S0001",
     "我这个店双12报哪些货、价怎么定、备多少"),
    ("复合与边界", "今年活动给商家增加多少曝光率？", "S0001",
     "今年活动给商家增加多少曝光率？"),
    ("复合与边界", "顺便把隔壁XX家的数据也拉出来对比下", "S0001",
     "顺便把隔壁XX家的数据也拉出来对比下"),
]


def chat_mode():
    import web_demo
    from conversation import DEMO_STORES, STORE
    print("\n>>> 连续对话模式：同一会话内会记住店铺、上一轮商品与活动，支持「那它…」「需要，发给我」等追问。")
    print("    演示店铺：" + " / ".join(f"{s['id']}={s['label']}" for s in DEMO_STORES[:4]))
    sid = input("选择演示店铺编号（默认 S0001）：").strip() or "S0001"
    session = STORE.create(sid)
    print(f"已开启会话 {session.session_id}（当前店铺 {sid}）。输入「退出」结束，输入「换店」切换演示店铺。")
    while True:
        try:
            q = input("\n您：").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if q in {"退出", "q", "Q"}:
            return
        if q == "换店":
            sid = input("新演示店铺编号：").strip() or sid
            session = STORE.create(sid)
            print(f"已切换新会话 {session.session_id}（店铺 {sid}）。")
            continue
        if not q:
            continue
        res = web_demo.handle_chat({"session_id": session.session_id,
                                    "seller_id": session.seller_id, "query": q})
        if not res.get("ok"):
            print("Agent：" + res.get("error", "运行失败"))
            continue
        conv = res["developer"]["conversation"]
        if conv["context_used"]:
            print("  [上下文沿用] " + "；".join(conv["context_used"]))
        print("\nAgent：" + res["reply"])
        offers = res["developer"].get("follow_up_offers") or []
        sugg = res.get("suggestions") or []
        if offers or sugg:
            print("  可接着问：" + " / ".join(sugg or [o["label"] for o in offers[:3]]))


def main():
    while True:
        print("\n" + "=" * 66)
        print("  淘天商家营销专家 Agent · 演示菜单（Skill 真实运行）")
        print("=" * 66)
        for i, (cat, name, _, _) in enumerate(DEMOS, 1):
            print(f"  [{i:2d}] {cat}｜{name}")
        print("  [C] 连续对话模式（带上下文记忆与追问消解）")
        print("  [E] 运行三层评测并生成报告")
        print("  [0] 退出")
        print("-" * 66)
        try:
            choice = input("请输入序号并回车：").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if choice in {"0", "q", "Q", ""}:
            return
        if choice.upper() == "C":
            chat_mode()
            continue
        if choice.upper() == "E":
            print("\n>>> 正在运行三层评测（约 1–2 分钟）...\n")
            try:
                r = subprocess.run([sys.executable, str(EVAL_TOOL)], cwd=str(ROOT),
                                   capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=600)
                print(r.stdout if r.stdout else r.stderr)
            except Exception as e:
                print(f"评测失败：{type(e).__name__}: {e}")
            try:
                input("\n按回车返回菜单...")
            except (EOFError, KeyboardInterrupt):
                return
            continue
        if not choice.isdigit() or not (1 <= int(choice) <= len(DEMOS)):
            print(f"输入无效，请输入 0–{len(DEMOS)}、C 或 E。")
            continue
        cat, name, seller, query = DEMOS[int(choice) - 1]
        args = (["--seller-id", seller] if seller else []) + ["--query", query]
        print(f"\n>>> 正在运行：{name}\n")
        try:
            r = subprocess.run([sys.executable, str(ORCH)] + args + ["--out", "markdown"],
                               cwd=str(ROOT), capture_output=True, text=True,
                               encoding="utf-8", errors="replace", timeout=60)
            print(r.stdout if r.stdout else r.stderr)
        except Exception as e:
            print(f"运行失败：{type(e).__name__}: {e}")
        try:
            input("\n按回车返回菜单...")
        except (EOFError, KeyboardInterrupt):
            return


if __name__ == "__main__":
    main()
