# -*- coding: utf-8 -*-
"""网络可行性：储能注入裕度与调度校核（基于逐时段潮流二分搜索）。"""
from __future__ import annotations

import numpy as np
import pandas as pd

from . import engine


def _run(net, case):
    engine._runpp(net, {**case, "calc": "loadflow"}, "results")


def _ok(net, limit_percent: float, vmin: float, vmax: float) -> bool:
    if len(net.res_line) and float(net.res_line["loading_percent"].max()) > limit_percent:
        return False
    if len(net.res_trafo) and float(net.res_trafo["loading_percent"].max()) > limit_percent:
        return False
    v = net.res_bus["vm_pu"].astype(float)
    return bool((v.min() >= vmin) and (v.max() <= vmax))


def headroom_limits(net, profiles: pd.DataFrame, case: dict, limit_percent: float = 100.0,
                    margin: float = 0.95, vmin: float = 0.90, vmax: float = 1.10,
                    max_p: float | None = None) -> pd.DataFrame:
    """逐时段计算储能可充/可放功率上限（满足线路负载率与电压约束）。"""
    st = net.get("storage")
    if st is None or len(st) == 0:
        return pd.DataFrame()
    ui = int(st.index[0])
    P = float(abs(float(st.at[ui, "p_mw"]))) or 1.0
    P = float(max_p) if max_p else P
    base_scaling = net.load["scaling"].astype(float).copy() if len(net.load) else None
    p0 = float(st.at[ui, "p_mw"])
    lim = float(limit_percent) * float(margin)
    rows = []
    for _, row in profiles.iterrows():
        lf = float(row.get("负荷系数", 1.0))
        if base_scaling is not None:
            net.load["scaling"] = base_scaling.values * lf
        net.storage.at[ui, "p_mw"] = 0.0
        _run(net, case)
        if not _ok(net, lim, vmin, vmax):
            rows.append({"时间": row.get("时间", None), "充电上限(MW)": 0.0, "放电上限(MW)": 0.0})
            continue
        out = {}
        for sign, key in ((-1.0, "放电上限(MW)"), (1.0, "充电上限(MW)")):
            lo, hi = 0.0, P
            if not _ok_safe(net, sign * P, ui, case, lim, vmin, vmax):
                hi = 0.0
            else:
                for _ in range(8):
                    mid = (lo + hi) / 2
                    if _ok_safe(net, sign * mid, ui, case, lim, vmin, vmax):
                        lo = mid
                    else:
                        hi = mid
                hi = lo
            out[key] = round(hi, 2)
        rows.append({"时间": row.get("时间", None), **out})
    net.storage.at[ui, "p_mw"] = p0
    if base_scaling is not None:
        net.load["scaling"] = base_scaling.values
    return pd.DataFrame(rows)


def _ok_safe(net, p, ui, case, lim, vmin, vmax) -> bool:
    net.storage.at[ui, "p_mw"] = float(p)
    try:
        _run(net, case)
        return _ok(net, lim, vmin, vmax)
    except Exception:
        return False


