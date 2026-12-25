# -*- coding: utf-8 -*-
"""MISOCP 机会约束、共享储能、峰值割与 PWL 自适应优化。"""
from __future__ import annotations

import logging

import numpy as np
import pandas as pd

from .certificates import _mip_gap, _milp_relaxation_cert
from .cut_pool import (_PWL_POOL_VERSION, _load_pool_file, _save_pool_file,
                       network_fingerprint)
from .logging_utils import with_request_id
from .peaks import peak_curve, peak_curve_adaptive, peak_sensitivity
from .socp import (solve_distflow_socp, solve_joint_socp, solve_meshed_sdp,
                   solve_min_peak_socp)

_LOGGER = logging.getLogger("pfbench.socp")


@with_request_id("socp")
def solve_misocp_chance(net, scenarios: list, epsilon: float = 0.1,
                        import_limit_mw: float = 22.0, step_hours: int = 1,
                        terminal_soc: float | None = None, max_iter: int = 30) -> dict:
    """MISOCP 机会约束分解：0-1 场景选择主问题 + SOCP 子问题与割平面。"""
    from scipy.optimize import milp, LinearConstraint, Bounds
    import math
    if not scenarios:
        return {"ok": False, "message": "没有场景。"}
    S = len(scenarios)
    K = max(1, int(math.ceil((1.0 - float(epsilon)) * S)))
    c = np.array([float(sc["负荷系数"].max()) for sc in scenarios])
    cuts = []
    chosen = None
    it = 0
    for it in range(max(1, int(max_iter))):
        rows = [np.ones(S)]
        lb = [float(K)]; ub = [float(K)]
        for cut in cuts:
            r = np.zeros(S); r[list(cut)] = 1.0
            rows.append(r); lb.append(-np.inf); ub.append(len(cut) - 1.0)
        res = milp(c, integrality=np.ones(S), bounds=Bounds(np.zeros(S), np.ones(S)),
                   constraints=LinearConstraint(np.array(rows), np.array(lb), np.array(ub)))
        if not res.success:
            return {"ok": False, "message": f"主问题失败：{res.message}"}
        subset = [i for i in range(S) if res.x[i] > 0.5]
        r_all = True
        for i in subset:
            r = solve_distflow_socp(net, scenarios[i], step_hours=step_hours,
                                    terminal_soc=terminal_soc, import_limit_mw=import_limit_mw)
            if not r.get("ok"):
                r = solve_meshed_sdp(net, scenarios[i], step_hours=step_hours,
                                     terminal_soc=terminal_soc, import_limit_mw=import_limit_mw)
            if not r.get("ok"):
                r_all = False
                break
        if r_all:
            chosen = subset
            break
        cuts.append(tuple(subset))
    if chosen is None:
        return {"ok": False, "message": "未找到满足机会约束的场景子集。"}
    peaks, costs = [], []
    for i in chosen:
        r = solve_distflow_socp(net, scenarios[i], step_hours=step_hours, terminal_soc=terminal_soc)
        if not r.get("ok"):
            r = solve_meshed_sdp(net, scenarios[i], step_hours=step_hours, terminal_soc=terminal_soc)
        peaks.append(float(r["table"]["根节点有功(MW)"].max()) if r.get("ok") else None)
        costs.append(float(r["stats"]["平均购电成本"]) if r.get("ok") else None)
    rows_t = []
    y = [1 if i in chosen else 0 for i in range(S)]
    for i in range(S):
        rows_t.append({"场景": i + 1, "选中": ("是" if y[i] else "否"),
                       "预测峰值(负荷系数max)": round(float(c[i]), 3)})
    relaxed = _milp_relaxation_cert(c, rows, np.array(lb), np.array(ub),
                                    np.zeros(S), np.ones(S), float(res.fun)) if chosen is not None else None
    return {"ok": True, "table": pd.DataFrame(rows_t), "relaxation_certificate": relaxed,
            "stats": {"场景数": S, "ε": epsilon, "需满足场景数": K,
                      "选中场景数": len(chosen), "割平面轮数": it + 1,
                      "求解器间隙": _mip_gap(res), "KKT证书": "不适用（混合整数主问题）",
                      "松弛KKT": (bool(relaxed.get("ok")) if relaxed else None),
                      "松弛积分间隙": (round(float(relaxed.get("integrality_gap", 0.0)), 6) if relaxed else None),
                      "割平面条数": len(cuts),
                      "满足限值比例": round(len(chosen) / S, 3),
                      "最坏峰值(MW)": round(max([p for p in peaks if p is not None] or [0]), 2),
                      "期望成本": round(float(np.mean([x for x in costs if x is not None] or [0])), 2)}}


