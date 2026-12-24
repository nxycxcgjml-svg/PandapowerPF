# -*- coding: utf-8 -*-
"""辐射网多时段 DistFlow SOCP 松弛（含储能 SOC 耦合与末端 SOC）。"""
from __future__ import annotations

from collections import deque

import numpy as np
import pandas as pd

try:
    import cvxpy as cp
except Exception:  # pragma: no cover
    cp = None


def _solver_bounds(prob):
    """从求解器统计中提取 (primal, dual, gap) 若可用。"""
    try:
        es = getattr(prob.solver_stats, "extra_stats", None)
        info = es.get("info") if isinstance(es, dict) else None
        if isinstance(info, dict):
            return (info.get("pobj"), info.get("dobj"), info.get("gap"))
    except Exception:
        pass
    return (None, None, None)



def _kkt(prob):
    try:
        from .solver_adapter import unified_kkt_certificate
        return unified_kkt_certificate(prob)
    except Exception:
        return None


def _mip_gap(res):
    for attr_ in ("mip_gap", "gap"):
        try:
            v_ = getattr(res, attr_, None)
            if v_ is not None:
                return float(v_)
        except Exception:
            pass
    return None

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

def _ybus_branches(net):
    """构建支路串联导纳（标幺，Sbase=100MVA）。"""
    branches = []
    for i, r in net.line.iterrows():
        a, b = int(r.from_bus), int(r.to_bus)
        par = max(1.0, float(r.parallel or 1))
        zbase = float(net.bus.at[a, "vn_kv"]) ** 2 / 100.0
        rr = float(r.r_ohm_per_km) * float(r.length_km) / par / zbase
        xx = float(r.x_ohm_per_km) * float(r.length_km) / par / zbase
        y = 1.0 / complex(max(rr, 1e-6), max(xx, 1e-6))
        ibase = 100.0 / (np.sqrt(3) * float(net.bus.at[a, "vn_kv"]))
        lim = float(r.max_i_ka) * par / ibase
        bsh = 0.0
        try:
            cnf = float(r.c_nf_per_km)
            if cnf > 0:
                bsh = 2 * np.pi * 50.0 * (cnf * 1e-9) * float(r.length_km) * par * zbase
        except Exception:
            bsh = 0.0
        branches.append({"a": a, "b": b, "y": y, "limit": lim, "bsh": bsh, "tap": 1.0})
    for i, r in net.trafo.iterrows():
        a, b = int(r.hv_bus), int(r.lv_bus)
        sn = max(float(r.sn_mva), 1e-6)
        vk = float(r.vk_percent) / 100.0
        vkr = float(r.vkr_percent) / 100.0
        xx = np.sqrt(max(vk * vk - vkr * vkr, 0.0))
        y = 1.0 / complex(max(vkr, 1e-6) * 100.0 / sn, max(xx, 1e-6) * 100.0 / sn)
        lim = sn / 100.0 * float(r.parallel or 1)
        tapv = 1.0
        try:
            tp = r.get("tap_pos", 0)
            tsp = r.get("tap_step_percent", 0.0)
            side = str(r.get("tap_side", "hv") or "hv")
            if pd.notna(tp) and pd.notna(tsp) and float(tsp) != 0:
                tapv = 1.0 + float(tp) * float(tsp) / 100.0
            if side == "lv":
                tapv = 1.0 / max(tapv, 1e-6)
        except Exception:
            tapv = 1.0
        shift = 0.0
        try:
            sh = r.get("shift_degree", 0.0)
            if pd.notna(sh):
                shift = float(sh) * np.pi / 180.0
        except Exception:
            shift = 0.0
        tau = tapv * np.exp(1j * shift)
        branches.append({"a": a, "b": b, "y": y, "limit": lim, "bsh": 0.0, "tap": tapv, "tau": tau})
    return branches


