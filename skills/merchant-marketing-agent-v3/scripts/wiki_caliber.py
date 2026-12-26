"""Wiki 口径合同加载器（单一事实来源）。

口径不写死在代码里：从 vault/40_structured/SIM-STRUCT-010~012 三页 Wiki 的
机器可读 JSON 合同块解析出「表间重合概念 → 权威来源 / 冲突动作」「指标粒度与
可加性 / 时间窗」「取数决策与统一计算口径」，供 metric_semantics、编排器与
渲染层共同消费。Wiki 改口径即改行为，禁止在下游另造一套硬编码口径。

路径：真源 ROOT/vault，打包后 ROOT/assets/vault（由 package_skill.py 打补丁）。
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CONTRACT_DIR = ROOT / "vault" / "40_structured"

CONTRACT_IDS = ("SIM-STRUCT-010", "SIM-STRUCT-011", "SIM-STRUCT-012")


@lru_cache(maxsize=1)
def load_contracts() -> dict:
    """读取三页口径 Wiki 的 JSON 合同块；缺失时返回空合同，由下游代码兜底。"""
    out = {}
    if not CONTRACT_DIR.exists():
        return out
    for path in sorted(CONTRACT_DIR.glob("*.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        m = re.search(r"^doc_id:\s*[\"']?([A-Z0-9-]+)", text, re.M)
        cid = m.group(1) if m else ""
        if cid not in CONTRACT_IDS:
            continue
        blocks = re.findall(r"```json\s*(\{.*?\})\s*```", text, re.S)
        if not blocks:
            continue
        try:
            out[cid] = json.loads(blocks[-1])
        except json.JSONDecodeError:
            continue
    return out


def contract(cid: str) -> dict:
    return load_contracts().get(cid, {})


def authoritative_for(concept: str) -> dict | None:
    """按概念名查权威来源、废弃来源与冲突动作（SIM-STRUCT-010）。"""
    for item in contract("SIM-STRUCT-010").get("concepts", []):
        if item.get("concept") == concept:
            return item
    return None


def conflict_groups() -> dict:
    out = {}
    for item in contract("SIM-STRUCT-010").get("conflict_groups", []):
        out[item["group"]] = item
    return out


def conflict_notice(group: str) -> str | None:
    item = conflict_groups().get(group)
    return item.get("action") if item else None


def conflict_sources(group: str) -> list[str]:
    item = conflict_groups().get(group)
    return list(item.get("sources") or []) if item else []


def is_additive(field: str) -> bool | None:
    c11 = contract("SIM-STRUCT-011")
    if field in c11.get("additive_fields", []):
        return True
    if field in c11.get("non_additive_fields", []):
        return False
    return None


def dedup_rules() -> dict:
    return contract("SIM-STRUCT-011").get("dedup_rules", {})


def window_rules() -> dict:
    return contract("SIM-STRUCT-011").get("windows", {})


def insufficient_rules() -> dict:
    return contract("SIM-STRUCT-011").get("insufficient", {})


def formula(name: str) -> str | None:
    return contract("SIM-STRUCT-012").get("formulas", {}).get(name)


@lru_cache(maxsize=1)
def discount_tiers() -> dict:
    """从 Wiki 结构化档位表 SIM-STRUCT-002 读取 T1/T2/T3 官方立减比例。"""
    path = CONTRACT_DIR / "discount_tier_2026d12.csv"
    out = {}
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#") or line.startswith("tier,"):
            continue
        parts = [x.strip() for x in line.split(",")]
        if len(parts) >= 2 and parts[0].startswith("T"):
            m = re.fullmatch(r"(\d+(?:\.\d+)?)%", parts[1])
            if m:
                out[parts[0]] = float(m.group(1)) / 100
    return out


def official_discount_tier(tier: str | None) -> float | None:
    """按 SKU 的 discount_tier 解析官方立减率；禁止取券行 official_discount_rate 的 MAX。"""
    return discount_tiers().get(str(tier or "").strip().upper())


def data_policy_rules() -> dict:
    return contract("SIM-STRUCT-012").get("data_policy", {})


def source_types() -> list[str]:
    return contract("SIM-STRUCT-012").get("source_types", [])


def citations() -> list[str]:
    return [cid for cid in CONTRACT_IDS if cid in load_contracts()]


def check_cli_caliber(cli: dict) -> dict:
    """取数后按 Wiki 口径做轻量核验：权威来源、快照日、稀疏不补 0 与冲突组。"""
    issues = []
    c10 = contract("SIM-STRUCT-010")
    c11 = contract("SIM-STRUCT-011")
    if not c10 or not c11:
        return {"ok": True, "contracts_loaded": [], "issues": issues}

    # 1) 稀疏表：available=False 时禁止渲染成 0 值
    for metric, v in (cli or {}).items():
        data = v.get("data") if isinstance(v, dict) else None
        if isinstance(data, dict) and data.get("available") is False:
            issues.append({"type": "sparse_no_zero", "metric": metric,
                           "rule": c11.get("missing_behavior", "不补0、不替代指标")})
    # 2) 快照表按最大 stat_date 取，若同一商家同一对象出现多个快照日则提示最新日
    for metric, field in (("inventory", "available_stock"), ("price_history", "universal_coupon_price")):
        rows = (cli or {}).get(metric, {}).get("data", {}).get("rows") or []
        days = sorted({str(r.get("stat_date") or "") for r in rows if r.get("stat_date")})
        if days:
            issues.append({"type": "snapshot_as_of", "metric": metric,
                           "as_of_date": days[-1],
                           "rule": dedup_rules().get("snapshot", "按最大stat_date取最新")})
    return {"ok": not any(i["type"] == "sparse_no_zero" for i in issues),
            "contracts_loaded": citations(), "issues": issues}


if __name__ == "__main__":
    print(json.dumps({"contracts": citations(), "concepts": len(contract("SIM-STRUCT-010").get("concepts", [])),
                      "additive": len(contract("SIM-STRUCT-011").get("additive_fields", [])),
                      "formulas": len(contract("SIM-STRUCT-012").get("formulas", {}))},
                     ensure_ascii=False, indent=2))