def check_schedule(net, profiles: pd.DataFrame, schedule: pd.DataFrame, case: dict,
                   limit_percent: float = 100.0, vmin: float = 0.90,
                   vmax: float = 1.10) -> dict:
    """用给定储能调度逐时段校核网络越限。"""
    st = net.get("storage")
    if st is None or len(st) == 0 or schedule is None or len(schedule) == 0:
        return {"ok": False, "message": "缺少储能或调度结果。"}
    ui = int(st.index[0])
    base_scaling = net.load["scaling"].astype(float).copy() if len(net.load) else None
    p0 = float(st.at[ui, "p_mw"])
    rows = []
    for k, (_, srow) in enumerate(schedule.iterrows()):
        if k >= len(profiles):
            break
        lf = float(profiles.iloc[k].get("负荷系数", 1.0))
        if base_scaling is not None:
            net.load["scaling"] = base_scaling.values * lf
        net.storage.at[ui, "p_mw"] = float(srow.get("储能功率(MW)", 0.0))
        try:
            _run(net, case)
            load_max = 0.0
            if len(net.res_line):
                load_max = max(load_max, float(net.res_line["loading_percent"].max()))
            if len(net.res_trafo):
                load_max = max(load_max, float(net.res_trafo["loading_percent"].max()))
            v = net.res_bus["vm_pu"].astype(float)
            rows.append({"时段": k, "最大负载率(%)": round(load_max, 2),
                         "最低电压": round(float(v.min()), 4),
                         "最高电压": round(float(v.max()), 4),
                         "越限": ("是" if (load_max > limit_percent or v.min() < vmin or v.max() > vmax) else "否")})
        except Exception as exc:  # noqa: BLE001
            rows.append({"时段": k, "最大负载率(%)": None, "最低电压": None,
                         "最高电压": None, "越限": f"不收敛:{exc}"})
    net.storage.at[ui, "p_mw"] = p0
    if base_scaling is not None:
        net.load["scaling"] = base_scaling.values
    df = pd.DataFrame(rows)
    bad = int((df["越限"] != "否").sum()) if len(df) else 0
    return {"ok": True, "table": df, "violations": bad,
            "stats": {"校核时段": len(df), "越限时段": bad}}

def _build_ptdf(net, slack_bus: int):
    """构建直流潮流 PTDF（MW 注入 -> MW 支路潮流）。"""
    buses = [int(b) for b in net.bus.index]
    N = len(buses)
    pos = {b: i for i, b in enumerate(buses)}
    Sbase = 1.0
    rows = []
    branches = []
    for i, r in net.line.iterrows():
        a, b = int(r.from_bus), int(r.to_bus)
        zbase = float(net.bus.at[a, "vn_kv"]) ** 2 / Sbase
        x = float(r.x_ohm_per_km) * float(r.length_km) / max(1.0, float(r.parallel or 1))
        x_pu = x / zbase if zbase > 0 else 1e-6
        bval = 1.0 / max(x_pu, 1e-6)
        rows.append((pos[a], pos[b], bval)); branches.append(("line", int(i)))
    for i, r in net.trafo.iterrows():
        a, b = int(r.hv_bus), int(r.lv_bus)
        sn = float(r.sn_mva); vk = float(r.vk_percent)
        x_pu = (vk / 100.0) * (Sbase / max(sn, 1e-6))
        # 分接头变比：tap = 1 + tap_pos*tap_step/100（按 hv 侧近似）
        tap = 1.0
        try:
            tp = r.get("tap_pos", 0)
            tsp = r.get("tap_step_percent", 0.0)
            if pd.notna(tp) and pd.notna(tsp) and float(tsp) != 0:
                tap = 1.0 + float(tp) * float(tsp) / 100.0
        except Exception:
            tap = 1.0
        x_pu = x_pu * max(tap, 0.5) if tap > 0 else x_pu
        bval = 1.0 / max(x_pu, 1e-6)
        rows.append((pos[a], pos[b], bval)); branches.append(("trafo", int(i)))
    if not rows:
        return None
    Bf = np.zeros((len(rows), N))
    Bbus = np.zeros((N, N))
    for k, (i, j, bv) in enumerate(rows):
        Bf[k, i] = bv; Bf[k, j] = -bv
        Bbus[i, i] += bv; Bbus[j, j] += bv
        Bbus[i, j] -= bv; Bbus[j, i] -= bv
    s_idx = pos[slack_bus]
    keep = [i for i in range(N) if i != s_idx]
    Bred = Bbus[np.ix_(keep, keep)]
    try:
        inv = np.linalg.inv(Bred)
    except Exception:
        inv = np.linalg.pinv(Bred)
    # PTDF[l, k] = Bf[l, keep] @ inv[:, keep_col]；松弛节点列为 0
    PTDF = np.zeros((len(rows), N))
    PTDF[:, keep] = Bf[:, keep] @ inv
    return {"PTDF": PTDF, "branches": branches, "slack": slack_bus, "buses": buses}


