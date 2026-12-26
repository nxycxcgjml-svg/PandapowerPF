# -*- coding: utf-8 -*-
"""SOCP DistFlow 求解器"""
from __future__ import annotations

import logging
from collections import deque

import cvxpy as cp
import numpy as np
import pandas as pd

from .certificates import _kkt
from .timeseries import _classify_sgen

_LOGGER = logging.getLogger("pfbench.socp_distflow")



def _oriented_branches(net, slack_bus: int):
    branches = []
    for i, r in net.line.iterrows():
        a, b = int(r.from_bus), int(r.to_bus)
        par = max(1.0, float(r.parallel or 1))
        branches.append({"kind": "line", "a": a, "b": b,
                         "r": float(r.r_ohm_per_km) * float(r.length_km) / par,
                         "x": float(r.x_ohm_per_km) * float(r.length_km) / par,
                         "imax": float(r.max_i_ka), "smax": None,
                         "vn": float(net.bus.at[a, "vn_kv"]), "parallel": par})
    for i, r in net.trafo.iterrows():
        a, b = int(r.hv_bus), int(r.lv_bus)
        sn = max(float(r.sn_mva), 1e-6)
        vk = float(r.vk_percent) / 100.0
        vkr = float(r.vkr_percent) / 100.0
        x_pu = np.sqrt(max(vk * vk - vkr * vkr, 0.0))
        vn_hv = float(net.bus.at[a, "vn_kv"])
        zbase = vn_hv * vn_hv / 100.0
        branches.append({"kind": "trafo", "a": a, "b": b,
                         "r": vkr * 100.0 / sn * zbase, "x": x_pu * 100.0 / sn * zbase,
                         "imax": None, "smax": sn, "vn": vn_hv,
                         "parallel": float(r.parallel or 1)})
    adj = {}
    for bi, br in enumerate(branches):
        adj.setdefault(br["a"], []).append((bi, br["b"]))
        adj.setdefault(br["b"], []).append((bi, br["a"]))
    if len(branches) != len(net.bus) - 1:
        return None
    dq = deque([slack_bus]); seen = {slack_bus}; oriented = []
    while dq:
        u = dq.popleft()
        for bi, v in adj.get(u, []):
            if v in seen:
                continue
            seen.add(v)
            br = branches[bi]
            oriented.append((bi, u, v))
            dq.append(v)
    if len(seen) != len(net.bus):
        return None
    return branches, oriented


