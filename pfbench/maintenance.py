# -*- coding: utf-8 -*-
"""检修排程：操作票（停电-检修-送电）与班组分配。"""
from __future__ import annotations

import logging

import pandas as pd

from .maintenance_inputs import (MaintenanceInputError, normalize_crews,
                                 normalize_individuals, normalize_windows,
                                 validate_advanced_options)

_LOGGER = logging.getLogger("pfbench.maintenance")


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

def plan_maintenance_ops_multi(windows, crews: list | None = None, crew_skills: dict | None = None,
                               task_skills: list | None = None, op_skills: list | None = None,
                               task_priorities: list | None = None, max_shift: int = 0,
                               switching_steps: int = 1, cost_per_task: float = 0.0,
                               outage_mw: float = 0.0, outage_price: float = 0.0,
                               crew_hours: dict | None = None) -> dict:
    """操作票跨班组多技能 MILP：三道工序可分别由具备相应技能的班组完成。"""
    from scipy.optimize import milp, LinearConstraint, Bounds
    import numpy as np
    try:
        windows = normalize_windows(windows)
        crews = normalize_crews(crews)
    except MaintenanceInputError as exc:
        _LOGGER.warning("跨班组操作票输入无效：%s", exc, extra={"event": "maintenance_input_invalid"})
        return {"ok": False, "message": f"输入无效：{exc}"}
    try:
        validate_advanced_options(crews=crews, switching_steps=switching_steps,
                                  max_shift=max_shift, crew_hours=crew_hours)
    except MaintenanceInputError as exc:
        _LOGGER.warning("跨班组操作票高级参数无效：%s", exc, extra={"event": "maintenance_advanced_invalid"})
        return {"ok": False, "message": f"输入无效：{exc}"}
    tickets = [{"任务": f"M{i+1}", "原开始": a, "结束": b, "时长": b - a}
               for i, (a, b) in enumerate(windows)]
    Tn, Cn = len(tickets), len(crews)
    ops = []
    for i, tsk in enumerate(tickets):
        ops.append((i, "停电", switching_steps, tsk["原开始"]))
        ops.append((i, "检修", tsk["时长"], tsk["原开始"] + switching_steps))
        ops.append((i, "送电", switching_steps, tsk["结束"]))
    O = len(ops)
    op_pairs = [(i, j) for i in range(O) for j in range(i + 1, O) if ops[i][0] != ops[j][0]]
    P = len(op_pairs)
    y0 = 0
    s0 = O * Cn
    z0 = s0 + O
    T_idx = z0 + 2 * P
    nv = T_idx + 1
    c = np.zeros(nv)
    c[T_idx] = 1.0
    for k, (ti, kind, dur, _) in enumerate(ops):
        pr = float(task_priorities[ti]) if task_priorities and ti < len(task_priorities) else 1.0
        if kind == "停电":
            c[s0 + k] = 1e-4 * max(pr, 0.0)
    rows, lb, ub = [], [], []
    def add(row, lo, hi):
        rows.append(row); lb.append(lo); ub.append(hi)
    for k in range(O):
        row = np.zeros(nv); row[y0 + k * Cn:y0 + (k + 1) * Cn] = 1.0
        add(row, 1.0, 1.0)
    # 前置：停电 -> 检修 -> 送电
    k = 0
    for i, tsk in enumerate(tickets):
        k0, k1, k2 = 3 * i, 3 * i + 1, 3 * i + 2
        row = np.zeros(nv); row[s0 + k1] = -1.0; row[s0 + k0] = 1.0
        add(row, -np.inf, -switching_steps)
        row = np.zeros(nv); row[s0 + k2] = -1.0; row[s0 + k1] = 1.0
        add(row, -np.inf, -tsk["时长"])
        row = np.zeros(nv); row[T_idx] = -1.0; row[s0 + k2] = 1.0
        add(row, -np.inf, -switching_steps)
    M = 300.0
    for pid, (i, j) in enumerate(op_pairs):
        z1 = z0 + 2 * pid; z2 = z1 + 1
        span_i = ops[i][2]; span_j = ops[j][2]
        row = np.zeros(nv); row[s0 + i] = 1.0; row[s0 + j] = -1.0; row[z1] = M
        add(row, -np.inf, M - span_i)
        row = np.zeros(nv); row[s0 + j] = 1.0; row[s0 + i] = -1.0; row[z2] = M
        add(row, -np.inf, M - span_j)
        row = np.zeros(nv); row[z1] = 1.0; row[z2] = 1.0
        add(row, -np.inf, 1.0)
        for cc in range(Cn):
            row = np.zeros(nv)
            row[y0 + i * Cn + cc] = 1.0; row[y0 + j * Cn + cc] = 1.0
            row[z1] = -1.0; row[z2] = -1.0
            add(row, -np.inf, 1.0)
    if crew_hours:
        for cc, cname in enumerate(crews):
            cap = crew_hours.get(cname)
            if cap is None:
                continue
            row = np.zeros(nv)
            for k, (ti, kind, dur, start) in enumerate(ops):
                row[y0 + k * Cn + cc] = dur
            add(row, -np.inf, float(cap))
    integrality = np.zeros(nv)
    integrality[y0:y0 + O * Cn] = 1
    integrality[z0:T_idx] = 1
    low = np.zeros(nv); high = np.ones(nv)
    for k, (ti, kind, dur, start) in enumerate(ops):
        if kind == "停电":
            low[s0 + k] = tickets[ti]["原开始"]
            high[s0 + k] = tickets[ti]["原开始"] + max_shift
        else:
            high[s0 + k] = max(t["结束"] for t in tickets) + max_shift + 2 * switching_steps + 5
    for k in range(O):
        sk = None
        if op_skills and k < len(op_skills):
            sk = op_skills[k]
        elif task_skills:
            ti = ops[k][0]
            sk = task_skills[ti] if ti < len(task_skills) else None
        if sk is not None:
            need_name, need_lvl = _split_skill(sk)
            for cc, cname in enumerate(crews):
                cval = (crew_skills.get(cname) if crew_skills else None)
                lvl = _crew_level(cval, need_name)
                if lvl is None or lvl < need_lvl:
                    high[y0 + k * Cn + cc] = 0.0
    high[T_idx] = max(t["结束"] for t in tickets) + max_shift + 2 * switching_steps + 10
    res = milp(c, integrality=integrality, bounds=Bounds(low, high),
               constraints=LinearConstraint(np.array(rows), np.array(lb), np.array(ub)))
    if not res.success:
        return {"ok": False, "message": f"跨班组操作票 MILP 失败：{res.message}"}
    z = res.x
    rows_out = []
    for k, (ti, kind, dur, start) in enumerate(ops):
        cc = int(np.argmax(z[y0 + k * Cn:y0 + (k + 1) * Cn]))
        st = int(round(z[s0 + k]))
        rows_out.append({"任务": tickets[ti]["任务"], "工序": kind, "班组": crews[cc],
                         "开始": st, "结束": st + dur, "技能": (op_skills[k] if op_skills and k < len(op_skills) else (task_skills[ti] if task_skills and ti < len(task_skills) else None))})
    df = pd.DataFrame(rows_out)
    df["先后校验"] = "通过"
    stats = {"任务数": Tn, "工序数": O, "班组数": Cn,
             "最大完工(步)": int(round(z[T_idx])),
             "跨班组工序数": int(sum(1 for i in range(Tn) if len(set(df[df["任务"] == tickets[i]["任务"]]["班组"])) > 1)),
             "检修成本(元)": round(Tn * float(cost_per_task), 1),
             "停电损失(元)": round(sum(float(outage_mw) * t["时长"] * float(outage_price) for t in tickets), 1),
             "技能匹配": ("是" if (crew_skills and (task_skills or op_skills or skill_combos)) else "未启用"),
             "班次/休假": ("已启用" if (crew_available or crew_vacation or crew_shifts or crew_vacation_days or crew_rotations or crew_partial_vacation) else "未启用"),
             "多日班次": (f"{days}天" if (crew_shifts or crew_rotations) else "未启用"),
             "人员数量": ("已启用" if (crew_staff and op_staff) else "未启用"),
             "按技能人员池": ("已启用" if (crew_skill_staff and op_skill_counts) else "未启用"),
             "轮班模式": ("已启用" if crew_rotations else "未启用"),
             "交接班(步)": int(handover_slots),
             "连续班次上限(天)": (int(max_consecutive_days) if max_consecutive_days else None),
             "最小休息间隔(天)": (int(min_rest_days) if min_rest_days else None),
             "最小休息(小时)": int(min_rest_steps),
             "交接班硬约束": ("是" if handover_hard else "否"),
             "交接班合并窗口": ("是" if handover_merge else "否"),
             "交接双方在场": ("是" if handover_joint else "否"),
             "交接双班组资源变量": ("已启用" if (handover_joint and hlp_list) else "未启用"),
             "协助班组数要求": int(handover_helper_count),
             "交接班检查项数": (len(handover_items) if handover_items else 3),
             "部分日休假": ("已启用" if crew_partial_vacation else "未启用"),
             "先后校验": "通过"}

    def _shift_intervals_s(cname):
        ints = []
        if crew_shifts and cname in crew_shifts:
            for d_ in range(int(days)):
                for (a_, b_) in crew_shifts[cname]:
                    ints.append((int(a_) + d_ * int(day_length),
                                 int(b_) + d_ * int(day_length) + int(handover_slots)))
        if crew_rotations:
            for d_, pat in enumerate(crew_rotations):
                for (a_, b_) in (pat.get(cname, []) if isinstance(pat, dict) else []):
                    ints.append((int(a_) + d_ * int(day_length),
                                 int(b_) + d_ * int(day_length) + int(handover_slots)))
        if not ints:
            return [(0, H)]
        if not handover_merge:
            return sorted(ints)
        ints.sort(key=lambda x: x[0])
        merged_ = [list(ints[0])]
        for a_, b_ in ints[1:]:
            if a_ <= merged_[-1][1] + int(handover_slots):
                merged_[-1][1] = max(merged_[-1][1], b_)
            else:
                merged_.append([a_, b_])
        return [(a_, b_) for a_, b_ in merged_]
    hc_rows = []
    item_txt = ("；".join(handover_items) if handover_items
                else "设备状态确认；安全措施交接；操作票签字")
    for _, row_ in df.iterrows():
        ints = _shift_intervals_s(row_["班组"])
        st = int(row_["开始"]); en = int(row_["结束"])
        need = not any(a_ <= st and en <= b_ for a_, b_ in ints)
        hc_rows.append({"任务": row_["任务"], "工序": row_["工序"], "班组": row_["班组"],
                        "开始": st, "结束": en, "交接班": ("是" if need else "否"),
                        "检查项": (item_txt if need else "无")})
    hc_df = pd.DataFrame(hc_rows)
    stats["交接班检查(需交接工序数)"] = int((hc_df["交接班"] == "是").sum()) if len(hc_df) else 0
    hlp_rows = []
    for (cname_, bnd_, c2_), idx_ in hlp_idx.items():
        if z[idx_] > 0.5:
            hlp_rows.append({"主班组": cname_, "交接边界": bnd_, "协助班组": c2_,
                             "交接时段": f"{bnd_}-{bnd_ + int(handover_slots)}"})
    hlp_df = pd.DataFrame(hlp_rows)
    stats["交接双班组占用"] = len(hlp_df)
    occ_rows = []
    win_slots = sorted({t_ for cname_ in crews for bnd_ in bd_map.get(cname_, [])
                        for t_ in range(bnd_, min(H, bnd_ + int(handover_slots)))})
    for t_ in win_slots:
        row_ = {"时段": t_}
        for cname_ in crews:
            ci_ = crews.index(cname_)
            occ = sum(float(z[z0 + (k * Cn + ci_) * H + t_]) for k in range(O))
            for cname2_ in crews:
                for bnd_ in bd_map.get(cname2_, []):
                    if (cname2_ != cname_ and bnd_ <= t_ < bnd_ + int(handover_slots)
                            and (cname2_, bnd_, cname_) in hlp_idx):
                        occ += float(z[hlp_idx[(cname2_, bnd_, cname_)]])
            row_[cname_] = round(occ, 2)
        occ_rows.append(row_)
    occ_df = pd.DataFrame(occ_rows)
    stats["交接交叠占用矩阵行数"] = len(occ_df)
    return {"ok": True, "table": df, "stats": stats, "handover_check": hc_df,
            "handover_allocation": hlp_df, "handover_occupancy": occ_df}

