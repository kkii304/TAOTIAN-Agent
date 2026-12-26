"""会话上下文与商家身份解析（纯函数、无状态、无前端依赖）。

对话历史由千问办公会话保存，本 Skill 不维护内存会话库：
  - 每轮把上一轮锚点以 --context-json 传入
  - 本模块做追问消解（resolve_followup）与身份解析（resolve_seller_id）
  - 把返回的 developer.context_next 存回会话，供下一轮传入

身份判定原则：绝不猜测商家 ID，绝不预设/兜底任何演示 ID（例如 S0001）。
默认不绑定任何店铺；只有在商家本轮显式声明、会话已确认或平台授权注入时才使用身份，
否则涉及店铺个人数据的问题必须追问商家提供 ID，绝不提前取数。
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

# 商家在自然语言中显式声明店铺身份的说法（优先级高于会话上下文，支持主动换店）
DECLARATION_RE = re.compile(
    r"(我的\s*(商家|店铺|店)\s*(id|ID|编号|号)|商家\s*(id|ID|编号)|店铺\s*(id|ID|编号)|"
    r"我是\s*(商家|店铺)?|本店\s*(id|ID|编号)\s*是|绑定\s*(商家|店铺)\s*(id|ID|编号))",
    re.I,
)
# 声明词之后紧跟的 4 位裸数字（如「我的商家id是 0002」），自动补 S 前缀
BARE_ID_RE = re.compile(r"(?:是|为|[:：])\s*0*(\d{4})(?!\d)")

CONTEXT_KEYS = (
    "last_query", "last_slots", "last_response", "last_sku_ids",
    "last_activity", "last_scenes", "last_offers", "last_suggestions",
)


# ---------------------------------------------------------------------------
# 1. 追问消解（与演示台共用同一套逻辑，演示台不另存分叉实现）
# ---------------------------------------------------------------------------

def resolve_followup(query: str, context: dict | None) -> dict:
    """把当前追问与对话框传入的上下文合并，返回改写后的 query。"""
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
    """从当轮结果抽取可复用的上下文锚点，返回新的上下文 dict 供会话保存。"""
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
# 2. 商家身份解析（确定性规则，禁止 LLM 猜测，禁止默认绑定演示店铺）
# ---------------------------------------------------------------------------

def _query_seller_ids(query: str) -> list[str]:
    """仅提取独立商家编号，排除 SKU 编号（S0001-SKU04）中的前缀。"""
    cleaned = SKU_RE.sub("", query or "")
    return [m.upper() for m in SELLER_FIND_RE.findall(cleaned)]


def _sku_prefix_seller_ids(query: str) -> list[str]:
    """v2 · P0-5：题面唯一 SKU 编号前缀可反推所属商家（不是默认绑定）。

    仅当题面没有独立商家编号、没有显式声明且无多个不同店铺前缀时生效；
    若与平台注入或会话已确认身份不一致，仍按冲突拦截，绝不跨店取数。
    """
    return [m[:5].upper() for m in SKU_RE.findall(query or "")]


def _declared_seller_ids(query: str) -> list[str]:
    """提取商家显式声明的店铺编号（「我的商家ID是 S0002」等）。

    同时兼容独立出现的 S\\d{4} 与声明词后的 4 位裸数字；排除 SKU 前缀。
    """
    q = query or ""
    cleaned = SKU_RE.sub("", q)
    ids = [m.upper() for m in SELLER_FIND_RE.findall(cleaned)]
    for m in DECLARATION_RE.finditer(cleaned):
        tail = cleaned[m.end():m.end() + 24]
        bare = BARE_ID_RE.search(tail)
        if bare:
            sid = f"S{bare.group(1)}"
            if sid not in ids:
                ids.append(sid)
    return ids


def resolve_seller_id(query: str, *, host_seller_id: str | None = None,
                      context: dict | None = None,
                      binding_path: str | Path | None = None,
                      env: dict | None = None) -> dict:
    """按优先级确定性解析 seller_id，并记录每一级检查结果供审计。

    默认不绑定任何店铺、不读取 assets/data/seller_binding.json。
    返回：{seller_id, source, status, checked, conflict, explicit_declaration}
      status: ok / missing / invalid / ambiguous
      source: platform_injected / user_query / context / skill_binding / none
    """
    env = os.environ if env is None else env
    ctx = context or {}
    checked: list[str] = []
    conflict = None
    declared = _declared_seller_ids(query)
    plain = _query_seller_ids(query)
    sku_prefix_ids = _sku_prefix_seller_ids(query)
    explicit_declaration = bool(DECLARATION_RE.search(SKU_RE.sub("", query or "")))

    def accept(candidate: str | None, source: str) -> dict | None:
        if not candidate:
            return None
        sid = str(candidate).strip().upper()
        if not SELLER_RE.fullmatch(sid):
            checked.append(f"{source}: 格式非法（{sid}）")
            return {"seller_id": None, "source": source, "status": "invalid",
                    "checked": checked, "conflict": conflict,
                    "explicit_declaration": explicit_declaration}
        checked.append(f"{source}: {sid}")
        return {"seller_id": sid, "source": source, "status": "ok",
                "checked": checked, "conflict": conflict,
                "explicit_declaration": explicit_declaration}

    # 1) 平台授权注入的登录态身份最高优先，且不可被 query 覆盖（防越权）
    if host_seller_id:
        res = accept(host_seller_id, "platform_injected")
        if res:
            q_ids = set(declared or plain or sku_prefix_ids)
            if q_ids and q_ids != {res["seller_id"]}:
                conflict = f"query 中提到的商家编号与平台注入身份不一致（{sorted(q_ids)}）"
                res["conflict"] = conflict
            checked.append(f"user_query: {sorted(q_ids) or '未提供'}")
            return res

    # 2) 商家本轮显式声明身份优先于会话上下文，支持主动换店
    checked.append(f"default_binding: 未预设任何商家 ID（不读取 seller_binding.json）")
    if len(declared) > 1:
        return {"seller_id": None, "source": "none", "status": "ambiguous",
                "checked": checked, "conflict": "一句中出现多个商家编号，禁止任选其一或跨店对比",
                "explicit_declaration": explicit_declaration}
    if declared:
        res = accept(declared[0], "user_query")
        if ctx.get("seller_id") and res and ctx["seller_id"] != res["seller_id"]:
            checked.append(f"context: {ctx['seller_id']}（本轮显式声明切换为新店铺）")
        return res

    # 3) 当前会话已确认过的身份（由 --context-json 传入）
    if ctx.get("seller_id"):
        res = accept(ctx["seller_id"], "context")
        if res:
            if plain and plain != [res["seller_id"]]:
                conflict = f"query 中提到的商家编号与会话身份不一致（{sorted(set(plain))}）"
                res["conflict"] = conflict
            checked.append(f"user_query: {sorted(set(plain)) or '未提供'}")
            return res

    # 4) 本轮出现但未用声明词的独立商家编号（如「帮我看 S0002 的数据」）
    checked.append(f"user_query: {sorted(set(plain)) or '未提供'}")
    if len(set(plain)) > 1:
        return {"seller_id": None, "source": "none", "status": "ambiguous",
                "checked": checked, "conflict": "一句中出现多个商家编号，禁止任选其一或跨店对比",
                "explicit_declaration": explicit_declaration}
    if plain:
        return accept(plain[0], "user_query")

    # 4b) 唯一 SKU 编号前缀反推：题面给出了 S0001-SKU04，即已明确指向 S0001，不是默认绑定
    if sku_prefix_ids:
        checked.append(f"user_query_sku_prefix: {sorted(set(sku_prefix_ids))}")
        if len(set(sku_prefix_ids)) > 1:
            return {"seller_id": None, "source": "none", "status": "ambiguous",
                    "checked": checked, "conflict": "题面出现多个店铺的 SKU 编号，禁止跨店对比",
                    "explicit_declaration": explicit_declaration}
        return accept(sku_prefix_ids[0], "user_query_sku_prefix")

    # 5) 仅显式配置环境变量/显式指定绑定文件才生效；默认一律不绑定
    explicit_binding = None
    if binding_path:
        try:
            data = json.loads(Path(binding_path).read_text(encoding="utf-8"))
            sid = data.get("seller_id") if isinstance(data, dict) else None
            if isinstance(sid, str) and SELLER_RE.fullmatch(sid.strip().upper()):
                explicit_binding = sid.strip().upper()
        except (OSError, ValueError):
            pass
    for candidate, source in ((env.get("TAOTIAN_SELLER_ID"), "skill_binding"),
                              (explicit_binding, "skill_binding")):
        if candidate:
            return accept(candidate, source)

    return {"seller_id": None, "source": "none", "status": "missing",
            "checked": checked, "conflict": conflict,
            "explicit_declaration": explicit_declaration}
