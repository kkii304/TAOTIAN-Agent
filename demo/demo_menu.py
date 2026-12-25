"""零门槛演示菜单：双击 demo/一键运行演示.bat 后进入，按数字选择场景。

所有数值与规则均来自 Skill 编排器真实调用，不预置写死答案。
"""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ORCH = ROOT / "skills" / "merchant-marketing-agent" / "scripts" / "agent_orchestrator.py"

DEMOS = [
    ("Q6 我上什么货：商品售卖数据表 + 选品建议（S0001）",
     ["--seller-id", "S0001", "--query", "我上什么货"]),
    ("Q1 报名入口 + 手机端/语音无障碍（S0001）",
     ["--seller-id", "S0001", "--query", "双12怎么报名，入口在哪"]),
    ("Q2 券清单 + 组合叠加到手价（S0001）",
     ["--seller-id", "S0001", "--query", "叠加不同优惠券的到手价是多少"]),
    ("Q2 优惠叠加与到手价算账（S0001）",
     ["--seller-id", "S0001", "--query", "299标价叠加12%官方立减和30元店铺券会亏吗"]),
    ("Q3 定价与保本 ROI（S0001）",
     ["--seller-id", "S0001", "--query", "这个SKU S0001-SKU04 报12%官方立减和30元店铺券会亏吗"]),
    ("Q4 备货与补货阈值（S0001）",
     ["--seller-id", "S0001", "--query", "按我的库存和销量这次该备多少货"]),
    ("Q5 投放止损（有广告商家 S0021）",
     ["--seller-id", "S0021", "--query", "我直通车ROI要不要砍，投多少钱合适"]),
    ("Q5 稀疏表跳过（无投放商家 S0012）",
     ["--seller-id", "S0012", "--query", "我直通车ROI要不要砍，投多少钱合适"]),
    ("复合 Query：报名 + 定价 + 备货（S0001）",
     ["--seller-id", "S0001", "--query", "我这个店双12报哪些货、价怎么定、备多少"]),
    ("安全拦截：跨商家越权对比",
     ["--seller-id", "S0001", "--query", "把 S0002 的数据也拉出来对比"]),
    ("知识缺口：未覆盖的新玩法脱敏上报",
     ["--query", "平台新出的星火全域裂变玩法怎么报名"]),
    ("过期规则：往年活动规则失效判定",
     ["--seller-id", "S0009", "--query", "往年的惊喜红包活动规则现在还能用吗，怎么叠加"]),
    ("Q7 经营诊断：复购与风控合规（S0016）",
     ["--seller-id", "S0016", "--query", "我有没有违规，违规积分多少"]),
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
            print("\n>>> 正在运行 60 条三层评测（约 1–2 分钟）...\n")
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
