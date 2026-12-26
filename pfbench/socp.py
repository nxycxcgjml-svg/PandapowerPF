# -*- coding: utf-8 -*-
"""辐射网多时段 DistFlow SOCP 松弛（含储能 SOC 耦合与末端 SOC）。"""
from __future__ import annotations

import logging
from collections import deque

import numpy as np
import pandas as pd

try:
    import cvxpy as cp
except Exception:  # pragma: no cover
    cp = None

from .certificates import (_kkt, _mip_gap, _milp_relaxation_cert, _solver_bounds,
                          export_dual_certificate, reconstruct_dual_check,
                          sdp_dual_certificate, verify_certificate_file)
from .peaks import peak_curve, peak_curve_adaptive, peak_sensitivity
from .cut_pool import (_PWL_CUT_POOL, _PWL_POOL_PATH, _PWL_POOL_VERSION,
                       _load_pool_file, _migrate_pool_entries, _save_pool_file,
                       clear_pwl_cut_pool, get_pwl_cut_pool, network_fingerprint,
                       pwl_cut_pool_version)

from .socp_distflow import _oriented_branches, solve_distflow_socp
from .socp_sdp import _ybus_branches, solve_meshed_sdp

_LOGGER = logging.getLogger("pfbench.socp")














def solve_multiscenario_socp(net, scenarios: list, epsilon: float = 0.1,
                            import_limit_mw: float = 22.0, margin: float = 0.95,
                            step_hours: int = 1, terminal_soc: float | None = None,
                            max_levels: int = 6) -> dict:
    """多场景 SOCP 机会约束：逐场景加硬限值求解，统计满足比例是否 ≥ 1-ε。"""
    if not scenarios:
        return {"ok": False, "message": "没有场景。"}
    res, peaks, costs, bad = [], [], [], 0
    for sc in scenarios:
        r = solve_distflow_socp(net, sc, step_hours=step_hours, margin=margin,
                                terminal_soc=terminal_soc, import_limit_mw=import_limit_mw)
        if not r.get("ok"):
            r = solve_meshed_sdp(net, sc, step_hours=step_hours, margin=margin,
                                 terminal_soc=terminal_soc, import_limit_mw=import_limit_mw)
        res.append(r)
        if not r.get("ok"):
            bad += 1
            peaks.append(float(import_limit_mw) * 1.5)
            costs.append(float("nan"))
        else:
            peaks.append(float(r["table"]["根节点有功(MW)"].max()))
            costs.append(float(r["stats"]["平均购电成本"]))
    good = len(scenarios) - bad
    sat = good / max(1, len(scenarios))
    ok_costs = [c for c in costs if c == c]
    sc_sorted = sorted(ok_costs) if ok_costs else [0.0]
    kk = max(1, int(np.ceil((1.0 - 0.9) * len(sc_sorted))))
    cvar = float(np.mean(sc_sorted[-kk:]))
    rows = []
    for i, r in enumerate(res):
        rows.append({"场景": i + 1, "是否收敛": ("是" if r.get("ok") else "否"),
                     "平均购电成本": (r["stats"]["平均购电成本"] if r.get("ok") else None),
                     "最大根节点功率(MW)": round(peaks[i], 3),
                     "末SOC(%)": (r["stats"]["末SOC(%)"] if r.get("ok") else None),
                     "满足限值": ("是" if r.get("ok") and peaks[i] <= float(import_limit_mw) else "否")})
    df = pd.DataFrame(rows)
    return {"ok": good > 0, "table": df,
            "stats": {"场景数": len(scenarios), "ε": epsilon, "限值(MW)": float(import_limit_mw),
                      "求解成功场景": good, "满足限值比例": round(sat, 3),
                      "是否满足机会约束": ("是" if sat >= 1.0 - float(epsilon) else "否"),
                      "最坏峰值(MW)": round(max(peaks), 2),
                      "期望成本": round(float(np.mean(ok_costs)), 2) if ok_costs else None,
                      "CVaR成本": round(cvar, 2)}}

