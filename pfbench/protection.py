# -*- coding: utf-8 -*-
"""过流保护配合校核（IEC 60255 反时限曲线）。"""
from __future__ import annotations

import copy
import math
from collections import defaultdict

import numpy as np
import pandas as pd
from pandapower.shortcircuit import calc_sc

CURVES = {"SI": (0.14, 0.02), "VI": (13.5, 1.0), "EI": (80.0, 2.0), "LTI": (120.0, 1.0)}
CURVE_LABELS = {"SI": "标准反时限 SI", "VI": "非常反时限 VI", "EI": "极端反时限 EI", "LTI": "长反时限 LTI"}


def oc_time(i_ka: float, is_ka: float, tms: float, curve: str = "SI") -> float:
    """IEC 60255 反时限动作时间（s）；I<=Is 时返回 inf。"""
    if is_ka <= 0 or i_ka <= is_ka:
        return float("inf")
    k, alpha = CURVES.get(curve, CURVES["SI"])
    return tms * k / ((i_ka / is_ka) ** alpha - 1.0)


def _topology(net):
    adj = defaultdict(list)
    for i, r in net.line.iterrows():
        a, b = int(r.from_bus), int(r.to_bus)
        adj[a].append(("line", int(i), b)); adj[b].append(("line", int(i), a))
    for i, r in net.trafo.iterrows():
        a, b = int(r.hv_bus), int(r.lv_bus)
        adj[a].append(("trafo", int(i), b)); adj[b].append(("trafo", int(i), a))
    roots = [int(b) for b in net.ext_grid["bus"]]
    dist = {}
    queue = list(roots)
    for r in roots:
        dist[r] = 0
    while queue:
        cur = queue.pop(0)
        for _kind, _idx, other in adj[cur]:
            if other not in dist:
                dist[other] = dist[cur] + 1
                queue.append(other)
    return adj, dist, roots


def check_coordination(net, case: dict, pickup_factor: float = 1.2, tms: float = 0.1,
                       curve: str = "SI", safety_margin: float = 0.3,
                       auto_grade: bool = True, grade_step: float = 0.5) -> dict:
    if len(net.line) == 0:
        return {"ok": False, "message": "电网中没有线路，无法做保护配合。"}
    if len(net.ext_grid) == 0:
        return {"ok": False, "message": "缺少外部电网，无法计算短路电流。"}

    work = copy.deepcopy(net)
    try:
        calc_sc(work, fault="3ph", case="max", branch_results=True)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": f"短路计算失败：{exc}"}

    rsc = work.res_line_sc
    fault = {}
    for i in work.line.index:
        try:
            fault[int(i)] = float(max(rsc.at[i, "ikss_from_ka"], rsc.at[i, "ikss_to_ka"]))
        except Exception:
            fault[int(i)] = float("nan")

    adj, dist, roots = _topology(work)
    max_level = max(dist.values()) if dist else 0
    rows = []
    is_map = {}
    tms_map = {}
    for i, r in work.line.iterrows():
        i = int(i)
        i_rated = float(r.get("max_i_ka", 0.0) or 0.0)
        is_ka = round(pickup_factor * i_rated, 4)
        is_map[i] = is_ka
        # 按距电源距离自动分级：离电源越近，TMS 越大，形成时间级差
        d_from = dist.get(int(r.from_bus), 0)
        d_to = dist.get(int(r.to_bus), 0)
        level = min(d_from, d_to)
        # 靠近电源层级小、但需要更长的后备延时；越靠末端动作越快
        tms_line = round(tms * (1.0 + grade_step * (max_level - level)), 3) if auto_grade else tms
        tms_map[i] = tms_line
        i_f = fault.get(i, float("nan"))
        t = oc_time(i_f, is_ka, tms_line, curve) if not math.isnan(i_f) else float("inf")
        rows.append({
            "编号": i, "线路": str(r.get("name", "")), "距电源层级": level,
            "额定载流(kA)": round(i_rated, 4), "保护定值 Is(kA)": is_ka,
            "短路电流(kA)": round(i_f, 4) if not math.isnan(i_f) else None,
            "动作时间(s)": round(t, 3) if math.isfinite(t) else None,
            "曲线": curve, "TMS": tms_line,
        })
    lines = pd.DataFrame(rows)
    pairs = []
    for bus, branches in adj.items():
        if bus not in dist:
            continue
        ups = [br for br in branches if br[0] == "line" and br[2] in dist and dist[br[2]] == dist[bus] - 1]
        downs = [br for br in branches if br[0] == "line" and br[2] in dist and dist[br[2]] == dist[bus] + 1]
        for _uk, u, _ub in ups:
            for _dk, d, _db in downs:
                i_f = fault.get(d, float("nan"))
                if math.isnan(i_f):
                    continue
                t_u = oc_time(i_f, is_map.get(u, 0.0), tms_map.get(u, tms), curve)
                t_d = oc_time(i_f, is_map.get(d, 0.0), tms_map.get(d, tms), curve)
                if not (math.isfinite(t_u) and math.isfinite(t_d)):
                    verdict, margin = "无法配合（电流低于定值）", None
                else:
                    margin = round(t_u - t_d, 3)
                    verdict = "满足" if margin >= safety_margin else "不满足"
                pairs.append({
                    "母线": bus, "上级线路": u, "下级线路": d,
                    "故障电流(kA)": round(i_f, 4),
                    "上级时间(s)": round(t_u, 3) if math.isfinite(t_u) else None,
                    "下级时间(s)": round(t_d, 3) if math.isfinite(t_d) else None,
                    "级差(s)": margin, "结论": verdict,
                })
    pdf = pd.DataFrame(pairs)
    if len(pdf):
        pdf = pdf.sort_values(["结论", "级差(s)"], ascending=[False, True]).reset_index(drop=True)

    bad = int((pdf["结论"] == "不满足").sum()) if len(pdf) else 0
    stats = {
        "线路数": len(lines), "配合对": len(pdf), "不满足": bad,
        "曲线": curve, "TMS": tms, "定值倍数": pickup_factor, "要求级差(s)": safety_margin,
    }
    return {"ok": True, "lines": lines, "pairs": pdf, "stats": stats,
            "message": "校核完成" if len(pdf) else "未找到可配合的串接线路对（可能是环网或单辐射结构）。"}
