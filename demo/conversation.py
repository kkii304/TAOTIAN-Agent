"""多轮对话会话管理（演示台专用，生产环境由登录态绑定商家身份）。

能力：
  - 以 session_id 维护商家身份、历史轮次与最近一轮槽位/商品/活动上下文
  - 追问消解：代词指代（这款/它/那个）、省略主语（那怎么报名？）、
    确认追加指引（需要/发给我）、放弃（先不用）、继续追问（还有呢）
  - 所有上下文沿用都记录在 developer.conversation.context_used，便于开发者核验
"""
from __future__ import annotations

import re
import threading
import time
import uuid
from dataclasses import dataclass, field

# 演示店铺：真实商家登录场景不需要手填店铺编号，此处仅用于演示不同数据形态
DEMO_STORES = [
    {"id": "S0001", "label": "演示店铺 A · 常规经营", "note": "货盘、券与库存齐全"},
    {"id": "S0021", "label": "演示店铺 B · 有投放计划", "note": "可直接看投产复盘"},
    {"id": "S0012", "label": "演示店铺 C · 无投放记录", "note": "演示稀疏表跳过"},
    {"id": "S0016", "label": "演示店铺 D · 有违规记录", "note": "演示报名风控提示"},
    {"id": "S0009", "label": "演示店铺 E · 往年活动", "note": "演示过期规则裁决"},
    {"id": "S0083", "label": "演示店铺 F · 全档位", "note": "演示活动规则总览"},
]

GUIDANCE_CONFIRM = {"需要", "需要，发给我", "发给我", "好的，发给我", "要", "可以", "好", "发我", "需要指引"}
GUIDANCE_DECLINE = {"先不用", "不用", "不用了", "先不用，看别的", "不需要", "暂不需要"}
CONTINUE_WORDS = {"还有呢", "继续", "再说说", "其他呢", "还有吗", "接着说"}

PRONOUN_RE = re.compile(r"(它|这款|这个|那款|那个|这件|该产品|该商品|这个价|这张券|该券|上面|刚才|该款|同款)")
SKU_RE = re.compile(r"S\d{4}-SKU\d{2}", re.I)
TOPIC_SWITCH_RE = re.compile(r"(一共有哪些活动|活动规则|怎么报名|什么时候开卖|曝光率|别的商家|其他商家)")


@dataclass
class Turn:
    role: str                 # user / assistant / system
    text: str
    ts: float = field(default_factory=time.time)
    developer: dict | None = None


@dataclass
class Session:
    session_id: str
    seller_id: str = "S0001"
    turns: list[Turn] = field(default_factory=list)
    last_query: str = ""
    last_slots: dict | None = None
    last_response: dict | None = None
    last_sku_ids: list[str] = field(default_factory=list)
    last_activity: str = ""
    last_scenes: list[str] = field(default_factory=list)
    last_offers: list[dict] = field(default_factory=list)
    last_suggestions: list[str] = field(default_factory=list)
    created_at: float = field(default_factory=time.time)
    updated_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict:
        return {
            "session_id": self.session_id,
            "seller_id": self.seller_id,
            "turn_count": len(self.turns),
            "last_query": self.last_query,
            "last_scenes": self.last_scenes,
            "updated_at": self.updated_at,
        }


class SessionStore:
    TTL = 3 * 3600
    MAX = 100

    def __init__(self):
        self._lock = threading.RLock()
        self._sessions: dict[str, Session] = {}

    def _gc(self):
        now = time.time()
        for sid, s in list(self._sessions.items()):
            if now - s.updated_at > self.TTL:
                del self._sessions[sid]
        while len(self._sessions) > self.MAX:
            oldest = min(self._sessions.values(), key=lambda x: x.updated_at)
            del self._sessions[oldest.session_id]

    def create(self, seller_id: str = "S0001") -> Session:
        with self._lock:
            self._gc()
            sid = uuid.uuid4().hex[:12]
            s = Session(session_id=sid, seller_id=seller_id)
            self._sessions[sid] = s
            return s

    def get(self, session_id: str | None, seller_id: str | None = None) -> Session:
        with self._lock:
            s = self._sessions.get(session_id or "")
            if s is None:
                s = self.create(seller_id or "S0001")
            else:
                s.updated_at = time.time()
                if seller_id and re.fullmatch(r"S\d{4}", seller_id):
                    s.seller_id = seller_id
            return s

    def reset(self, session_id: str | None, seller_id: str = "S0001") -> Session:
        with self._lock:
            if session_id and session_id in self._sessions:
                del self._sessions[session_id]
            return self.create(seller_id)