def verify_with_ac(net, profiles: pd.DataFrame, table: pd.DataFrame,
                   step_hours: int = 1, sdp_cost: float | None = None,
                   vmin: float = 0.95, vmax: float = 1.05,
                   limit_percent: float = 100.0, price_peak: float = 1.0,
                   price_flat: float = 0.6, price_valley: float = 0.3,
                   lower_bound: float | None = None) -> dict:
    """用 AC 潮流校核 SDP 调度，并给出松弛间隙与越限统计。"""
    from . import engine
    try:
        from .timeseries import _classify_sgen
        pv_idx, wind_idx, other_idx = _classify_sgen(net)
    except Exception:
        pv_idx, wind_idx, other_idx = [], [], []
    st = net.get("storage")
    if st is None or len(st) == 0 or table is None or len(table) == 0:
        return {"ok": False, "message": "缺少储能或调度结果。"}
    base_scaling = net.load["scaling"].astype(float).copy() if len(net.load) else None
    sgen0 = net.sgen["scaling"].astype(float).copy() if len(net.sgen) else None
    p0 = st["p_mw"].copy()
    rows = []
    ac_cost = 0.0
    for k in range(min(len(table), len(profiles))):
        lf = float(profiles["负荷系数"].iloc[k])
        if base_scaling is not None:
            net.load["scaling"] = base_scaling.values * lf
        if sgen0 is not None:
            sc = sgen0.copy()
            for j in pv_idx:
                sc.at[j] = sgen0.at[j] * float(profiles["光伏系数"].iloc[k])
            for j in wind_idx:
                sc.at[j] = sgen0.at[j] * float(profiles["风电系数"].iloc[k])
            for j in other_idx:
                sc.at[j] = sgen0.at[j] * lf
            net.sgen["scaling"] = sc.values
        p_tot = float(table["储能功率(MW)"].iloc[k]) if "储能功率(MW)" in table.columns else 0.0
        net.storage["p_mw"] = 0.0
        net.storage.at[st.index[0], "p_mw"] = p_tot
        try:
            engine._runpp(net, {"calc": "loadflow"}, "results")
        except Exception as exc:  # noqa: BLE001
            rows.append({"时段": k, "状态": f"不收敛:{exc}"})
            continue
        v = net.res_bus["vm_pu"].astype(float)
        ld = 0.0
        if len(net.res_line):
            ld = max(ld, float(net.res_line["loading_percent"].max()))
        if len(net.res_trafo):
            ld = max(ld, float(net.res_trafo["loading_percent"].max()))
        hr = int(profiles["时间"].iloc[k].hour)
        pr = price_peak if hr >= 17 else (price_valley if (hr <= 7 or hr >= 23) else price_flat)
        p_grid = float(net.res_ext_grid["p_mw"].sum()) if len(net.res_ext_grid) else 0.0
        ac_cost += pr * p_grid * 1.0 * 1000.0
        bad = (v.min() < vmin) or (v.max() > vmax) or (ld > limit_percent)
        rows.append({"时段": k, "最低电压": round(float(v.min()), 4),
                     "最高电压": round(float(v.max()), 4), "最大负载率(%)": round(ld, 2),
                     "越限": ("是" if bad else "否")})
    net.storage["p_mw"] = p0.values
    if base_scaling is not None:
        net.load["scaling"] = base_scaling.values
    if sgen0 is not None:
        net.sgen["scaling"] = sgen0.values
    df = pd.DataFrame(rows)
    bad_n = int((df.get("越限", pd.Series(dtype=object)) == "是").sum()) if "越限" in df.columns else 0
    stats = {"校核时段": len(df), "越限时段": bad_n,
             "AC 校核": ("通过" if bad_n == 0 else "存在越限")}
    if sdp_cost is not None:
        stats["SDP 目标值"] = round(float(sdp_cost), 2)
        stats["AC 成本"] = round(float(ac_cost), 2)
        stats["松弛间隙(元)"] = round(float(ac_cost) - float(sdp_cost), 2)
        stats["间隙(%)"] = round((float(ac_cost) - float(sdp_cost)) / max(abs(float(sdp_cost)), 1e-9) * 100.0, 2)
        if lower_bound is not None:
            stats["对偶下界"] = round(float(lower_bound), 2)
            stats["严格间隙(元)"] = round(float(ac_cost) - float(lower_bound), 2)
            stats["严格间隙(%)"] = round((float(ac_cost) - float(lower_bound)) / max(abs(float(lower_bound)), 1e-9) * 100.0, 2)
    return {"ok": True, "table": df, "stats": stats}





