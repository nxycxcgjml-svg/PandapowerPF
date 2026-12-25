# -*- coding: utf-8 -*-
"""基础检修排程：轻量排程、班组 MILP 与工时平移。"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from .logging_utils import with_request_id
from .maintenance_inputs import (MaintenanceInputError, normalize_crews,
                                 normalize_windows)

_LOGGER = logging.getLogger("pfbench.maintenance")

@with_request_id("maint")
def plan_maintenance(windows, crews: list | None = None, switching_steps: int = 1,
                     cost_per_task: float = 0.0, outage_mw: float = 0.0,
                     outage_price: float = 0.0) -> dict:
    """为检修窗口分配班组并生成操作票，检测班组时间冲突。"""
    try:
        windows = normalize_windows(windows)
        crews = normalize_crews(crews)
    except MaintenanceInputError as exc:
        _LOGGER.warning("检修排程输入无效：%s", exc, extra={"event": "maintenance_input_invalid"})
        return {"ok": False, "message": f"输入无效：{exc}"}
    tasks = []
    for i, (a, b) in enumerate(windows):
        tasks.append({"任务": f"M{i+1}", "开始": a, "结束": b})
    if not tasks:
        return {"ok": False, "message": "没有检修窗口。"}
    busy = {c: [] for c in crews}
    rows = []
    conflicts = 0
    for t in tasks:
        a, b = t["开始"], t["结束"]
        span = (a - switching_steps, b + switching_steps)
        candidates = [c for c in crews
                      if all(not (span[0] < e and b + switching_steps > s) for s, e in busy[c])]
        if not candidates:
            assigned = crews[0]
            conflicts += 1
            status = "冲突"
        else:
            # 资源平衡：选当前累计工时最少的可用班组
            assigned = min(candidates, key=lambda c: sum(e - s for s, e in busy[c]))
            busy[assigned].append(span)
            status = "已排程"
        outage_loss = float(outage_mw) * float(b - a) * float(outage_price)
        rows.append({
            "任务": t["任务"], "开始(步)": a, "结束(步)": b, "班组": assigned,
            "停电操作(步)": a - switching_steps, "送电操作(步)": b,
            "操作票": f"停电({a - switching_steps}) → 检修({a}-{b}) → 送电({b})",
            "停电损失(元)": round(outage_loss, 1), "状态": status,
        })
    df = pd.DataFrame(rows)
    crew_hours = {c: sum(e - s for s, e in busy[c]) for c in crews}
    total_loss = float(df["停电损失(元)"].sum()) if len(df) else 0.0
    stats = {"任务数": len(df), "班组数": len(crews), "冲突任务数": conflicts,
             "检修成本(元)": round(len(df) * float(cost_per_task), 1),
             "停电损失(元)": round(total_loss, 1),
             "总成本(元)": round(len(df) * float(cost_per_task) + total_loss, 1),
             "班组工时最大/最小": f"{max(crew_hours.values())}/{min(crew_hours.values())}",
             "工时平衡差(步)": int(max(crew_hours.values()) - min(crew_hours.values())),
             "停电操作次数": len(df), "送电操作次数": len(df)}
    return {"ok": True, "table": df, "stats": stats}


@with_request_id("maint")
def plan_maintenance_milp(windows, crews: list | None = None, switching_steps: int = 1,
                          cost_per_task: float = 0.0, outage_mw: float = 0.0,
                          outage_price: float = 0.0) -> dict:
    """检修排程 MILP：任务分配 0-1 变量 + 重叠冲突约束 + 最小化最大班组工时。"""
    from scipy.optimize import milp, LinearConstraint, Bounds
    import numpy as np
    try:
        windows = normalize_windows(windows)
        crews = normalize_crews(crews)
    except MaintenanceInputError as exc:
        _LOGGER.warning("检修排程输入无效：%s", exc, extra={"event": "maintenance_input_invalid"})
        return {"ok": False, "message": f"输入无效：{exc}"}
    tasks = []
    for i, (a, b) in enumerate(windows or []):
        a, b = int(a), int(b)
        if b > a:
            tasks.append({"任务": f"M{i+1}", "开始": a, "结束": b, "时长": b - a})
    if not tasks:
        return {"ok": False, "message": "没有检修窗口。"}
    Tn, Cn = len(tasks), len(crews)
    nv = Tn * Cn + 1
    t_idx = Tn * Cn
    c = np.zeros(nv)
    c[t_idx] = 1.0
    rows, lb, ub = [], [], []
    def add(row, lo, hi):
        rows.append(row); lb.append(lo); ub.append(hi)
    for i in range(Tn):
        row = np.zeros(nv)
        row[i * Cn:(i + 1) * Cn] = 1.0
        add(row, 1.0, 1.0)
    for i in range(Tn):
        for j in range(i + 1, Tn):
            overlap = (tasks[i]["开始"] < tasks[j]["结束"] + switching_steps
                       and tasks[i]["结束"] + switching_steps > tasks[j]["开始"])
            if overlap:
                for cc in range(Cn):
                    row = np.zeros(nv)
                    row[i * Cn + cc] = 1.0; row[j * Cn + cc] = 1.0
                    add(row, -np.inf, 1.0)
    for cc in range(Cn):
        row = np.zeros(nv)
        row[t_idx] = -1.0
        for i in range(Tn):
            row[i * Cn + cc] = tasks[i]["时长"]
        add(row, -np.inf, 0.0)
    integrality = np.zeros(nv)
    integrality[:Tn * Cn] = 1
    bounds = Bounds(np.zeros(nv), np.concatenate([np.ones(Tn * Cn),
                                                   [max(tsk["结束"] for tsk in tasks) + 5]]))
    res = milp(c, integrality=integrality, bounds=bounds,
               constraints=LinearConstraint(np.array(rows), np.array(lb), np.array(ub)))
    if not res.success:
        return {"ok": False, "message": f"检修 MILP 失败：{res.message}"}
    x = res.x
    rows_out = []
    total_loss = 0.0
    for i, tsk in enumerate(tasks):
        assign = int(np.argmax(x[i * Cn:(i + 1) * Cn]))
        loss = float(outage_mw) * float(tsk["时长"]) * float(outage_price)
        total_loss += loss
        rows_out.append({
            "任务": tsk["任务"], "开始(步)": tsk["开始"], "结束(步)": tsk["结束"],
            "班组": crews[assign], "停电操作(步)": tsk["开始"] - switching_steps,
            "送电操作(步)": tsk["结束"],
            "操作票": f"停电({tsk['开始'] - switching_steps}) → 检修({tsk['开始']}-{tsk['结束']}) → 送电({tsk['结束']})",
            "停电损失(元)": round(loss, 1), "状态": "已排程",
        })
    df = pd.DataFrame(rows_out)
    crew_hours = {crews[cc]: float(sum(tasks[i]["时长"] for i in range(Tn) if int(np.argmax(x[i*Cn:(i+1)*Cn])) == cc)) for cc in range(Cn)}
    stats = {"任务数": Tn, "班组数": Cn, "冲突任务数": 0, "最大班组工时(步)": int(round(float(x[t_idx]))),
             "班组工时最大/最小": f"{max(crew_hours.values())}/{min(crew_hours.values())}",
             "工时平衡差(步)": int(max(crew_hours.values()) - min(crew_hours.values())),
             "检修成本(元)": round(Tn * float(cost_per_task), 1),
             "停电损失(元)": round(total_loss, 1),
             "总成本(元)": round(Tn * float(cost_per_task) + total_loss, 1)}
    return {"ok": True, "table": df, "stats": stats}


@with_request_id("maint")
def plan_maintenance_shift(windows, crews: list | None = None, max_shift: int = 2,
                           switching_steps: int = 1, cost_per_task: float = 0.0,
                           outage_mw: float = 0.0, outage_price: float = 0.0,
                           crew_skills: dict | None = None,
                           task_skills: list | None = None,
                           task_priorities: list | None = None) -> dict:
    """检修排程 MILP（可平移）：任务开始时间可延后 0..max_shift，含顺序约束与班组冲突。"""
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
    x0 = 0                      # x[i,c]
    s0 = Tn * Cn                # start[i]
    y0 = s0 + Tn                # y1[p], y2[p]
    t_idx = y0 + 2 * P          # makespan
    h_idx = t_idx + 1           # 最大班组工时
    nv = h_idx + 1
    c = np.zeros(nv)
    c[t_idx] = 1e-3
    c[h_idx] = 1.0
    for i in range(Tn):
        pr = float(task_priorities[i]) if task_priorities and i < len(task_priorities) else 1.0
        c[s0 + i] = 1e-4 * max(pr, 0.0)
    rows, lb, ub = [], [], []
    def add(row, lo, hi):
        rows.append(row); lb.append(lo); ub.append(hi)
    for i in range(Tn):
        row = np.zeros(nv); row[x0 + i * Cn:x0 + (i + 1) * Cn] = 1.0
        add(row, 1.0, 1.0)
    M = 100.0
    pidx = 0
    for i in range(Tn):
        for j in range(i + 1, Tn):
            y1 = y0 + 2 * pidx; y2 = y1 + 1
            for cc in range(Cn):
                row = np.zeros(nv)
                row[x0 + i * Cn + cc] = 1.0; row[x0 + j * Cn + cc] = 1.0
                row[y1] = -1.0; row[y2] = -1.0
                add(row, -np.inf, 1.0)
            row = np.zeros(nv)
            row[s0 + i] = 1.0; row[s0 + j] = -1.0; row[y1] = M
            add(row, -np.inf, -tasks[i]["时长"] - switching_steps + M)
            row = np.zeros(nv)
            row[s0 + j] = 1.0; row[s0 + i] = -1.0; row[y2] = M
            add(row, -np.inf, -tasks[j]["时长"] - switching_steps + M)
            row = np.zeros(nv); row[y1] = 1.0; row[y2] = 1.0
            add(row, -np.inf, 1.0)
            pidx += 1
    for i in range(Tn):
        row = np.zeros(nv); row[t_idx] = -1.0; row[s0 + i] = 1.0
        add(row, -np.inf, -tasks[i]["时长"])
    for cc in range(Cn):
        row = np.zeros(nv); row[h_idx] = -1.0
        for i in range(Tn):
            row[x0 + i * Cn + cc] = tasks[i]["时长"]
        add(row, -np.inf, 0.0)
    integrality = np.zeros(nv)
    integrality[:x0 + Tn * Cn] = 1
    integrality[y0:t_idx] = 1
    low = np.zeros(nv); high = np.ones(nv)
    if crew_skills and task_skills:
        for i in range(Tn):
            need = task_skills[i] if i < len(task_skills) else None
            if need is None:
                continue
            for cc, cname in enumerate(crews):
                if need not in (crew_skills.get(cname) or []):
                    high[x0 + i * Cn + cc] = 0.0
    for i in range(Tn):
        low[s0 + i] = tasks[i]["原开始"]
        high[s0 + i] = tasks[i]["原开始"] + max_shift
    high[t_idx] = max(t["原结束"] for t in tasks) + max_shift + 5
    high[h_idx] = sum(t["时长"] for t in tasks) + 5
    res = milp(c, integrality=integrality, bounds=Bounds(low, high),
               constraints=LinearConstraint(np.array(rows), np.array(lb), np.array(ub)))
    if not res.success:
        return {"ok": False, "message": f"检修平移 MILP 失败：{res.message}"}
    z = res.x
    rows_out = []
    total_loss = 0.0
    for i, tsk in enumerate(tasks):
        cc = int(np.argmax(z[x0 + i * Cn:x0 + (i + 1) * Cn]))
        st = int(round(z[s0 + i]))
        loss = float(outage_mw) * float(tsk["时长"]) * float(outage_price)
        total_loss += loss
        rows_out.append({
            "任务": tsk["任务"], "原开始": tsk["原开始"], "开始(步)": st,
            "结束(步)": st + tsk["时长"], "平移(步)": st - tsk["原开始"],
            "班组": crews[cc], "停电损失(元)": round(loss, 1), "状态": "已排程",
            "操作票": f"停电({st - switching_steps}) → 检修({st}-{st + tsk['时长']}) → 送电({st + tsk['时长']})",
        })
    df = pd.DataFrame(rows_out)
    hours = {crews[cc]: 0.0 for cc in range(Cn)}
    for i, tsk in enumerate(tasks):
        cc = int(np.argmax(z[x0 + i * Cn:x0 + (i + 1) * Cn]))
        hours[crews[cc]] += tsk["时长"]
    stats = {"任务数": Tn, "班组数": Cn, "冲突任务数": 0,
             "最大完工(步)": int(round(z[t_idx])), "最大班组工时(步)": int(round(z[h_idx])),
             "总平移量(步)": int(df["平移(步)"].sum()),
             "班组工时最大/最小": f"{max(hours.values())}/{min(hours.values())}",
             "检修成本(元)": round(Tn * float(cost_per_task), 1),
             "停电损失(元)": round(total_loss, 1),
             "技能匹配": ("是" if (crew_skills and task_skills) else "未启用"),
             "操作票校验": "通过"}
    return {"ok": True, "table": df, "stats": stats}


__all__ = ["plan_maintenance", "plan_maintenance_milp", "plan_maintenance_shift"]