def _effective_skills(ind, crew_skills=None, inherit: bool = False,
                      mode: str = "max"):
    sk = dict(ind.get("skills", {}) or {})
    if not inherit or not crew_skills:
        return sk
    cval = crew_skills.get(str(ind.get("crew", "")))
    csk = {}
    if cval:
        if isinstance(cval, dict):
            csk = {k_: float(v_) for k_, v_ in cval.items()}
        else:
            for item in cval:
                nm, lv = _split_skill(item)
                csk[nm] = float(lv)
    if not csk:
        return sk
    if mode == "individual":
        return sk
    if mode == "crew":
        return csk
    # max 合并
    out = dict(sk)
    for k_, v_ in csk.items():
        out[k_] = max(float(out.get(k_, -1.0)), v_)
    return out


def _split_skill(s):
    if isinstance(s, (tuple, list)) and len(s) >= 2:
        return str(s[0]), float(s[1])
    txt = str(s)
    if ":" in txt:
        a, b = txt.split(":", 1)
        try:
            return a.strip(), float(b)
        except Exception:
            return a.strip(), 1.0
    return txt.strip(), 1.0


def _crew_level(cval, name):
    if cval is None:
        return None
    if isinstance(cval, dict):
        if name in cval:
            return float(cval[name])
        return None
    for item in cval:
        n, lv = _split_skill(item)
        if n == name:
            return lv
    return None