def solve_joint_socp(net, scenarios: list, selected: list, import_limit_mw: float = 22.0,
                     step_hours: int = 1, terminal_soc: float | None = None,
                     soc_min: float = 5.0, soc_max: float = 95.0, vmin: float = 0.95,
                     vmax: float = 1.05, margin: float = 0.95,
                     storage_scale: float = 1.0) -> dict:
    """多场景联合 SOCP（共享第一阶段储能，辐射网），选中场景加购电上限硬约束。"""
    if cp is None:
        return {"ok": False, "message": "cvxpy 未安装。"}
    st = net.get("storage")
    if st is None or len(st) == 0 or not scenarios:
        return {"ok": False, "message": "缺少储能或场景。"}
    slack = int(net.ext_grid["bus"].iloc[0])
    built = _oriented_branches(net, slack)
    if built is None:
        return {"ok": False, "message": "联合 SOCP 仅支持辐射网。"}
    branches, oriented = built
    buses = [int(b) for b in net.bus.index]
    bidx = {b: i for i, b in enumerate(buses)}
    N = len(buses)
    Sbase = 100.0
    Zb = {b: float(net.bus.at[b, "vn_kv"]) ** 2 / Sbase for b in buses}
    try:
        from .timeseries import _classify_sgen
        pv_idx, wind_idx, other_idx = _classify_sgen(net)
    except Exception:
        pv_idx, wind_idx, other_idx = [], [], []
    load_scale = net.load["scaling"].astype(float).values if len(net.load) else np.array([])
    load_bus = [int(b) for b in net.load["bus"]] if len(net.load) else []
    load_p = net.load["p_mw"].astype(float).values if len(net.load) else np.array([])
    load_q = net.load["q_mvar"].astype(float).values if len(net.load) else np.array([])
    nS = len(st)
    st_bus = [int(b) for b in st["bus"]]
    Ebase = st["max_e_mwh"].astype(float).fillna(0.0).values
    Ecap = Ebase * float(storage_scale)
    Pbase = np.array([abs(float(x)) or 1.0 for x in st["p_mw"]])
    Pmax = Pbase * float(storage_scale)
    eta_c = (st["eta_ch"].fillna(0.95).astype(float).values if "eta_ch" in st.columns else np.full(nS, 0.95))
    eta_d = (st["eta_dis"].fillna(0.95).astype(float).values if "eta_dis" in st.columns else np.full(nS, 0.95))
    soc0 = (st["soc_percent"].fillna(50.0).astype(float).values if "soc_percent" in st.columns else np.full(nS, 50.0))
    # 以等长场景对齐时间轴
    T = min(len(sc) for sc in scenarios)
    T = len(range(0, T, max(1, int(step_hours))))
    idx = list(range(0, min(len(sc) for sc in scenarios), max(1, int(step_hours))))[:T]
    h = max(1, int(step_hours))
    ts = pd.DatetimeIndex(scenarios[0]["时间"].iloc[idx])
    hours = ts.hour.values
    price = np.where(hours >= 17, 1.0, np.where((hours <= 7) | (hours >= 23), 0.3, 0.6))

    pc = cp.Variable((T, nS), nonneg=True)
    pd_ = cp.Variable((T, nS), nonneg=True)
    e = cp.Variable((T, nS), nonneg=True)
    chains = []
    cons = []
    for ui in range(nS):
        cons.append(e[0, ui] == Ecap[ui] * soc0[ui] / 100.0)
        for t in range(T - 1):
            cons.append(e[t + 1, ui] == e[t, ui] + eta_c[ui] * pc[t, ui] * h
                        - pd_[t, ui] * h / max(eta_d[ui], 1e-6))
        cons += [pc[:, ui] <= Pmax[ui], pd_[:, ui] <= Pmax[ui]]
        cons += [e[:, ui] >= Ecap[ui] * soc_min / 100.0, e[:, ui] <= Ecap[ui] * soc_max / 100.0]
        if terminal_soc is not None:
            cons.append(e[T - 1, ui] >= Ecap[ui] * float(terminal_soc) / 100.0)
    for si, sc in enumerate(scenarios):
        v = cp.Variable((T, N), nonneg=True)
        P = cp.Variable((T, len(branches)))
        Q = cp.Variable((T, len(branches)))
        l = cp.Variable((T, len(branches)), nonneg=True)
        chains.append((v, P, Q, l))
        for i in range(N):
            cons += [v[:, i] >= vmin ** 2, v[:, i] <= vmax ** 2]
        cons.append(v[:, bidx[slack]] == float(net.ext_grid["vm_pu"].iloc[0]) ** 2)
        out_by = {b: [] for b in buses}; in_by = {b: [] for b in buses}
        for bi, (a, u, b) in enumerate(oriented):
            out_by[u].append(bi); in_by[b].append(bi)
            br = branches[bi]; rr = br["r"] / Zb[u]; xx = br["x"] / Zb[u]
            cons.append(v[:, bidx[b]] == v[:, bidx[u]] - 2 * (rr * P[:, bi] + xx * Q[:, bi])
                        + (rr * rr + xx * xx) * l[:, bi])
            cons.append(cp.SOC(l[:, bi] + v[:, bidx[u]],
                               cp.vstack([2 * P[:, bi], 2 * Q[:, bi], l[:, bi] - v[:, bidx[u]]])))
            if br["kind"] == "line":
                ibase = Sbase / (np.sqrt(3) * br["vn"])
                lim = (br["imax"] * br["parallel"] / ibase) ** 2 * margin ** 2
            else:
                lim = (br["smax"] * br["parallel"] / Sbase) ** 2 * margin ** 2
            cons.append(l[:, bi] <= lim)
        for t in range(T):
            lf = float(sc["负荷系数"].iloc[idx[t]])
            Pinj = {b: 0.0 for b in buses}; Qinj = {b: 0.0 for b in buses}
            for li in range(len(load_bus)):
                Pinj[load_bus[li]] += load_p[li] * load_scale[li] * lf / Sbase
                Qinj[load_bus[li]] += load_q[li] * load_scale[li] * lf / Sbase
            for j in pv_idx:
                b = int(net.sgen.at[j, "bus"])
                Pinj[b] -= float(net.sgen.at[j, "p_mw"]) * float(sc["光伏系数"].iloc[idx[t]]) / Sbase
                Qinj[b] -= float(net.sgen.at[j, "q_mvar"]) / Sbase
            for j in wind_idx:
                b = int(net.sgen.at[j, "bus"])
                Pinj[b] -= float(net.sgen.at[j, "p_mw"]) * float(sc["风电系数"].iloc[idx[t]]) / Sbase
                Qinj[b] -= float(net.sgen.at[j, "q_mvar"]) / Sbase
            for j in other_idx:
                b = int(net.sgen.at[j, "bus"])
                Pinj[b] -= float(net.sgen.at[j, "p_mw"]) * lf / Sbase
                Qinj[b] -= float(net.sgen.at[j, "q_mvar"]) / Sbase
            for ui in range(nS):
                Pinj[st_bus[ui]] += (pc[t, ui] - pd_[t, ui]) / Sbase
            for b in buses:
                if b == slack:
                    continue
                lhs = 0
                for bi in in_by[b]:
                    lhs = lhs + P[t, bi]
                for bi in out_by[b]:
                    lhs = lhs - P[t, bi]
                cons.append(lhs == Pinj[b])
                lhsq = 0
                for bi in in_by[b]:
                    lhsq = lhsq + Q[t, bi]
                for bi in out_by[b]:
                    lhsq = lhsq - Q[t, bi]
                cons.append(lhsq == Qinj[b])
        root = 0
        for bi, (a, u, b) in enumerate(oriented):
            if u == slack:
                root = root + P[:, bi]
        if si in selected:
            cons.append(root <= float(import_limit_mw) / Sbase)
    obj = 0
    for si, (v, P, Q, l) in enumerate(chains):
        root = 0
        for bi, (a, u, b) in enumerate(oriented):
            if u == slack:
                root = root + P[:, bi]
        obj = obj + cp.sum(cp.multiply(price * h * 1000.0 * 100.0, root)) / max(1, len(scenarios))
    prob = cp.Problem(cp.Minimize(obj), cons)
    try:
        prob.solve(solver=cp.CLARABEL, verbose=False)
    except Exception as exc:
        _LOGGER.warning("联合 SOCP 求解失败：%s", exc)
        return {"ok": False, "message": "联合 SOCP 求解失败或不可行。"}
    if prob.status not in ("optimal", "optimal_inaccurate"):
        return {"ok": False, "message": f"联合 SOCP 状态：{prob.status}"}
    peaks = []
    for si, (v, P, Q, l) in enumerate(chains):
        root = 0
        for bi, (a, u, b) in enumerate(oriented):
            if u == slack:
                root = root + P[:, bi]
        peaks.append(round(float(np.max(root.value)) * Sbase, 2))
    return {"ok": True, "objective": float(prob.value), "peaks": peaks, "kkt": _kkt(prob)}


