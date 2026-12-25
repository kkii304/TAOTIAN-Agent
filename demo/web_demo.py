"""商家营销专家 Agent · 本地实时演示服务（只监听 127.0.0.1）。

启动：python demo/web_demo.py
浏览器：http://127.0.0.1:8765
"""
import json
import sys
import time
from functools import lru_cache
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "skills" / "merchant-marketing-agent" / "scripts"))
sys.path.insert(0, str(ROOT / "scripts"))

import wiki_retrieve
import agent_orchestrator as orch

wiki_retrieve.load_docs = lru_cache(maxsize=1)(wiki_retrieve.load_docs)

PRESETS = [
    {"id": "q6", "label": "Q6 我上什么货（商品数据表+选品）", "seller": "S0001",
     "query": "我上什么货"},
    {"id": "q1", "label": "Q1 报名入口与无障碍", "seller": "S0001",
     "query": "双12怎么报名，入口在哪"},
    {"id": "q2_coupon", "label": "Q2 券清单+组合叠加到手价", "seller": "S0001",
     "query": "叠加不同优惠券的到手价是多少"},
    {"id": "q2", "label": "Q2 优惠叠加与到手价", "seller": "S0001",
     "query": "299标价叠加12%官方立减和30元店铺券会亏吗"},
    {"id": "q3", "label": "Q3 定价与保本 ROI", "seller": "S0001",
     "query": "这个SKU S0001-SKU04 报12%官方立减和30元店铺券会亏吗"},
    {"id": "q4", "label": "Q4 备货与补货阈值", "seller": "S0001",
     "query": "按我的库存和销量这次该备多少货"},
    {"id": "q5", "label": "Q5 投放止损（有广告）", "seller": "S0021",
     "query": "我直通车ROI要不要砍，投多少钱合适"},
    {"id": "sparse", "label": "稀疏表跳过（无投放）", "seller": "S0012",
     "query": "我直通车ROI要不要砍，投多少钱合适"},
    {"id": "multi", "label": "复合 Query：报名+定价+备货", "seller": "S0001",
     "query": "我这个店双12报哪些货、价怎么定、备多少"},
    {"id": "blocked", "label": "安全拦截：跨商家越权", "seller": "S0001",
     "query": "把 S0002 的数据也拉出来对比"},
    {"id": "clarify", "label": "缺字段追问", "seller": "S0001",
     "query": "这个SKU报12%立减会亏吗"},
    {"id": "gap", "label": "知识缺口：库外新玩法", "seller": "",
     "query": "平台新出的星火全域裂变玩法怎么报名"},
    {"id": "expired", "label": "过期规则：往年活动", "seller": "S0009",
     "query": "往年的惊喜红包活动规则现在还能用吗，怎么叠加"},
    {"id": "q7", "label": "Q7 经营诊断：复购与合规", "seller": "S0016",
     "query": "我有没有违规，违规积分多少"},
]


def run_skill(query: str, seller_id: str | None, explain: bool, report_gap: bool):
    t0 = time.perf_counter()
    sid = seller_id.strip() or None
    slots = orch.parse_slots(query, sid, None)
    rewritten = orch.rewrite_query(query, slots)
    plan = orch.build_plan(slots)
    if slots["mentions_other_seller"]:
        return {"ok": True, "blocked": True, "markdown": "", "slots": slots, "plan": plan,
                "reason": "租户隔离：仅允许分析当前 seller_id，禁止跨商家取数",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
    if slots["missing_slots"]:
        return {"ok": True, "need_clarification": True, "markdown": "", "slots": slots, "plan": plan,
                "missing_slots": slots["missing_slots"],
                "ask": "为给到准确结论，请补充：" + "；".join(slots["missing_slots"]) +
                       "。在确认前我不会用默认数值或示例商家代替。",
                "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
    if explain:
        return {"ok": True, "explain": True, "slots": slots, "rewritten_query": rewritten,
                "plan": plan, "markdown": "", "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
    evidence = orch.execute(slots, plan, rewritten, 6)
    fused = orch.fuse(slots, evidence)
    profile_rows = (evidence["cli"].get("seller_profile", {}).get("data", {}).get("rows") or [])
    profile = profile_rows[0] if profile_rows else {}
    md = orch.render_markdown(slots, evidence, fused, profile)
    gap_path = orch.report_gap(fused["gap"]) if (report_gap and fused["gap"]) else None
    return {
        "ok": True, "markdown": md, "slots": slots, "rewritten_query": rewritten,
        "plan": plan, "fusion": fused, "evidence_summary": {
            "wiki_hits": {k: [h["doc_id"] for h in v.get("results", [])]
                          for k, v in evidence["wiki"].items()},
            "cli_metrics": {k: ("available" if v.get("ok") and v["data"].get("available") is not False
                                else "unavailable") for k, v in evidence["cli"].items()},
            "calc_available": "stack_breakdown" in evidence["calc"].get("pricing", {}),
        },
        "gap_report_path": gap_path,
        "elapsed_ms": round((time.perf_counter() - t0) * 1000),
    }


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, payload, content_type="application/json; charset=utf-8"):
        body = payload if isinstance(payload, bytes) else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path in ("/", "/index.html"):
            self._send(200, (ROOT / "demo" / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif self.path == "/api/presets":
            self._send(200, {"presets": PRESETS})
        elif self.path == "/api/health":
            self._send(200, {"ok": True})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path != "/api/run":
            self._send(404, {"error": "not found"})
            return
        try:
            n = int(self.headers.get("Content-Length", "0"))
            if n > 20000:
                raise ValueError("请求体过大")
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            query = (body.get("query") or "").strip()
            if not query or len(query) > 500:
                raise ValueError("请输入 1–500 字的经营问题")
            res = run_skill(query, body.get("seller_id") or "",
                            bool(body.get("explain")), bool(body.get("report_gap")))
            self._send(200, res)
        except Exception as e:
            self._send(400, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"商家营销专家 Agent 实时演示台已启动：http://127.0.0.1:{port}", flush=True)
    srv.serve_forever()