@with_request_id("socp")
def solve_misocp_shared(net, scenarios: list, epsilon: float = 0.1,
                        import_limit_mw: float = 22.0, step_hours: int = 1,
                        terminal_soc: float | None = None, max_iter: int = 20) -> dict:
    """MISOCP（共享第一阶段储能）：0-1 场景选择主问题 + 联合 SOCP 子问题 + 割平面。"""
    from scipy.optimize import milp, LinearConstraint, Bounds
    import math
    if not scenarios:
        return {"ok": False, "message": "没有场景。"}
    S = len(scenarios)
    K = max(1, int(math.ceil((1.0 - float(epsilon)) * S)))
    sev = []
    for sc in scenarios:
        mp = solve_min_peak_socp(net, sc, step_hours=step_hours, terminal_soc=terminal_soc)
        if mp.get("ok"):
            sev.append(float(mp["min_peak_mw"]))
        else:
            r = solve_distflow_socp(net, sc, step_hours=step_hours)
            if not r.get("ok"):
                r = solve_meshed_sdp(net, sc, step_hours=step_hours)
            sev.append(float(r["table"]["根节点有功(MW)"].max()) if r.get("ok") else float(import_limit_mw) * 1.5)
    c = np.array(sev)
    cuts = []
    chosen = None
    it = 0
    for it in range(max(1, int(max_iter))):
        rows = [np.ones(S)]; lb = [float(K)]; ub = [float(K)]
        for cut in cuts:
            r = np.zeros(S); r[list(cut)] = 1.0
            rows.append(r); lb.append(-np.inf); ub.append(len(cut) - 1.0)
        res = milp(c, integrality=np.ones(S), bounds=Bounds(np.zeros(S), np.ones(S)),
                   constraints=LinearConstraint(np.array(rows), np.array(lb), np.array(ub)))
        if not res.success:
            return {"ok": False, "message": f"主问题失败：{res.message}"}
        subset = [i for i in range(S) if res.x[i] > 0.5]
        joint = solve_joint_socp(net, scenarios, subset, import_limit_mw=import_limit_mw,
                                 step_hours=step_hours, terminal_soc=terminal_soc)
        if joint.get("ok"):
            chosen = subset
            peaks = joint["peaks"]
            break
        cuts.append(tuple(subset))
    if chosen is None:
        return {"ok": False, "message": "未找到满足机会约束的场景子集（共享储能联合 SOCP 不可行）。"}
    rows_t = [{"场景": i + 1, "选中": ("是" if i in chosen else "否"),
               "个体峰值(MW)": round(sev[i], 2),
               "共享调度峰值(MW)": round(peaks[i], 2)} for i in range(S)]
    relaxed = _milp_relaxation_cert(c, rows, np.array(lb), np.array(ub),
                                    np.zeros(S), np.ones(S), float(res.fun)) if chosen is not None else None
    return {"ok": True, "table": pd.DataFrame(rows_t), "relaxation_certificate": relaxed,
            "stats": {"场景数": S, "ε": epsilon, "需满足场景数": K, "选中场景数": len(chosen),
                      "割平面轮数": it + 1, "割平面条数": len(cuts),
                      "松弛KKT": (bool(relaxed.get("ok")) if relaxed else None),
                      "松弛积分间隙": (round(float(relaxed.get("integrality_gap", 0.0)), 6) if relaxed else None),
                      "联合目标值": round(float(joint.get("objective", float("nan"))), 2),
                      "满足限值比例": round(len(chosen) / S, 3),
                      "最坏峰值(MW)": round(max(peaks), 2)}}


