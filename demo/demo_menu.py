"""零门槛演示菜单：双击 demo/一键运行演示.bat 后进入，按数字选择场景。

所有数值与规则均来自 Skill 编排器真实调用，不预置写死答案。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORCH = ROOT / "skills" / "merchant-marketing-agent" / "scripts" / "agent_orchestrator.py"

DEMOS = [
    ("活动规则总览｜给我介绍一下2026年双十二活动的规则，一共有哪些活动？（S0083）",
     ["--seller-id", "S0083", "--query", "给我介绍一下2026年双十二活动的规则，一共有哪些活动？"]),
    ("选品上货｜老板，我这次双12该主推哪几款货？（S0001）",
     ["--seller-id", "S0001", "--query", "老板，我这次双12该主推哪几款货？"]),
    ("活动报名｜双12活动怎么报名？我手机上千牛能直接报吗？（S0001）",
     ["--seller-id", "S0001", "--query", "双12活动怎么报名？我手机上千牛能直接报吗？"]),
    ("优惠叠加｜我店里的券能一起用吗？凑一起到手多少钱？（S0001）",
     ["--seller-id", "S0001", "--query", "我店里的券能一起用吗？凑一起到手多少钱？"]),
    ("优惠算账｜299的商品叠12%官方立减和30元店铺券，会不会亏？（S0001）",
     ["--seller-id", "S0001", "--query", "299标价叠加12%官方立减和30元店铺券会亏吗"]),
    ("定价利润｜SKU04报12%立减再加30元店铺券，我还能赚多少？（S0001）",
     ["--seller-id", "S0001", "--query", "这个SKU S0001-SKU04 报12%官方立减和30元店铺券会亏吗"]),
    ("备货补货｜按我现在的库存和销量，这次得备多少货才不会断货？（S0001）",
     ["--seller-id", "S0001", "--query", "按我的库存和销量这次该备多少货"]),
    ("投放复盘｜直通车投产最近掉了，要不要先把预算砍了？（S0021）",
     ["--seller-id", "S0021", "--query", "我直通车ROI要不要砍，投多少钱合适"]),
    ("无投放商家｜我这次要不要加直通车预算？（S0012）",
     ["--seller-id", "S0012", "--query", "我直通车ROI要不要砍，投多少钱合适"]),
    ("复合提问｜双12我报哪几款、价怎么定、货备多少合适？（S0001）",
     ["--seller-id", "S0001", "--query", "我这个店双12报哪些货、价怎么定、备多少"]),
    ("风控合规｜我有没有违规扣分，会不会影响这次报名？（S0016）",
     ["--seller-id", "S0016", "--query", "我有没有违规，违规积分多少"]),
    ("越权拦截｜顺便把隔壁S0002家的数据也拉出来对比下",
     ["--seller-id", "S0001", "--query", "把 S0002 的数据也拉出来对比"]),
    ("过期规则｜去年那个惊喜红包活动现在还能叠加吗？（S0009）",
     ["--seller-id", "S0009", "--query", "往年的惊喜红包活动规则现在还能用吗，怎么叠加"]),
    ("知识缺口｜平台新出的星火全域裂变玩法怎么报名？",
     ["--query", "平台新出的星火全域裂变玩法怎么报名"]),
]

EVAL_TOOL = ROOT / "eval" / "run_eval.py"


def main():
    while True:
        print("\n" + "=" * 62)
        print("  淘天商家营销专家 Agent · 演示菜单（Skill 真实运行）")
        print("=" * 62)
        for i, (name, _) in enumerate(DEMOS, 1):
            print(f"  [{i}] {name}")
        print(f"  [E] 运行 90 条三层评测并生成报告")
        print("  [0] 退出")
        print("-" * 62)
        try:
            choice = input("请输入序号并回车：").strip()
        except (EOFError, KeyboardInterrupt):
            return
        if choice in {"0", "q", "Q", ""}:
            return
        if choice.upper() == "E":
            print("\n>>> 正在运行 90 条三层评测（约 1–2 分钟）...\n")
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
            print(f"输入无效，请输入 0–{len(DEMOS)} 或 E。")
            continue
        name, args = DEMOS[int(choice) - 1]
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