def dc_constraints(net, profiles: pd.DataFrame, case: dict, margin: float = 0.95,
                   limit_percent: float = 100.0, scenarios: list | None = None) -> dict:
    """直流潮流联合约束：各时段各支路潮流 = 基态 + Σ PTDF·储能注入 <= 限值。"""
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "没有储能元件。"}
    if len(net.ext_grid) == 0:
        return {"ok": False, "message": "缺少平衡节点。"}
    slack = int(net.ext_grid["bus"].iloc[0])
    ptdf_info = _build_ptdf(net, slack)
    if ptdf_info is None:
        return {"ok": False, "message": "网络没有支路。"}
    PTDF = ptdf_info["PTDF"]
    branches = ptdf_info["branches"]
    buses = ptdf_info["buses"]
    storage_buses = sorted({int(b) for b in st["bus"]})
    sb_idx = [buses.index(b) for b in storage_buses]

    base_scaling = net.load["scaling"].astype(float).copy() if len(net.load) else None
    p0 = st["p_mw"].copy()
    sgen0 = net.sgen["scaling"].astype(float).copy() if len(net.sgen) else None
    try:
        from .timeseries import _classify_sgen
        pv_idx, wind_idx, other_idx = _classify_sgen(net)
    except Exception:
        pv_idx, wind_idx, other_idx = [], [], []

    def build_one(prof: pd.DataFrame):
        rows, rhs = [], []
        for _, row in prof.iterrows():
            lf = float(row.get("负荷系数", 1.0))
            if base_scaling is not None:
                net.load["scaling"] = base_scaling.values * lf
            if sgen0 is not None:
                sc = sgen0.copy()
                for j in pv_idx:
                    sc.at[j] = sgen0.at[j] * float(row.get("光伏系数", 1.0))
                for j in wind_idx:
                    sc.at[j] = sgen0.at[j] * float(row.get("风电系数", 1.0))
                for j in other_idx:
                    sc.at[j] = sgen0.at[j] * lf
                net.sgen["scaling"] = sc.values
            net.storage["p_mw"] = 0.0
            engine._runpp(net, {**case, "calc": "loadflow"}, "results")
            for k, (kind, idx) in enumerate(branches):
                if kind == "line":
                    base = float(net.res_line.at[idx, "p_from_mw"])
                    b = net.line.loc[idx]
                    vn = float(net.bus.at[int(b.from_bus), "vn_kv"])
                    lim = float(b.max_i_ka) * np.sqrt(3) * vn * float(b.parallel or 1) * float(limit_percent) / 100.0
                else:
                    base = float(net.res_trafo.at[idx, "p_hv_mw"])
                    b = net.trafo.loc[idx]
                    lim = float(b.sn_mva) * float(b.parallel or 1) * float(limit_percent) / 100.0
                rows.append(PTDF[k, sb_idx])
                rhs.append(lim * float(margin) - base)
        return np.array(rows), np.array(rhs)

    out = {"ok": True, "storage_buses": storage_buses, "branches": branches}
    if scenarios:
        out["scenarios"] = []
        for sc in scenarios:
            A, rhs = build_one(sc)
            out["scenarios"].append({"A": A, "rhs": rhs})
    else:
        A, rhs = build_one(profiles)
        out["A"] = A; out["rhs"] = rhs
    net.storage["p_mw"] = p0.values
    if base_scaling is not None:
        net.load["scaling"] = base_scaling.values
    if sgen0 is not None:
        net.sgen["scaling"] = sgen0.values
    return out