@with_request_id("socp")
def solve_misocp_peaks(net, scenarios: list, epsilon: float = 0.1,
                       import_limit_mw: float = 22.0, step_hours: int = 1,
                       terminal_soc: float | None = None, max_iter: int = 20,
                       low: float = 0.8) -> dict:
    """MISOCP + 峰值灵敏度割：主问题含储能容量比例 x 与线性峰值割。"""
    from scipy.optimize import milp, LinearConstraint, Bounds
    import math
    if not scenarios:
        return {"ok": False, "message": "没有场景。"}
    S = len(scenarios)
    K = max(1, int(math.ceil((1.0 - float(epsilon)) * S)))
    sens = peak_sensitivity(net, scenarios, step_hours=step_hours,
                            terminal_soc=terminal_soc, low=low)
    p0 = []
    slope = []
    for x_ in sens:
        if x_["peak"] is None:
            p0.append(float(import_limit_mw) * 1.5)
            slope.append(0.0)
        else:
            p0.append(float(x_["peak"]))
            slope.append(float(x_["slope"]))
    p0 = np.array(p0); slope = np.array(slope)
    L = float(import_limit_mw)
    M = max(1e3, float(np.max(p0) + np.max(slope) + L) * 2.0)
    cuts = []
    x_lb = 0.0
    chosen = None
    xval = 1.0
    joint = None
    it = 0
    for it in range(max(1, int(max_iter))):
        sumrow = np.zeros(S + 1); sumrow[:S] = 1.0
        rows = [sumrow]
        lb = [float(K)]; ub = [float(K)]
        for cut in cuts:
            r = np.zeros(S + 1); r[list(cut)] = 1.0
            rows.append(r); lb.append(-np.inf); ub.append(len(cut) - 1.0)
        # x >= x_lb
        r = np.zeros(S + 1); r[S] = -1.0
        rows.append(r); lb.append(-np.inf); ub.append(-x_lb)
        for i in range(S):
            r = np.zeros(S + 1)
            r[S] = -slope[i]
            r[i] = M
            rows.append(r)
            lb.append(-np.inf)
            ub.append(L + M - p0[i] - slope[i])
        c = np.zeros(S + 1); c[S] = 1.0
        integrality = np.ones(S + 1); integrality[S] = 0
        bounds = Bounds(np.zeros(S + 1), np.ones(S + 1))
        res = milp(c, integrality=integrality, bounds=bounds,
                   constraints=LinearConstraint(np.array(rows), np.array(lb), np.array(ub)))
        if not res.success:
            return {"ok": False, "message": f"主问题失败：{res.message}"}
        subset = [i for i in range(S) if res.x[i] > 0.5]
        xval = float(res.x[S])
        scale = max(min(xval, 1.0), 0.0)
        joint = solve_joint_socp(net, scenarios, subset, import_limit_mw=L,
                                 step_hours=step_hours, terminal_soc=terminal_soc,
                                 storage_scale=scale)
        if joint.get("ok"):
            chosen = subset
            break
        cuts.append(tuple(subset))
        x_lb = min(1.0, x_lb + 0.05)
    if chosen is None:
        return {"ok": False, "message": "峰值割迭代未找到可行子集。"}
    relaxed = _milp_relaxation_cert(c, rows, np.array(lb), np.array(ub),
                                    bounds.lb, bounds.ub, float(res.fun))
    peaks = joint.get("peaks", [0.0] * S)
    rows_t = []
    for i in range(S):
        rows_t.append({"场景": i + 1, "选中": ("是" if i in chosen else "否"),
                       "最小峰值(MW)": round(p0[i], 2),
                       "峰值灵敏度(MW/容量)": round(slope[i], 2)})
    return {"ok": True, "table": pd.DataFrame(rows_t), "relaxation_certificate": relaxed,
            "stats": {"场景数": S, "ε": epsilon, "需满足场景数": K, "选中场景数": len(chosen),
                      "峰值割轮数": it + 1, "峰值割条数": len(cuts),
                      "求解器间隙": _mip_gap(res), "KKT证书": "不适用（混合整数主问题）",
                      "松弛KKT": (bool(relaxed.get("ok")) if relaxed else None),
                      "松弛积分间隙": (round(float(relaxed.get("integrality_gap", 0.0)), 6) if relaxed else None),
                      "所需储能容量比例": round(xval, 3),
                      "联合目标值": round(float(joint.get("objective", float("nan"))), 2),
                      "满足限值比例": round(len(chosen) / S, 3),
                      "最坏峰值(MW)": round(max(peaks), 2)}}


