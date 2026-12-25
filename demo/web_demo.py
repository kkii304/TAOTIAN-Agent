"""商家营销专家 Agent · 本地实时演示服务（多轮对话，只监听 127.0.0.1）。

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
sys.path.insert(0, str(ROOT / "demo"))

import wiki_retrieve
import agent_orchestrator as orch
from conversation import DEMO_STORES, STORE, record_turn, resolve_followup, update_context

wiki_retrieve.load_docs = lru_cache(maxsize=1)(wiki_retrieve.load_docs)

CATEGORIES = [
    {"id": "rules", "name": "活动规则", "desc": "平台口径与报名玩法，不看店铺数据"},
    {"id": "mine", "name": "我的店铺数据", "desc": "结合本店经营数据的诊断与建议"},
    {"id": "price", "name": "优惠与定价", "desc": "券叠加、到手价与真实毛利"},
    {"id": "ops", "name": "备货与投放", "desc": "库存补货、直通车与内容复盘"},
    {"id": "edge", "name": "复合与边界", "desc": "复合提问、拦截与无资料示例"},
]

# 商家常问：全部使用抽象/XX 问法，不出现具体商家编号、价格或优惠数字
PRESETS = [
    # 活动规则
    {"id": "rules_overview", "category": "rules",
     "label": "今年双十二活动的规则是什么？一共有哪些活动？",
     "query": "给我介绍一下2026年双十二活动的规则，一共有哪些活动？"},
    {"id": "rules_link", "category": "rules",
     "label": "双12和双旦是怎么连档的，哪些活动能一起报？",
     "query": "今年双12和双旦是怎么连档的，哪些活动能一起报？"},
    {"id": "rules_time", "category": "rules",
     "label": "今年双12什么时候开始报名、什么时候开卖？",
     "query": "今年双12什么时候开始报名、什么时候开卖？"},
    {"id": "q1", "category": "rules",
     "label": "双12活动怎么报名？手机上千牛能直接报吗？",
     "query": "双12活动怎么报名？我手机上千牛能直接报吗？"},
    {"id": "expired", "category": "rules", "store_id": "S0009",
     "store_hint": "演示店：有往年活动",
     "label": "去年那个活动规则现在还能叠加吗？",
     "query": "往年的惊喜红包活动规则现在还能用吗，怎么叠加"},
    {"id": "gap", "category": "rules",
     "label": "平台新出的XX玩法怎么报名？",
     "query": "平台新出的星火全域裂变玩法怎么报名"},
    # 我的店铺数据
    {"id": "q6", "category": "mine",
     "label": "老板，我这次双12该主推哪几款货？",
     "query": "老板，我这次双12该主推哪几款货？"},
    {"id": "q7_risk", "category": "mine", "store_id": "S0016",
     "store_hint": "演示店：有违规记录",
     "label": "我有没有违规扣分，会不会影响这次报名？",
     "query": "我有没有违规，违规积分多少"},
    {"id": "q7_gmv", "category": "mine",
     "label": "我店近30天的成交和退款情况怎么样？",
     "query": "我店近30天的成交额和退款情况怎么样"},
    {"id": "q7_customer", "category": "mine",
     "label": "我店的老客复购和回款情况怎么样？",
     "query": "我店的老客复购和现金流回款情况怎么样"},
    # 优惠与定价
    {"id": "q2_coupon", "category": "price",
     "label": "我店里的券能一起用吗？凑一起到手多少钱？",
     "query": "我店里的券能一起用吗？凑一起到手多少钱？"},
    {"id": "q2_q3", "category": "price",
     "label": "我这款商品报活动立减和店铺券，到手价和真实毛利怎么算？",
     "query": "我这款商品报活动立减和店铺券，到手价和真实毛利怎么算？"},
    {"id": "q2_term", "category": "price",
     "label": "活动价和普惠券后价有什么区别？",
     "query": "活动价和普惠券后价有什么区别"},
    {"id": "q3_breakeven", "category": "price",
     "label": "我这店的保本投产比和投放底线是多少？",
     "query": "保本ROI怎么算，我这店投放底线是多少"},
    {"id": "clarify", "category": "price",
     "label": "这个商品报XX%立减会亏吗？",
     "query": "这个SKU报活动立减会亏吗？"},
    # 备货与投放
    {"id": "q4", "category": "ops",
     "label": "按我现在的库存和销量，这次得备多少货才不会断货？",
     "query": "按我的库存和销量这次该备多少货"},
    {"id": "q4_risk", "category": "ops",
     "label": "我店里有没有断货风险，哪些款要先补？",
     "query": "我店里有没有断货风险，哪些款要优先补货？"},
    {"id": "q5", "category": "ops", "store_id": "S0021",
     "store_hint": "演示店：有投放计划",
     "label": "直通车投产最近掉了，要不要先把预算砍了？",
     "query": "我直通车ROI要不要砍，投多少钱合适"},
    {"id": "sparse", "category": "ops", "store_id": "S0012",
     "store_hint": "演示店：无投放记录",
     "label": "我这次要不要加直通车预算？",
     "query": "我直通车ROI要不要砍，投多少钱合适"},
    # 复合与边界
    {"id": "multi", "category": "edge",
     "label": "双12我报哪几款、价怎么定、货备多少合适？",
     "query": "我这个店双12报哪些货、价怎么定、备多少"},
    {"id": "no_data", "category": "edge",
     "label": "今年活动给商家增加多少曝光率？",
     "query": "今年活动给商家增加多少曝光率？"},
    {"id": "blocked", "category": "edge",
     "label": "顺便把隔壁XX家的数据也拉出来对比下",
     "query": "顺便把隔壁XX家的数据也拉出来对比下"},
]


def run_skill(query: str, seller_id: str | None, explain: bool, report_gap: bool,
              guidance: bool = False):
    t0 = time.perf_counter()
    sid = seller_id.strip() or None
    slots = orch.parse_slots(query, sid, None)
    rewritten = orch.rewrite_query(query, slots)
    plan = orch.build_plan(slots)
    if slots["mentions_other_seller"] or slots["missing_slots"]:
        detail = orch.conversational_guard_detail(slots)
        audit = "\n".join(f"[WIKI:{d}]" for d in detail["wiki_docs"])
        return {"ok": True, "blocked": slots["mentions_other_seller"],
                "need_clarification": bool(slots["missing_slots"]),
                "reply": detail["reply"],
                "developer": {"slots": slots, "plan": plan,
                              "citations": {"wiki": detail["wiki_docs"], "sql": [], "calc": [],
                                            "audit_markdown": audit},
                              "no_data_kind": detail["no_data_kind"],
                              "suggestions": detail["suggestions"],
                              "follow_up_offers": []},
                "suggestions": detail["suggestions"],
                "no_data_kind": detail["no_data_kind"],
                "reason": detail["reply"],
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


def handle_chat(body: dict) -> dict:
    session = STORE.get(body.get("session_id"), body.get("seller_id"))
    query = (body.get("query") or "").strip()
    if not query:
        return {"ok": False, "error": "请输入 1–500 字的经营问题"}
    resolved = resolve_followup(query, session)
    if resolved["special"] == "decline":
        text = "好的，那先不展开～ 您想接着问哪块？比如活动规则、店里的券、备货或投产，我都在。"
        record_turn(session, "user", query)
        record_turn(session, "assistant", text)
        return {"ok": True, "reply": text, "suggestions": [], "developer": {
            "conversation": {"session_id": session.session_id, "context_used": resolved["context_used"],
                             "is_followup": True, "turn_index": len(session.turns) // 2},
            "citations": {"wiki": [], "sql": [], "calc": []}, "follow_up_offers": []},
            "elapsed_ms": 0}
    effective_query = resolved["query"]
    res = run_skill(effective_query, session.seller_id,
                    bool(body.get("explain")), bool(body.get("report_gap")),
                    bool(body.get("guidance")) or resolved["guidance"])
    dev = res.setdefault("developer", {})
    dev["conversation"] = {
        "session_id": session.session_id,
        "seller_id": session.seller_id,
        "turn_index": len(session.turns) // 2 + 1,
        "is_followup": resolved["is_followup"],
        "resolved_query": effective_query,
        "context_used": resolved["context_used"],
        "history": [{"role": t.role, "text": t.text[:300]} for t in session.turns[-10:]],
    }
    record_turn(session, "user", query, dev)
    record_turn(session, "assistant", res.get("reply", ""), dev)
    update_context(session, effective_query, res, resolved)
    return res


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
            self._send(200, {"categories": CATEGORIES, "presets": PRESETS, "stores": DEMO_STORES})
        elif self.path == "/api/health":
            self._send(200, {"ok": True})
        elif self.path.startswith("/api/session"):
            sid = self.path.split("session_id=", 1)[1] if "session_id=" in self.path else None
            s = STORE.get(sid)
            self._send(200, {"session": s.to_dict(),
                             "turns": [{"role": t.role, "text": t.text,
                                        "developer": t.developer if t.role == "assistant" else None}
                                       for t in s.turns]})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if self.path == "/api/session":
            try:
                n = int(self.headers.get("Content-Length", "0"))
                body = json.loads(self.rfile.read(n).decode("utf-8")) if n else {}
                s = STORE.reset(body.get("session_id"), body.get("seller_id") or "S0001")
                self._send(200, {"ok": True, "session": s.to_dict(), "turns": []})
            except Exception as e:
                self._send(400, {"ok": False, "error": f"{type(e).__name__}: {e}"})
            return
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
            self._send(200, handle_chat(body))
        except Exception as e:
            self._send(400, {"ok": False, "error": f"{type(e).__name__}: {e}"})

    def log_message(self, fmt, *args):
        pass


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    srv = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    print(f"商家营销专家 Agent 实时演示台已启动：http://127.0.0.1:{port}", flush=True)
    srv.serve_forever()