def ac_operating_cuts(net, profiles: pd.DataFrame, case: dict, p_vec, margin: float = 0.98,
                      limit_percent: float = 100.0, vmin: float = 0.95, vmax: float = 1.05,
                      step_hours: int = 1) -> list:
    """AC 可行性割：对给定调度做逐时段交流潮流，按有限差分灵敏度生成电压/负载率线性割。"""
    st = net.get("storage")
    if st is None or len(st) == 0:
        return []
    bus = int(st["bus"].iloc[0])
    P = float(abs(float(st["p_mw"].iloc[0]))) or 1.0
    base_scaling = net.load["scaling"].astype(float).copy() if len(net.load) else None
    sgen0 = net.sgen["scaling"].astype(float).copy() if len(net.sgen) else None
    try:
        from .timeseries import _classify_sgen
        pv_idx, wind_idx, other_idx = _classify_sgen(net)
    except Exception:
        pv_idx, wind_idx, other_idx = [], [], []
    p0 = st["p_mw"].copy()
    cuts = []
    n = min(len(profiles), len(p_vec))
    for t in range(n):
        row = profiles.iloc[t]
        lf = float(row.get("负荷系数", 1.0))
        if base_scaling is not None:
            net.load["scaling"] = base_scaling.values * lf
        if sgen0 is not None:
            sc = sgen0.copy()
            for j in pv_idx:
                sc.at[j] = sgen0.at[j] * float(row.get("光伏系数", 1.0))
            for j in wind_idx:
                sc.at[j] = sgen0.at[j] * float(row.get("风电系数", 1.0))
            for j in other_idx:
                sc.at[j] = sgen0.at[j] * lf
            net.sgen["scaling"] = sc.values
        net.storage["p_mw"] = 0.0
        net.storage.at[st.index[0], "p_mw"] = float(p_vec[t])
        try:
            engine._runpp(net, {**case, "calc": "loadflow"}, "results")
        except Exception:
            continue
        v = net.res_bus["vm_pu"].astype(float)
        load_max = 0.0
        load_idx = None
        if len(net.res_line):
            k = net.res_line["loading_percent"].idxmax()
            load_max = float(net.res_line.at[k, "loading_percent"]); load_idx = ("line", int(k))
        if len(net.res_trafo):
            k = net.res_trafo["loading_percent"].idxmax()
            if float(net.res_trafo.at[k, "loading_percent"]) > load_max:
                load_max = float(net.res_trafo.at[k, "loading_percent"]); load_idx = ("trafo", int(k))

        violated = []
        vb = int(v.idxmin()); vbmax = int(v.idxmax())
        if v.min() < vmin:
            violated.append(("vmin", vb, float(v.min()), vmin))
        if v.max() > vmax:
            violated.append(("vmax", vbmax, float(v.max()), vmax))
        if load_max > limit_percent:
            violated.append(("load", load_idx, load_max, limit_percent))
        if not violated:
            continue
        # 有限差分灵敏度
        dp = min(1.0, P * 0.2)
        net.storage.at[st.index[0], "p_mw"] = float(p_vec[t]) + dp
        engine._runpp(net, {**case, "calc": "loadflow"}, "results")
        v1 = net.res_bus["vm_pu"].astype(float)
        ld1 = 0.0
        if len(net.res_line):
            ld1 = max(ld1, float(net.res_line["loading_percent"].max()))
        if len(net.res_trafo):
            ld1 = max(ld1, float(net.res_trafo["loading_percent"].max()))
        for kind, ref, val, lim in violated:
            if kind == "vmin":
                s_b = (float(v1.at[ref]) - float(v.at[ref])) / dp
                base_s = float(v.at[ref])
                cuts.append({"t": t, "kind": "vmin", "bus": int(bus), "sens": float(s_b),
                             "rhs": float(s_b) * float(p_vec[t]) - (base_s - vmin)})
            elif kind == "vmax":
                s_b = (float(v1.at[ref]) - float(v.at[ref])) / dp
                base_s = float(v.at[ref])
                cuts.append({"t": t, "kind": "vmax", "bus": int(bus), "sens": float(s_b),
                             "rhs": float(s_b) * float(p_vec[t]) + (vmax - base_s)})
            else:
                s_b = (ld1 - load_max) / dp
                cuts.append({"t": t, "kind": "load", "bus": int(bus), "sens": float(s_b),
                             "rhs": float(s_b) * float(p_vec[t]) + (limit_percent * margin - load_max)})
    net.storage["p_mw"] = p0.values
    if base_scaling is not None:
        net.load["scaling"] = base_scaling.values
    if sgen0 is not None:
        net.sgen["scaling"] = sgen0.values
    return cuts