@with_request_id("socp")
def solve_misocp_pwl(net, scenarios: list, epsilon: float = 0.1,
                     import_limit_mw: float = 22.0, step_hours: int = 1,
                     terminal_soc: float | None = None, max_iter: int = 20,
                     scales=None) -> dict:
    """多点分段线性峰值割 MISOCP：SOS2 分段 + 0-1 场景选择 + 割平面池。"""
    from scipy.optimize import milp, LinearConstraint, Bounds
    import math
    if not scenarios:
        return {"ok": False, "message": "没有场景。"}
    scales = list(scales) if scales else [0.0, 0.25, 0.5, 0.75, 1.0]
    G = len(scales)
    S = len(scenarios)
    K = max(1, int(math.ceil((1.0 - float(epsilon)) * S)))
    pcurve = peak_curve(net, scenarios, scales=scales, step_hours=step_hours,
                        terminal_soc=terminal_soc)
    P = np.array([[float(v) if v is not None else float(import_limit_mw) * 1.5
                   for v in row] for row in pcurve["curves"]])
    L = float(import_limit_mw)
    M = max(1e3, float(np.max(P) + L) * 2.0)
    # 变量: y[S], x, lam[S*G], z[S*(G-1)], peak[S]
    y0 = 0
    x_idx = S
    lam0 = S + 1
    z0 = lam0 + S * G
    peak0 = z0 + S * max(1, G - 1)
    nv = peak0 + S
    c = np.zeros(nv); c[x_idx] = 1.0
    rows, lb, ub = [], [], []
    def add(row, lo, hi):
        rows.append(row); lb.append(lo); ub.append(hi)
    sumrow = np.zeros(nv); sumrow[:S] = 1.0
    add(sumrow, float(K), float(K))
    for si in range(S):
        r = np.zeros(nv)
        for g in range(G):
            r[lam0 + si * G + g] = 1.0
        add(r, 1.0, 1.0)
        r = np.zeros(nv); r[x_idx] = -1.0
        for g in range(G):
            r[lam0 + si * G + g] = float(scales[g])
        add(r, 0.0, 0.0)
        r = np.zeros(nv); r[peak0 + si] = 1.0
        for g in range(G):
            r[lam0 + si * G + g] = -float(P[si, g])
        add(r, 0.0, 0.0)
        # SOS2: 选一段
        r = np.zeros(nv)
        for g in range(G - 1):
            r[z0 + si * max(1, G - 1) + g] = 1.0
        add(r, 1.0, 1.0)
        for g in range(G):
            r = np.zeros(nv); r[lam0 + si * G + g] = 1.0
            if g - 1 >= 0:
                r[z0 + si * max(1, G - 1) + (g - 1)] = -1.0
            if g <= G - 2:
                r[z0 + si * max(1, G - 1) + g] = -1.0
            add(r, -np.inf, 0.0)
        r = np.zeros(nv); r[peak0 + si] = 1.0; r[si] = M
        add(r, -np.inf, L + M)
    cuts = []
    x_lb = 0.0
    chosen = None
    xval = 0.0
    joint = None
    it = 0
    for it in range(max(1, int(max_iter))):
        # 追加割（每轮重建约束集合，保留静态 + 新增）
        extra_rows, extra_lb, extra_ub = [], [], []
        r = np.zeros(nv); r[x_idx] = -1.0
        extra_rows.append(r); extra_lb.append(-np.inf); extra_ub.append(-x_lb)
        for cut in cuts:
            r = np.zeros(nv); r[list(cut)] = 1.0
            extra_rows.append(r); extra_lb.append(-np.inf); extra_ub.append(len(cut) - 1.0)
        all_rows = rows + extra_rows
        high_ = np.ones(nv)
        high_[peak0:peak0 + S] = float(M)
        res = milp(c, integrality=np.concatenate([np.ones(S), [0], np.zeros(S * G),
                                                   np.ones(S * max(1, G - 1)), np.zeros(S)]),
                   bounds=Bounds(np.zeros(nv), high_),
                   constraints=LinearConstraint(np.array(all_rows), np.array(lb + extra_lb), np.array(ub + extra_ub)))
        if not res.success:
            return {"ok": False, "message": f"主问题失败：{res.message}"}
        subset = [i for i in range(S) if res.x[i] > 0.5]
        xval = float(res.x[x_idx])
        joint = solve_joint_socp(net, scenarios, subset, import_limit_mw=L,
                                 step_hours=step_hours, terminal_soc=terminal_soc,
                                 storage_scale=max(min(xval, 1.0), 0.0))
        if joint.get("ok"):
            chosen = subset
            break
        cuts.append(tuple(subset))
        x_lb = min(1.0, x_lb + 0.05)
    if chosen is None:
        return {"ok": False, "message": "分段峰值割迭代未找到可行子集。"}
    relaxed = _milp_relaxation_cert(c, all_rows, np.array(lb + extra_lb),
                                    np.array(ub + extra_ub), np.zeros(nv), high_, float(res.fun))
    peaks = joint.get("peaks", [0.0] * S)
    rows_t = []
    for i in range(S):
        rows_t.append({"场景": i + 1, "选中": ("是" if i in chosen else "否"),
                       "峰值@0": round(P[i, 0], 2), "峰值@0.5": round(P[i, G // 2], 2),
                       "峰值@1": round(P[i, G - 1], 2)})
    return {"ok": True, "table": pd.DataFrame(rows_t), "relaxation_certificate": relaxed,
            "stats": {"场景数": S, "ε": epsilon, "需满足场景数": K, "选中场景数": len(chosen),
                      "分段点": G, "峰值割轮数": it + 1, "割平面池": len(cuts),
                      "求解器间隙": _mip_gap(res), "KKT证书": "不适用（混合整数主问题）",
                      "松弛KKT": (bool(relaxed.get("ok")) if relaxed else None),
                      "松弛积分间隙": (round(float(relaxed.get("integrality_gap", 0.0)), 6) if relaxed else None),
                      "所需储能容量比例": round(xval, 3),
                      "联合目标值": round(float(joint.get("objective", float("nan"))), 2),
                      "满足限值比例": round(len(chosen) / S, 3),
                      "最坏峰值(MW)": round(max(peaks), 2)},
            "cut_pool": cuts}


@with_request_id("socp")
def solve_misocp_pwl_adaptive(net, scenarios: list, epsilon: float = 0.1,
                              import_limit_mw: float = 22.0, step_hours: int = 1,
                              terminal_soc: float | None = None, max_iter: int = 20,
                              tol: float = 0.05, max_points: int = 9,
                              use_cut_pool: bool = True,
                              error_budget: float | None = None,
                              bound_tol: float = 1e-3) -> dict:
    """自适应分段峰值割 + 跨调用持久化割平面池。"""
    if not scenarios:
        return {"ok": False, "message": "没有场景。"}
    curves = peak_curve_adaptive(net, scenarios, tol=tol, max_points=max_points,
                                 step_hours=step_hours, terminal_soc=terminal_soc,
                                 error_budget=error_budget, bound_tol=bound_tol)
    scales = curves["scales"]
    P = np.array([[float(v) if v is not None else float(import_limit_mw) * 1.5
                   for v in row] for row in curves["curves"]])
    fp = network_fingerprint(net)
    key = f"{fp}|{len(scenarios)}|{round(float(import_limit_mw), 2)}|{round(float(epsilon), 4)}"
    pool_data = _load_pool_file() if use_cut_pool else {}
    pool = list(pool_data.get(key, []))
    import math
    S = len(scenarios); G = len(scales)
    K = max(1, int(math.ceil((1.0 - float(epsilon)) * S)))
    from scipy.optimize import milp, LinearConstraint, Bounds
    L = float(import_limit_mw)
    M = max(1e3, float(np.max(P) + L) * 2.0)
    y0 = 0; x_idx = S; lam0 = S + 1; z0 = lam0 + S * G
    peak0 = z0 + S * max(1, G - 1); nv = peak0 + S
    c = np.zeros(nv); c[x_idx] = 1.0
    rows, lb, ub = [], [], []
    def add(row, lo, hi):
        rows.append(row); lb.append(lo); ub.append(hi)
    sumrow = np.zeros(nv); sumrow[:S] = 1.0
    add(sumrow, float(K), float(K))
    for si in range(S):
        r = np.zeros(nv)
        for g in range(G):
            r[lam0 + si * G + g] = 1.0
        add(r, 1.0, 1.0)
        r = np.zeros(nv); r[x_idx] = -1.0
        for g in range(G):
            r[lam0 + si * G + g] = float(scales[g])
        add(r, 0.0, 0.0)
        if G > 1:
            r = np.zeros(nv); r[peak0 + si] = 1.0
            for g in range(G):
                r[lam0 + si * G + g] = -float(P[si, g])
            add(r, 0.0, 0.0)
            r = np.zeros(nv)
            for g in range(G - 1):
                r[z0 + si * (G - 1) + g] = 1.0
            add(r, 1.0, 1.0)
            for g in range(G):
                r = np.zeros(nv); r[lam0 + si * G + g] = 1.0
                if g - 1 >= 0:
                    r[z0 + si * (G - 1) + (g - 1)] = -1.0
                if g <= G - 2:
                    r[z0 + si * (G - 1) + g] = -1.0
                add(r, -np.inf, 0.0)
        else:
            r = np.zeros(nv); r[peak0 + si] = 1.0
            r[lam0 + si * G] = -float(P[si, 0])
            add(r, 0.0, 0.0)
        r = np.zeros(nv); r[peak0 + si] = 1.0; r[si] = M
        add(r, -np.inf, L + M)
    cuts = list(pool)
    x_lb = 0.0
    chosen = None
    xval = 0.0
    joint = None
    it = 0
    for it in range(max(1, int(max_iter))):
        extra_rows, extra_lb, extra_ub = [], [], []
        r = np.zeros(nv); r[x_idx] = -1.0
        extra_rows.append(r); extra_lb.append(-np.inf); extra_ub.append(-x_lb)
        for cut in cuts:
            r = np.zeros(nv); r[list(cut)] = 1.0
            extra_rows.append(r); extra_lb.append(-np.inf); extra_ub.append(len(cut) - 1.0)
        all_rows = rows + extra_rows
        high_ = np.ones(nv); high_[peak0:peak0 + S] = float(M)
        integ = np.concatenate([np.ones(S), [0], np.zeros(S * G), np.ones(S * max(1, G - 1)), np.zeros(S)])
        res = milp(c, integrality=integ, bounds=Bounds(np.zeros(nv), high_),
                   constraints=LinearConstraint(np.array(all_rows), np.array(lb + extra_lb), np.array(ub + extra_ub)))
        if not res.success:
            return {"ok": False, "message": f"主问题失败：{res.message}"}
        subset = [i for i in range(S) if res.x[i] > 0.5]
        xval = float(res.x[x_idx])
        joint = solve_joint_socp(net, scenarios, subset, import_limit_mw=L,
                                 step_hours=step_hours, terminal_soc=terminal_soc,
                                 storage_scale=max(min(xval, 1.0), 0.0))
        if joint.get("ok"):
            chosen = subset
            break
        cuts.append(tuple(subset))
        x_lb = min(1.0, x_lb + 0.05)
    if chosen is None:
        return {"ok": False, "message": "自适应分段峰值割未找到可行子集。"}
    if use_cut_pool:
        pool_data[key] = cuts
        _save_pool_file(pool_data)
    relaxed = _milp_relaxation_cert(c, all_rows, np.array(lb + extra_lb),
                                    np.array(ub + extra_ub), np.zeros(nv), high_, float(res.fun))
    peaks = joint.get("peaks", [0.0] * S)
    rows_t = [{"场景": i + 1, "选中": ("是" if i in chosen else "否"),
               "峰值@0": round(float(P[i, 0]), 2),
               "峰值@1": round(float(P[i, -1]), 2),
               "自适应点数": G} for i in range(S)]
    return {"ok": True, "relaxation_certificate": relaxed,
            "table": pd.DataFrame(rows_t),
            "stats": {"场景数": S, "ε": epsilon, "需满足场景数": K, "选中场景数": len(chosen),
                      "分段点": G, "自适应评估次数": curves["evals"], "容差": tol,
                      "求解器间隙": _mip_gap(res), "KKT证书": "不适用（混合整数主问题）",
                      "松弛KKT": (bool(relaxed.get("ok")) if relaxed else None),
                      "松弛积分间隙": (round(float(relaxed.get("integrality_gap", 0.0)), 6) if relaxed else None),
                      "峰值割轮数": it + 1, "割平面池": len(cuts),
                      "最坏验证上界": round(float(curves.get("worst_error", 0.0)), 4),
                      "总误差估计": round(float(curves.get("total_error", 0.0)), 4),
                      "误差预算": error_budget,
                      "数值余量": float(bound_tol),
                      "不一致段数": int(curves.get("inconsistent_segments", 0)),
                      "误差证书满足预算": bool(curves.get("certificate", {}).get("meets_budget")),
                      "对偶证书全部通过": bool(curves.get("certificate", {}).get("dual_certified_all")),
                      "割池版本": _PWL_POOL_VERSION,
                      "网络指纹": fp,
                      "分段概率": [s_.get("区间") for s_ in curves.get("segments", [])],
                      "所需储能容量比例": round(xval, 3),
                      "联合目标值": round(float(joint.get("objective", float("nan"))), 2),
                      "满足限值比例": round(len(chosen) / S, 3),
                      "最坏峰值(MW)": round(max(peaks), 2)},
            "cuts": cuts}


__all__ = ["solve_misocp_chance", "solve_misocp_shared", "solve_misocp_peaks",
           "solve_misocp_pwl", "solve_misocp_pwl_adaptive"]
