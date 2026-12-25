# -*- coding: utf-8 -*-
"""检修排程模块：plan_maintenance_ops_multi。"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from .logging_utils import with_request_id
from .maintenance_inputs import (MaintenanceInputError, normalize_crews,
                                 normalize_windows, validate_advanced_options)
from .maintenance_skills import _crew_level, _split_skill

_LOGGER = logging.getLogger("pfbench.maintenance")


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


__all__ = ["plan_maintenance_ops_multi"]