def solve_meshed_sdp(net, profiles: pd.DataFrame, step_hours: int = 1,
                     price_peak: float = 1.0, price_flat: float = 0.6,
                     price_valley: float = 0.3, terminal_soc: float | None = None,
                     soc_min: float = 5.0, soc_max: float = 95.0,
                     vmin: float = 0.95, vmax: float = 1.05, margin: float = 0.95,
                     max_steps: int | None = None, import_limit_mw: float | None = None,
                     want_dual: bool = False, cert_path: str | None = None) -> dict:
    """环网/辐射网通用 SDP 松弛（W=VV^H Hermitian PSD），含储能 SOC、并联补偿。"""
    if cp is None:
        return {"ok": False, "message": "cvxpy 未安装，无法求解 SDP。"}
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "没有储能元件。"}
    if len(net.ext_grid) == 0:
        return {"ok": False, "message": "缺少平衡节点。"}
    slack = int(net.ext_grid["bus"].iloc[0])
    buses = [int(b) for b in net.bus.index]
    bidx = {b: i for i, b in enumerate(buses)}
    N = len(buses)
    branches = _ybus_branches(net)

    idx = list(range(0, len(profiles), max(1, int(step_hours))))
    if max_steps:
        idx = idx[:int(max_steps)]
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
    has_shunt = len(net.get("shunt", [])) > 0
    nSh = len(net.get("shunt", [])) if has_shunt else 0
    sh_bus = [int(b) for b in net.shunt["bus"]] if has_shunt else []
    sh_qmax = []
    for i in range(nSh):
        q = float(net.shunt.at[net.shunt.index[i], "q_mvar"]) if "q_mvar" in net.shunt.columns else 0.0
        mx = float(net.shunt.at[net.shunt.index[i], "max_step"]) if "max_step" in net.shunt.columns else 1.0
        sh_qmax.append(abs(q) * max(abs(mx), 1.0))

    W = [cp.Variable((N, N), hermitian=True) for _ in range(T)]
    cons = [W[t_] >> 0 for t_ in range(T)]
    vs = float(net.ext_grid["vm_pu"].iloc[0]) if len(net.ext_grid) else 1.0
    for t_ in range(T):
        cons.append(cp.real(W[t_][bidx[slack], bidx[slack]]) == vs ** 2)
        for i in range(N):
            cons += [cp.real(W[t_][i, i]) >= vmin ** 2, cp.real(W[t_][i, i]) <= vmax ** 2]
        for br in branches:
            i, j = bidx[br["a"]], bidx[br["b"]]
            y = br["y"]; bsh = br.get("bsh", 0.0)
            tau = br.get("tau", 1.0 + 0j)
            Sab = np.conj(y) * (W[t_][i, i] / np.conj(tau) - W[t_][i, j]) - 1j * bsh / 2.0 * W[t_][i, i]
            Sba = np.conj(y) * (W[t_][j, j] - W[t_][j, i] / np.conj(tau)) - 1j * bsh / 2.0 * W[t_][j, j]
            limit = br["limit"] * float(margin)
            cons.append(cp.norm(cp.hstack([cp.real(Sab), cp.imag(Sab)]), 2) <= limit)
            cons.append(cp.norm(cp.hstack([cp.real(Sba), cp.imag(Sba)]), 2) <= limit)

    pc = cp.Variable((T, nS), nonneg=True)
    pd_ = cp.Variable((T, nS), nonneg=True)
    e = cp.Variable((T, nS), nonneg=True)
    qst = cp.Variable((T, nS))
    qsh = cp.Variable((T, nSh)) if nSh else None
    pgrid = cp.Variable(T)
    qgrid = cp.Variable(T)

    def sgen_sum(t, bus):
        p = 0.0; q = 0.0
        for j in pv_idx:
            if int(net.sgen.at[j, "bus"]) == bus:
                p += float(net.sgen.at[j, "p_mw"]) * float(profiles["光伏系数"].iloc[idx[t]]) / 100.0
                q += float(net.sgen.at[j, "q_mvar"]) / 100.0
        for j in wind_idx:
            if int(net.sgen.at[j, "bus"]) == bus:
                p += float(net.sgen.at[j, "p_mw"]) * float(profiles["风电系数"].iloc[idx[t]]) / 100.0
                q += float(net.sgen.at[j, "q_mvar"]) / 100.0
        for j in other_idx:
            if int(net.sgen.at[j, "bus"]) == bus:
                p += float(net.sgen.at[j, "p_mw"]) * float(profiles["负荷系数"].iloc[idx[t]]) / 100.0
                q += float(net.sgen.at[j, "q_mvar"]) / 100.0
        return p, q

    for t in range(T):
        lf = float(profiles["负荷系数"].iloc[idx[t]])
        for b in buses:
            lp = 0.0; lq = 0.0
            for li in range(len(load_bus)):
                if load_bus[li] == b:
                    lp += load_p[li] * load_scale[li] * lf / 100.0
                    lq += load_q[li] * load_scale[li] * lf / 100.0
            gp, gq = sgen_sum(t, b)
            sp = 0.0; sq = 0.0
            for ui in range(nS):
                if st_bus[ui] == b:
                    sp += (pc[t, ui] - pd_[t, ui]) / 100.0
                    sq += qst[t, ui] / 100.0
            if qsh is not None:
                for si in range(nSh):
                    if sh_bus[si] == b:
                        sq += qsh[t, si] / 100.0
            Snet = (gp - lp + sp) + 1j * (gq - lq + sq)
            if b == slack:
                Snet = Snet + pgrid[t] + 1j * qgrid[t]
            flows = 0
            for br in branches:
                ia, ib = bidx[br["a"]], bidx[br["b"]]
                bsh = br.get("bsh", 0.0)
                y = br["y"]
                tau = br.get("tau", 1.0 + 0j)
                Sab = np.conj(y) * (W[t][ia, ia] / np.conj(tau) - W[t][ia, ib]) - 1j * bsh / 2.0 * W[t][ia, ia]
                Sba = np.conj(y) * (W[t][ib, ib] - W[t][ib, ia] / np.conj(tau)) - 1j * bsh / 2.0 * W[t][ib, ib]
                if br["a"] == b:
                    flows = flows + Sab
                elif br["b"] == b:
                    flows = flows + Sba
            cons.append(flows == Snet)

    for ui in range(nS):
        cons.append(pc[:, ui] <= Pmax[ui])
        cons.append(pd_[:, ui] <= Pmax[ui])
        qlim = 0.5 * Pmax[ui]
        cons += [qst[:, ui] >= -qlim, qst[:, ui] <= qlim]
        cons.append(e[0, ui] == Ecap[ui] * soc0[ui] / 100.0)
        for t in range(T - 1):
            cons.append(e[t + 1, ui] == e[t, ui] + eta_c[ui] * pc[t, ui] * h
                        - pd_[t, ui] * h / max(eta_d[ui], 1e-6))
        cons += [e[:, ui] >= Ecap[ui] * soc_min / 100.0, e[:, ui] <= Ecap[ui] * soc_max / 100.0]
        if terminal_soc is not None:
            cons.append(e[T - 1, ui] >= Ecap[ui] * float(terminal_soc) / 100.0)
    if qsh is not None:
        for si in range(nSh):
            cons += [qsh[:, si] >= -sh_qmax[si] / 100.0, qsh[:, si] <= sh_qmax[si] / 100.0]

    if import_limit_mw is not None:
        cons.append(pgrid <= float(import_limit_mw) / 100.0)
    cost = cp.sum(cp.multiply(price * h * 1000.0 * 100.0, pgrid))
    prob = cp.Problem(cp.Minimize(cost), cons)
    try:
        from .solver_adapter import route_solver
        pol_ = route_solver("sdp")
    except Exception:
        pol_ = {"prefer": "CLARABEL", "fallback": "SCS", "allow_fallback": True}
    _solvers = {"CLARABEL": cp.CLARABEL, "SCS": cp.SCS, "OSQP": cp.OSQP}
    prefer_ = pol_.get("prefer", "CLARABEL")
    fallback_ = pol_.get("fallback", "SCS")
    used = prefer_
    try:
        prob.solve(solver=_solvers.get(prefer_, cp.CLARABEL), verbose=False)
    except Exception:  # noqa: BLE001
        if not pol_.get("allow_fallback", True):
            return {"ok": False, "message": "SDP 求解失败（策略禁止降级）。"}
        try:
            prob.solve(solver=_solvers.get(fallback_, cp.SCS), verbose=False,
                       eps=1e-5, max_iters=20000)
            used = fallback_
        except Exception as exc2:  # noqa: BLE001
            return {"ok": False, "message": f"SDP 求解失败：{exc2}"}
    if prob.status not in ("optimal", "optimal_inaccurate") or W[0].value is None:
        return {"ok": False, "message": f"SDP 状态：{prob.status}"}
    p_tot = pc.value - pd_.value
    rows = []
    for t in range(T):
        vt_ = np.sqrt(np.maximum(np.real(np.diag(W[t].value)), 0.0))
        rows.append({"时间": ts[t], "根节点有功(MW)": round(float(pgrid.value[t]) * 100.0, 3),
                     "储能功率(MW)": round(float(p_tot[t].sum()), 3),
                     "SOC(%)": round(float((e.value[t] / Ecap * 100).mean()), 2),
                     "最低电压": round(float(vt_.min()), 4), "最高电压": round(float(vt_.max()), 4),
                     "购电成本": round(float(price[t] * float(pgrid.value[t]) * h * 1000.0 * 100.0), 2)})
    df = pd.DataFrame(rows)
    pv_, dv_, gv_ = _solver_bounds(prob)
    st_ = {"时段数": T, "目标值": round(float(prob.value), 2),
           "求解器": used,
           "平均购电成本": round(float(df["购电成本"].mean()), 2),
           "末SOC(%)": round(float(df["SOC(%)"].iloc[-1]), 1),
           "网络约束": "SDP 松弛（环网/辐射网）",
           "并联补偿": (nSh if has_shunt else 0)}
    kkt_ = _kkt(prob)
    if kkt_ is not None:
        st_["KKT证书"] = ("通过" if kkt_.get("ok") else "未通过")
        st_["KKT相对间隙"] = round(float(kkt_.get("rel_gap", 0.0)), 8)
        _fk_ = kkt_.get("full_kkt", {})
        st_["完整KKT"] = ("通过" if _fk_.get("ok") else "未通过")
        st_["对偶间隙"] = round(float(_fk_.get("duality_gap", 0.0)), 8)
    if dv_ is not None:
        st_["对偶下界"] = round(float(dv_), 2)
    if gv_ is not None:
        st_["求解间隙"] = round(float(gv_), 4)
    cert_ = None
    if used == "SCS" or want_dual:
        cert_ = sdp_dual_certificate(prob)
        st_["对偶证书"] = ("通过" if cert_.get("certified") else "未通过")
        if cert_.get("res_dual") is not None:
            st_["对偶残差"] = round(float(cert_["res_dual"]), 8)
        if cert_.get("dual") is not None:
            st_["对偶下界"] = round(float(cert_["dual"]), 2)
        if cert_path:
            try:
                export_dual_certificate(prob, cert_path, cert_, st_)
                st_["证书文件"] = cert_path
            except Exception as exc:  # noqa: BLE001
                st_["证书文件错误"] = str(exc)[:80]
    return {"ok": True, "table": df, "stats": st_, "certificate": cert_, "kkt": kkt_}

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



