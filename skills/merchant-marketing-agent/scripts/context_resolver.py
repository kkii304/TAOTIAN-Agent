"""宿主会话上下文与商家身份解析（纯函数，无状态、无前端依赖）。

千问办公等宿主 Agent 保存对话历史，Skill 本身不维护内存会话库：
  - 宿主每轮把上一轮锚点以 --context-json 传入
  - 本模块做追问消解（resolve_followup）与身份解析（resolve_seller_id）
  - 宿主把返回的 developer.context_next 存回自己的会话，供下一轮传入

身份判定原则：绝不猜测商家 ID，绝不拿示例 ID 兜底。
优先级：宿主注入 > Skill 绑定/环境变量 > 会话上下文 > 用户本轮显式单个 ID。
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

SELLER_RE = re.compile(r"^S\d{4}$")
SELLER_FIND_RE = re.compile(r"S\d{4}", re.I)

GUIDANCE_CONFIRM = {"需要", "需要，发给我", "发给我", "好的，发给我", "要", "可以", "好", "发我", "需要指引"}
GUIDANCE_DECLINE = {"先不用", "不用", "不用了", "先不用，看别的", "不需要", "暂不需要"}
CONTINUE_WORDS = {"还有呢", "继续", "再说说", "其他呢", "还有吗", "接着说"}

PRONOUN_RE = re.compile(r"(它|这款|这个|那款|那个|这件|该产品|该商品|这个价|这张券|该券|上面|刚才|该款|同款)")
SKU_RE = re.compile(r"S\d{4}-SKU\d{2}", re.I)
TOPIC_SWITCH_RE = re.compile(r"(一共有哪些活动|活动规则|怎么报名|什么时候开卖|曝光率|别的商家|其他商家)")

CONTEXT_KEYS = (
    "last_query", "last_slots", "last_response", "last_sku_ids",
    "last_activity", "last_scenes", "last_offers", "last_suggestions",
)


# ---------------------------------------------------------------------------
# 1. 追问消解（与演示台共用同一套逻辑，演示台不另存分叉实现）
# ---------------------------------------------------------------------------

def resolve_followup(query: str, context: dict | None) -> dict:
    """把当前追问与宿主传入的上下文合并，返回改写后的 query。"""
    q = (query or "").strip()
    out = {"query": q, "guidance": False, "context_used": [], "is_followup": False,
           "special": "", "reuse_last": False}
    ctx = context or {}
    last_query = ctx.get("last_query") or ""
    if not last_query:
        return out

    if q in GUIDANCE_CONFIRM:
        out.update({"query": last_query, "guidance": True,
                    "context_used": ["沿用上一轮问题，追加活动参加指引与风险提示"],
                    "is_followup": True, "reuse_last": True})
        return out
    if q in GUIDANCE_DECLINE:
        out.update({"special": "decline", "is_followup": True,
                    "context_used": ["用户暂不需要活动参加指引与风险提示"]})
        return out
    if q in CONTINUE_WORDS:
        out.update({"query": last_query, "guidance": True,
                    "context_used": ["沿用上一轮问题，继续补充活动参加指引与风险提示"],
                    "is_followup": True, "reuse_last": True})
        return out

    has_sku = bool(SKU_RE.search(q))
    switched = bool(TOPIC_SWITCH_RE.search(q)) and not PRONOUN_RE.search(q)
    if has_sku or switched:
        return out

    has_pronoun = bool(PRONOUN_RE.search(q))
    short = len(q) <= 14
    if not (has_pronoun or short):
        return out

    expanded = q
    last_sku_ids = ctx.get("last_sku_ids") or []
    last_activity = ctx.get("last_activity") or ""
    if last_sku_ids and (has_pronoun or re.search(r"(亏|毛利|价|备货|补货|库存|券|立减|投产)", q)):
        sku = last_sku_ids[0]
        expanded = f"{sku} " + expanded
        out["context_used"].append(f"沿用上一轮商品编号：{sku}")
    if (last_activity and "双" in last_activity
            and last_activity.split("（")[0].strip() not in expanded
            and re.search(r"(活动|报名|券|立减|备货|价格|报哪)", q)):
        act = last_activity.split("（")[0].strip()
        expanded = f"{act} " + expanded
        out["context_used"].append(f"沿用上一轮活动：{act}")
    if out["context_used"]:
        out.update({"query": expanded, "is_followup": True})
    return out


def update_context(context: dict | None, query: str, response: dict,
                   resolved: dict | None = None) -> dict:
    """从当轮结果抽取可复用的上下文锚点，返回新的上下文 dict 供宿主保存。"""
    ctx = dict(context or {})
    dev = response.get("developer") or {}
    slots = dev.get("slots") or {}
    ctx["last_query"] = query
    ctx["last_slots"] = slots
    # 只存轻量快照，避免把整个 response（含 context_next）塞进上下文造成循环引用
    ctx["last_response"] = {
        "reply": (response.get("reply") or "")[:500],
        "guidance_shown": (dev.get("guidance_shown") or False),
    }
    skus = slots.get("sku_ids") or []
    if not skus:
        skus = re.findall(r"S\d{4}-SKU\d{2}", response.get("reply") or "", re.I)[:1]
    ctx["last_sku_ids"] = skus
    ctx["last_activity"] = slots.get("activity") or ""
    ctx["last_scenes"] = slots.get("scenes") or []
    ctx["last_offers"] = dev.get("follow_up_offers") or []
    ctx["last_suggestions"] = (response.get("suggestions") or
                               [o["prompt"] for o in ctx["last_offers"] if not o.get("guidance")])
    if slots.get("seller_id"):
        ctx["seller_id"] = slots["seller_id"]
    return ctx


def load_context(raw: str | None) -> dict:
    """解析 --context-json（JSON 字符串或文件路径）；不可解析时返回空上下文，不报错中断。"""
    if not raw:
        return {}
    try:
        text = Path(raw).read_text(encoding="utf-8") if not raw.lstrip().startswith("{") else raw
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


# ---------------------------------------------------------------------------
# 2. 商家身份解析（确定性规则，禁止 LLM 猜测）
# ---------------------------------------------------------------------------

def _read_binding(binding_path: str | Path | None) -> str | None:
    candidates = []
    if binding_path:
        candidates.append(Path(binding_path))
    else:
        here = Path(__file__).resolve().parent
        candidates.append(here.parent / "assets" / "data" / "seller_binding.json")
    for p in candidates:
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            sid = data.get("seller_id") if isinstance(data, dict) else None
            if isinstance(sid, str) and SELLER_RE.fullmatch(sid.strip().upper()):
                return sid.strip().upper()
        except (OSError, ValueError):
            continue
    return None


def _query_seller_ids(query: str) -> list[str]:
    """仅提取独立商家编号，排除 SKU 编号（S0001-SKU04）中的前缀。"""
    cleaned = SKU_RE.sub("", query or "")
    return [m.upper() for m in SELLER_FIND_RE.findall(cleaned)]


def resolve_seller_id(query: str, *, host_seller_id: str | None = None,
                      context: dict | None = None,
                      binding_path: str | Path | None = None,
                      env: dict | None = None) -> dict:
    """按优先级确定性解析 seller_id，并记录每一级检查结果供审计。

    返回：{seller_id, source, status, checked, conflict}
      status: ok / missing / invalid / ambiguous
      source: host_injected / skill_binding / context / user_query / none
    """
    env = os.environ if env is None else env
    ctx = context or {}
    checked: list[str] = []
    conflict = None

    def accept(candidate: str | None, source: str) -> dict | None:
        if not candidate:
            return None
        sid = str(candidate).strip().upper()
        if not SELLER_RE.fullmatch(sid):
            checked.append(f"{source}: 格式非法（{sid}）")
            return {"seller_id": None, "source": source, "status": "invalid",
                    "checked": checked, "conflict": conflict}
        checked.append(f"{source}: {sid}")
        return {"seller_id": sid, "source": source, "status": "ok",
                "checked": checked, "conflict": conflict}

    for candidate, source in (
        (host_seller_id, "host_injected"),
        (env.get("TAOTIAN_SELLER_ID"), "skill_binding"),
        (_read_binding(binding_path), "skill_binding"),
        (ctx.get("seller_id"), "context"),
    ):
        if not candidate:
            continue
        res = accept(candidate, source)
        if res:
            if source != "host_injected" and host_seller_id:
                pass  # host_injected 已优先命中，不会走到这里
            q_ids = set(_query_seller_ids(query))
            if q_ids and q_ids != {res["seller_id"]}:
                conflict = f"query 中提到的商家编号与{source}身份不一致（{sorted(q_ids)}）"
                res["conflict"] = conflict
            return res

    # 最后才看 query 中显式给出的单个商家编号；多个 ID 不允许任选其一
    q_ids = set(_query_seller_ids(query))
    checked.append(f"user_query: {sorted(q_ids) or '未提供'}")
    if len(q_ids) > 1:
        return {"seller_id": None, "source": "none", "status": "ambiguous",
                "checked": checked, "conflict": "一句中出现多个商家编号，禁止任选其一或跨店对比"}
    if len(q_ids) == 1:
        return accept(next(iter(q_ids)), "user_query")
    return {"seller_id": None, "source": "none", "status": "missing",
            "checked": checked, "conflict": conflict}
