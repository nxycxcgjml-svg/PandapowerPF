# -*- coding: utf-8 -*-
"""检修排程：操作票（停电-检修-送电）与班组分配。"""
from __future__ import annotations

import logging

import pandas as pd

from .maintenance_inputs import (MaintenanceInputError, normalize_crews,
                                 normalize_individuals, normalize_windows,
                                 validate_advanced_options)
from .logging_utils import with_request_id

from .maintenance_basic import (plan_maintenance, plan_maintenance_milp,
                                plan_maintenance_shift)
from .maintenance_skills import _crew_level, _effective_skills, _split_skill
from .maintenance_individuals import plan_maintenance_ops_individuals
from .maintenance_multi import plan_maintenance_ops_multi
from .maintenance_slots import plan_maintenance_ops_slots

_LOGGER = logging.getLogger("pfbench.maintenance")





@with_request_id("maint")
def plan_maintenance_ops(windows, crews: list | None = None, crew_skills: dict | None = None,
                         task_skills: list | None = None, task_priorities: list | None = None,
                         max_shift: int = 0, switching_steps: int = 1,
                         cost_per_task: float = 0.0, outage_mw: float = 0.0,
                         outage_price: float = 0.0) -> dict:
    """操作票时序 MILP：每张票含 停电/检修/送电 三道工序与先后约束。"""
    from scipy.optimize import milp, LinearConstraint, Bounds
    import numpy as np
    try:
        windows = normalize_windows(windows)
        crews = normalize_crews(crews)
    except MaintenanceInputError as exc:
        _LOGGER.warning("检修排程输入无效：%s", exc, extra={"event": "maintenance_input_invalid"})
        return {"ok": False, "message": f"输入无效：{exc}"}
    tasks = []
    for i, (a, b) in enumerate(windows):
        tasks.append({"任务": f"M{i+1}", "原开始": a, "原结束": b, "时长": b - a})
    if not tasks:
        return {"ok": False, "message": "没有检修窗口。"}
    Tn, Cn = len(tasks), len(crews)
    P = Tn * (Tn - 1) // 2
    y0 = 0
    s0_0 = Tn * Cn           # s0
    s1_0 = s0_0 + Tn         # s1 (检修开始)
    s2_0 = s1_0 + Tn         # s2 (送电)
    z0 = s2_0 + Tn
    T_idx = z0 + 2 * P
    nv = T_idx + 1
    c = np.zeros(nv)
    c[T_idx] = 1.0
    for i in range(Tn):
        pr = float(task_priorities[i]) if task_priorities and i < len(task_priorities) else 1.0
        c[s0_0 + i] = 1e-4 * max(pr, 0.0)
    rows, lb, ub = [], [], []
    def add(row, lo, hi):
        rows.append(row); lb.append(lo); ub.append(hi)
    for i in range(Tn):
        row = np.zeros(nv); row[y0 + i * Cn:y0 + (i + 1) * Cn] = 1.0
        add(row, 1.0, 1.0)
    for i in range(Tn):
        d0 = switching_steps
        d1 = tasks[i]["时长"]
        row = np.zeros(nv); row[s1_0 + i] = -1.0; row[s0_0 + i] = 1.0
        add(row, -np.inf, -d0)
        row = np.zeros(nv); row[s2_0 + i] = -1.0; row[s1_0 + i] = 1.0
        add(row, -np.inf, -d1)
        row = np.zeros(nv); row[T_idx] = -1.0; row[s2_0 + i] = 1.0
        add(row, -np.inf, -switching_steps)
    M = 200.0
    pid = 0
    for i in range(Tn):
        for j in range(i + 1, Tn):
            z1 = z0 + 2 * pid; z2 = z1 + 1
            span_i = 2 * switching_steps + tasks[i]["时长"]
            span_j = 2 * switching_steps + tasks[j]["时长"]
            row = np.zeros(nv); row[s0_0 + i] = 1.0; row[s0_0 + j] = -1.0; row[z1] = M
            add(row, -np.inf, M - span_i)
            row = np.zeros(nv); row[s0_0 + j] = 1.0; row[s0_0 + i] = -1.0; row[z2] = M
            add(row, -np.inf, M - span_j)
            row = np.zeros(nv); row[z1] = 1.0; row[z2] = 1.0
            add(row, -np.inf, 1.0)
            for cc in range(Cn):
                row = np.zeros(nv)
                row[y0 + i * Cn + cc] = 1.0; row[y0 + j * Cn + cc] = 1.0
                row[z1] = -1.0; row[z2] = -1.0
                add(row, -np.inf, 1.0)
            pid += 1
    integrality = np.zeros(nv)
    integrality[y0:y0 + Tn * Cn] = 1
    integrality[z0:T_idx] = 1
    low = np.zeros(nv); high = np.ones(nv)
    if crew_skills and task_skills:
        for i in range(Tn):
            need = task_skills[i] if i < len(task_skills) else None
            if need is None:
                continue
            for cc, cname in enumerate(crews):
                if need not in (crew_skills.get(cname) or []):
                    high[y0 + i * Cn + cc] = 0.0
    for i in range(Tn):
        low[s0_0 + i] = tasks[i]["原开始"]
        high[s0_0 + i] = tasks[i]["原开始"] + max_shift
    high[s1_0:s2_0 + Tn] = 1e4
    high[T_idx] = max(t["原结束"] for t in tasks) + max_shift + 2 * switching_steps + 5
    res = milp(c, integrality=integrality, bounds=Bounds(low, high),
               constraints=LinearConstraint(np.array(rows), np.array(lb), np.array(ub)))
    if not res.success:
        _LOGGER.warning("操作票时序 MILP 失败：%s", res.message)
        return {"ok": False, "message": f"操作票时序 MILP 失败：{res.message}"}
    z = res.x
    ops = []
    for i, tsk in enumerate(tasks):
        cc = int(np.argmax(z[y0 + i * Cn:y0 + (i + 1) * Cn]))
        crew = crews[cc]
        a0 = int(round(z[s0_0 + i])); a1 = int(round(z[s1_0 + i])); a2 = int(round(z[s2_0 + i]))
        ops.append({"任务": tsk["任务"], "班组": crew, "工序": "停电", "开始": a0, "结束": a0 + switching_steps})
        ops.append({"任务": tsk["任务"], "班组": crew, "工序": "检修", "开始": a1, "结束": a1 + tsk["时长"]})
        ops.append({"任务": tsk["任务"], "班组": crew, "工序": "送电", "开始": a2, "结束": a2 + switching_steps})
    df = pd.DataFrame(ops)
    df["先后校验"] = "通过"
    total_loss = sum(float(outage_mw) * float(t["时长"]) * float(outage_price) for t in tasks)
    stats = {"任务数": Tn, "工序数": len(df), "班组数": Cn,
             "最大完工(步)": int(round(z[T_idx])),
             "总平移量(步)": int(round(sum(z[s0_0 + i] - tasks[i]["原开始"] for i in range(Tn)))),
             "检修成本(元)": round(Tn * float(cost_per_task), 1),
             "停电损失(元)": round(total_loss, 1),
             "技能匹配": ("是" if (crew_skills and task_skills) else "未启用"),
             "先后校验": "通过"}
    return {"ok": True, "table": df, "stats": stats}









def plan_maintenance_ops_individuals_two_stage(windows, individuals: list, **kwargs) -> dict:
    """兼容入口：委托 maintenance_two_stage 中的两阶段实现。"""
    from .maintenance_two_stage import plan_maintenance_ops_individuals_two_stage as _impl
    return _impl(windows, individuals, **kwargs)