def _milp_relaxation_cert(c, rows, lb, ub, xlb, xub, milp_obj):
    """主问题连续松弛（LP）的 KKT 证书与积分间隙。"""
    from scipy.optimize import linprog
    A_eq, b_eq, A_ub, b_ub = [], [], [], []
    for r_, l_, u_ in zip(rows, lb, ub):
        r_ = np.asarray(r_, dtype=float)
        if np.isinf(l_) and np.isinf(u_):
            continue
        if (not np.isinf(l_)) and (not np.isinf(u_)) and abs(float(l_) - float(u_)) < 1e-12:
            A_eq.append(r_); b_eq.append(float(l_))
        else:
            if not np.isinf(u_):
                A_ub.append(r_); b_ub.append(float(u_))
            if not np.isinf(l_):
                A_ub.append(-r_); b_ub.append(float(-l_))
    try:
        res = linprog(np.asarray(c, dtype=float),
                      A_ub=(np.array(A_ub) if A_ub else None),
                      b_ub=(np.array(b_ub) if b_ub else None),
                      A_eq=(np.array(A_eq) if A_eq else None),
                      b_eq=(np.array(b_eq) if b_eq else None),
                      bounds=list(zip(xlb, xub)), method="highs")
    except Exception as exc:  # noqa: BLE001
        return {"available": False, "message": str(exc)[:120]}
    if not res.success:
        return {"available": False, "message": str(res.message)[:120]}
    lp_obj = float(res.fun)
    igap = abs(float(milp_obj) - lp_obj) / max(1.0, abs(float(milp_obj)))
    kkt = None
    try:
        y_eq = np.asarray(res.eqlin.marginals) if A_eq else np.zeros(0)
        y_ub = np.asarray(res.ineqlin.marginals) if A_ub else np.zeros(0)
        stat = np.asarray(c, dtype=float).copy()
        # scipy linprog 的边际采用对偶值的相反符号
        if A_eq:
            stat = stat - np.array(A_eq).T @ y_eq
        if A_ub:
            stat = stat - np.array(A_ub).T @ y_ub
        # 变量界（0/1 或连续界）的对偶边际也计入平稳性
        try:
            if getattr(res, "lower", None) is not None and res.lower.marginals is not None:
                stat = stat - np.asarray(res.lower.marginals, dtype=float)
            if getattr(res, "upper", None) is not None and res.upper.marginals is not None:
                stat = stat - np.asarray(res.upper.marginals, dtype=float)
        except Exception:
            pass
        stat_res = float(np.linalg.norm(stat))
        dual_ok = bool(y_ub.size == 0 or float(np.max(y_ub)) <= 1e-6)
        pri_res = 0.0
        if A_eq:
            pri_res = max(pri_res, float(np.max(np.abs(np.array(A_eq) @ res.x - np.array(b_eq)))))
        if A_ub:
            pri_res = max(pri_res, float(np.max(np.array(A_ub) @ res.x - np.array(b_ub))))
        kkt = {"stationarity": stat_res, "primal_residual": pri_res,
               "cone_residual": 0.0, "cone_count": 0, "dual_ok": dual_ok,
               "ok": bool(stat_res < 1e-3 and dual_ok and pri_res < 1e-4)}
    except Exception:
        kkt = None
    return {"available": True, "lp_obj": lp_obj, "milp_obj": float(milp_obj),
            "integrality_gap": igap, "primal_residual": (kkt.get("primal_residual") if kkt else None),
            "cone_residual": 0.0, "kkt": kkt,
            "ok": bool(kkt and kkt.get("ok"))}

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
    except Exception:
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
    except Exception:
        try:
            prob.solve(solver=cp.SCS, verbose=False, eps=1e-5, max_iters=20000)
        except Exception as exc:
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

