# -*- coding: utf-8 -*-
"""两阶段个人级排班：先排班，再按实际跨班增量展开协助变量。"""
from __future__ import annotations

import logging

from .logging_utils import with_request_id

_LOGGER = logging.getLogger("pfbench.maintenance")

from .maintenance_individuals import plan_maintenance_ops_individuals


@with_request_id("maint")
def plan_maintenance_ops_individuals_two_stage(windows, individuals: list, **kwargs) -> dict:
    """两阶段个人级排班：先排班，再按实际跨班增量展开协助变量；失败时回退完整模型。"""
    kw = dict(kwargs)
    kw.pop("handover_joint", None)
    kw.pop("helper_crossing_only", None)
    stage1 = plan_maintenance_ops_individuals(windows, individuals, handover_joint=False, **kw)
    if not stage1.get("ok"):
        return stage1
    crossed = stage1.get("crossing") or []
    allowed = sorted({(c.get("k"), c.get("p"), c.get("b")) for c in crossed
                      if None not in (c.get("k"), c.get("p"), c.get("b"))})
    if not allowed:
        stage1.setdefault("stats", {})["两阶段协助"] = "无需协助"
        stage1["stage"] = "stage1"
        return stage1
    tried = set(allowed)
    candidates = sorted({(c.get("k"), c.get("p"), c.get("b"))
                         for c in (stage1.get("crossing_candidates") or [])
                         if None not in (c.get("k"), c.get("p"), c.get("b"))} - tried)
    attempts = 0
    res = plan_maintenance_ops_individuals(
        windows, individuals, handover_joint=True,
        helper_crossing_only=list(tried), **kw)
    while (not res.get("ok")) and candidates and attempts < 12:
        nxt_ = candidates.pop(0)
        tried.add(nxt_)
        attempts += 1
        res = plan_maintenance_ops_individuals(
            windows, individuals, handover_joint=True,
            helper_crossing_only=list(tried), **kw)
    if res.get("ok"):
        res.setdefault("stats", {})["两阶段协助"] = (
            "按需增量展开" if attempts else "已按实际跨班展开")
        res["stats"]["增量展开次数"] = attempts
        res["stage"] = "stage2"
        return res
    _LOGGER.warning("两阶段协助阶段2/增量展开失败，回退完整模型")
    stage3 = plan_maintenance_ops_individuals(windows, individuals, handover_joint=True, **kw)
    if stage3.get("ok"):
        stage3.setdefault("stats", {})["两阶段协助"] = "回退完整模型"
        stage3["stage"] = "stage3"
        return stage3
    return res


__all__ = ["plan_maintenance_ops_individuals_two_stage"]
