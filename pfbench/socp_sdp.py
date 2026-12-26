# -*- coding: utf-8 -*-
"""SDP 环网求解器"""
from __future__ import annotations

import logging

import cvxpy as cp
import numpy as np
import pandas as pd

from .certificates import (_kkt, _solver_bounds, export_dual_certificate,
                          sdp_dual_certificate)
from .timeseries import _classify_sgen

_LOGGER = logging.getLogger("pfbench.socp_sdp")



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
    except Exception as exc_pref:  # noqa: BLE001
        _LOGGER.warning("SDP 首选求解器 %s 失败：%s", prefer_, exc_pref,
                        extra={"event": "solver_fallback", "prefer": prefer_})
        if not pol_.get("allow_fallback", True):
            _LOGGER.error("SDP 求解失败且策略禁止降级")
            return {"ok": False, "message": "SDP 求解失败（策略禁止降级）。"}
        try:
            prob.solve(solver=_solvers.get(fallback_, cp.SCS), verbose=False,
                       eps=1e-5, max_iters=20000)
            used = fallback_
            _LOGGER.warning("SDP 已回退求解器：%s -> %s", prefer_, fallback_,
                            extra={"event": "solver_fallback", "prefer": prefer_, "fallback": fallback_})
        except Exception as exc2:  # noqa: BLE001
            _LOGGER.exception("SDP 求解失败：%s", exc2)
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


__all__ = ["_ybus_branches", "solve_meshed_sdp"]