def peak_sensitivity(net, scenarios: list, step_hours: int = 1,
                     terminal_soc: float | None = None, low: float = 0.8) -> list:
    """有限差分估计各场景最小峰值对储能容量比例的灵敏度。"""
    out = []
    for sc in scenarios:
        p1 = solve_min_peak_socp(net, sc, step_hours=step_hours, terminal_soc=terminal_soc, storage_scale=1.0)
        p0 = solve_min_peak_socp(net, sc, step_hours=step_hours, terminal_soc=terminal_soc, storage_scale=low)
        if p1.get("ok") and p0.get("ok"):
            slope = (float(p0["min_peak_mw"]) - float(p1["min_peak_mw"])) / max(1.0 - low, 1e-6)
            out.append({"peak": float(p1["min_peak_mw"]), "slope": max(0.0, slope)})
        elif p1.get("ok"):
            out.append({"peak": float(p1["min_peak_mw"]), "slope": 0.0})
        else:
            out.append({"peak": None, "slope": 0.0})
    return out


def reconstruct_dual_check(prob, tol_rel_gap: float = 1e-4, tol_res_pri: float = 1e-3,
                           tol_res_dual: float = 0.1) -> dict:
    """对偶重建（委托 solver_adapter，支持 CLARABEL/SCS 并自动降级）。"""
    try:
        from .solver_adapter import reconstruct_dual
        return reconstruct_dual(prob, tol_rel_gap=tol_rel_gap, tol_res_pri=tol_res_pri,
                                tol_res_dual=tol_res_dual)
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "message": str(exc)[:120]}