def ac_opf_dispatch(net, profiles: pd.DataFrame, step_hours: int = 1,
                    price_charge: float = 30.0, price_discharge: float = 80.0,
                    q_max_frac: float = 0.5) -> dict:
    """逐时段 AC-OPF：储能可控，最小化购电成本，返回储能出力与网络校核结果。"""
    import pandapower as pp
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "没有储能元件。"}
    try:
        pp.runopp.__call__  # noqa: B018
    except Exception:
        pass
    # 成本：若没有成本模型，给外部电网加购电成本
    if len(net.get("poly_cost", [])) == 0 and len(net.ext_grid):
        pp.create_poly_cost(net, 0, "ext_grid", cp1_eur_per_mw=float(price_charge))
    # 储能 OPF 边界
    for u in st.index:
        P = abs(float(st.at[u, "p_mw"]) or 1.0)
        net.storage.at[u, "controllable"] = True
        net.storage.at[u, "min_p_mw"] = -P
        net.storage.at[u, "max_p_mw"] = P
        qcap = P * float(q_max_frac)
        net.storage.at[u, "min_q_mvar"] = -qcap
        net.storage.at[u, "max_q_mvar"] = qcap

    base_scaling = net.load["scaling"].astype(float).copy() if len(net.load) else None
    try:
        from .timeseries import _classify_sgen
        pv_idx, wind_idx, other_idx = _classify_sgen(net)
    except Exception:
        pv_idx, wind_idx, other_idx = [], [], []
    sgen0 = net.sgen["scaling"].astype(float).copy() if len(net.sgen) else None
    soc = [float(st.at[u, "soc_percent"]) if "soc_percent" in st.columns else 50.0 for u in st.index]
    E = [float(st.at[u, "max_e_mwh"]) or 1.0 for u in st.index]
    rows = []
    ok_n = 0
    h = max(1, int(step_hours))
    for t, row in profiles.iterrows():
        lf = float(row.get("负荷系数", 1.0))
        if base_scaling is not None:
            net.load["scaling"] = base_scaling.values * lf
        if sgen0 is not None:
            sc = sgen0.copy()
            for j in pv_idx:
                sc.at[j] = sgen0.at[j] * float(row.get("光伏系数", 1.0))
            for j in wind_idx:
                sc.at[j] = sgen0.at[j] * float(row.get("风电系数", 1.0))
            for j in other_idx:
                sc.at[j] = sgen0.at[j] * lf
            net.sgen["scaling"] = sc.values
        try:
            pp.runopp(net, verbose=False, init="flat")
            p_store = float(net.res_storage["p_mw"].sum())
            p_load = float((net.load["p_mw"] * net.load["scaling"]).sum()) if len(net.load) else 0.0
            cost = float(net["res_cost"]) if "res_cost" in net else float("nan")
            for ui, u in enumerate(st.index):
                soc[ui] = float(np.clip(soc[ui] - p_store * h / E[ui] * 100.0 / max(1, len(st)), 0, 100))
            v = net.res_bus["vm_pu"].astype(float)
            ld = 0.0
            if len(net.res_line):
                ld = max(ld, float(net.res_line["loading_percent"].max()))
            if len(net.res_trafo):
                ld = max(ld, float(net.res_trafo["loading_percent"].max()))
            rows.append({"时间": row.get("时间", t), "负荷系数": round(lf, 3),
                         "储能功率(MW)": round(p_store, 3), "负荷(MW)": round(p_load, 2),
                         "最低电压": round(float(v.min()), 4), "最高电压": round(float(v.max()), 4),
                         "最大负载率(%)": round(ld, 2), "购电成本": round(cost, 2),
                         "OPF": "收敛"})
            ok_n += 1
        except Exception as exc:  # noqa: BLE001
            rows.append({"时间": row.get("时间", t), "负荷系数": round(lf, 3), "储能功率(MW)": None,
                         "负荷(MW)": None, "最低电压": None, "最高电压": None,
                         "最大负载率(%)": None, "购电成本": None, "OPF": f"失败:{str(exc)[:80]}"})
    if base_scaling is not None:
        net.load["scaling"] = base_scaling.values
    if sgen0 is not None:
        net.sgen["scaling"] = sgen0.values
    df = pd.DataFrame(rows)
    stats = {"时段数": len(df), "OPF收敛": ok_n,
             "总储能充电/放电(MWh)": None,
             "平均购电成本": round(float(pd.to_numeric(df["购电成本"], errors="coerce").mean()), 2) if ok_n else None}
    return {"ok": ok_n > 0, "table": df, "stats": stats}

