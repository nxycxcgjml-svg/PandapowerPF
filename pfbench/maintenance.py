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

@with_request_id("maint")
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






@with_request_id("maint")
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


def plan_maintenance_ops_individuals_two_stage(windows, individuals: list, **kwargs) -> dict:
    """兼容入口：委托 maintenance_two_stage 中的两阶段实现。"""
    from .maintenance_two_stage import plan_maintenance_ops_individuals_two_stage as _impl
    return _impl(windows, individuals, **kwargs)