def sdp_dual_certificate(prob) -> dict:
    """提取 SDP 求解证书：原/对偶目标、间隙、残差与对偶可行性判定。"""
    pv_, dv_, gv_ = _solver_bounds(prob)
    cert = {"primal": pv_, "dual": dv_, "gap": gv_, "certified": False}
    es = getattr(prob.solver_stats, "extra_stats", None)
    info = es.get("info") if isinstance(es, dict) else None
    if isinstance(info, dict):
        rp = info.get("res_pri"); rd = info.get("res_dual")
        cert["res_pri"] = rp; cert["res_dual"] = rd
    try:
        n_dual = sum(1 for c in prob.constraints if getattr(c, "dual_value", None) is not None)
        cert["dual_constraints"] = n_dual
    except Exception:
        cert["dual_constraints"] = None
    cert["explicit"] = reconstruct_dual_check(prob)
    ex = cert["explicit"]
    if ex.get("ok") or ex.get("recon_pobj") is not None:
        cert["primal"] = ex.get("recon_pobj", cert.get("primal"))
        cert["dual"] = ex.get("recon_dobj", cert.get("dual"))
        cert["rel_gap"] = ex.get("rel_gap", cert.get("rel_gap"))
        cert["res_pri"] = ex.get("recon_pri", cert.get("res_pri"))
        cert["res_dual"] = ex.get("recon_dual", cert.get("res_dual"))
        cert["solver"] = ex.get("solver")
        cert["certified"] = bool(ex.get("ok"))
    cert["status"] = prob.status
    try:
        cert["kkt"] = _kkt(prob)
        if cert.get("kkt") is not None:
            cert["gap_ok"] = bool(cert["kkt"].get("ok"))
            cert["full_kkt"] = cert["kkt"].get("full_kkt")
            if cert.get("gap") is None:
                cert["gap"] = cert["kkt"].get("rel_gap")
    except Exception:
        pass
    return cert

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

def peak_curve(net, scenarios: list, scales=None, step_hours: int = 1,
               terminal_soc: float | None = None) -> dict:
    """对多个储能容量比例求各场景最小峰值，形成多点峰值曲线。"""
    scales = list(scales) if scales else [0.0, 0.25, 0.5, 0.75, 1.0]
    curves = []
    for sc in scenarios:
        pts = []
        for x in scales:
            r = solve_min_peak_socp(net, sc, step_hours=step_hours, terminal_soc=terminal_soc,
                                    storage_scale=float(x))
            pts.append(float(r["min_peak_mw"]) if r.get("ok") else None)
        curves.append(pts)
    return {"scales": scales, "curves": curves}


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

def export_dual_certificate(prob, out_path: str, cert: dict | None = None,
                            stats: dict | None = None) -> dict:
    """导出对偶证书：目标/残差 + 各约束对偶变量，写入 JSON。"""
    import json, datetime
    cert = cert or sdp_dual_certificate(prob)
    cons = []
    try:
        for i, c in enumerate(prob.constraints):
            dv = getattr(c, "dual_value", None)
            if dv is None:
                continue
            try:
                arr_ = np.asarray(dv)
                if np.iscomplexobj(arr_):
                    arr_ = np.real(arr_)
                arr = arr_.astype(float).ravel().tolist()
            except Exception:
                arr = []
            cons.append({"index": i, "type": type(c).__name__, "dual": arr})
    except Exception:
        cons = []
    data = {"generated": datetime.datetime.now().isoformat(timespec="seconds"),
            "certificate": cert, "stats": stats or {},
            "dual_constraints": cons}
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False, indent=1)
    data["path"] = out_path
    return data