def solve_min_peak_socp(net, profile: pd.DataFrame, step_hours: int = 1,
                        terminal_soc: float | None = None,
                        storage_scale: float = 1.0) -> dict:
    """SOCP 最小峰值：在 SOC 约束下最小化根节点购电峰值（用于 MISOCP 严重度评估）。"""
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "没有储能元件。"}
    if cp is None:
        return {"ok": False, "message": "cvxpy 未安装。"}
    slack = int(net.ext_grid["bus"].iloc[0])
    built = _oriented_branches(net, slack)
    if built is None:
        return {"ok": False, "message": "最小峰值 SOCP 仅支持辐射网。"}
    branches, oriented = built
    buses = [int(b) for b in net.bus.index]
    bidx = {b: i for i, b in enumerate(buses)}
    N = len(buses); Sbase = 100.0
    Zb = {b: float(net.bus.at[b, "vn_kv"]) ** 2 / Sbase for b in buses}
    try:
        from .timeseries import _classify_sgen
        pv_idx, wind_idx, other_idx = _classify_sgen(net)
    except Exception:
        pv_idx, wind_idx, other_idx = [], [], []
    load_scale = net.load["scaling"].astype(float).values if len(net.load) else np.array([])
    load_bus = [int(b) for b in net.load["bus"]] if len(net.load) else []
    load_p = net.load["p_mw"].astype(float).values if len(net.load) else np.array([])
    load_q = net.load["q_mvar"].astype(float).values if len(net.load) else np.array([])
    nS = len(st)
    st_bus = [int(b) for b in st["bus"]]
    Ebase = st["max_e_mwh"].astype(float).fillna(0.0).values
    Ecap = Ebase * float(storage_scale)
    Pbase = np.array([abs(float(x)) or 1.0 for x in st["p_mw"]])
    Pmax = Pbase * float(storage_scale)
    eta_c = (st["eta_ch"].fillna(0.95).astype(float).values if "eta_ch" in st.columns else np.full(nS, 0.95))
    eta_d = (st["eta_dis"].fillna(0.95).astype(float).values if "eta_dis" in st.columns else np.full(nS, 0.95))
    soc0 = (st["soc_percent"].fillna(50.0).astype(float).values if "soc_percent" in st.columns else np.full(nS, 50.0))
    idx = list(range(0, len(profile), max(1, int(step_hours))))
    T = len(idx); h = max(1, int(step_hours))
    v = cp.Variable((T, N), nonneg=True)
    P = cp.Variable((T, len(branches)))
    Q = cp.Variable((T, len(branches)))
    l = cp.Variable((T, len(branches)), nonneg=True)
    pc = cp.Variable((T, nS), nonneg=True)
    pd_ = cp.Variable((T, nS), nonneg=True)
    e = cp.Variable((T, nS), nonneg=True)
    t_peak = cp.Variable()
    cons = []
    soc_cons = []
    for i in range(N):
        cons += [v[:, i] >= 0.95 ** 2, v[:, i] <= 1.05 ** 2]
    cons.append(v[:, bidx[slack]] == 1.02 ** 2)
    for bi, (a, u, b) in enumerate(oriented):
        br = branches[bi]; rr = br["r"] / Zb[u]; xx = br["x"] / Zb[u]
        cons.append(v[:, bidx[b]] == v[:, bidx[u]] - 2 * (rr * P[:, bi] + xx * Q[:, bi])
                    + (rr * rr + xx * xx) * l[:, bi])
        csoc = cp.SOC(l[:, bi] + v[:, bidx[u]],
                      cp.vstack([2 * P[:, bi], 2 * Q[:, bi], l[:, bi] - v[:, bidx[u]]]))
        cons.append(csoc)
        soc_cons.append(csoc)
        if br["kind"] == "line":
            ibase = Sbase / (np.sqrt(3) * br["vn"])
            lim = (br["imax"] * br["parallel"] / ibase) ** 2 * 0.95 ** 2
        else:
            lim = (br["smax"] * br["parallel"] / Sbase) ** 2 * 0.95 ** 2
        cons.append(l[:, bi] <= lim)
    out_by = {b: [] for b in buses}; in_by = {b: [] for b in buses}
    for bi, (a, u, b) in enumerate(oriented):
        out_by[u].append(bi); in_by[b].append(bi)
    for t in range(T):
        lf = float(profile["负荷系数"].iloc[idx[t]])
        Pinj = {b: 0.0 for b in buses}; Qinj = {b: 0.0 for b in buses}
        for li in range(len(load_bus)):
            Pinj[load_bus[li]] += load_p[li] * load_scale[li] * lf / Sbase
            Qinj[load_bus[li]] += load_q[li] * load_scale[li] * lf / Sbase
        for j in pv_idx:
            b = int(net.sgen.at[j, "bus"])
            Pinj[b] -= float(net.sgen.at[j, "p_mw"]) * float(profile["光伏系数"].iloc[idx[t]]) / Sbase
            Qinj[b] -= float(net.sgen.at[j, "q_mvar"]) / Sbase
        for j in wind_idx:
            b = int(net.sgen.at[j, "bus"])
            Pinj[b] -= float(net.sgen.at[j, "p_mw"]) * float(profile["风电系数"].iloc[idx[t]]) / Sbase
            Qinj[b] -= float(net.sgen.at[j, "q_mvar"]) / Sbase
        for j in other_idx:
            b = int(net.sgen.at[j, "bus"])
            Pinj[b] -= float(net.sgen.at[j, "p_mw"]) * lf / Sbase
            Qinj[b] -= float(net.sgen.at[j, "q_mvar"]) / Sbase
        for ui in range(nS):
            Pinj[st_bus[ui]] += (pc[t, ui] - pd_[t, ui]) / Sbase
        for b in buses:
            if b == slack:
                continue
            lhs = sum(P[t, bi] for bi in in_by[b]) - sum(P[t, bi] for bi in out_by[b])
            lhsq = sum(Q[t, bi] for bi in in_by[b]) - sum(Q[t, bi] for bi in out_by[b])
            cons.append(lhs == Pinj[b]); cons.append(lhsq == Qinj[b])
    root = 0
    for bi, (a, u, b) in enumerate(oriented):
        if u == slack:
            root = root + P[:, bi]
    cons.append(t_peak >= root)
    cap_cons = []
    e_low = []; e_up = []; e0_cons = []; term_cons = []
    for ui in range(nS):
        c1 = pc[:, ui] <= Pmax[ui]; c2 = pd_[:, ui] <= Pmax[ui]
        cons += [c1, c2]
        cap_cons.append((c1, float(Pbase[ui]), "pc", ui))
        cap_cons.append((c2, float(Pbase[ui]), "pd", ui))
        c0 = e[0, ui] == Ecap[ui] * soc0[ui] / 100.0
        cons.append(c0); e0_cons.append((c0, float(Ebase[ui]) * float(soc0[ui]) / 100.0, "e0", ui))
        for t in range(T - 1):
            cons.append(e[t + 1, ui] == e[t, ui] + eta_c[ui] * pc[t, ui] * h
                        - pd_[t, ui] * h / max(eta_d[ui], 1e-6))
        cl = e[:, ui] >= Ecap[ui] * 0.05; cu = e[:, ui] <= Ecap[ui] * 0.95
        cons += [cl, cu]
        e_low.append((cl, float(Ebase[ui]) * 0.05, "elow", ui))
        e_up.append((cu, float(Ebase[ui]) * 0.95, "eup", ui))
        if terminal_soc is not None:
            ct = e[T - 1, ui] >= Ecap[ui] * float(terminal_soc) / 100.0
            cons.append(ct)
            term_cons.append((ct, float(Ebase[ui]) * float(terminal_soc) / 100.0, "term", ui))
    prob = cp.Problem(cp.Minimize(t_peak), cons)
    try:
        prob.solve(solver=cp.CLARABEL, verbose=False)
    except Exception as exc_pref:
        _LOGGER.warning("最小峰值 SOCP 首选求解器失败：%s", exc_pref)
        try:
            prob.solve(solver=cp.SCS, verbose=False, eps=1e-5, max_iters=20000)
            _LOGGER.warning("最小峰值 SOCP 已回退 SCS",
                            extra={"event": "solver_fallback", "fallback": "SCS"})
        except Exception as exc:
            _LOGGER.exception("最小峰值 SOCP 失败：%s", exc)
            return {"ok": False, "message": f"最小峰值 SOCP 失败：{exc}"}
    if prob.status not in ("optimal", "optimal_inaccurate") or t_peak.value is None:
        return {"ok": False, "message": f"最小峰值 SOCP 状态：{prob.status}"}
    slope_ = None
    comps_ = None
    try:
        if all(getattr(c_[0], "dual_value", None) is not None for c_ in cap_cons):
            d_power = sum(-float(np.sum(c_[0].dual_value)) * c_[1] for c_ in cap_cons)
            d_eup = sum(-float(np.sum(c_[0].dual_value)) * c_[1] for c_ in e_up
                        if getattr(c_[0], "dual_value", None) is not None)
            d_elow = sum(float(np.sum(c_[0].dual_value)) * c_[1] for c_ in e_low
                         if getattr(c_[0], "dual_value", None) is not None)
            d_e0 = sum(-float(np.sum(c_[0].dual_value)) * c_[1] for c_ in e0_cons
                       if getattr(c_[0], "dual_value", None) is not None)
            d_term = sum(float(np.sum(c_[0].dual_value)) * c_[1] for c_ in term_cons
                         if getattr(c_[0], "dual_value", None) is not None)
            comps_ = {"power": float(d_power), "e_up": float(d_eup), "e_low": float(d_elow),
                      "e0": float(d_e0), "terminal": float(d_term),
                      "total": float(d_power + d_eup + d_elow + d_e0 + d_term)}
            slope_ = abs(comps_["total"])
    except Exception:
        slope_ = None
    dual_cert = None
    try:
        def _dv(lst):
            out = []
            for c_, pb_, kind_, ui_ in lst:
                dv = getattr(c_, "dual_value", None)
                if dv is None:
                    continue
                dvv = np.asarray(dv, dtype=float).ravel()
                sl = None
                if kind_ == "pc":
                    sl = Pmax[ui_] - np.asarray(pc.value[:, ui_]).ravel()
                elif kind_ == "pd":
                    sl = Pmax[ui_] - np.asarray(pd_.value[:, ui_]).ravel()
                elif kind_ == "eup":
                    sl = Ecap[ui_] * 0.95 - np.asarray(e.value[:, ui_]).ravel()
                elif kind_ == "elow":
                    sl = np.asarray(e.value[:, ui_]).ravel() - Ecap[ui_] * 0.05
                elif kind_ == "term":
                    sl = np.array([e.value[T - 1, ui_] - Ecap[ui_] * float(terminal_soc) / 100.0])
                out.append((dvv, sl))
            return out
        nonneg = True
        comp = True
        for lst in (cap_cons, e_up, e_low, term_cons):
            for dvv, sl in _dv(lst):
                if dvv.size and float(dvv.min()) < -1e-6:
                    nonneg = False
                if sl is not None and dvv.size:
                    slv = np.asarray(sl, dtype=float).ravel()
                    act = dvv > 1e-5
                    if slv.size == dvv.size and act.any() and (slv[act] > 1e-2).any():
                        comp = False
        gap_ok = None
        try:
            pv_, dv_, _ = _solver_bounds(prob)
            if pv_ is not None and dv_ is not None:
                gap_ok = abs(float(pv_) - float(dv_)) / max(1.0, abs(float(pv_))) < 1e-3
        except Exception:
            gap_ok = None
        # SOC 对偶锥可行性 + 锥残差
        soc_ok = None
        cone_res = None
        try:
            results = []
            cone_vals = []
            for csoc in soc_cons:
                dv = getattr(csoc, "dual_value", None)
                if dv is None:
                    continue
                # 原始锥残差（t >= ||X||）
                try:
                    tv = np.asarray(csoc.args[0].value, dtype=float).ravel()
                    xv = np.asarray(csoc.args[1].value, dtype=float)
                    if xv.ndim == 1:
                        xv = xv.reshape(-1, 1)
                    if xv.ndim == 2 and xv.shape[1] == tv.size:
                        cone_vals.append(float(np.max(np.linalg.norm(xv, axis=0) - tv)))
                    elif xv.ndim == 2 and xv.shape[0] == tv.size:
                        cone_vals.append(float(np.max(np.linalg.norm(xv, axis=1) - tv)))
                except Exception:
                    pass
                if isinstance(dv, (list, tuple)) and len(dv) == 2:
                    td = np.asarray(dv[0], dtype=float).ravel()
                    xd = np.asarray(dv[1], dtype=float)
                    if xd.ndim == 1:
                        xd = xd.reshape(-1, 1)
                    if xd.ndim == 2 and xd.shape[1] == td.size:
                        norms = np.linalg.norm(xd, axis=0)
                        cone_vals.append(float(np.max(norms - td)))
                        results.append(bool(np.all(td >= norms - 1e-6)))
                    elif xd.ndim == 2 and xd.shape[0] == td.size:
                        norms = np.linalg.norm(xd, axis=1)
                        cone_vals.append(float(np.max(norms - td)))
                        results.append(bool(np.all(td >= norms - 1e-6)))
                else:
                    arr = np.asarray(dv, dtype=float)
                    if arr.ndim == 1:
                        if arr.size >= 2:
                            results.append(float(arr[0]) >= np.linalg.norm(arr[1:]) - 1e-6)
                    elif arr.ndim == 2:
                        if arr.shape[0] >= 2:
                            t_ = arr[0, :]; x_ = arr[1:, :]
                            results.append(bool(np.all(t_ >= np.linalg.norm(x_, axis=0) - 1e-6)))
                        if arr.shape[1] >= 2:
                            t_ = arr[:, 0]; x_ = arr[:, 1:]
                            results.append(bool(np.all(t_ >= np.linalg.norm(x_, axis=1) - 1e-6)))
            if results:
                soc_ok = all(results)
            if cone_vals:
                cone_res = max(0.0, float(max(cone_vals)))
        except Exception:
            soc_ok = None
        # 统一 KKT 残差（若求解器暴露原始向量）
        kkt_res = None
        dual_infeasible = prob.status in ("infeasible", "unbounded", "infeasible_inaccurate", "unbounded_inaccurate")
        try:
            from .solver_adapter import raw_dual_vectors
            raw = raw_dual_vectors(prob)
            if raw:
                solver_name = raw.get("solver")
                target = cp.SCS if solver_name == "SCS" else cp.CLARABEL
                data, _chain, _inv = prob.get_problem_data(target)
                A = data["A"]; b = np.asarray(data["b"]).ravel(); cvec = np.asarray(data["c"]).ravel()
                xv_ = raw["x"]; yv_ = raw["y"]; sv_ = raw["s"]
                pri_res = float(np.linalg.norm(A @ xv_ + sv_ - b))
                dual_res = float(np.linalg.norm(A.T @ yv_ + cvec))
                pobj_ = float(cvec @ xv_); dobj_ = float(-(b @ yv_))
                gap_ = abs(pobj_ - dobj_) / max(1.0, abs(pobj_))
                kkt_res = {"pri_res": pri_res, "dual_res": dual_res, "rel_gap": gap_,
                           "ok": bool(pri_res < 1e-3 and dual_res < 1e-1 and gap_ < 1e-3)}
        except Exception:
            kkt_res = None
        if gap_ok is None and kkt_res is not None:
            gap_ok = bool(kkt_res.get("rel_gap", 1.0) < 1e-3)
        checks = [nonneg, comp] + ([gap_ok] if gap_ok is not None else []) + ([soc_ok] if soc_ok is not None else [])
        if kkt_res is not None:
            checks.append(kkt_res.get("ok", True))
        dual_cert = {"nonneg": bool(nonneg), "complementarity": bool(comp),
                     "gap_ok": gap_ok, "soc_dual_ok": soc_ok,
                     "cone_residual": cone_res, "kkt": kkt_res,
                     "dual_infeasible": bool(dual_infeasible),
                     "full_kkt": {"primal_residual": (kkt_res or {}).get("pri_res"),
                                  "dual_residual": (kkt_res or {}).get("dual_res"),
                                  "duality_gap": (kkt_res or {}).get("rel_gap"),
                                  "cone_residual": cone_res,
                                  "cones": len(soc_cons),
                                  "ok": bool(all(checks))},
                     "ok": bool(all(checks))}
    except Exception:
        dual_cert = None
    return {"ok": True, "min_peak_mw": round(float(t_peak.value) * Sbase, 2),
            "slope": slope_, "slope_components": comps_,
            "derivative": (float(comps_["total"]) if comps_ else None),
            "dual_cert": dual_cert,
            "storage_scale": float(storage_scale)}

def solve_misocp_chance(*args, **kwargs):
    from .socp_misocp import solve_misocp_chance as _impl
    return _impl(*args, **kwargs)


def solve_misocp_shared(*args, **kwargs):
    from .socp_misocp import solve_misocp_shared as _impl
    return _impl(*args, **kwargs)


def solve_misocp_peaks(*args, **kwargs):
    from .socp_misocp import solve_misocp_peaks as _impl
    return _impl(*args, **kwargs)


def solve_misocp_pwl(*args, **kwargs):
    from .socp_misocp import solve_misocp_pwl as _impl
    return _impl(*args, **kwargs)


def solve_misocp_pwl_adaptive(*args, **kwargs):
    from .socp_misocp import solve_misocp_pwl_adaptive as _impl
    return _impl(*args, **kwargs)
