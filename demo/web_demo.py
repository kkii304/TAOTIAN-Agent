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
    {"id": "rules", "tag": "活动规则总览", "label": "给我介绍一下2026年双十二活动的规则，一共有哪些活动？", "seller": "S0083",
     "query": "给我介绍一下2026年双十二活动的规则，一共有哪些活动？"},
    {"id": "q6", "tag": "选品上货", "label": "老板，我这次双12该主推哪几款货？", "seller": "S0001",
     "query": "老板，我这次双12该主推哪几款货？"},
    {"id": "q1", "tag": "活动报名", "label": "双12活动怎么报名？我手机上千牛能直接报吗？", "seller": "S0001",
     "query": "双12活动怎么报名？我手机上千牛能直接报吗？"},
    {"id": "q2_coupon", "tag": "优惠叠加", "label": "我店里的券能一起用吗？凑一起到手多少钱？", "seller": "S0001",
     "query": "我店里的券能一起用吗？凑一起到手多少钱？"},
    {"id": "q2", "tag": "优惠算账", "label": "299的商品叠12%官方立减和30元店铺券，会不会亏？", "seller": "S0001",
     "query": "299标价叠加12%官方立减和30元店铺券会亏吗"},
    {"id": "q3", "tag": "定价利润", "label": "SKU04报12%立减再加30元店铺券，我还能赚多少？", "seller": "S0001",
     "query": "这个SKU S0001-SKU04 报12%官方立减和30元店铺券会亏吗"},
    {"id": "q4", "tag": "备货补货", "label": "按我现在的库存和销量，这次得备多少货才不会断货？", "seller": "S0001",
     "query": "按我的库存和销量这次该备多少货"},
    {"id": "q5", "tag": "投放复盘", "label": "直通车投产最近掉了，要不要先把预算砍了？", "seller": "S0021",
     "query": "我直通车ROI要不要砍，投多少钱合适"},
    {"id": "sparse", "tag": "无投放商家", "label": "我这次要不要加直通车预算？", "seller": "S0012",
     "query": "我直通车ROI要不要砍，投多少钱合适"},
    {"id": "multi", "tag": "复合提问", "label": "双12我报哪几款、价怎么定、货备多少合适？", "seller": "S0001",
     "query": "我这个店双12报哪些货、价怎么定、备多少"},
    {"id": "q7", "tag": "风控合规", "label": "我有没有违规扣分，会不会影响这次报名？", "seller": "S0016",
     "query": "我有没有违规，违规积分多少"},
    {"id": "blocked", "tag": "越权拦截", "label": "顺便把隔壁S0002家的数据也拉出来对比下", "seller": "S0001",
     "query": "把 S0002 的数据也拉出来对比"},
    {"id": "clarify", "tag": "追问确认", "label": "这个产品报12%立减会亏吗？", "seller": "S0001",
     "query": "这个SKU报12%立减会亏吗"},
    {"id": "expired", "tag": "过期规则", "label": "去年那个惊喜红包活动现在还能叠加吗？", "seller": "S0009",
     "query": "往年的惊喜红包活动规则现在还能用吗，怎么叠加"},
    {"id": "gap", "tag": "知识缺口", "label": "平台新出的星火全域裂变玩法怎么报名？", "seller": "",
     "query": "平台新出的星火全域裂变玩法怎么报名"},
]


def run_skill(query: str, seller_id: str | None, explain: bool, report_gap: bool,
              guidance: bool = False):
    t0 = time.perf_counter()
    sid = seller_id.strip() or None
    slots = orch.parse_slots(query, sid, None)
    rewritten = orch.rewrite_query(query, slots)
    plan = orch.build_plan(slots)
    if slots["mentions_other_seller"] or slots["missing_slots"]:
        return {"ok": True, "blocked": slots["mentions_other_seller"],
                "need_clarification": bool(slots["missing_slots"]),
                "reply": orch.conversational_guard(slots),
                "developer": {"slots": slots, "plan": plan,
                              "citations": {"wiki": [], "sql": [], "calc": []}},
                "reason": orch.conversational_guard(slots),
                "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
    if explain:
        return {"ok": True, "explain": True, "slots": slots, "rewritten_query": rewritten,
                "plan": plan, "reply": "", "elapsed_ms": round((time.perf_counter() - t0) * 1000)}
    evidence = orch.execute(slots, plan, rewritten, 6)
    fused = orch.fuse(slots, evidence)
    profile_rows = (evidence["cli"].get("seller_profile", {}).get("data", {}).get("rows") or [])
    profile = profile_rows[0] if profile_rows else {}
    reply = orch.merchant_response(slots, evidence, fused, profile, guidance=guidance)
    gap_path = orch.report_gap(fused["gap"]) if (report_gap and fused["gap"]) else None
    return {
        "ok": True, "reply": reply["markdown"],
        "developer": {
            "slots": slots, "rewritten_query": rewritten, "plan": plan,
            "citations": reply["citations"], "glossary": reply["glossary"],
            "follow_up_offers": reply["follow_up_offers"],
            "guidance_shown": reply["guidance_shown"],
            "fusion": fused, "gap_report_path": gap_path,
            "evidence_summary": {
                "wiki_hits": {k: [h["doc_id"] for h in v.get("results", [])]
                              for k, v in evidence["wiki"].items()},
                "cli_metrics": {k: ("available" if v.get("ok") and v["data"].get("available") is not False
                                    else "unavailable") for k, v in evidence["cli"].items()},
                "calc_available": "stack_breakdown" in evidence["calc"].get("pricing", {}),
            },
        },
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
                            bool(body.get("explain")), bool(body.get("report_gap")),
                            bool(body.get("guidance")))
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