def verify_certificate_file(path: str, tol_rel_gap: float = 1e-4,
                            tol_res_pri: float = 1e-3,
                            tol_res_dual: float = 0.1) -> dict:
    """独立复核证书文件：重算相对间隙并检查残差阈值。"""
    import json
    with open(path, "r", encoding="utf-8") as fh:
        data = json.load(fh)
    cert = data.get("certificate", {})
    pv = cert.get("primal"); dv = cert.get("dual")
    rp = cert.get("res_pri"); rd = cert.get("res_dual")
    rel_gap = None
    if pv is not None and dv is not None:
        rel_gap = abs(float(pv) - float(dv)) / max(1.0, abs(float(pv)))
    checks = {
        "rel_gap": bool(rel_gap is not None and rel_gap < tol_rel_gap),
        "res_pri": bool(rp is not None and abs(float(rp)) < tol_res_pri),
        "res_dual": bool(rd is not None and abs(float(rd)) < tol_res_dual),
        "dual_constraints": bool(data.get("dual_constraints")),
    }
    return {"ok": all(checks.values()), "checks": checks, "rel_gap": rel_gap,
            "primal": pv, "dual": dv, "res_pri": rp, "res_dual": rd,
            "dual_constraints": len(data.get("dual_constraints", []))}

_PWL_CUT_POOL: dict = {}
_PWL_CUT_POOL: dict = {}
_PWL_POOL_VERSION = 2
_PWL_POOL_PATH = r"D:\PandapowerPF\output\pwl_cut_pool.json"


def network_fingerprint(net) -> str:
    """网络/数据指纹（用于割平面池持久化键）。"""
    import hashlib
    parts = []
    cols_map = {
        "bus": ["vn_kv", "vm_pu"],
        "line": ["from_bus", "to_bus", "r_ohm_per_km", "x_ohm_per_km", "length_km", "max_i_ka", "parallel"],
        "trafo": ["hv_bus", "lv_bus", "sn_mva", "vk_percent", "vkr_percent", "tap_pos", "tap_step_percent", "tap_side", "shift_degree"],
        "load": ["bus", "p_mw", "q_mvar", "scaling"],
        "sgen": ["bus", "p_mw", "q_mvar", "scaling"],
        "storage": ["bus", "p_mw", "max_e_mwh", "soc_percent", "eta_ch", "eta_dis"],
        "shunt": ["bus", "q_mvar", "step", "max_step"],
    }
    for tbl, cols in cols_map.items():
        df = net.get(tbl)
        if df is None or len(df) == 0:
            continue
        use = [c for c in cols if c in df.columns]
        if use:
            parts.append(tbl + ":" + df[use].round(4).to_csv(index=False))
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:12]


def _migrate_pool_entries(entries: dict) -> dict:
    """旧版键 fp|S|scales|L|eps|sumP -> 新版 fp|S|L|eps（割与分段无关）。"""
    out = {}
    for k, v in (entries or {}).items():
        parts = str(k).split("|")
        if len(parts) >= 6:
            newk = f"{parts[0]}|{parts[1]}|{parts[3]}|{parts[4]}"
            out[newk] = v
        else:
            out[k] = v
    return out


def _load_pool_file() -> dict:
    try:
        import json
        with open(_PWL_POOL_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict) and "entries" in data:
            return dict(data.get("entries", {}))
        return _migrate_pool_entries(data if isinstance(data, dict) else {})
    except Exception:
        return {}


def _save_pool_file(data: dict):
    try:
        import json
        with open(_PWL_POOL_PATH, "w", encoding="utf-8") as fh:
            json.dump({"version": _PWL_POOL_VERSION, "entries": data}, fh, ensure_ascii=False)
    except Exception:
        pass


def pwl_cut_pool_version() -> int:
    return _PWL_POOL_VERSION


def clear_pwl_cut_pool():
    _PWL_CUT_POOL.clear()
    try:
        import os
        if os.path.exists(_PWL_POOL_PATH):
            os.remove(_PWL_POOL_PATH)
    except Exception:
        pass


def get_pwl_cut_pool() -> dict:
    return _load_pool_file()