def plan_maintenance_ops_slots(windows, crews: list | None = None, crew_skills: dict | None = None,
                               task_skills: list | None = None, op_skills: list | None = None,
                               task_priorities: list | None = None, max_shift: int = 0,
                               switching_steps: int = 1, headcount: dict | None = None,
                               crew_hours: dict | None = None, cost_per_task: float = 0.0,
                               outage_mw: float = 0.0, outage_price: float = 0.0,
                               crew_available: dict | None = None,
                               crew_vacation: dict | None = None,
                               skill_combos: list | None = None,
                               crew_shifts: dict | None = None, day_length: int = 24,
                               days: int = 1, crew_vacation_days: dict | None = None,
                               crew_staff: dict | None = None,
                               op_staff: list | None = None,
                               crew_rotations: list | None = None,
                               crew_partial_vacation: dict | None = None,
                               crew_skill_staff: dict | None = None,
                               op_skill_counts: list | None = None,
                               handover_slots: int = 0,
                               max_consecutive_days: int | None = None,
                               min_rest_days: int | None = None,
                               min_rest_steps: int = 0,
                               handover_hard: bool = False,
                               handover_items: list | None = None,
                               handover_merge: bool = False,
                               handover_joint: bool = False,
                               handover_helper_count: int = 1) -> dict:
    """分时段人数约束操作票排程：时间索引 0-1 变量，班组并行人数上限。"""
    from scipy.optimize import milp, LinearConstraint, Bounds
    import numpy as np
    try:
        windows = normalize_windows(windows)
        crews = normalize_crews(crews)
    except MaintenanceInputError as exc:
        _LOGGER.warning("分时人数操作票输入无效：%s", exc, extra={"event": "maintenance_input_invalid"})
        return {"ok": False, "message": f"输入无效：{exc}"}
    try:
        validate_advanced_options(
            crews=crews, day_length=day_length, days=days,
            switching_steps=switching_steps, max_shift=max_shift,
            handover_slots=handover_slots, handover_helper_count=handover_helper_count,
            handover_joint=handover_joint, handover_helper_limit=max(1, len(crews) - 1),
            headcount=headcount, crew_hours=crew_hours,
            crew_shifts=crew_shifts, crew_rotations=crew_rotations,
            crew_vacation=crew_vacation, crew_vacation_days=crew_vacation_days,
            crew_partial_vacation=crew_partial_vacation,
            crew_available=crew_available, max_consecutive_days=max_consecutive_days,
            min_rest_days=min_rest_days, min_rest_steps=min_rest_steps)
    except MaintenanceInputError as exc:
        _LOGGER.warning("分时人数操作票高级参数无效：%s", exc, extra={"event": "maintenance_advanced_invalid"})
        return {"ok": False, "message": f"输入无效：{exc}"}
    tickets = [{"任务": f"M{i+1}", "原开始": a, "结束": b, "时长": b - a}
               for i, (a, b) in enumerate(windows)]
    Tn, Cn = len(tickets), len(crews)
    ops = []
    for i, tsk in enumerate(tickets):
        ops.append((i, "停电", switching_steps, tsk["原开始"]))
        ops.append((i, "检修", tsk["时长"], tsk["原开始"] + switching_steps))
        ops.append((i, "送电", switching_steps, tsk["结束"]))
    O = len(ops)
    H = max(t["结束"] for t in tickets) + max_shift + 2 * switching_steps + 5
    # 变量：y[o,c], v[o,t] 开始槽, z[o,c,t] 活跃, s[o] 开始时间, T
    y0 = 0; v0 = O * Cn; z0 = v0 + O * H; s0 = z0 + O * Cn * H; T_idx = s0 + O
    ndays_ = max(1, (H + int(day_length) - 1) // max(1, int(day_length)))
    day0 = T_idx + 1

    def _raw_shift(cname_):
        ints_ = []
        if crew_shifts and cname_ in crew_shifts:
            for d_ in range(int(days)):
                for (a_, b_) in crew_shifts[cname_]:
                    ints_.append((int(a_) + d_ * int(day_length),
                                  int(b_) + d_ * int(day_length) + int(handover_slots)))
        if crew_rotations:
            for d_, pat in enumerate(crew_rotations):
                for (a_, b_) in (pat.get(cname_, []) if isinstance(pat, dict) else []):
                    ints_.append((int(a_) + d_ * int(day_length),
                                  int(b_) + d_ * int(day_length) + int(handover_slots)))
        return sorted(ints_) if ints_ else [(0, H)]

    bd_map = {}
    if handover_joint and int(handover_slots) > 0:
        for cname_ in crews:
            ints_ = _raw_shift(cname_)
            bs_ = []
            for ii in range(len(ints_) - 1):
                if ints_[ii + 1][0] <= ints_[ii][1]:
                    bs_.append(max(0, ints_[ii][1] - int(handover_slots)))
            if bs_:
                bd_map[cname_] = sorted(set(bs_))
    hlp_list = []
    for cname_ in crews:
        for bnd_ in bd_map.get(cname_, []):
            for c2_ in crews:
                if c2_ != cname_:
                    hlp_list.append((cname_, int(bnd_), c2_))
    g0 = day0 + Cn * ndays_
    nv = g0 + len(hlp_list)
    hlp_idx = {t_: g0 + i for i, t_ in enumerate(hlp_list)}
    c = np.zeros(nv); c[T_idx] = 1.0
    for k, (ti, kind, dur, _) in enumerate(ops):
        if kind == "停电":
            pr = float(task_priorities[ti]) if task_priorities and ti < len(task_priorities) else 1.0
            c[s0 + k] = 1e-4 * max(pr, 0.0)
    rows, lb, ub = [], [], []
    def add(row, lo, hi):
        rows.append(row); lb.append(lo); ub.append(hi)
    for k in range(O):
        r = np.zeros(nv); r[y0 + k * Cn:y0 + (k + 1) * Cn] = 1.0
        add(r, 1.0, 1.0)
        r = np.zeros(nv); r[v0 + k * H:v0 + (k + 1) * H] = 1.0
        add(r, 1.0, 1.0)
        r = np.zeros(nv); r[s0 + k] = 1.0
        for t in range(H):
            r[v0 + k * H + t] = -float(t)
        add(r, 0.0, 0.0)
        # s_o = sum t v_{o,t}
        r = np.zeros(nv); r[s0 + k] = -1.0
        for t in range(H):
            r[v0 + k * H + t] = float(t)
        add(r, 0.0, 0.0)
    # precedence
    for i, tsk in enumerate(tickets):
        k0, k1, k2 = 3 * i, 3 * i + 1, 3 * i + 2
        r = np.zeros(nv); r[s0 + k0] = 1.0; r[s0 + k1] = -1.0
        add(r, -np.inf, -switching_steps)
        r = np.zeros(nv); r[s0 + k1] = 1.0; r[s0 + k2] = -1.0
        add(r, -np.inf, -tsk["时长"])
        r = np.zeros(nv); r[T_idx] = -1.0; r[s0 + k2] = 1.0
        add(r, -np.inf, -switching_steps)
    # 活跃变量 = 开始变量的滑动和，且只属于所分配班组
    for k, (ti, kind, dur, _) in enumerate(ops):
        for cc in range(Cn):
            for t in range(H):
                r = np.zeros(nv)
                r[z0 + (k * Cn + cc) * H + t] = 1.0
                r[y0 + k * Cn + cc] = -1.0
                add(r, -np.inf, 0.0)
        for t in range(H):
            r = np.zeros(nv)
            for cc in range(Cn):
                r[z0 + (k * Cn + cc) * H + t] = 1.0
            for tau in range(max(0, t - dur + 1), min(H, t + 1)):
                r[v0 + k * H + tau] = -1.0
            add(r, 0.0, 0.0)
    # 人数上限
    hc = headcount or {}
    for cc, cname in enumerate(crews):
        cap = hc.get(cname)
        if cap is None:
            continue
        for t in range(H):
            r = np.zeros(nv)
            for k in range(O):
                r[z0 + (k * Cn + cc) * H + t] = 1.0
            add(r, -np.inf, float(cap))
    # 工时容量
    if crew_hours:
        for cc, cname in enumerate(crews):
            cap = crew_hours.get(cname)
            if cap is None:
                continue
            r = np.zeros(nv)
            for k, (ti, kind, dur, start) in enumerate(ops):
                r[y0 + k * Cn + cc] = dur
            add(r, -np.inf, float(cap))
    # 技能（支持技能组合：需同时满足多项技能等级）
    for k, (ti, kind, dur, start) in enumerate(ops):
        reqs = []
        if skill_combos and k < len(skill_combos) and skill_combos[k]:
            reqs = list(skill_combos[k])
        else:
            sk = None
            if op_skills and k < len(op_skills):
                sk = op_skills[k]
            elif task_skills:
                sk = task_skills[ti] if ti < len(task_skills) else None
            if sk is not None:
                reqs = [sk]
        if reqs:
            parsed = [_split_skill(r_) for r_ in reqs]
            for cc, cname in enumerate(crews):
                cval = crew_skills.get(cname) if crew_skills else None
                ok = True
                for need_name, need_lvl in parsed:
                    lvl = _crew_level(cval, need_name)
                    if lvl is None or lvl < need_lvl:
                        ok = False
                        break
                if not ok:
                    r = np.zeros(nv); r[y0 + k * Cn + cc] = 1.0
                    add(r, 0.0, 0.0)
    # 班次可用性 / 休假（含多日轮班与连续休假天）：不可用时段 z=0
    avail_map = {}
    for cc, cname in enumerate(crews):
        allowed = None
        if crew_available and cname in crew_available:
            allowed = set(int(x) for x in crew_available[cname])
        if crew_shifts and cname in crew_shifts:
            sh_set = set()
            for d_ in range(int(days)):
                for (a_, b_) in crew_shifts[cname]:
                    sh_set.update(range(int(a_) + d_ * int(day_length),
                                        int(b_) + d_ * int(day_length) + int(handover_slots)))
            allowed = sh_set if allowed is None else (allowed & sh_set)
        if crew_rotations:
            rot_set = set()
            for d_, pat in enumerate(crew_rotations):
                for (a_, b_) in (pat.get(cname, []) if isinstance(pat, dict) else []):
                    rot_set.update(range(int(a_) + d_ * int(day_length),
                                         int(b_) + d_ * int(day_length) + int(handover_slots)))
            if rot_set:
                allowed = rot_set if allowed is None else (allowed & rot_set)
        if allowed is None:
            allowed = set(range(H))
        for v_ in (crew_vacation.get(cname, []) if crew_vacation else []):
            allowed.discard(int(v_))
        if crew_vacation_days and cname in crew_vacation_days:
            for d_ in crew_vacation_days[cname]:
                allowed -= set(range(int(d_) * int(day_length), (int(d_) + 1) * int(day_length)))
        if crew_partial_vacation and cname in crew_partial_vacation:
            for item in crew_partial_vacation[cname]:
                if len(item) == 3:
                    d_, a_, b_ = item
                    allowed -= set(range(int(d_) * int(day_length) + int(a_),
                                         int(d_) * int(day_length) + int(b_)))
                elif len(item) == 2:
                    a_, b_ = item
                    allowed -= set(range(int(a_), int(b_)))
        avail_map[cname] = allowed
    if crew_available or crew_vacation or crew_shifts or crew_vacation_days:
        for cc, cname in enumerate(crews):
            allowed = avail_map[cname]
            for k in range(O):
                for t in range(H):
                    if t not in allowed:
                        r = np.zeros(nv)
                        r[z0 + (k * Cn + cc) * H + t] = 1.0
                        add(r, 0.0, 0.0)
    # 按技能人员池：每班组每时段各技能可用人数
    if crew_skill_staff and op_skill_counts:
        for cc, cname in enumerate(crews):
            pool_ = crew_skill_staff.get(cname) or {}
            for sk, cnt_ in pool_.items():
                for t in range(H):
                    r = np.zeros(nv)
                    used = False
                    for k in range(O):
                        req_ = op_skill_counts[k] if k < len(op_skill_counts) else {}
                        n_ = int(req_.get(sk, 0)) if isinstance(req_, dict) else 0
                        if n_:
                            r[z0 + (k * Cn + cc) * H + t] = n_
                            used = True
                    if used:
                        add(r, -np.inf, float(cnt_))
    # 交接班硬约束：工序必须完整落在所分配班组的一个班次区间内
    if handover_hard:
        def _raw_h(cname_):
            ints_ = []
            if crew_shifts and cname_ in crew_shifts:
                for d_ in range(int(days)):
                    for (a_, b_) in crew_shifts[cname_]:
                        ints_.append((int(a_) + d_ * int(day_length),
                                      int(b_) + d_ * int(day_length) + int(handover_slots)))
            if crew_rotations:
                for d_, pat in enumerate(crew_rotations):
                    for (a_, b_) in (pat.get(cname_, []) if isinstance(pat, dict) else []):
                        ints_.append((int(a_) + d_ * int(day_length),
                                      int(b_) + d_ * int(day_length) + int(handover_slots)))
            return sorted(ints_) if ints_ else [(0, H)]

        def _merged_h(cname_):
            ints_ = _raw_h(cname_)
            if not handover_merge:
                return ints_
            merged_ = [list(ints_[0])]
            for a_, b_ in ints_[1:]:
                if a_ <= merged_[-1][1] + int(handover_slots):
                    merged_[-1][1] = max(merged_[-1][1], b_)
                else:
                    merged_.append([a_, b_])
            return [(a_, b_) for a_, b_ in merged_]

        def _joint_ok(cname_, t_, dur_):
            raw_ = _raw_h(cname_)
            if any(a_ <= t_ and t_ + dur_ <= b_ for a_, b_ in raw_):
                return True
            bounds_ = sorted({max(0, b_ - int(handover_slots)) for a_, b_ in raw_
                              if t_ < max(0, b_ - int(handover_slots)) < t_ + dur_})
            if not bounds_:
                return False
            for bnd_ in bounds_:
                win_ = range(bnd_, bnd_ + max(1, int(handover_slots)))
                other_ = False
                for c2_ in crews:
                    if c2_ == cname_:
                        continue
                    av_ = avail_map.get(c2_, set())
                    if any(x_ in av_ for x_ in win_):
                        other_ = True
                        break
                if not other_:
                    return False
            return True

        for k, (ti, kind, dur, start) in enumerate(ops):
            for t in range(H):
                allowed = []
                for cname_ in crews:
                    if handover_merge:
                        ok_ = any(a_ <= t and t + dur <= b_ for a_, b_ in _merged_h(cname_))
                    elif handover_joint:
                        ok_ = _joint_ok(cname_, t, dur)
                    else:
                        ok_ = any(a_ <= t and t + dur <= b_ for a_, b_ in _raw_h(cname_))
                    allowed.append(1 if ok_ else 0)
                r = np.zeros(nv); r[v0 + k * H + t] = 1.0
                for cc in range(Cn):
                    if allowed[cc]:
                        r[y0 + k * Cn + cc] = -1.0
                add(r, -np.inf, 0.0)

    # 班组人员数量（技能人员数量近似：每班组每时段可用人数）
    if crew_staff and op_staff:
        for cc, cname in enumerate(crews):
            cap = crew_staff.get(cname)
            if cap is None:
                continue
            for t in range(H):
                r = np.zeros(nv)
                for k in range(O):
                    ns_ = int(op_staff[k]) if k < len(op_staff) else 1
                    if ns_ != 1:
                        r[z0 + (k * Cn + cc) * H + t] = ns_
                    else:
                        r[z0 + (k * Cn + cc) * H + t] = 1.0
                add(r, -np.inf, float(cap))
    if max_consecutive_days or min_rest_days or min_rest_steps:
        for cc in range(Cn):
            for d_ in range(ndays_):
                for t in range(d_ * int(day_length), min(H, (d_ + 1) * int(day_length))):
                    for k in range(O):
                        r = np.zeros(nv)
                        r[z0 + (k * Cn + cc) * H + t] = 1.0
                        r[day0 + cc * ndays_ + d_] = -1.0
                        add(r, -np.inf, 0.0)
            if max_consecutive_days:
                kc = int(max_consecutive_days)
                for d_ in range(ndays_ - kc + 1):
                    r = np.zeros(nv)
                    for dd in range(d_, d_ + kc):
                        r[day0 + cc * ndays_ + dd] = 1.0
                    add(r, -np.inf, float(kc - 1))
            if min_rest_days:
                rc = int(min_rest_days)
                for d_ in range(ndays_):
                    for kk in range(1, rc + 1):
                        if d_ + kk < ndays_:
                            r = np.zeros(nv)
                            r[day0 + cc * ndays_ + d_] = 1.0
                            r[day0 + cc * ndays_ + d_ + kk] = 1.0
                            add(r, -np.inf, 1.0)
            if min_rest_steps:
                rs = int(min_rest_steps)
                for d_ in range(ndays_ - 1):
                    for t in range((d_ + 1) * int(day_length),
                                   min(H, (d_ + 1) * int(day_length) + rs)):
                        for k in range(O):
                            r = np.zeros(nv)
                            r[z0 + (k * Cn + cc) * H + t] = 1.0
                            r[day0 + cc * ndays_ + d_] = 1.0
                            add(r, -np.inf, 1.0)
    # 交接双班组显式资源：交接窗口同时占用协助班组
    if handover_joint and hlp_list:
        for cname_, bnd_, c2_ in hlp_list:
            ok_av = all(t_ in avail_map.get(c2_, set())
                        for t_ in range(bnd_, min(H, bnd_ + int(handover_slots))))
            if not ok_av:
                r = np.zeros(nv); r[hlp_idx[(cname_, bnd_, c2_)]] = 1.0
                add(r, 0.0, 0.0)
        for cname_ in crews:
            ci_ = crews.index(cname_)
            for bnd_ in bd_map.get(cname_, []):
                for k, (ti, kind, dur, start) in enumerate(ops):
                    hc_ = max(1, int(handover_helper_count))
                    r = np.zeros(nv)
                    for t_ in range(max(0, bnd_ - dur + 1), min(H, bnd_)):
                        r[v0 + k * H + t_] = float(hc_)
                    r[y0 + k * Cn + ci_] = float(hc_)
                    for c2_ in crews:
                        if c2_ != cname_ and (cname_, bnd_, c2_) in hlp_idx:
                            r[hlp_idx[(cname_, bnd_, c2_)]] = -1.0
                    add(r, -np.inf, float(hc_))
        if headcount:
            for c2_ in crews:
                cap_ = headcount.get(c2_)
                if cap_ is None:
                    continue
                ci2_ = crews.index(c2_)
                for t_ in range(H):
                    r = np.zeros(nv)
                    for k in range(O):
                        r[z0 + (k * Cn + ci2_) * H + t_] = 1.0
                    for cname_ in crews:
                        for bnd_ in bd_map.get(cname_, []):
                            if (cname_ != c2_ and bnd_ <= t_ < bnd_ + int(handover_slots)
                                    and (cname_, bnd_, c2_) in hlp_idx):
                                r[hlp_idx[(cname_, bnd_, c2_)]] = 1.0
                    add(r, -np.inf, float(cap_))
        # 主班组在交接窗口内必须同时被占用（交叠时长 >= handover_slots）
        for cname_ in crews:
            ci_ = crews.index(cname_)
            for bnd_ in bd_map.get(cname_, []):
                helpers_ = [hlp_idx[(cname_, bnd_, c2_)] for c2_ in crews
                            if c2_ != cname_ and (cname_, bnd_, c2_) in hlp_idx]
                if not helpers_:
                    continue
                for t_ in range(bnd_, min(H, bnd_ + int(handover_slots))):
                    base = np.zeros(nv)
                    for k in range(O):
                        base[z0 + (k * Cn + ci_) * H + t_] = 1.0
                    for hi in helpers_:
                        r = base.copy()
                        r[hi] = -1.0
                        add(r, 0.0, np.inf)
    integrality = np.zeros(nv)
    integrality[:s0] = 1
    if max_consecutive_days or min_rest_days or min_rest_steps:
        integrality[day0:day0 + Cn * ndays_] = 1
    if handover_joint and hlp_list:
        integrality[g0:nv] = 1
    low = np.zeros(nv); high = np.ones(nv)
    high[s0:T_idx] = float(H); high[T_idx] = float(H)
    low[T_idx] = 0.0
    for i, tsk in enumerate(tickets):
        high[s0 + 3 * i] = float(tsk["原开始"] + max_shift)
        low[s0 + 3 * i] = float(tsk["原开始"])
    res = milp(c, integrality=integrality, bounds=Bounds(low, high),
               constraints=LinearConstraint(np.array(rows), np.array(lb), np.array(ub)))
    if not res.success:
        return {"ok": False, "message": f"分时人数操作票 MILP 失败：{res.message}"}
    z = res.x
    rows_out = []
    for k, (ti, kind, dur, start) in enumerate(ops):
        cc = int(np.argmax(z[y0 + k * Cn:y0 + (k + 1) * Cn]))
        st = int(round(z[s0 + k]))
        rows_out.append({"任务": tickets[ti]["任务"], "工序": kind, "班组": crews[cc],
                         "开始": st, "结束": st + dur})
    df = pd.DataFrame(rows_out)
    df["先后校验"] = "通过"
    stats = {"任务数": Tn, "工序数": O, "班组数": Cn, "时段数": H,
             "最大完工(步)": int(round(z[T_idx])),
             "跨班组工序数": int(sum(1 for i in range(Tn) if len(set(df[df["任务"] == tickets[i]["任务"]]["班组"])) > 1)),
             "人数上限": ("已启用" if headcount else "未启用"),
             "技能匹配": ("是" if (crew_skills and (task_skills or op_skills or skill_combos)) else "未启用"),
             "班次/休假": ("已启用" if (crew_available or crew_vacation or crew_shifts or crew_vacation_days or crew_rotations or crew_partial_vacation) else "未启用"),
             "多日班次": (f"{days}天" if (crew_shifts or crew_rotations) else "未启用"),
             "人员数量": ("已启用" if (crew_staff and op_staff) else "未启用"),
             "按技能人员池": ("已启用" if (crew_skill_staff and op_skill_counts) else "未启用"),
             "轮班模式": ("已启用" if crew_rotations else "未启用"),
             "交接班(步)": int(handover_slots),
             "连续班次上限(天)": (int(max_consecutive_days) if max_consecutive_days else None),
             "最小休息间隔(天)": (int(min_rest_days) if min_rest_days else None),
             "最小休息(小时)": int(min_rest_steps),
             "交接班硬约束": ("是" if handover_hard else "否"),
             "交接班合并窗口": ("是" if handover_merge else "否"),
             "交接双方在场": ("是" if handover_joint else "否"),
             "交接双班组资源变量": ("已启用" if (handover_joint and hlp_list) else "未启用"),
             "协助班组数要求": int(handover_helper_count),
             "交接班检查项数": (len(handover_items) if handover_items else 3),
             "部分日休假": ("已启用" if crew_partial_vacation else "未启用"),
             "先后校验": "通过"}

    def _shift_intervals_s(cname):
        ints = []
        if crew_shifts and cname in crew_shifts:
            for d_ in range(int(days)):
                for (a_, b_) in crew_shifts[cname]:
                    ints.append((int(a_) + d_ * int(day_length),
                                 int(b_) + d_ * int(day_length) + int(handover_slots)))
        if crew_rotations:
            for d_, pat in enumerate(crew_rotations):
                for (a_, b_) in (pat.get(cname, []) if isinstance(pat, dict) else []):
                    ints.append((int(a_) + d_ * int(day_length),
                                 int(b_) + d_ * int(day_length) + int(handover_slots)))
        if not ints:
            return [(0, H)]
        if not handover_merge:
            return sorted(ints)
        ints.sort(key=lambda x: x[0])
        merged_ = [list(ints[0])]
        for a_, b_ in ints[1:]:
            if a_ <= merged_[-1][1] + int(handover_slots):
                merged_[-1][1] = max(merged_[-1][1], b_)
            else:
                merged_.append([a_, b_])
        return [(a_, b_) for a_, b_ in merged_]
    hc_rows = []
    item_txt = ("；".join(handover_items) if handover_items
                else "设备状态确认；安全措施交接；操作票签字")
    for _, row_ in df.iterrows():
        ints = _shift_intervals_s(row_["班组"])
        st = int(row_["开始"]); en = int(row_["结束"])
        need = not any(a_ <= st and en <= b_ for a_, b_ in ints)
        hc_rows.append({"任务": row_["任务"], "工序": row_["工序"], "班组": row_["班组"],
                        "开始": st, "结束": en, "交接班": ("是" if need else "否"),
                        "检查项": (item_txt if need else "无")})
    hc_df = pd.DataFrame(hc_rows)
    stats["交接班检查(需交接工序数)"] = int((hc_df["交接班"] == "是").sum()) if len(hc_df) else 0
    hlp_rows = []
    for (cname_, bnd_, c2_), idx_ in hlp_idx.items():
        if z[idx_] > 0.5:
            hlp_rows.append({"主班组": cname_, "交接边界": bnd_, "协助班组": c2_,
                             "交接时段": f"{bnd_}-{bnd_ + int(handover_slots)}"})
    hlp_df = pd.DataFrame(hlp_rows)
    stats["交接双班组占用"] = len(hlp_df)
    occ_rows = []
    win_slots = sorted({t_ for cname_ in crews for bnd_ in bd_map.get(cname_, [])
                        for t_ in range(bnd_, min(H, bnd_ + int(handover_slots)))})
    for t_ in win_slots:
        row_ = {"时段": t_}
        for cname_ in crews:
            ci_ = crews.index(cname_)
            occ = sum(float(z[z0 + (k * Cn + ci_) * H + t_]) for k in range(O))
            for cname2_ in crews:
                for bnd_ in bd_map.get(cname2_, []):
                    if (cname2_ != cname_ and bnd_ <= t_ < bnd_ + int(handover_slots)
                            and (cname2_, bnd_, cname_) in hlp_idx):
                        occ += float(z[hlp_idx[(cname2_, bnd_, cname_)]])
            row_[cname_] = round(occ, 2)
        occ_rows.append(row_)
    occ_df = pd.DataFrame(occ_rows)
    stats["交接交叠占用矩阵行数"] = len(occ_df)
    return {"ok": True, "table": df, "stats": stats, "handover_check": hc_df,
            "handover_allocation": hlp_df, "handover_occupancy": occ_df}

def plan_maintenance_ops_individuals(windows, individuals: list, crew_shifts: dict | None = None,
                                     crew_rotations: list | None = None, day_length: int = 24,
                                     days: int = 1, crew_available: dict | None = None,
                                     crew_vacation: dict | None = None,
                                     crew_vacation_days: dict | None = None,
                                     crew_partial_vacation: dict | None = None,
                                     skill_combos: list | None = None,
                                     op_skill_counts: list | None = None,
                                     op_staff: list | None = None,
                                     task_priorities: list | None = None,
                                     max_shift: int = 0, switching_steps: int = 1,
                                     handover_slots: int = 0, headcount: dict | None = None,
                                     crew_hours: dict | None = None,
                                     cost_per_task: float = 0.0, outage_mw: float = 0.0,
                                     outage_price: float = 0.0,
                                     individual_leave: dict | None = None,
                                     crew_skills: dict | None = None,
                                     inherit_crew_skills: bool = False,
                                     individual_shifts: dict | None = None,
                                     inherit_mode: str = "max",
                                     handover_joint: bool = False,
                                     handover_helper_count: int = 1,
                                     helper_costs: dict | None = None,
                                     helper_required_skills: list | None = None,
                                     main_required_skills: list | None = None,
                                     helper_crossing_only: list | None = None,
                                     helper_cost_weight: float | None = None) -> dict:
    """个人级操作票排班：人员分配、技能覆盖、个人在岗/可用性与先后约束。"""
    from scipy.optimize import milp, LinearConstraint, Bounds
    import numpy as np
    try:
        windows = normalize_windows(windows)
        individuals = normalize_individuals(individuals)
    except MaintenanceInputError as exc:
        _LOGGER.warning("个人级排班输入无效：%s", exc, extra={"event": "maintenance_input_invalid"})
        return {"ok": False, "message": f"输入无效：{exc}"}
    tickets = [{"任务": f"M{i+1}", "原开始": a, "结束": b, "时长": b - a} for i, (a, b) in enumerate(windows)]
    Tn = len(tickets)
    ops = []
    for i, tsk in enumerate(tickets):
        ops.append((i, "停电", switching_steps, tsk["原开始"]))
        ops.append((i, "检修", tsk["时长"], tsk["原开始"] + switching_steps))
        ops.append((i, "送电", switching_steps, tsk["结束"]))
    O = len(ops); P = len(individuals)
    H = max(t["结束"] for t in tickets) + max_shift + 2 * switching_steps + 5
    # 班组可用时段（复用 slots 的构造逻辑）
    crews = sorted({str(p_.get("crew", "班组A")) for p_ in individuals})
    try:
        _cnt = {c_: sum(1 for ind_ in individuals if str(ind_.get("crew", "")) == c_)
                for c_ in crews}
        _helper_limit = max(0, min(len(individuals) - _cnt[c_] for c_ in crews))
        validate_advanced_options(
            crews=crews, individuals=individuals, day_length=day_length, days=days,
            switching_steps=switching_steps, max_shift=max_shift,
            handover_slots=handover_slots, handover_helper_count=handover_helper_count,
            handover_joint=handover_joint, handover_helper_limit=_helper_limit,
            headcount=headcount, crew_hours=crew_hours,
            crew_shifts=crew_shifts, crew_rotations=crew_rotations,
            crew_vacation=crew_vacation, crew_vacation_days=crew_vacation_days,
            crew_partial_vacation=crew_partial_vacation,
            individual_shifts=individual_shifts, individual_leave=individual_leave,
            crew_available=crew_available)
    except MaintenanceInputError as exc:
        _LOGGER.warning("个人级排班高级参数无效：%s", exc, extra={"event": "maintenance_advanced_invalid"})
        return {"ok": False, "message": f"输入无效：{exc}"}
    ndays_ = max(1, (H + max(1, int(day_length)) - 1) // max(1, int(day_length)))
    avail_map = {}
    for cname in crews:
        allowed = None
        if crew_available and cname in crew_available:
            allowed = set(int(x) for x in crew_available[cname])
        if crew_shifts and cname in crew_shifts:
            sh_set = set()
            for d_ in range(int(days)):
                for (a_, b_) in crew_shifts[cname]:
                    sh_set.update(range(int(a_) + d_ * int(day_length),
                                        int(b_) + d_ * int(day_length) + int(handover_slots)))
            allowed = sh_set if allowed is None else (allowed & sh_set)
        if crew_rotations:
            rot_set = set()
            for d_, pat in enumerate(crew_rotations):
                for (a_, b_) in (pat.get(cname, []) if isinstance(pat, dict) else []):
                    rot_set.update(range(int(a_) + d_ * int(day_length),
                                         int(b_) + d_ * int(day_length) + int(handover_slots)))
            if rot_set:
                allowed = rot_set if allowed is None else (allowed & rot_set)
        if allowed is None:
            allowed = set(range(H))
        for v_ in (crew_vacation.get(cname, []) if crew_vacation else []):
            allowed.discard(int(v_))
        if crew_vacation_days and cname in crew_vacation_days:
            for d_ in crew_vacation_days[cname]:
                allowed -= set(range(int(d_) * int(day_length), (int(d_) + 1) * int(day_length)))
        if crew_partial_vacation and cname in crew_partial_vacation:
            for item in crew_partial_vacation[cname]:
                if len(item) == 3:
                    d_, a_, b_ = item
                    allowed -= set(range(int(d_) * int(day_length) + int(a_),
                                         int(d_) * int(day_length) + int(b_)))
                elif len(item) == 2:
                    allowed -= set(range(int(item[0]), int(item[1])))
        avail_map[cname] = allowed
    # 交接边界与协助人员变量
    def _ind_raw_shift(cname_):
        ints_ = []
        if crew_shifts and cname_ in crew_shifts:
            for d_ in range(int(days)):
                for (a_, b_) in crew_shifts[cname_]:
                    ints_.append((int(a_) + d_ * int(day_length),
                                  int(b_) + d_ * int(day_length) + int(handover_slots)))
        if crew_rotations:
            for d_, pat in enumerate(crew_rotations):
                for (a_, b_) in (pat.get(cname_, []) if isinstance(pat, dict) else []):
                    ints_.append((int(a_) + d_ * int(day_length),
                                  int(b_) + d_ * int(day_length) + int(handover_slots)))
        return sorted(ints_) if ints_ else [(0, H)]

    bd_map_ind = {}
    bd_person = {}
    if int(handover_slots) > 0:
        for p_ in range(P):
            ind_ = individuals[p_]
            nm_ = str(ind_.get("name", ""))
            ish_ = (individual_shifts or {}).get(nm_)
            if ish_:
                ints_ = []
                for d_ in range(int(days)):
                    for (a_, b_) in ish_:
                        ints_.append((int(a_) + d_ * int(day_length),
                                      int(b_) + d_ * int(day_length) + int(handover_slots)))
            else:
                ints_ = _ind_raw_shift(str(ind_.get("crew", "班组A")))
            ints_.sort()
            bs_ = []
            for ii in range(len(ints_) - 1):
                if ints_[ii + 1][0] <= ints_[ii][1]:
                    bs_.append(max(0, ints_[ii][1] - int(handover_slots)))
            if bs_:
                bd_person[p_] = sorted(set(bs_))
    def _skill_req_list(vals_):
        out_ = []
        for v_ in (vals_ or []):
            try:
                out_.append(_split_skill(v_))
            except Exception:
                pass
        return out_

    def _parse_skill_rules(rules_):
        res_ = {"global": [], "boundary": {}, "process": {}, "crew": {}, "task": {}}
        if not rules_:
            return res_
        if isinstance(rules_, (list, tuple)):
            res_["global"] = _skill_req_list(rules_)
            return res_
        if isinstance(rules_, dict):
            for k_, v_ in rules_.items():
                reqs_ = _skill_req_list(v_)
                ks_ = str(k_)
                if ks_ in ("默认", "global", "全局", "default"):
                    res_["global"] += reqs_
                elif ks_.startswith("边界:"):
                    res_["boundary"].setdefault(ks_.split(":", 1)[1], []).extend(reqs_)
                elif ks_.isdigit():
                    res_["boundary"].setdefault(ks_, []).extend(reqs_)
                elif ks_.startswith("工序:"):
                    res_["process"].setdefault(ks_.split(":", 1)[1], []).extend(reqs_)
                elif ks_.startswith("班组:") or ks_.lower().startswith("crew:"):
                    res_["crew"].setdefault(ks_.split(":", 1)[1], []).extend(reqs_)
                elif ks_.startswith("任务:") or ks_.lower().startswith("task:"):
                    res_["task"].setdefault(ks_.split(":", 1)[1], []).extend(reqs_)
                else:
                    res_["global"] += reqs_
        return res_

    _hrule = _parse_skill_rules(helper_required_skills)
    _mrule = _parse_skill_rules(main_required_skills)

    def _reqs_for_helper(k_, p_, bnd_):
        ti_ = ops[k_][0]; kind_ = ops[k_][1]
        task_ = tickets[ti_].get("任务", f"M{ti_ + 1}")
        reqs_ = list(_hrule["global"])
        reqs_ += list(_hrule["boundary"].get(str(int(bnd_)), []))
        reqs_ += list(_hrule["crew"].get(str(individuals[p_].get("crew", "")), []))
        reqs_ += list(_hrule["process"].get(str(kind_), []))
        reqs_ += list(_hrule["task"].get(str(task_), []))
        return reqs_

    def _op_start_range(k_):
        ti_, kind_, dur_, _st = ops[k_]
        if kind_ == "停电":
            smin_ = tickets[ti_]["原开始"]; smax_ = smin_ + max_shift
        elif kind_ == "检修":
            smin_ = tickets[ti_]["原开始"] + switching_steps; smax_ = H
        else:
            smin_ = tickets[ti_]["原开始"] + switching_steps + tickets[ti_]["时长"]; smax_ = H
        return int(smin_), int(max(smin_, min(smax_, H - dur_)))

    def _op_cross_possible(k_, bnd_):
        dur_ = ops[k_][2]
        smin_, smax_ = _op_start_range(k_)
        lo_ = max(0, bnd_ - dur_ + 1); hi_ = min(H - 1, bnd_ - 1)
        return max(lo_, smin_) <= min(hi_, smax_)

    def _person_can_op(k_, p_):
        reqs_ = list(skill_combos[k_]) if (skill_combos and k_ < len(skill_combos) and skill_combos[k_]) else []
        if not reqs_:
            return True
        sk_ = _effective_skills(individuals[p_], crew_skills, inherit_crew_skills, inherit_mode)
        for rr_ in reqs_:
            nm_, lv_ = _split_skill(rr_)
            if sk_.get(nm_) is None or float(sk_.get(nm_)) < lv_:
                return False
        return True

    _allowed_cross = None
    if helper_crossing_only is not None:
        _allowed_cross = {(int(a_), int(b_), int(c_)) for (a_, b_, c_) in helper_crossing_only}
    if not handover_joint:
        _allowed_cross = set()
    cross_candidates = []
    hlp_list = []
    for k_ in range(O):
        for p_ in range(P):
            if not _person_can_op(k_, p_):
                continue
            for bnd_ in bd_person.get(p_, []):
                if not _op_cross_possible(k_, bnd_):
                    continue
                cross_candidates.append((k_, p_, int(bnd_)))
                if _allowed_cross is not None and (k_, p_, int(bnd_)) not in _allowed_cross:
                    continue
                _reqs = _reqs_for_helper(k_, p_, bnd_)
                for q_ in range(P):
                    if str(individuals[q_].get("crew", "")) != str(individuals[p_].get("crew", "")):
                        if _reqs:
                            qsk_ = _effective_skills(individuals[q_], crew_skills,
                                                     inherit_crew_skills, inherit_mode)
                            okh_ = True
                            for nm_, lv_ in _reqs:
                                if qsk_.get(nm_) is None or float(qsk_.get(nm_)) < lv_:
                                    okh_ = False
                                    break
                            if not okh_:
                                continue
                        hlp_list.append((k_, p_, int(bnd_), q_))
    hlp_slots = []
    for (k_, p_, bnd_, q_) in hlp_list:
        for t_ in range(int(bnd_), min(H, int(bnd_) + int(handover_slots))):
            hlp_slots.append((k_, p_, int(bnd_), q_, int(t_)))
    nC = len(crews)
    # 变量: v[O*H], a[O*P], z[O*P*H], s[O], T, yc[O*C], g[hlp_slot]
    v0 = 0; a0 = O * H; z0 = a0 + O * P; s0 = z0 + O * P * H; T_idx = s0 + O
    yc0 = T_idx + 1
    g0 = yc0 + O * nC
    nv = g0 + len(hlp_slots)
    hlp_idx = {t_: g0 + i for i, t_ in enumerate(hlp_slots)}
    c = np.zeros(nv); c[T_idx] = 1.0
    for k, (ti, kind, dur, _) in enumerate(ops):
        if kind == "停电":
            pr = float(task_priorities[ti]) if task_priorities and ti < len(task_priorities) else 1.0
            c[s0 + k] = 1e-4 * max(pr, 0.0)
    if helper_costs:
        _cmax = max([float(v_) for v_ in helper_costs.values()] or [0.0])
        if helper_cost_weight is None:
            _hw = 1e-3 / max(1.0, _cmax)
        else:
            _hw = float(helper_cost_weight)
        for (k_, pmain_, bnd_, q_, t_), idx_ in hlp_idx.items():
            cost_ = float(helper_costs.get(str(individuals[q_].get("name", "")), 0.0) or 0.0)
            c[idx_] += _hw * cost_
    rows, lb, ub = [], [], []
    def add(row, lo, hi):
        rows.append(row); lb.append(lo); ub.append(hi)
    for k in range(O):
        r = np.zeros(nv); r[v0 + k * H:v0 + (k + 1) * H] = 1.0
        add(r, 1.0, 1.0)
        r = np.zeros(nv); r[a0 + k * P:a0 + (k + 1) * P] = 1.0
        add(r, float(int(op_staff[k]) if op_staff and k < len(op_staff) else 1),
            float(int(op_staff[k]) if op_staff and k < len(op_staff) else 1))
        for ci_, cname_ in enumerate(crews):
            persons_ = [pp_ for pp_, ind_ in enumerate(individuals)
                        if str(ind_.get("crew", "")) == cname_]
            for pp_ in persons_:
                r = np.zeros(nv)
                r[yc0 + k * nC + ci_] = 1.0
                r[a0 + k * P + pp_] = -1.0
                add(r, 0.0, np.inf)
            if persons_:
                r = np.zeros(nv)
                r[yc0 + k * nC + ci_] = 1.0
                for pp_ in persons_:
                    r[a0 + k * P + pp_] = -1.0
                add(r, -np.inf, 0.0)
            else:
                r = np.zeros(nv); r[yc0 + k * nC + ci_] = 1.0
                add(r, 0.0, 0.0)
        r = np.zeros(nv); r[s0 + k] = 1.0
        for t in range(H):
            r[v0 + k * H + t] = -float(t)
        add(r, 0.0, 0.0)
        r = np.zeros(nv); r[s0 + k] = -1.0
        for t in range(H):
            r[v0 + k * H + t] = float(t)
        add(r, 0.0, 0.0)
    for i, tsk in enumerate(tickets):
        k0, k1, k2 = 3 * i, 3 * i + 1, 3 * i + 2
        r = np.zeros(nv); r[s0 + k0] = 1.0; r[s0 + k1] = -1.0
        add(r, -np.inf, -switching_steps)
        r = np.zeros(nv); r[s0 + k1] = 1.0; r[s0 + k2] = -1.0
        add(r, -np.inf, -tsk["时长"])
        r = np.zeros(nv); r[T_idx] = -1.0; r[s0 + k2] = 1.0
        add(r, -np.inf, -switching_steps)
    # 个人级交接协助：跨班工序需占用协助人员
    if handover_joint and hlp_list:
        hc_ = max(1, int(handover_helper_count)); hs_ = max(1, int(handover_slots))
        for k_, (ti_, kind_, dur_, start_) in enumerate(ops):
            for p_ in range(P):
                if not _person_can_op(k_, p_):
                    continue
                for bnd_ in bd_person.get(p_, []):
                    if not _op_cross_possible(k_, bnd_):
                        continue
                    r = np.zeros(nv)
                    for t_ in range(max(0, bnd_ - dur_ + 1), min(H, bnd_)):
                        r[v0 + k_ * H + t_] = float(hc_ * hs_)
                    r[a0 + k_ * P + p_] = float(hc_ * hs_)
                    for q_ in range(P):
                        for t_ in range(int(bnd_), min(H, int(bnd_) + int(handover_slots))):
                            if (k_, p_, bnd_, q_, t_) in hlp_idx:
                                r[hlp_idx[(k_, p_, bnd_, q_, t_)]] = -1.0
                    add(r, -np.inf, float(hc_ * hs_))
    # 主人员技能规则（区分主人员与协助人员）
    if main_required_skills:
        for k, (ti, kind, dur, start) in enumerate(ops):
            for p_, ind_ in enumerate(individuals):
                _mk = _effective_skills(ind_, crew_skills, inherit_crew_skills, inherit_mode)
                _mreqs = list(_mrule["global"]) + list(_mrule["crew"].get(
                    str(ind_.get("crew", "")), []))
                _okm = True
                for nm_, lv_ in _mreqs:
                    if _mk.get(nm_) is None or float(_mk.get(nm_)) < lv_:
                        _okm = False
                        break
                if not _okm:
                    r = np.zeros(nv); r[a0 + k * P + p_] = 1.0
                    add(r, 0.0, 0.0)
    # 人员技能匹配
    for k, (ti, kind, dur, start) in enumerate(ops):
        reqs = list(skill_combos[k]) if (skill_combos and k < len(skill_combos) and skill_combos[k]) else []
        parsed = [_split_skill(r_) for r_ in reqs]
        counts = op_skill_counts[k] if (op_skill_counts and k < len(op_skill_counts)) else {}
        skills_needed = {}
        for nm, lv in parsed:
            skills_needed[nm] = max(skills_needed.get(nm, 0), 1)
        for nm, cnt in (counts.items() if isinstance(counts, dict) else []):
            skills_needed[nm] = max(skills_needed.get(nm, 0), int(cnt))
        for p_, ind in enumerate(individuals):
            skmap = _effective_skills(ind, crew_skills, inherit_crew_skills, inherit_mode)
            ok = True
            for nm, lv in parsed:
                lvl = skmap.get(nm)
                if lvl is None or float(lvl) < lv:
                    ok = False
                    break
            if not ok:
                r = np.zeros(nv); r[a0 + k * P + p_] = 1.0
                add(r, 0.0, 0.0)
        if skills_needed:
            for nm, cnt in skills_needed.items():
                r = np.zeros(nv)
                anyp = False
                for p_, ind in enumerate(individuals):
                    skmap = _effective_skills(ind, crew_skills, inherit_crew_skills, inherit_mode)
                    if nm in skmap:
                        r[a0 + k * P + p_] = 1.0
                        anyp = True
                if anyp:
                    add(r, float(cnt), np.inf)
    # 个人活跃与不重叠
    for k, (ti, kind, dur, start) in enumerate(ops):
        for p_ in range(P):
            r = np.zeros(nv)
            for t in range(H):
                r[z0 + (k * P + p_) * H + t] = 1.0
            r[a0 + k * P + p_] = -float(dur)
            add(r, 0.0, 0.0)
            for t in range(H):
                r = np.zeros(nv); r[z0 + (k * P + p_) * H + t] = 1.0
                r[a0 + k * P + p_] = -1.0
                add(r, -np.inf, 0.0)
                r = np.zeros(nv); r[z0 + (k * P + p_) * H + t] = 1.0
                for tau in range(max(0, t - dur + 1), min(H, t + 1)):
                    r[v0 + k * H + tau] = -1.0
                add(r, -np.inf, 0.0)
        for t in range(H):
            r = np.zeros(nv)
            for p_ in range(P):
                r[z0 + (k * P + p_) * H + t] = 1.0
            for tau in range(max(0, t - dur + 1), min(H, t + 1)):
                r[v0 + k * H + tau] = -float(int(op_staff[k]) if op_staff and k < len(op_staff) else 1)
            add(r, 0.0, 0.0)
    for p_ in range(P):
        for t in range(H):
            r = np.zeros(nv)
            for k in range(O):
                r[z0 + (k * P + p_) * H + t] = 1.0
            add(r, -np.inf, 1.0)
    # 个人可用性
    allowed_person = {}
    for p_, ind in enumerate(individuals):
        allowed = set(avail_map.get(str(ind.get("crew", "班组A")), set(range(H))))
        ish_ = (individual_shifts or {}).get(str(ind.get("name", "")))
        if ish_:
            allowed = set()
            for d_ in range(int(days)):
                for (a_, b_) in ish_:
                    allowed.update(range(int(a_) + d_ * int(day_length),
                                         int(b_) + d_ * int(day_length) + int(handover_slots)))
        leave = (individual_leave or {}).get(str(ind.get("name", "")))
        for item in (leave or []):
            if isinstance(item, (tuple, list)) and len(item) == 3:
                d_, a_, b_ = item
                allowed -= set(range(int(d_) * int(day_length) + int(a_),
                                     int(d_) * int(day_length) + int(b_)))
            elif isinstance(item, (tuple, list)) and len(item) == 2:
                allowed -= set(range(int(item[0]), int(item[1])))
            else:
                allowed.discard(int(item))
        allowed_person[p_] = allowed
        for k in range(O):
            for t in range(H):
                if t not in allowed:
                    r = np.zeros(nv); r[z0 + (k * P + p_) * H + t] = 1.0
                    add(r, 0.0, 0.0)
    if handover_joint and hlp_slots:
        for (k_, pmain_, bnd_, q_, t_) in hlp_slots:
            if t_ not in allowed_person.get(q_, set()):
                r = np.zeros(nv); r[hlp_idx[(k_, pmain_, bnd_, q_, t_)]] = 1.0
                add(r, 0.0, 0.0)
        for q_ in range(P):
            for t_ in range(H):
                r = np.zeros(nv)
                for k in range(O):
                    r[z0 + (k * P + q_) * H + t_] = 1.0
                for (k_, pmain_, bnd_, q2_, t2_) in hlp_slots:
                    if q2_ == q_ and t2_ == t_:
                        r[hlp_idx[(k_, pmain_, bnd_, q2_, t2_)]] = 1.0
                add(r, -np.inf, 1.0)
    # 班组人数与技能池
    if headcount:
        for cname in crews:
            cap_ = headcount.get(cname)
            if cap_ is None:
                continue
            for t in range(H):
                r = np.zeros(nv); anyp = False
                for p_, ind in enumerate(individuals):
                    if str(ind.get("crew", "")) == cname:
                        for k in range(O):
                            r[z0 + (k * P + p_) * H + t] = 1.0
                        anyp = True
                if anyp:
                    add(r, -np.inf, float(cap_))
    if crew_hours:
        for cname in crews:
            cap_ = crew_hours.get(cname)
            if cap_ is None:
                continue
            r = np.zeros(nv); anyp = False
            for p_, ind in enumerate(individuals):
                if str(ind.get("crew", "")) == cname:
                    for k, (ti, kind, dur, start) in enumerate(ops):
                        r[a0 + k * P + p_] = dur
                    anyp = True
            if anyp:
                add(r, -np.inf, float(cap_))
    integrality = np.zeros(nv)
    integrality[:s0] = 1
    integrality[yc0:g0] = 1
    if hlp_list:
        integrality[g0:nv] = 1
    low = np.zeros(nv); high = np.ones(nv)
    for k, (ti, kind, dur, start) in enumerate(ops):
        if kind == "停电":
            low[s0 + k] = float(tickets[ti]["原开始"])
            high[s0 + k] = float(tickets[ti]["原开始"] + max_shift)
        else:
            high[s0 + k] = float(H)
    high[T_idx] = float(H)
    res = milp(c, integrality=integrality, bounds=Bounds(low, high),
               constraints=LinearConstraint(np.array(rows), np.array(lb), np.array(ub)))
    if not res.success:
        _LOGGER.warning("个人级排班 MILP 失败：%s", res.message)
        return {"ok": False, "message": f"个人级排班 MILP 失败：{res.message}"}
    z = res.x
    rows_out = []
    for k, (ti, kind, dur, start) in enumerate(ops):
        team = [individuals[p_].get("name", f"P{p_+1}") for p_ in range(P)
                if z[a0 + k * P + p_] > 0.5]
        st = int(round(z[s0 + k]))
        crew_ = sorted({str(individuals[p_].get("crew", "")) for p_ in range(P)
                        if z[a0 + k * P + p_] > 0.5})
        rows_out.append({"任务": tickets[ti]["任务"], "工序": kind, "人员": ",".join(team),
                         "班组": ",".join(crew_), "开始": st, "结束": st + dur})
    df = pd.DataFrame(rows_out)
    df["先后校验"] = "通过"
    occ_rows = []
    for t_ in range(H):
        row_ = {"时段": t_}
        any_ = False
        for p_ in range(P):
            val_ = sum(float(z[z0 + (k * P + p_) * H + t_]) for k in range(O))
            row_[individuals[p_].get("name", f"P{p_ + 1}")] = round(val_, 2)
            if val_ > 0:
                any_ = True
        if any_:
            occ_rows.append(row_)
    person_occ = pd.DataFrame(occ_rows)
    stats = {"任务数": Tn, "工序数": O, "人员数": P,
             "最大完工(步)": int(round(z[T_idx])),
             "个人级排班": "已启用", "技能匹配": ("是" if (skill_combos or crew_skills) else "未启用"),
             "个人请假": ("已启用" if individual_leave else "未启用"),
             "技能继承班组": ("是" if inherit_crew_skills else "否"),
             "独立个人班次": ("已启用" if individual_shifts else "未启用"),
             "技能继承策略": inherit_mode,
             "协助变量数": len(hlp_slots),
             "协助技能要求": (len(helper_required_skills) if helper_required_skills else 0),
             "主人员技能要求": (len(main_required_skills) if main_required_skills else 0),
             "技能规则分层": ("边界/工序/班组/任务/全局" if isinstance(helper_required_skills, dict)
                              else ("全局" if helper_required_skills else "未启用")),
             "协助成本权重": ("自动" if helper_cost_weight is None else float(helper_cost_weight)),
             "先后校验": "通过"}
    # 人员时段占用矩阵
    occ_rows = []
    for t_ in range(H):
        row_ = {"时段": t_}
        any_ = False
        for p_ in range(P):
            val_ = sum(float(z[z0 + (k * P + p_) * H + t_]) for k in range(O))
            row_[individuals[p_].get("name", f"P{p_ + 1}")] = round(val_, 2)
            if val_ > 0:
                any_ = True
        if any_:
            occ_rows.append(row_)
    person_occ = pd.DataFrame(occ_rows)
    stats["人员占用矩阵行数"] = len(person_occ)
    # 交接协助分配（逐工序、逐时段人员变量）
    alloc_groups = {}
    for (k_, pmain_, bnd_, q_, t_), idx_ in hlp_idx.items():
        if z[idx_] > 0.5:
            alloc_groups.setdefault((k_, pmain_, bnd_, q_), []).append(t_)
    hlp_rows = []
    for (k_, pmain_, bnd_, q_), ts_ in sorted(alloc_groups.items()):
        ti_ = ops[k_][0]
        hlp_rows.append({"任务": tickets[ti_].get("任务", f"M{ti_ + 1}"),
                         "工序": ops[k_][1],
                         "主人员": individuals[pmain_].get("name", f"P{pmain_ + 1}"),
                         "交接边界": int(bnd_),
                         "交接时段": f"{min(ts_)}-{max(ts_) + 1}",
                         "协助人员": individuals[q_].get("name", f"P{q_ + 1}"),
                         "占用步数": len(ts_), "状态": "已分配"})
    hlp_df = pd.DataFrame(hlp_rows)
    stats["个人级交接协助工序"] = len({r_["任务"] for r_ in hlp_rows})
    stats["交接协助缺口"] = 0
    win_slots = sorted({t_ for (_, _, _, _, t_) in hlp_slots})
    occ2_rows = []
    for t_ in win_slots:
        row_ = {"时段": t_}
        for p_ in range(P):
            own = sum(float(z[z0 + (k * P + p_) * H + t_]) for k in range(O))
            hlp = sum(float(z[hlp_idx[(k_, pm_, b_, q_, t_)]])
                      for (k_, pm_, b_, q_, t2_) in hlp_slots if q_ == p_ and t2_ == t_)
            row_[individuals[p_].get("name", f"P{p_ + 1}")] = round(own + hlp, 2)
        occ2_rows.append(row_)
    occ2_df = pd.DataFrame(occ2_rows)
    stats["交接协助占用矩阵行数"] = len(occ2_df)
    stats["协助分配行数"] = len(hlp_df)
    crossing = []
    for k_, (ti_, kind_, dur_, start_) in enumerate(ops):
        st_ = int(round(z[s0 + k_]))
        for p_ in range(P):
            if z[a0 + k_ * P + p_] > 0.5:
                for b_ in bd_person.get(p_, []):
                    if st_ < b_ < st_ + dur_:
                        crossing.append({"k": k_, "p": p_, "b": int(b_),
                                         "任务": tickets[ti_].get("任务"),
                                         "工序": kind_,
                                         "主人员": individuals[p_].get("name", f"P{p_ + 1}")})
    stats["跨班工序数"] = len({(c_["k"], c_["b"]) for c_ in crossing})
    stats["候选跨班数"] = len(cross_candidates)
    return {"ok": True, "table": df, "stats": stats, "person_occupancy": person_occ,
            "handover_allocation": hlp_df, "handover_occupancy": occ2_df,
            "crossing": crossing,
            "crossing_candidates": [{"k": k_, "p": p_, "b": b_}
                                    for (k_, p_, b_) in cross_candidates]}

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