STORE = SessionStore()


def resolve_followup(query: str, session: Session) -> dict:
    """把当前追问与上一轮上下文合并，返回可直接交给编排器的 query。"""
    q = query.strip()
    out = {"query": q, "guidance": False, "context_used": [], "is_followup": False,
           "special": "", "reuse_last": False}
    if not session.last_query:
        return out

    if q in GUIDANCE_CONFIRM:
        out.update({"query": session.last_query, "guidance": True,
                    "context_used": ["沿用上一轮问题，追加活动参加指引与风险提示"],
                    "is_followup": True, "reuse_last": True})
        return out
    if q in GUIDANCE_DECLINE:
        out.update({"special": "decline", "is_followup": True,
                    "context_used": ["用户暂不需要活动参加指引与风险提示"]})
        return out
    if q in CONTINUE_WORDS:
        out.update({"query": session.last_query, "guidance": True,
                    "context_used": ["沿用上一轮问题，继续补充活动参加指引与风险提示"],
                    "is_followup": True, "reuse_last": True})
        return out

    # 已有明确 SKU 或明显切换新话题时，不沿用上一轮指代
    has_sku = bool(SKU_RE.search(q))
    switched = bool(TOPIC_SWITCH_RE.search(q)) and not PRONOUN_RE.search(q)
    if has_sku or switched:
        return out

    has_pronoun = bool(PRONOUN_RE.search(q))
    short = len(q) <= 14
    if not (has_pronoun or short):
        return out

    expanded = q
    if session.last_sku_ids and (has_pronoun or re.search(r"(亏|毛利|价|备货|补货|库存|券|立减|投产)", q)):
        sku = session.last_sku_ids[0]
        expanded = f"{sku} " + expanded
        out["context_used"].append(f"沿用上一轮商品编号：{sku}")
    if (session.last_activity and "双" in session.last_activity
            and session.last_activity.split("（")[0].strip() not in expanded
            and re.search(r"(活动|报名|券|立减|备货|价格|报哪)", q)):
        act = session.last_activity.split("（")[0].strip()
        expanded = f"{act} " + expanded
        out["context_used"].append(f"沿用上一轮活动：{act}")
    if out["context_used"]:
        out.update({"query": expanded, "is_followup": True})
    return out


def record_turn(session: Session, role: str, text: str, developer: dict | None = None) -> None:
    session.turns.append(Turn(role=role, text=text, developer=developer))
    session.updated_at = time.time()


def update_context(session: Session, query: str, response: dict, resolved: dict | None = None) -> None:
    """从当轮结果抽取可复用的上下文锚点。"""
    dev = response.get("developer") or {}
    slots = dev.get("slots") or {}
    session.last_query = query
    session.last_slots = slots
    session.last_response = response
    skus = slots.get("sku_ids") or []
    if not skus:
        # 上一轮回答中若首次点名了具体商品（如主推款），作为「它/这款」的指代锚点
        skus = re.findall(r"S\d{4}-SKU\d{2}", response.get("reply") or "", re.I)[:1]
    session.last_sku_ids = skus
    session.last_activity = slots.get("activity") or ""
    session.last_scenes = slots.get("scenes") or []
    session.last_offers = dev.get("follow_up_offers") or []
    session.last_suggestions = (response.get("suggestions") or
                                [o["prompt"] for o in session.last_offers if not o.get("guidance")])
    session.updated_at = time.time()