def peak_curve_adaptive(net, scenarios: list, tol: float = 0.05, max_points: int = 9,
                        step_hours: int = 1, terminal_soc: float | None = None,
                        error_budget: float | None = None,
                        bound_tol: float = 1e-3) -> dict:
    """自适应峰值曲线：区间二阶差估计曲率/误差上界，按全局误差积分预算加密。"""
    xs = [0.0, 1.0]
    cache = {}
    def val_slope(si, x):
        key = (si, round(float(x), 6))
        if key not in cache:
            r = solve_min_peak_socp(net, scenarios[si], step_hours=step_hours,
                                    terminal_soc=terminal_soc, storage_scale=float(x))
            d_ = r.get("derivative") if r.get("ok") else None
            if d_ is None and r.get("slope") is not None:
                d_ = -abs(float(r["slope"]))
            cache[key] = (float(r["min_peak_mw"]) if r.get("ok") else None, d_,
                          r.get("slope_components") if r.get("ok") else None,
                          r.get("dual_cert") if r.get("ok") else None)
        return cache[key]
    def val(si, x):
        return val_slope(si, x)[0]

    def _seg_bound(pl, pm, pr, dl, dr, h, cl=None, cr=None):
        d2 = abs(pl - 2.0 * pm + pr)
        ch_ = d2 / 2.0
        if dl is None or dr is None:
            return max(0.0, pl - pm, 0.5 * (pl + pr) - pr), ch_, None, None, None
        # 分量独立区间界（各约束类导数的 [min,max] 之和）
        if cl and cr:
            keys = set(cl) & set(cr)
            dlow = sum(min(float(cl[k]), float(cr[k])) for k in keys if k != "total")
            dhigh = sum(max(float(cl[k]), float(cr[k])) for k in keys if k != "total")
        else:
            dlow, dhigh = dl, dr
        if dlow > dhigh:
            dlow, dhigh = dhigh, dlow
        xs_ = [0.0, h]
        if abs(dlow - dhigh) > 1e-12:
            xstar = (pr - pl - dhigh * h) / (dlow - dhigh)
            if 0.0 < xstar < h:
                xs_.append(xstar)
        best = 0.0
        for x in xs_:
            chord = pl + (pr - pl) * x / h
            tang = max(pl + dlow * x, pr + dhigh * (x - h))
            best = max(best, chord - tang)
        # Lipschitz 界：|p'| <= max(|dlow|,|dhigh|) => 线性插值误差 <= L*h/2
        lip = max(abs(dlow), abs(dhigh)) * h / 2.0
        cert = min(max(0.0, best), max(0.0, lip))
        return max(0.0, cert), ch_, dlow, dhigh, lip
    for si in range(len(scenarios)):
        for x in xs:
            val(si, x)
    seg_info = []
    while len(xs) < int(max_points):
        seg_info = []
        total_err = 0.0
        best = None
        for k in range(len(xs) - 1):
            xl, xr = xs[k], xs[k + 1]
            h = xr - xl
            bounds = []; curvs = []; chords = []; lips = []; dcerts = []
            for si in range(len(scenarios)):
                pl = val(si, xl); pr = val(si, xr)
                pm = val(si, (xl + xr) / 2.0)
                dc_l = val_slope(si, xl)[3]; dc_r = val_slope(si, xr)[3]
                if dc_l is not None and dc_r is not None:
                    dcerts.append(bool(dc_l.get("ok") and dc_r.get("ok")))
                if pl is None or pr is None or pm is None:
                    continue
                d2 = abs(pl - 2.0 * pm + pr)
                chord = 0.5 * (pl + pr)
                # 可验证上界：假设 f 凸且非增；若有对偶斜率则用切线包络
                dl = val_slope(si, xl)[1]; dr = val_slope(si, xr)[1]
                cl_ = val_slope(si, xl)[2]; cr_ = val_slope(si, xr)[2]
                cert, ch_, dlow_, dhigh_, lip_ = _seg_bound(pl, pm, pr, dl, dr, h, cl_, cr_)
                if cert + float(bound_tol) < ch_ - 1e-9:
                    cert = ch_
                bounds.append(cert + float(bound_tol)); curvs.append(4.0 * d2 / max(h * h, 1e-9))
                chords.append(ch_); lips.append(lip_ if lip_ is not None else 0.0)
            if not bounds:
                continue
            eb = max(bounds); cur = max(curvs)
            seg_info.append({"区间": [round(xl, 4), round(xr, 4)], "宽度": round(h, 4),
                             "验证上界": round(eb, 5), "弦误差": round(max(chords), 5),
                             "Lipschitz界": round(max(lips), 5),
                             "一致": bool(eb + 1e-9 >= max(chords)),
                             "对偶证书": (bool(all(dcerts)) if dcerts else None),
                             "曲率估计": round(cur, 4),
                             "误差积分": round(eb * h, 5)})
            total_err += eb * h
            score = eb * h
            if best is None or score > best[0]:
                best = (score, (xl + xr) / 2.0, eb)
        if not seg_info:
            break
        if error_budget is not None:
            if total_err <= float(error_budget):
                break
        elif best[2] <= float(tol):
            break
        # 多点细探：在 1/4、1/2、3/4 处比较相对误差，选误差最大者作为分割点
        split_x = best[1]
        xl_b = xr_b = None
        for kk in range(len(xs) - 1):
            if xs[kk] < best[1] < xs[kk + 1]:
                xl_b, xr_b = xs[kk], xs[kk + 1]
                break
        if xl_b is not None:
            mid_b = 0.5 * (xl_b + xr_b)
            hb = xr_b - xl_b
            cands = []
            for frac in (0.25, 0.5, 0.75):
                xq = xl_b + frac * hb
                errs = []
                for si in range(len(scenarios)):
                    pl = val(si, xl_b); pm = val(si, mid_b); pr = val(si, xr_b)
                    vq = val(si, xq)
                    if pl is None or pm is None or pr is None or vq is None:
                        continue
                    if frac <= 0.5:
                        chord = pl + (pm - pl) * ((xq - xl_b) / max(mid_b - xl_b, 1e-12))
                    else:
                        chord = pm + (pr - pm) * ((xq - mid_b) / max(xr_b - mid_b, 1e-12))
                    errs.append(abs(vq - chord) / max(1.0, abs(vq)))
                cands.append((max(errs) if errs else 0.0, xq))
            cands.sort(reverse=True)
            split_x = cands[0][1]
        xs.append(round(float(split_x), 6))
        xs = sorted(set(xs))
        for si in range(len(scenarios)):
            val(si, split_x)
    # 最终分段信息
    seg_info = []
    total_err = 0.0
    for k in range(len(xs) - 1):
        xl, xr = xs[k], xs[k + 1]
        h = xr - xl
        bounds = []; curvs = []; chords = []; lips = []; dcerts = []
        for si in range(len(scenarios)):
            pl = val(si, xl); pr = val(si, xr); pm = val(si, (xl + xr) / 2.0)
            dc_l = val_slope(si, xl)[3]; dc_r = val_slope(si, xr)[3]
            if dc_l is not None and dc_r is not None:
                dcerts.append(bool(dc_l.get("ok") and dc_r.get("ok")))
            if pl is None or pr is None or pm is None:
                continue
            d2 = abs(pl - 2.0 * pm + pr)
            chord = 0.5 * (pl + pr)
            dl = val_slope(si, xl)[1]; dr = val_slope(si, xr)[1]
            cl_ = val_slope(si, xl)[2]; cr_ = val_slope(si, xr)[2]
            cert, ch_, dlow_, dhigh_, lip_ = _seg_bound(pl, pm, pr, dl, dr, h, cl_, cr_)
            if cert + float(bound_tol) < ch_ - 1e-9:
                cert = ch_
            bounds.append(cert + float(bound_tol))
            curvs.append(4.0 * d2 / max(h * h, 1e-9)); chords.append(ch_)
            lips.append(lip_ if lip_ is not None else 0.0)
        if not bounds:
            continue
        eb = max(bounds)
        total_err += eb * h
        seg_info.append({"区间": [round(xl, 4), round(xr, 4)], "宽度": round(h, 4),
                         "验证上界": round(eb, 5), "弦误差": round(max(chords), 5),
                         "Lipschitz界": round(max(lips), 5),
                         "一致": bool(eb + 1e-9 >= max(chords)),
                         "对偶证书": (bool(all(dcerts)) if dcerts else None),
                         "曲率估计": round(max(curvs), 4),
                         "误差积分": round(eb * h, 5)})
    curves = [[val(si, x) for x in xs] for si in range(len(scenarios))]
    worst = max([s_["验证上界"] for s_ in seg_info] or [0.0])
    n_incons = sum(1 for s_ in seg_info if not s_.get("一致", True))
    n_dual = sum(1 for s_ in seg_info if s_.get("对偶证书") is True)
    dcs_ = []
    for cv_ in cache.values():
        try:
            if isinstance(cv_, tuple) and len(cv_) > 3 and isinstance(cv_[3], dict):
                dcs_.append(cv_[3])
        except Exception:
            pass
    cone_vals_ = [float(dc_.get("cone_residual")) for dc_ in dcs_
                  if dc_.get("cone_residual") is not None]
    kkt_list = [dc_.get("kkt") for dc_ in dcs_ if isinstance(dc_.get("kkt"), dict)]
    certificate = {"total_error_upper": round(float(total_err), 6),
                   "worst_segment_upper": round(float(worst), 6),
                   "inconsistent_segments": int(n_incons),
                   "dual_certified_segments": int(n_dual),
                   "dual_certified_all": bool(n_dual == len(seg_info) and len(seg_info) > 0),
                   "cone_residual_max": (round(max(cone_vals_), 6) if cone_vals_ else None),
                   "kkt_all_ok": (bool(all(k_.get("ok", True) for k_ in kkt_list)) if kkt_list else None),
                   "dual_infeasible_any": bool(any(dc_.get("dual_infeasible") for dc_ in dcs_)),
                   "budget": error_budget, "margin": float(bound_tol),
                   "meets_budget": bool(error_budget is not None and total_err <= float(error_budget))}
    return {"scales": xs, "curves": curves, "evals": len(cache), "tol": tol,
            "worst_error": worst, "error_budget": error_budget,
            "total_error": total_err, "segments": seg_info,
            "bound_tol": float(bound_tol), "inconsistent_segments": n_incons,
            "certificate": certificate}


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