def ac_opf_soc(net, profiles: pd.DataFrame, step_hours: int = 1, soc_min: float = 5.0,
               soc_max: float = 95.0, price_charge: float = 30.0,
               q_max_frac: float = 0.5, soc_init: dict | None = None,
               terminal_soc: float | None = None) -> dict:
    """跨时段 AC-OPF：逐时段 AC-OPF，储能功率边界由 SOC 实时折算，SOC 用效率更新。"""
    import pandapower as pp
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "没有储能元件。"}
    if len(net.get("poly_cost", [])) == 0 and len(net.ext_grid):
        pp.create_poly_cost(net, 0, "ext_grid", cp1_eur_per_mw=float(price_charge))
    base_scaling = net.load["scaling"].astype(float).copy() if len(net.load) else None
    try:
        from .timeseries import _classify_sgen
        pv_idx, wind_idx, other_idx = _classify_sgen(net)
    except Exception:
        pv_idx, wind_idx, other_idx = [], [], []
    sgen0 = net.sgen["scaling"].astype(float).copy() if len(net.sgen) else None
    st_idx = list(st.index)
    soc = {u: (float(soc_init[u]) if soc_init and u in soc_init else
               (float(st.at[u, "soc_percent"]) if "soc_percent" in st.columns else 50.0))
           for u in st_idx}
    E = {u: max(float(st.at[u, "max_e_mwh"]) or 1.0, 1e-6) for u in st_idx}
    eta_c = {u: min(max(float(st.at[u, "eta_ch"]) if "eta_ch" in st.columns else 0.95, 0.05), 1.0) for u in st_idx}
    eta_d = {u: min(max(float(st.at[u, "eta_dis"]) if "eta_dis" in st.columns else 0.95, 0.05), 1.0) for u in st_idx}
    Pn = {u: abs(float(st.at[u, "p_mw"])) or 1.0 for u in st_idx}
    h = max(1, int(step_hours))
    rows = []
    soc_hist = []
    ok_n = 0
    for t, row in profiles.iterrows():
        lf = float(row.get("负荷系数", 1.0))
        if base_scaling is not None:
            net.load["scaling"] = base_scaling.values * lf
        if sgen0 is not None:
            sc = sgen0.copy()
            for j in pv_idx:
                sc.at[j] = sgen0.at[j] * float(row.get("光伏系数", 1.0))
            for j in wind_idx:
                sc.at[j] = sgen0.at[j] * float(row.get("风电系数", 1.0))
            for j in other_idx:
                sc.at[j] = sgen0.at[j] * lf
            net.sgen["scaling"] = sc.values
        last_step = (t == profiles.index[-1]) if hasattr(profiles, "index") and len(profiles) else True
        for u in st_idx:
            p_dis = min(Pn[u], max(0.0, (soc[u] - soc_min) / 100.0 * E[u] * eta_d[u] / h))
            p_chg = min(Pn[u], max(0.0, (soc_max - soc[u]) / 100.0 * E[u] / max(eta_c[u], 1e-6) / h))
            if last_step and terminal_soc is not None:
                if soc[u] > float(terminal_soc):
                    p_dis = min(p_dis, max(0.0, (soc[u] - float(terminal_soc)) / 100.0 * E[u] * eta_d[u] / h))
                elif soc[u] < float(terminal_soc):
                    need = (float(terminal_soc) - soc[u]) / 100.0 * E[u] / max(eta_c[u], 1e-6) / h
                    p_chg = max(p_chg, min(Pn[u], need))
                    p_dis = 0.0
            net.storage.at[u, "controllable"] = True
            min_p = -p_dis
            if last_step and terminal_soc is not None and soc[u] < float(terminal_soc):
                need = (float(terminal_soc) - soc[u]) / 100.0 * E[u] / max(eta_c[u], 1e-6) / h
                min_p = max(min_p, min(Pn[u], need))
            net.storage.at[u, "min_p_mw"] = min_p
            net.storage.at[u, "max_p_mw"] = p_chg
            net.storage.at[u, "min_q_mvar"] = -Pn[u] * float(q_max_frac)
            net.storage.at[u, "max_q_mvar"] = Pn[u] * float(q_max_frac)
        try:
            pp.runopp(net, verbose=False, init="flat")
            p_store = float(net.res_storage["p_mw"].sum())
            for u in st_idx:
                pu = float(net.res_storage.at[u, "p_mw"])
                if pu >= 0:
                    soc[u] = min(soc_max, soc[u] + pu * eta_c[u] * h / E[u] * 100.0)
                else:
                    soc[u] = max(soc_min, soc[u] + pu * h / max(eta_d[u], 1e-6) / E[u] * 100.0)
            v = net.res_bus["vm_pu"].astype(float)
            ld = 0.0
            if len(net.res_line):
                ld = max(ld, float(net.res_line["loading_percent"].max()))
            if len(net.res_trafo):
                ld = max(ld, float(net.res_trafo["loading_percent"].max()))
            soc_hist.append(dict(soc))
            rows.append({"时间": row.get("时间", t), "储能功率(MW)": round(p_store, 3),
                         "SOC(%)": round(float(np.mean(list(soc.values()))), 2),
                         "最低电压": round(float(v.min()), 4), "最高电压": round(float(v.max()), 4),
                         "最大负载率(%)": round(ld, 2), "购电成本": round(float(net["res_cost"]), 2),
                         "OPF": "收敛"})
            ok_n += 1
        except Exception as exc:  # noqa: BLE001
            rows.append({"时间": row.get("时间", t), "储能功率(MW)": None, "SOC(%)": None,
                         "最低电压": None, "最高电压": None, "最大负载率(%)": None,
                         "购电成本": None, "OPF": f"失败:{str(exc)[:60]}"})
    if base_scaling is not None:
        net.load["scaling"] = base_scaling.values
    if sgen0 is not None:
        net.sgen["scaling"] = sgen0.values
    df = pd.DataFrame(rows)
    return {"ok": ok_n > 0, "table": df,
            "stats": {"时段数": len(df), "OPF收敛": ok_n,
                      "末SOC(%)": (round(float(soc[st_idx[0]]), 1) if st_idx else None),
                      "平均购电成本": (round(float(pd.to_numeric(df["购电成本"], errors="coerce").mean()), 2) if ok_n else None)},
            "soc_final": dict(soc), "soc_hist": soc_hist}