def solve_distflow_socp(net, profiles: pd.DataFrame, step_hours: int = 1,
                        price_peak: float = 1.0, price_flat: float = 0.6,
                        price_valley: float = 0.3, terminal_soc: float | None = None,
                        soc_min: float = 5.0, soc_max: float = 95.0,
                        vmin: float = 0.95, vmax: float = 1.05, margin: float = 0.95,
                        import_limit_mw: float | None = None) -> dict:
    if cp is None:
        return {"ok": False, "message": "cvxpy 未安装，无法求解 SOCP。"}
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "没有储能元件。"}
    if len(net.ext_grid) == 0:
        return {"ok": False, "message": "缺少平衡节点。"}
    slack = int(net.ext_grid["bus"].iloc[0])
    built = _oriented_branches(net, slack)
    if built is None:
        return {"ok": False, "message": "网络不是辐射状（SOCP 仅支持辐射拓扑）。"}
    branches, oriented = built
    buses = [int(b) for b in net.bus.index]
    bidx = {b: i for i, b in enumerate(buses)}
    N = len(buses)
    Sbase = 100.0
    Zb = {b: float(net.bus.at[b, "vn_kv"]) ** 2 / Sbase for b in buses}

    idx = list(range(0, len(profiles), max(1, int(step_hours))))
    T = len(idx)
    h = max(1, int(step_hours))
    ts = pd.DatetimeIndex(profiles["时间"].iloc[idx])
    hours = ts.hour.values
    price = np.where(hours >= 17, price_peak, np.where((hours <= 7) | (hours >= 23), price_valley, price_flat))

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
    Ecap = st["max_e_mwh"].astype(float).fillna(0.0).values
    Pmax = np.array([abs(float(x)) or 1.0 for x in st["p_mw"]])
    eta_c = (st["eta_ch"].fillna(0.95).astype(float).values if "eta_ch" in st.columns else np.full(nS, 0.95))
    eta_d = (st["eta_dis"].fillna(0.95).astype(float).values if "eta_dis" in st.columns else np.full(nS, 0.95))
    soc0 = (st["soc_percent"].fillna(50.0).astype(float).values if "soc_percent" in st.columns else np.full(nS, 50.0))

    v = cp.Variable((T, N), nonneg=True)
    P = cp.Variable((T, len(branches)))
    Q = cp.Variable((T, len(branches)))
    l = cp.Variable((T, len(branches)), nonneg=True)
    pc = cp.Variable((T, nS), nonneg=True)
    pd_ = cp.Variable((T, nS), nonneg=True)
    e = cp.Variable((T, nS), nonneg=True)
    cons = []
    soc_cons = []
    for i in range(N):
        cons.append(v[:, i] >= vmin ** 2)
        cons.append(v[:, i] <= vmax ** 2)
    vs = float(net.ext_grid['vm_pu'].iloc[0]) if len(net.ext_grid) else 1.0
    cons.append(v[:, bidx[slack]] == vs ** 2)

    out_by = {b: [] for b in buses}
    in_by = {b: [] for b in buses}
    for bi, (a, u, b) in enumerate(oriented):
        out_by[u].append(bi); in_by[b].append(bi)
        br = branches[bi]
        zb = Zb[u]
        rr = br["r"] / zb; xx = br["x"] / zb
        cons.append(v[:, bidx[b]] == v[:, bidx[u]] - 2 * (rr * P[:, bi] + xx * Q[:, bi])
                    + (rr * rr + xx * xx) * l[:, bi])
        csoc = cp.SOC(l[:, bi] + v[:, bidx[u]],
                      cp.vstack([2 * P[:, bi], 2 * Q[:, bi], l[:, bi] - v[:, bidx[u]]]))
        cons.append(csoc)
        soc_cons.append(csoc)
        if br["kind"] == "line":
            ibase = Sbase / (np.sqrt(3) * br["vn"])
            lim = (br["imax"] * br["parallel"] / ibase) ** 2 * margin ** 2
        else:
            lim = (br["smax"] * br["parallel"] / Sbase) ** 2 * margin ** 2
        cons.append(l[:, bi] <= lim)

    for t in range(T):
        Pinj = {b: 0.0 for b in buses}
        Qinj = {b: 0.0 for b in buses}
        lf = float(profiles["负荷系数"].iloc[idx[t]])
        for li in range(len(load_bus)):
            Pinj[load_bus[li]] += load_p[li] * load_scale[li] * lf / Sbase
            Qinj[load_bus[li]] += load_q[li] * load_scale[li] * lf / Sbase
        for j in pv_idx:
            b = int(net.sgen.at[j, "bus"])
            Pinj[b] -= float(net.sgen.at[j, "p_mw"]) * float(profiles["光伏系数"].iloc[idx[t]]) / Sbase
            Qinj[b] -= float(net.sgen.at[j, "q_mvar"]) / Sbase
        for j in wind_idx:
            b = int(net.sgen.at[j, "bus"])
            Pinj[b] -= float(net.sgen.at[j, "p_mw"]) * float(profiles["风电系数"].iloc[idx[t]]) / Sbase
            Qinj[b] -= float(net.sgen.at[j, "q_mvar"]) / Sbase
        for j in other_idx:
            b = int(net.sgen.at[j, "bus"])
            Pinj[b] -= float(net.sgen.at[j, "p_mw"]) * lf / Sbase
            Qinj[b] -= float(net.sgen.at[j, "q_mvar"]) / Sbase
        for ui in range(nS):
            Pinj[st_bus[ui]] += (pc[t, ui] - pd_[t, ui]) / Sbase
        for b in buses:
            if b == slack:
                # 平衡节点注入自由（由上层电网提供）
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

    for ui in range(nS):
        cons.append(pc[:, ui] <= Pmax[ui])
        cons.append(pd_[:, ui] <= Pmax[ui])
        cons.append(e[0, ui] == Ecap[ui] * soc0[ui] / 100.0)
        for t in range(T - 1):
            cons.append(e[t + 1, ui] == e[t, ui] + eta_c[ui] * pc[t, ui] * h
                        - pd_[t, ui] * h / max(eta_d[ui], 1e-6))
        cons.append(e[:, ui] >= Ecap[ui] * soc_min / 100.0)
        cons.append(e[:, ui] <= Ecap[ui] * soc_max / 100.0)
        if terminal_soc is not None:
            cons.append(e[T - 1, ui] >= Ecap[ui] * float(terminal_soc) / 100.0)

    root_p = 0
    for bi, (a, u, b) in enumerate(oriented):
        if u == slack:
            root_p = root_p + P[:, bi]
    if import_limit_mw is not None:
        cons.append(root_p <= float(import_limit_mw) / 100.0)
    cost = cp.sum(cp.multiply(price.reshape(-1) * h * 1000.0 * 100.0, cp.maximum(root_p, 0)))
    prob = cp.Problem(cp.Minimize(cost), cons)
    try:
        prob.solve(solver=cp.CLARABEL, verbose=False)
    except Exception as exc:  # noqa: BLE001
        _LOGGER.warning("DistFlow SOCP 求解失败：%s", exc)
        return {"ok": False, "message": f"SOCP 求解失败：{exc}"}
    if prob.status not in ("optimal", "optimal_inaccurate") or P.value is None:
        return {"ok": False, "message": f"SOCP 状态：{prob.status}"}
    p_tot = pc.value - pd_.value
    vval = np.sqrt(np.maximum(v.value, 0.0))
    root_val = root_p.value
    rows = []
    for t in range(T):
        rows.append({"时间": ts[t], "根节点有功(MW)": round(float(root_val[t]) * Sbase, 3),
                     "储能功率(MW)": round(float(p_tot[t].sum()), 3),
                     "SOC(%)": round(float((e.value[t] / Ecap * 100).mean()), 2),
                     "最低电压": round(float(vval[t].min()), 4),
                     "最高电压": round(float(vval[t].max()), 4),
                     "购电成本": round(float(price[t] * max(float(root_val[t]), 0) * h * 1000.0 * 100.0), 2)})
    df = pd.DataFrame(rows)
    kkt_ = _kkt(prob)
    fk_ = (kkt_ or {}).get("full_kkt", {}) if kkt_ else {}
    return {"ok": True, "table": df, "kkt": kkt_,
            "stats": {"时段数": T, "目标值": round(float(prob.value), 2),
                      "完整KKT": ("通过" if fk_.get("ok") else ("未通过" if fk_ else "不可用")),
                      "对偶间隙": (round(float(fk_.get("duality_gap", 0.0)), 8) if fk_ else None),
                      "平均购电成本": round(float(df["购电成本"].mean()), 2),
                      "末SOC(%)": round(float(df["SOC(%)"].iloc[-1]), 1),
                      "网络约束": "DistFlow SOC 松弛"}}


__all__ = ["_oriented_branches", "solve_distflow_socp"]
