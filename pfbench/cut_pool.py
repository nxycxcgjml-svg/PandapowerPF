# -*- coding: utf-8 -*-
"""PWL 多层分段割平面池：网络指纹、持久化、版本迁移与查询。"""
from __future__ import annotations

import logging

from .paths import OUTPUT_DIR

_LOGGER = logging.getLogger("pfbench.cut_pool")

_PWL_CUT_POOL: dict = {}
_PWL_POOL_VERSION = 2
_PWL_POOL_PATH = str(OUTPUT_DIR / "pwl_cut_pool.json")


def network_fingerprint(net) -> str:
    """网络/数据指纹（用于割平面池持久化键）。"""
    import hashlib
    parts = []
    cols_map = {
        "bus": ["vn_kv", "vm_pu"],
        "line": ["from_bus", "to_bus", "r_ohm_per_km", "x_ohm_per_km", "length_km", "max_i_ka", "parallel"],
        "trafo": ["hv_bus", "lv_bus", "sn_mva", "vk_percent", "vkr_percent", "tap_pos", "tap_step_percent", "tap_side", "shift_degree"],
        "load": ["bus", "p_mw", "q_mvar", "scaling"],
        "sgen": ["bus", "p_mw", "q_mvar", "scaling"],
        "storage": ["bus", "p_mw", "max_e_mwh", "soc_percent", "eta_ch", "eta_dis"],
        "shunt": ["bus", "q_mvar", "step", "max_step"],
    }
    for tbl, cols in cols_map.items():
        df = net.get(tbl)
        if df is None or len(df) == 0:
            continue
        use = [c for c in cols if c in df.columns]
        if use:
            parts.append(tbl + ":" + df[use].round(4).to_csv(index=False))
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:12]


def _migrate_pool_entries(entries: dict) -> dict:
    """旧版键 fp|S|scales|L|eps|sumP -> 新版 fp|S|L|eps（割与分段无关）。"""
    out = {}
    for k, v in (entries or {}).items():
        parts = str(k).split("|")
        if len(parts) >= 6:
            newk = f"{parts[0]}|{parts[1]}|{parts[3]}|{parts[4]}"
            out[newk] = v
        else:
            out[k] = v
    return out


def _load_pool_file() -> dict:
    try:
        import json
        with open(_PWL_POOL_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and "entries" in data:
            return dict(data.get("entries", {}))
        return _migrate_pool_entries(data if isinstance(data, dict) else {})
    except Exception:
        return {}


def _save_pool_file(data: dict):
    try:
        import json
        with open(_PWL_POOL_PATH, "w", encoding="utf-8") as fh:
            json.dump({"version": _PWL_POOL_VERSION, "entries": data}, fh, ensure_ascii=False)
    except Exception:
        pass


def pwl_cut_pool_version() -> int:
    return _PWL_POOL_VERSION


def clear_pwl_cut_pool():
    _PWL_CUT_POOL.clear()
    try:
        import os
        if os.path.exists(_PWL_POOL_PATH):
            os.remove(_PWL_POOL_PATH)
    except Exception:
        pass


def get_pwl_cut_pool() -> dict:
    return _load_pool_file()


__all__ = ["_PWL_CUT_POOL", "_PWL_POOL_VERSION", "_PWL_POOL_PATH", "network_fingerprint",
           "_migrate_pool_entries", "_load_pool_file", "_save_pool_file",
           "pwl_cut_pool_version", "clear_pwl_cut_pool", "get_pwl_cut_pool"]