def ac_opf_soc_rolling(net, profiles: pd.DataFrame, horizon: int = 24, step: int = 6,
                       step_hours: int = 1, terminal_soc: float | None = None,
                       **kwargs) -> dict:
    """滚动 SOC-OPF：每 step 小时用未来 horizon 小时求解，只执行前 step 小时，SOC 递推。"""
    frames = []
    soc = None
    t = 0
    total = len(profiles)
    guard = 0
    while t < total and guard < 1000:
        guard += 1
        seg = profiles.iloc[t:min(t + horizon, total)]
        if len(seg) < 2:
            break
        r = ac_opf_soc(net, seg, step_hours=step_hours, soc_init=soc,
                       terminal_soc=terminal_soc, **kwargs)
        if not r.get("ok"):
            return r
        take = r["table"].iloc[:max(1, step)].copy()
        frames.append(take)
        hist = r.get("soc_hist") or []
        soc = hist[len(take) - 1] if hist and len(take) - 1 < len(hist) else r.get("soc_final")
        t += max(1, step)
    if not frames:
        return {"ok": False, "message": "滚动 SOC-OPF 未产生结果。"}
    df = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["时间"]).sort_values("时间")
    return {"ok": True, "table": df,
            "stats": {"时段数": len(df), "滚动窗口(h)": horizon, "滚动步长(h)": step,
                      "末SOC(%)": round(float(df["SOC(%)"].iloc[-1]), 1) if len(df) else None,
                      "平均购电成本": round(float(pd.to_numeric(df["购电成本"], errors="coerce").mean()), 2)}}
