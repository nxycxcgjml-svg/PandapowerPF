# -*- coding: utf-8 -*-
"""储能优化调度（线性规划）与策略对比。"""
from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.optimize import linprog

from .timeseries import _classify_sgen
from .optimize_scenarios import (_kmeans_reps, _kmeans_weighted, _sgen_profile,
    choose_k_by_target, make_scenarios, reduce_scenarios,
    reduce_scenarios_joint, reduce_scenarios_tail, reduction_front, tou_prices)






def optimize_storage(net, profiles: pd.DataFrame, step_hours: int = 1,
                     objective: str = "cost", soc_min: float = 5.0, soc_max: float = 95.0,
                     price_peak: float = 1.0, price_flat: float = 0.6,
                     price_valley: float = 0.3, grid_limit_mw: float | None = None,
                     w_peak: float = 0.0, w_cycle: float = 0.0,
                     soc0_override: float | None = None,
                     scenarios: list | None = None, robust: bool = False) -> dict:
    """聚合储能 LP 调度。objective: cost（套利）或 peak（削峰）。"""
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "当前工程没有储能元件。"}
    Pmax = float(sum(abs(float(x or 0)) for x in st["p_mw"])) or float(st["max_e_mwh"].sum())
    Emax = float(st["max_e_mwh"].fillna(0).sum())
    if Emax <= 0:
        return {"ok": False, "message": "储能电量容量需大于 0。"}
    eta_c = float((st.get("eta_ch", pd.Series(0.95, index=st.index)).fillna(0.95)).mean())
    eta_d = float((st.get("eta_dis", pd.Series(0.95, index=st.index)).fillna(0.95)).mean())
    soc0 = float(soc0_override) if soc0_override is not None else float(
        (st.get("soc_percent", pd.Series(50.0, index=st.index)).fillna(50.0)).mean())

    idx = list(range(0, len(profiles), max(1, int(step_hours))))
    h = max(1, int(step_hours))
    n = len(idx)
    ts = pd.DatetimeIndex(profiles["时间"].iloc[idx])
    price = tou_prices(ts, price_peak, price_flat, price_valley)

    base_load = float((net.load["p_mw"] * net.load.get("scaling", 1.0)).fillna(0).sum()) if len(net.load) else 0.0
    load_t = base_load * profiles["负荷系数"].values[idx]
    re_t = _sgen_profile(net, profiles, idx)
    net_load = load_t - re_t
    load_s = [net_load]
    if scenarios:
        load_s = []
        for sc in scenarios:
            lt = base_load * sc["负荷系数"].values[idx]
            rt = _sgen_profile(net, sc, idx)
            load_s.append(lt - rt)

    E0 = Emax * soc0 / 100.0
    Emin = Emax * soc_min / 100.0
    Emax_lim = Emax * soc_max / 100.0

    nv = 3 * n + 1  # p_ch, p_dis, e, z
    c = np.zeros(nv)
    cyc = float(w_cycle) / 1000.0   # 元/MWh -> 千元/MWh（与电价同量纲）
    if objective in ("peak", "multi"):
        c[3 * n] = 1.0 if objective == "peak" else float(w_peak) / 1000.0
        if objective == "multi":
            c[0:n] += price * h + cyc * h
            c[n:2 * n] += -price * h + cyc * h
    else:
        c[0:n] = price * h + cyc * h
        c[n:2 * n] = -price * h + cyc * h

    A_eq, b_eq = [], []
    for t in range(n - 1):
        row = np.zeros(nv)
        row[2 * n + t + 1] = 1.0
        row[2 * n + t] = -1.0
        row[t] = -eta_c * h
        row[n + t] = h / max(eta_d, 1e-6)
        A_eq.append(row); b_eq.append(0.0)
    row0 = np.zeros(nv); row0[2 * n] = 1.0
    A_eq.append(row0); b_eq.append(E0)

    A_ub, b_ub = [], []
    # 末端电量不低于初始
    row = np.zeros(nv); row[2 * n + n - 1] = -1.0
    A_ub.append(row); b_ub.append(-Emin)
    # 削峰：z >= 净负荷 + p
    if objective in ("peak", "multi"):
        for nl in load_s:
            for t in range(n):
                row = np.zeros(nv)
                row[3 * n] = -1.0
                row[t] = 1.0
                row[n + t] = -1.0
                A_ub.append(row); b_ub.append(-nl[t])
    if grid_limit_mw is not None:
        for t in range(n):
            row = np.zeros(nv)
            row[t] = 1.0; row[n + t] = -1.0
            A_ub.append(row); b_ub.append(grid_limit_mw - net_load[t])

    bounds = ([(0, Pmax)] * n + [(0, Pmax)] * n
              + [(Emin, Emax_lim)] * n + [(0, None)])
    res = linprog(c, A_ub=(np.array(A_ub) if A_ub else None), b_ub=(np.array(b_ub) if A_ub else None),
                  A_eq=np.array(A_eq), b_eq=np.array(b_eq), bounds=bounds, method="highs")
    if not res.success:
        return {"ok": False, "message": f"LP 求解失败：{res.message}"}

    x = res.x
    p_ch, p_dis, e = x[:n], x[n:2 * n], x[2 * n:3 * n]
    p = p_ch - p_dis
    grid = net_load + p
    soc = e / Emax * 100.0

    cost = float((price * np.maximum(grid, 0) * h).sum()) * 1000.0
    base_cost = float((price * np.maximum(net_load, 0) * h).sum()) * 1000.0

    # 阈值策略基线
    soc_b = soc0
    p_b = np.zeros(n)
    for t in range(n):
        lf = float(profiles["负荷系数"].iloc[idx[t]])
        if lf < 0.72 and soc_b < 95:
            p_b[t] = min(Pmax, (100 - soc_b) / 100 * Emax / max(eta_c, 1e-6) / h)
        elif lf > 0.92 and soc_b > 5:
            p_b[t] = -min(Pmax, soc_b / 100 * Emax * eta_d / h)
        if p_b[t] >= 0:
            soc_b = min(100, soc_b + p_b[t] * eta_c * h / Emax * 100)
        else:
            soc_b = max(0, soc_b + p_b[t] * h / max(eta_d, 1e-6) / Emax * 100)
    grid_b = net_load + p_b
    cost_b = float((price * np.maximum(grid_b, 0) * h).sum()) * 1000.0

    df = pd.DataFrame({
        "时间": ts, "净负荷(MW)": np.round(net_load, 3), "电价(元/kWh)": price,
        "充电(MW)": np.round(p_ch, 3), "放电(MW)": np.round(p_dis, 3),
        "储能功率(MW)": np.round(p, 3), "上网功率(MW)": np.round(grid, 3),
        "SOC(%)": np.round(soc, 2),
    })
    stats = {
        "目标": {"cost": "电价套利", "peak": "削峰", "multi": "多目标"}.get(objective, objective),
        "场景数": (len(scenarios) if scenarios else 1),
        "鲁棒": ("是" if (scenarios and robust) else "否"),
        "储能功率(MW)": round(Pmax, 2), "储能电量(MWh)": round(Emax, 2),
        "充电量(MWh)": round(float(p_ch.sum() * h), 1),
        "放电量(MWh)": round(float(p_dis.sum() * h), 1),
        "优化后电费(元)": round(cost, 1),
        "无储能电费(元)": round(base_cost, 1),
        "阈值策略电费(元)": round(cost_b, 1),
        "较无储能节省(元)": round(base_cost - cost, 1),
        "较阈值策略节省(元)": round(cost_b - cost, 1),
        "最大上网功率(MW)": round(float(grid.max()), 2),
        "基线最大上网功率(MW)": round(float(net_load.max()), 2),
        "峰值削减(MW)": round(float(net_load.max() - grid.max()), 2),
        "循环电量(MWh)": round(float((p_ch.sum() + p_dis.sum()) * h), 1),
        "求解状态": res.message,
    }
    return {"ok": True, "schedule": df, "stats": stats, "price": price,
            "baseline": {"p": p_b, "soc": None, "cost": cost_b}}


def economics(net, stats: dict, capex_energy: float = 1200.0, capex_power: float = 600.0,
              om_rate: float = 0.02, life_years: int = 10, hours_simulated: int = 24) -> dict:
    """储能经济性估算（元）。capex 单位：元/kWh、元/kW。"""
    st = net.get("storage")
    if st is None or len(st) == 0 or not stats:
        return {}
    E = float(st["max_e_mwh"].fillna(0).sum())
    P = float(sum(abs(float(x or 0)) for x in st["p_mw"]))
    invest = E * 1000 * capex_energy + P * 1000 * capex_power
    ch = float(stats.get("充电量(MWh)", 0.0))
    dis = float(stats.get("放电量(MWh)", 0.0))
    scale = 8760.0 / max(1, hours_simulated)
    ch_y = ch * scale
    dis_y = dis * scale
    saving = float(stats.get("较无储能节省(元)", 0.0)) * scale
    om = invest * om_rate
    net_annual = saving - om
    payback = invest / net_annual if net_annual > 0 else float("inf")
    lcos = ((invest + om * life_years) / max(1e-9, dis_y * 1000.0 * life_years))
    cycles = dis_y / max(1e-9, E)
    return {
        "投资(万元)": round(invest / 1e4, 1),
        "年充电量(MWh)": round(ch_y, 1),
        "年放电量(MWh)": round(dis_y, 1),
        "年运行收益(万元)": round(saving / 1e4, 1),
        "年运维成本(万元)": round(om / 1e4, 1),
        "年净收益(万元)": round(net_annual / 1e4, 1),
        "静态回收期(年)": round(payback, 1) if payback != float("inf") else "无法回收",
        "等效循环(次/年)": round(cycles, 1),
        "度电成本LCOS(元/kWh)": round(lcos, 3),
        "设计寿命(年)": life_years,
    }


def optimize_rolling(net, profiles: pd.DataFrame, horizon: int = 24, step: int = 6,
                     step_hours: int = 1, **kwargs) -> dict:
    """滚动优化：每 step 小时用未来 horizon 小时重新优化，只执行前 step 小时。"""
    frames = []
    soc = None
    t = 0
    total = len(profiles)
    guard = 0
    while t < total and guard < 10000:
        guard += 1
        seg = profiles.iloc[t:min(t + horizon, total)]
        if len(seg) < 2:
            break
        r = optimize_storage(net, seg, step_hours=step_hours, soc0_override=soc, **kwargs)
        if not r.get("ok"):
            return r
        take = r["schedule"].iloc[:max(1, step)].copy()
        frames.append(take)
        soc = float(take["SOC(%)"].iloc[-1])
        t += max(1, step)
        if t >= total:
            break
    if not frames:
        return {"ok": False, "message": "滚动优化未产生调度结果。"}
    df = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["时间"]).sort_values("时间")
    h = max(1, step_hours)
    cost = float((df["电价(元/kWh)"] * np.maximum(df["上网功率(MW)"], 0) * h).sum()) * 1000.0
    base = float((df["电价(元/kWh)"] * np.maximum(df["净负荷(MW)"], 0) * h).sum()) * 1000.0
    stats = {
        "目标": "滚动优化",
        "滚动窗口(h)": horizon, "滚动步长(h)": step,
        "优化后电费(元)": round(cost, 1),
        "无储能电费(元)": round(base, 1),
        "较无储能节省(元)": round(base - cost, 1),
        "充电量(MWh)": round(float(df["充电(MW)"].sum() * h), 1),
        "放电量(MWh)": round(float(df["放电(MW)"].sum() * h), 1),
    }
    return {"ok": True, "schedule": df, "stats": stats}


def pareto_front(net, profiles: pd.DataFrame, n_points: int = 6, step_hours: int = 1,
                 price_peak: float = 1.0, price_flat: float = 0.6, price_valley: float = 0.3,
                 w_max: float = 60000.0) -> dict:
    """权重扫描：削峰权重从 0 递增，得到 电费-峰值 的 Pareto 点集。"""
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "当前工程没有储能元件。"}
    rows = []
    for w in np.linspace(0.0, float(w_max), max(3, int(n_points))):
        r = optimize_storage(net, profiles, step_hours=step_hours, objective="multi",
                             price_peak=price_peak, price_flat=price_flat,
                             price_valley=price_valley, w_peak=float(w), w_cycle=0.0)
        if not r.get("ok"):
            continue
        rows.append({"削峰权重(元/MW)": round(float(w), 0),
                     "电费(元)": r["stats"]["优化后电费(元)"],
                     "最大上网功率(MW)": r["stats"]["最大上网功率(MW)"],
                     "充电量(MWh)": r["stats"]["充电量(MWh)"],
                     "放电量(MWh)": r["stats"]["放电量(MWh)"]})
    if not rows:
        return {"ok": False, "message": "Pareto 扫描失败。"}
    df = pd.DataFrame(rows).sort_values("最大上网功率(MW)")
    knee = knee_point(df)
    return {"ok": True, "table": df, "knee": knee,
            "stats": {"扫描点数": len(df),
                      "电费范围": f"{df['电费(元)'].min():,.0f} ~ {df['电费(元)'].max():,.0f} 元",
                      "峰值范围": f"{df['最大上网功率(MW)'].min()} ~ {df['最大上网功率(MW)'].max()} MW"}}

def knee_point(df: pd.DataFrame, x: str = "最大上网功率(MW)", y: str = "电费(元)") -> dict:
    """在 Pareto 点集中找拐点：离首末连线最远的点（归一化后）。"""
    d = df[[x, y]].dropna().sort_values(x).reset_index(drop=True)
    if len(d) == 0:
        return {}
    if len(d) < 3:
        return df.loc[d.index[0]].to_dict()
    xn = (d[x] - d[x].min()) / max(1e-9, d[x].max() - d[x].min())
    yn = (d[y] - d[y].min()) / max(1e-9, d[y].max() - d[y].min())
    p0 = np.array([xn.iloc[0], yn.iloc[0]])
    p1 = np.array([xn.iloc[-1], yn.iloc[-1]])
    v = p1 - p0
    nv = np.linalg.norm(v)
    dist = []
    for i in range(len(d)):
        p = np.array([xn.iloc[i], yn.iloc[i]])
        dist.append(abs(np.cross(v, p - p0)) / nv if nv > 1e-9 else 0.0)
    if max(dist) < 1e-6:
        return {}
    k = int(np.argmax(dist))
    row = df.loc[d.index[k]].to_dict()
    row["拐点"] = True
    return row


def evaluate_worst_case(net, profiles: pd.DataFrame, schedule: pd.DataFrame,
                        n_scenarios: int = 20, step_hours: int = 1) -> dict:
    """给定调度，在多个预测场景下评估最坏峰值。"""
    st = net.get("storage")
    if st is None or len(st) == 0 or schedule is None or len(schedule) == 0:
        return {}
    n = len(schedule)
    base_load = float((net.load["p_mw"] * net.load.get("scaling", 1.0)).fillna(0).sum()) if len(net.load) else 0.0
    p = schedule["储能功率(MW)"].values
    sc = make_scenarios(profiles.iloc[:n], n=n_scenarios)
    peaks = []
    for sdf in sc:
        idx = list(range(0, len(sdf), max(1, int(step_hours))))[:n]
        lt = base_load * sdf["负荷系数"].values[idx]
        rt = _sgen_profile(net, sdf, idx)
        grid = lt - rt + p
        peaks.append(float(grid.max()))
    return {"最坏峰值(MW)": round(max(peaks), 2), "平均峰值(MW)": round(float(np.mean(peaks)), 2),
            "场景数": len(peaks)}


def optimize_mpc(net, profiles: pd.DataFrame, horizon: int = 24, step: int = 6,
                 n_scenarios: int = 10, robust: bool = True, step_hours: int = 1,
                 objective: str = "peak", risk: str = "worst", beta: float = 0.9,
                 epsilon: float = 0.1, grid_limit_mw: float | None = None,
                 **kwargs) -> dict:
    """场景 MPC：每个滚动窗口内用 N 个预测场景做鲁棒优化，只执行前 step 小时。"""
    frames = []
    soc = None
    t = 0
    total = len(profiles)
    guard = 0
    while t < total and guard < 10000:
        guard += 1
        seg = profiles.iloc[t:min(t + horizon, total)]
        if len(seg) < 2:
            break
        sc = make_scenarios(seg, n=n_scenarios) if int(n_scenarios) > 1 else None
        if risk in ("cvar", "chance") and sc:
            r = optimize_risk(net, seg, sc, risk=risk, beta=beta, epsilon=epsilon,
                              step_hours=step_hours, grid_limit_mw=grid_limit_mw,
                              soc0_override=soc, **kwargs)
        else:
            r = optimize_storage(net, seg, step_hours=step_hours, objective=objective,
                                 scenarios=sc, robust=robust, soc0_override=soc, **kwargs)
        if not r.get("ok"):
            return r
        take = r["schedule"].iloc[:max(1, step)].copy()
        frames.append(take)
        soc = float(take["SOC(%)"].iloc[-1])
        t += max(1, step)
    if not frames:
        return {"ok": False, "message": "场景 MPC 未产生调度结果。"}
    df = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["时间"]).sort_values("时间")
    h = max(1, step_hours)
    cost = float((df["电价(元/kWh)"] * np.maximum(df["上网功率(MW)"], 0) * h).sum()) * 1000.0
    base = float((df["电价(元/kWh)"] * np.maximum(df["净负荷(MW)"], 0) * h).sum()) * 1000.0
    wc = evaluate_worst_case(net, profiles, df, n_scenarios=max(20, n_scenarios), step_hours=h)
    stats = {
        "目标": f"场景MPC-{risk}",
        "滚动窗口(h)": horizon, "滚动步长(h)": step, "场景数": int(n_scenarios),
        "鲁棒": ("是" if robust else "否"),
        "优化后电费(元)": round(cost, 1),
        "无储能电费(元)": round(base, 1),
        "较无储能节省(元)": round(base - cost, 1),
        "充电量(MWh)": round(float(df["充电(MW)"].sum() * h), 1),
        "放电量(MWh)": round(float(df["放电(MW)"].sum() * h), 1),
        "基准峰值(MW)": round(float(df["净负荷(MW)"].max()), 2),
    }
    if "场景数" in wc:
        wc["最坏评估场景数"] = wc.pop("场景数")
    stats.update(wc)
    return {"ok": True, "schedule": df, "stats": stats}

def optimize_risk(net, profiles: pd.DataFrame, scenarios: list, risk: str = "cvar",
                  beta: float = 0.9, epsilon: float = 0.1, step_hours: int = 1,
                  grid_limit_mw: float | None = None, cost_weight: float = 0.0,
                  price_peak: float = 1.0, price_flat: float = 0.6,
                  price_valley: float = 0.3, soc0_override: float | None = None) -> dict:
    """CVaR / 机会约束峰值优化。risk: cvar 或 chance。"""
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "当前工程没有储能元件。"}
    if not scenarios:
        return {"ok": False, "message": "需要至少一个预测场景。"}
    Pmax = float(sum(abs(float(x or 0)) for x in st["p_mw"])) or float(st["max_e_mwh"].sum())
    Emax = float(st["max_e_mwh"].fillna(0).sum())
    eta_c = float((st.get("eta_ch", pd.Series(0.95, index=st.index)).fillna(0.95)).mean())
    eta_d = float((st.get("eta_dis", pd.Series(0.95, index=st.index)).fillna(0.95)).mean())
    soc0 = float(soc0_override) if soc0_override is not None else float(
        (st.get("soc_percent", pd.Series(50.0, index=st.index)).fillna(50.0)).mean())

    idx = list(range(0, len(profiles), max(1, int(step_hours))))
    h = max(1, int(step_hours))
    n = len(idx)
    ts = pd.DatetimeIndex(profiles["时间"].iloc[idx])
    price = tou_prices(ts, price_peak, price_flat, price_valley)
    base_load = float((net.load["p_mw"] * net.load.get("scaling", 1.0)).fillna(0).sum()) if len(net.load) else 0.0
    loads = []
    for sc in scenarios:
        lt = base_load * sc["负荷系数"].values[idx]
        rt = _sgen_profile(net, sc, idx)
        loads.append(lt - rt)
    S = len(loads)
    E0 = Emax * soc0 / 100.0
    Emin = Emax * 5.0 / 100.0
    Emax_lim = Emax * 95.0 / 100.0

    nv = 3 * n + S + 1 + S
    z0 = 3 * n
    a0 = 3 * n + S
    u0 = a0 + 1
    c = np.zeros(nv)
    c[a0] = 1.0
    c[u0:u0 + S] = 1.0 / ((1.0 - float(beta)) * S)
    if cost_weight:
        c[0:n] += float(cost_weight) * price * h
        c[n:2 * n] += -float(cost_weight) * price * h

    A_eq, b_eq = [], []
    for t in range(n - 1):
        row = np.zeros(nv)
        row[2 * n + t + 1] = 1.0; row[2 * n + t] = -1.0
        row[t] = -eta_c * h; row[n + t] = h / max(eta_d, 1e-6)
        A_eq.append(row); b_eq.append(0.0)
    row0 = np.zeros(nv); row0[2 * n] = 1.0
    A_eq.append(row0); b_eq.append(E0)

    A_ub, b_ub = [], []
    row = np.zeros(nv); row[2 * n + n - 1] = -1.0
    A_ub.append(row); b_ub.append(-Emin)
    for si, nl in enumerate(loads):
        for t in range(n):
            row = np.zeros(nv)
            row[z0 + si] = -1.0; row[t] = 1.0; row[n + t] = -1.0
            A_ub.append(row); b_ub.append(-nl[t])
        row = np.zeros(nv)
        row[z0 + si] = 1.0; row[a0] = -1.0; row[u0 + si] = -1.0
        A_ub.append(row); b_ub.append(0.0)

    # 机会约束：剔除基线峰值最高的 epsilon 比例场景，其余场景峰值不超过限值
    kept = list(range(S))
    if risk == "chance" and grid_limit_mw is not None:
        base_peaks = np.array([float(nl.max()) for nl in loads])
        thr = float(np.quantile(base_peaks, 1.0 - float(epsilon)))
        kept = [i for i in range(S) if base_peaks[i] <= thr]
        for si in kept:
            row = np.zeros(nv); row[z0 + si] = 1.0
            A_ub.append(row); b_ub.append(float(grid_limit_mw))

    bounds = ([(0, Pmax)] * n + [(0, Pmax)] * n + [(Emin, Emax_lim)] * n
              + [(0, None)] * S + [(0, None)] + [(0, None)] * S)
    res = linprog(c, A_ub=np.array(A_ub), b_ub=np.array(b_ub),
                  A_eq=np.array(A_eq), b_eq=np.array(b_eq), bounds=bounds, method="highs")
    if not res.success:
        return {"ok": False, "message": f"风险 LP 求解失败：{res.message}"}
    x = res.x
    p_ch, p_dis = x[:n], x[n:2 * n]
    p = p_ch - p_dis
    net_load = loads[0]
    grid = net_load + p
    cost = float((price * np.maximum(grid, 0) * h).sum()) * 1000.0
    actual_peaks = np.array([float((nl + p).max()) for nl in loads])
    vs = np.sort(actual_peaks)
    k = int(np.ceil((1.0 - beta) * S))
    cvar = float(vs[-k:].mean()) if k > 0 else float(vs.max())
    frac_ok = float(np.mean(actual_peaks <= float(grid_limit_mw))) if grid_limit_mw is not None else None

    df = pd.DataFrame({
        "时间": ts, "净负荷(MW)": np.round(net_load, 3), "电价(元/kWh)": price,
        "充电(MW)": np.round(p_ch, 3), "放电(MW)": np.round(p_dis, 3),
        "储能功率(MW)": np.round(p, 3), "上网功率(MW)": np.round(grid, 3),
        "SOC(%)": np.round(x[2 * n:3 * n] / Emax * 100.0, 2),
    })
    stats = {
        "目标": ("CVaR" if risk == "cvar" else "机会约束"),
        "场景数": S, "β": round(float(beta), 2), "ε": round(float(epsilon), 2),
        "优化后电费(元)": round(cost, 1),
        "最坏峰值(MW)": round(float(actual_peaks.max()), 2),
        "平均峰值(MW)": round(float(actual_peaks.mean()), 2),
        "CVaR峰值(MW)": round(cvar, 2),
        "满足限值比例": (round(frac_ok, 3) if frac_ok is not None else None),
    }
    return {"ok": True, "schedule": df, "stats": stats}

def pareto_epsilon(net, profiles: pd.DataFrame, n_points: int = 8, step_hours: int = 1,
                   price_peak: float = 1.0, price_flat: float = 0.6,
                   price_valley: float = 0.3) -> dict:
    """ε-约束前沿：固定峰值上限 ε，最小化电费，并给出拐点对应的推荐 ε。"""
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "当前工程没有储能元件。"}
    Pmax = float(sum(abs(float(x or 0)) for x in st["p_mw"])) or 1.0
    idx = list(range(0, len(profiles), max(1, int(step_hours))))
    base_load = float((net.load["p_mw"] * net.load.get("scaling", 1.0)).fillna(0).sum()) if len(net.load) else 0.0
    net_load = base_load * profiles["负荷系数"].values[idx] - _sgen_profile(net, profiles, idx)
    peak_max = float(net_load.max())
    peak_min = max(0.0, peak_max - Pmax)
    eps_list = np.linspace(peak_min, peak_max, max(3, int(n_points)))
    rows = []
    for eps in eps_list:
        r = optimize_storage(net, profiles, step_hours=step_hours, objective="cost",
                             price_peak=price_peak, price_flat=price_flat,
                             price_valley=price_valley, grid_limit_mw=float(eps))
        if not r.get("ok"):
            continue
        rows.append({"峰值上限(MW)": round(float(eps), 2),
                     "电费(元)": r["stats"]["优化后电费(元)"],
                     "实际峰值(MW)": r["stats"]["最大上网功率(MW)"],
                     "充电量(MWh)": r["stats"]["充电量(MWh)"],
                     "放电量(MWh)": r["stats"]["放电量(MWh)"]})
    if not rows:
        return {"ok": False, "message": "ε 扫描全部不可行。"}
    df = pd.DataFrame(rows).sort_values("峰值上限(MW)").reset_index(drop=True)
    knee = knee_point(df, x="峰值上限(MW)", y="电费(元)")
    rec = knee.get("峰值上限(MW)") if knee else float(df["峰值上限(MW)"].min())
    return {"ok": True, "table": df, "knee": knee, "recommended_eps": rec,
            "stats": {"扫描点数": len(df),
                      "峰值范围": f"{df['峰值上限(MW)'].min()} ~ {df['峰值上限(MW)'].max()} MW",
                      "电费范围": f"{df['电费(元)'].min():,.0f} ~ {df['电费(元)'].max():,.0f} 元",
                      "推荐峰值上限": f"{rec} MW" if rec is not None else "—"}}

def optimize_two_stage(net, profiles: pd.DataFrame, scenarios: list, beta: float = 0.9,
                       cvar_weight: float = 0.0, step_hours: int = 1,
                       price_peak: float = 1.0, price_flat: float = 0.6,
                       price_valley: float = 0.3) -> dict:
    """两阶段随机优化：第一阶段充放电计划 + 各场景第二阶段再调度（recourse）。"""
    from scipy.optimize import linprog
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "当前工程没有储能元件。"}
    if not scenarios:
        return {"ok": False, "message": "需要至少一个预测场景。"}
    Pmax = float(sum(abs(float(x or 0)) for x in st["p_mw"])) or float(st["max_e_mwh"].sum())
    Emax = float(st["max_e_mwh"].fillna(0).sum())
    eta_c = float((st.get("eta_ch", pd.Series(0.95, index=st.index)).fillna(0.95)).mean())
    eta_d = float((st.get("eta_dis", pd.Series(0.95, index=st.index)).fillna(0.95)).mean())
    soc0 = float((st.get("soc_percent", pd.Series(50.0, index=st.index)).fillna(50.0)).mean())
    idx = list(range(0, len(profiles), max(1, int(step_hours))))
    h = max(1, int(step_hours))
    n = len(idx)
    ts = pd.DatetimeIndex(profiles["时间"].iloc[idx])
    price = tou_prices(ts, price_peak, price_flat, price_valley)
    base_load = float((net.load["p_mw"] * net.load.get("scaling", 1.0)).fillna(0).sum()) if len(net.load) else 0.0
    loads = []
    for sc in scenarios:
        lt = base_load * sc["负荷系数"].values[idx]
        rt = _sgen_profile(net, sc, idx)
        loads.append(lt - rt)
    S = len(loads)
    E0 = Emax * soc0 / 100.0
    Emin = Emax * 5.0 / 100.0
    Emax_lim = Emax * 95.0 / 100.0

    nv = 2 * n + 2 * S * n + S * n + 1 + S
    rc0 = 2 * n
    rd0 = rc0 + S * n
    e0 = rd0 + S * n
    a0 = e0 + S * n
    u0 = a0 + 1
    c = np.zeros(nv)
    for si in range(S):
        for t in range(n):
            c[rc0 + si * n + t] += price[t] * h / S
            c[rd0 + si * n + t] += -price[t] * h / S
    c[0:n] += price * h
    c[n:2 * n] += -price * h
    if cvar_weight:
        c[a0] += float(cvar_weight)
        c[u0:u0 + S] += float(cvar_weight) / ((1.0 - float(beta)) * S)

    A_eq, b_eq = [], []
    for si in range(S):
        for t in range(n - 1):
            row = np.zeros(nv)
            row[e0 + si * n + t + 1] = 1.0
            row[e0 + si * n + t] = -1.0
            row[t] = -eta_c * h
            row[rc0 + si * n + t] = -eta_c * h
            row[n + t] = h / max(eta_d, 1e-6)
            row[rd0 + si * n + t] = h / max(eta_d, 1e-6)
            A_eq.append(row); b_eq.append(0.0)
        row = np.zeros(nv); row[e0 + si * n] = 1.0
        A_eq.append(row); b_eq.append(E0)

    A_ub, b_ub = [], []
    for si in range(S):
        row = np.zeros(nv); row[e0 + si * n + n - 1] = -1.0
        A_ub.append(row); b_ub.append(-Emin)
        for t in range(n):
            row = np.zeros(nv)
            row[t] = 1.0; row[rc0 + si * n + t] = 1.0
            row[n + t] = -1.0; row[rd0 + si * n + t] = -1.0
            A_ub.append(row); b_ub.append(Pmax)
            A_ub.append(-row); b_ub.append(Pmax)
        if cvar_weight:
            row = np.zeros(nv)
            row[e0 + si * n:e0 + si * n] = 0
            for t in range(n):
                row[t] += price[t] * h
                row[rc0 + si * n + t] += price[t] * h
                row[n + t] += -price[t] * h
                row[rd0 + si * n + t] += -price[t] * h
            row[a0] = -1.0
            row[u0 + si] = -1.0
            A_ub.append(row); b_ub.append(0.0)

    bounds = ([(0, Pmax)] * n + [(0, Pmax)] * n
              + [(0, Pmax)] * (2 * S * n) + [(Emin, Emax_lim)] * (S * n)
              + [(0, None)] + [(0, None)] * S)
    res = linprog(c, A_ub=np.array(A_ub), b_ub=np.array(b_ub),
                  A_eq=np.array(A_eq), b_eq=np.array(b_eq), bounds=bounds, method="highs")
    if not res.success:
        return {"ok": False, "message": f"两阶段 LP 失败：{res.message}"}
    x = res.x
    pc, pdis = x[:n], x[n:2 * n]
    p = pc - pdis
    scenario_cost = []
    for si in range(S):
        grid = loads[si] + p + x[rc0 + si * n:rc0 + si * n + n] - x[rd0 + si * n:rd0 + si * n + n]
        scenario_cost.append(float((price * grid * h).sum()) * 1000.0)
    exp_cost = float(np.mean(scenario_cost))
    vs = np.sort(scenario_cost)
    k = int(np.ceil((1.0 - beta) * S))
    cvar = float(vs[-k:].mean()) if k > 0 else float(vs.max())
    df = pd.DataFrame({"时间": ts, "净负荷(MW)": np.round(loads[0], 3), "电价(元/kWh)": price,
                       "充电(MW)": np.round(pc, 3), "放电(MW)": np.round(pdis, 3),
                       "储能功率(MW)": np.round(p, 3),
                       "上网功率(MW)": np.round(loads[0] + p, 3),
                       "SOC(%)": np.round(x[e0:e0 + n] / Emax * 100.0, 2)})
    stats = {"目标": "两阶段随机", "场景数": S, "β": round(float(beta), 2),
             "期望电费(元)": round(exp_cost, 1), "CVaR成本(元)": round(cvar, 1),
             "最坏成本(元)": round(float(max(scenario_cost)), 1),
             "首阶段充电(MWh)": round(float(pc.sum() * h), 1),
             "首阶段放电(MWh)": round(float(pdis.sum() * h), 1)}
    return {"ok": True, "schedule": df, "stats": stats}


def optimize_chance_milp(net, profiles: pd.DataFrame, scenarios: list, epsilon: float = 0.1,
                         grid_limit_mw: float = 22.0, step_hours: int = 1,
                         price_peak: float = 1.0, price_flat: float = 0.6,
                         price_valley: float = 0.3, reduce_to: int | None = None,
                         weights: list | None = None, ess_target: float | None = None,
                         tail_beta: float | None = None, joint_tail: bool = False) -> dict:
    """机会约束 MILP：Σ 违约场景 <= ε·S（0-1 变量 + big-M）。"""
    from scipy.optimize import milp, LinearConstraint, Bounds
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "当前工程没有储能元件。"}
    if not scenarios:
        return {"ok": False, "message": "需要至少一个预测场景。"}
    if joint_tail and reduce_to and int(reduce_to) < len(scenarios):
        jr = reduce_scenarios_joint(scenarios, int(reduce_to), beta=float(tail_beta or 0.9))
        scenarios, weights = jr["reps"], jr["weights"]
    elif tail_beta is not None and reduce_to and int(reduce_to) < len(scenarios):
        scenarios, _w, _tail = reduce_scenarios_tail(scenarios, int(reduce_to), beta=float(tail_beta))
        weights = _w
    elif ess_target is not None:
        scenarios, _w = reduce_scenarios(scenarios, ess_target=float(ess_target))
        weights = _w
    elif reduce_to and int(reduce_to) < len(scenarios):
        scenarios, _w = reduce_scenarios(scenarios, int(reduce_to))
        weights = _w
    if weights is not None and len(weights) != len(scenarios):
        weights = None
    Pmax = float(sum(abs(float(x or 0)) for x in st["p_mw"])) or float(st["max_e_mwh"].sum())
    Emax = float(st["max_e_mwh"].fillna(0).sum())
    eta_c = float((st.get("eta_ch", pd.Series(0.95, index=st.index)).fillna(0.95)).mean())
    eta_d = float((st.get("eta_dis", pd.Series(0.95, index=st.index)).fillna(0.95)).mean())
    soc0 = float((st.get("soc_percent", pd.Series(50.0, index=st.index)).fillna(50.0)).mean())
    idx = list(range(0, len(profiles), max(1, int(step_hours))))
    h = max(1, int(step_hours))
    n = len(idx)
    ts = pd.DatetimeIndex(profiles["时间"].iloc[idx])
    price = tou_prices(ts, price_peak, price_flat, price_valley)
    base_load = float((net.load["p_mw"] * net.load.get("scaling", 1.0)).fillna(0).sum()) if len(net.load) else 0.0
    loads = []
    for sc in scenarios:
        lt = base_load * sc["负荷系数"].values[idx]
        rt = _sgen_profile(net, sc, idx)
        loads.append(lt - rt)
    S = len(loads)
    E0 = Emax * soc0 / 100.0
    Emin = Emax * 5.0 / 100.0
    Emax_lim = Emax * 95.0 / 100.0

    nv = 3 * n + 2 * S
    z0 = 3 * n
    y0 = z0 + S
    c = np.zeros(nv)
    c[0:n] = price * h
    c[n:2 * n] = -price * h
    c[z0:z0 + S] = 1e-4

    rows, lb, ub = [], [], []
    def add(row, lo, hi):
        rows.append(row); lb.append(lo); ub.append(hi)
    for t in range(n - 1):
        row = np.zeros(nv)
        row[2 * n + t + 1] = 1.0; row[2 * n + t] = -1.0
        row[t] = -eta_c * h; row[n + t] = h / max(eta_d, 1e-6)
        add(row, 0.0, 0.0)
    row = np.zeros(nv); row[2 * n] = 1.0
    add(row, E0, E0)
    row = np.zeros(nv); row[2 * n + n - 1] = 1.0
    add(row, Emin, np.inf)
    M = float(max(float(nl.max()) for nl in loads) + Pmax + 10.0)
    for si, nl in enumerate(loads):
        for t in range(n):
            row = np.zeros(nv)
            row[z0 + si] = -1.0; row[t] = 1.0; row[n + t] = -1.0
            add(row, -np.inf, -nl[t])
        row = np.zeros(nv)
        row[z0 + si] = 1.0; row[y0 + si] = M
        add(row, -np.inf, float(grid_limit_mw) + M)
    row = np.zeros(nv); row[y0:y0 + S] = -1.0
    if weights is not None:
        for si in range(S):
            row[y0 + si] = -float(weights[si])
        add(row, -np.inf, -(1.0 - float(epsilon)))
    else:
        add(row, -np.inf, -np.floor((1.0 - float(epsilon)) * S))

    integrality = np.zeros(nv)
    integrality[y0:y0 + S] = 1
    bounds = Bounds(np.concatenate([np.zeros(2 * n), np.full(n, Emin), np.zeros(2 * S)]),
                    np.concatenate([np.full(2 * n, Pmax), np.full(n, Emax_lim),
                                    np.full(S, M), np.ones(S)]))
    res = milp(c, integrality=integrality, bounds=bounds,
               constraints=LinearConstraint(np.array(rows), np.array(lb), np.array(ub)))
    if not res.success:
        return {"ok": False, "message": f"机会约束 MILP 失败：{res.message}"}
    x = res.x
    pc, pdis = x[:n], x[n:2 * n]
    p = pc - pdis
    grid = loads[0] + p
    cost = float((price * np.maximum(grid, 0) * h).sum()) * 1000.0
    peaks = np.array([float((nl + p).max()) for nl in loads])
    frac = float(np.mean(peaks <= float(grid_limit_mw)))
    df = pd.DataFrame({"时间": ts, "净负荷(MW)": np.round(loads[0], 3), "电价(元/kWh)": price,
                       "充电(MW)": np.round(pc, 3), "放电(MW)": np.round(pdis, 3),
                       "储能功率(MW)": np.round(p, 3), "上网功率(MW)": np.round(grid, 3),
                       "SOC(%)": np.round(x[2 * n:3 * n] / Emax * 100.0, 2)})
    stats = {"目标": "机会约束MILP", "场景数": S, "ε": round(float(epsilon), 2),
             "限值(MW)": round(float(grid_limit_mw), 2),
             "优化后电费(元)": round(cost, 1),
             "满足限值比例": round(frac, 3),
             "最坏峰值(MW)": round(float(peaks.max()), 2),
             "平均峰值(MW)": round(float(peaks.mean()), 2),
             "违约场景数": int((peaks > float(grid_limit_mw)).sum()),
             "加权违约率": (round(float(sum(w for w, p in zip(weights, peaks) if p > float(grid_limit_mw))), 3)
                           if weights is not None else None),
             "有效样本数ESS": (round(float(1.0 / sum(w * w for w in weights)), 1) if weights is not None else S)}
    return {"ok": True, "schedule": df, "stats": stats}







def optimize_two_stage_multi(net, profiles: pd.DataFrame, scenarios: list, beta: float = 0.9,
                             cvar_weight: float = 0.0, step_hours: int = 1,
                             price_peak: float = 1.0, price_flat: float = 0.6,
                             price_valley: float = 0.3, export_price: float = 0.2,
                             p_limits: pd.DataFrame | None = None,
                             dc_constraints: dict | None = None,
                             extra_cuts: list | None = None) -> dict:
    """多储能两阶段随机优化：分段线性购/售电价 + 各场景 recourse。"""
    from scipy.optimize import linprog
    st = net.get("storage")
    if st is None or len(st) == 0:
        return {"ok": False, "message": "当前工程没有储能元件。"}
    if not scenarios:
        return {"ok": False, "message": "需要至少一个预测场景。"}
    units = list(st.index)
    U = len(units)
    P = [float(abs(float(st.at[u, "p_mw"]))) or float(st.at[u, "max_e_mwh"]) for u in units]
    Ecap = [float(st.at[u, "max_e_mwh"]) for u in units]
    eta_c = [float(st.at[u, "eta_ch"]) if "eta_ch" in st.columns else 0.95 for u in units]
    eta_d = [float(st.at[u, "eta_dis"]) if "eta_dis" in st.columns else 0.95 for u in units]
    soc0 = [float(st.at[u, "soc_percent"]) if "soc_percent" in st.columns else 50.0 for u in units]
    for i in range(U):
        if np.isnan(eta_c[i]): eta_c[i] = 0.95
        if np.isnan(eta_d[i]): eta_d[i] = 0.95
        if np.isnan(soc0[i]): soc0[i] = 50.0

    idx = list(range(0, len(profiles), max(1, int(step_hours))))
    h = max(1, int(step_hours))
    n = len(idx)
    ts = pd.DatetimeIndex(profiles["时间"].iloc[idx])
    imp = tou_prices(ts, price_peak, price_flat, price_valley)
    exp = np.full(n, float(export_price))
    base_load = float((net.load["p_mw"] * net.load.get("scaling", 1.0)).fillna(0).sum()) if len(net.load) else 0.0
    loads = []
    for sc in scenarios:
        lt = base_load * sc["负荷系数"].values[idx]
        rt = _sgen_profile(net, sc, idx)
        loads.append(lt - rt)
    S = len(loads)

    pc0, pd0 = 0, U * n
    rc0 = 2 * U * n
    rd0 = rc0 + S * U * n
    e0 = rd0 + S * U * n
    gi0 = e0 + S * U * n
    ge0 = gi0 + S * n
    a0 = ge0 + S * n
    u0 = a0 + 1
    nv = u0 + S
    c = np.zeros(nv)
    for si in range(S):
        for t in range(n):
            c[gi0 + si * n + t] += imp[t] * h / S
            c[ge0 + si * n + t] += -exp[t] * h / S
    if cvar_weight:
        c[a0] += float(cvar_weight)
        c[u0:u0 + S] += float(cvar_weight) / ((1.0 - float(beta)) * S)

    A_eq, b_eq = [], []
    for si in range(S):
        for ui, u in enumerate(units):
            for t in range(n - 1):
                row = np.zeros(nv)
                row[e0 + (si * U + ui) * n + t + 1] = 1.0
                row[e0 + (si * U + ui) * n + t] = -1.0
                row[pc0 + ui * n + t] = -eta_c[ui] * h
                row[rc0 + (si * U + ui) * n + t] = -eta_c[ui] * h
                row[pd0 + ui * n + t] = h / max(eta_d[ui], 1e-6)
                row[rd0 + (si * U + ui) * n + t] = h / max(eta_d[ui], 1e-6)
                A_eq.append(row); b_eq.append(0.0)
            row = np.zeros(nv)
            row[e0 + (si * U + ui) * n] = 1.0
            A_eq.append(row); b_eq.append(Ecap[ui] * soc0[ui] / 100.0)
        for t in range(n):
            row = np.zeros(nv)
            row[gi0 + si * n + t] = 1.0
            row[ge0 + si * n + t] = -1.0
            for ui in range(U):
                row[pc0 + ui * n + t] -= 1.0
                row[pd0 + ui * n + t] += 1.0
                row[rc0 + (si * U + ui) * n + t] -= 1.0
                row[rd0 + (si * U + ui) * n + t] += 1.0
            A_eq.append(row); b_eq.append(float(loads[si][t]))

    A_ub, b_ub = [], []
    dis_lim = chg_lim = None
    if p_limits is not None and len(p_limits) >= n:
        dis_lim = p_limits["放电上限(MW)"].values[:n].astype(float)
        chg_lim = p_limits["充电上限(MW)"].values[:n].astype(float)
    dc = dc_constraints if (dc_constraints and dc_constraints.get("ok")) else None
    dc_L = 0
    dc_A_list = dc_rhs_list = None
    if dc is not None:
        dc_L = len(dc["branches"])
        dc_bus_units = []
        for bus in dc["storage_buses"]:
            dc_bus_units.append([ui for ui, u in enumerate(units) if int(st.at[u, "bus"]) == int(bus)])
        if dc.get("scenarios") and len(dc["scenarios"]) >= S:
            dc_A_list = []
            dc_rhs_list = []
            for sd in dc["scenarios"][:S]:
                dc_A_list.append(np.asarray(sd["A"], dtype=float).reshape(n, dc_L, len(dc["storage_buses"])))
                dc_rhs_list.append(np.asarray(sd["rhs"], dtype=float).reshape(n, dc_L))
        else:
            a_ = np.asarray(dc["A"], dtype=float).reshape(n, dc_L, len(dc["storage_buses"]))
            r_ = np.asarray(dc["rhs"], dtype=float).reshape(n, dc_L)
            dc_A_list = [a_] * S
            dc_rhs_list = [r_] * S
    for si in range(S):
        if extra_cuts:
            for cut in extra_cuts:
                t_ = int(cut["t"])
                if t_ < 0 or t_ >= n:
                    continue
                row = np.zeros(nv)
                for ui, u in enumerate(units):
                    if int(st.at[u, "bus"]) == int(cut["bus"]):
                        row[pc0 + ui * n + t_] += float(cut["sens"])
                        row[rc0 + (si * U + ui) * n + t_] += float(cut["sens"])
                        row[pd0 + ui * n + t_] -= float(cut["sens"])
                        row[rd0 + (si * U + ui) * n + t_] -= float(cut["sens"])
                A_ub.append(row); b_ub.append(float(cut["rhs"]))
        if dc is not None:
            dc_A = dc_A_list[si]
            dc_rhs = dc_rhs_list[si]
            for t in range(n):
                for li in range(dc_L):
                    row = np.zeros(nv)
                    for bi, uis in enumerate(dc_bus_units):
                        coeff = dc_A[t, li, bi]
                        if coeff == 0:
                            continue
                        for ui in uis:
                            row[pc0 + ui * n + t] += coeff
                            row[rc0 + (si * U + ui) * n + t] += coeff
                            row[pd0 + ui * n + t] -= coeff
                            row[rd0 + (si * U + ui) * n + t] -= coeff
                    A_ub.append(row); b_ub.append(float(dc_rhs[t, li]))
        if dis_lim is not None:
            for t in range(n):
                row = np.zeros(nv)
                for ui in range(U):
                    row[pc0 + ui * n + t] += 1.0
                    row[rc0 + (si * U + ui) * n + t] += 1.0
                    row[pd0 + ui * n + t] -= 1.0
                    row[rd0 + (si * U + ui) * n + t] -= 1.0
                A_ub.append(row); b_ub.append(float(dis_lim[t]))
                A_ub.append(-row); b_ub.append(float(chg_lim[t]))
        for ui in range(U):
            row = np.zeros(nv); row[e0 + (si * U + ui) * n + n - 1] = -1.0
            A_ub.append(row); b_ub.append(-Ecap[ui] * 5.0 / 100.0)
            for t in range(n):
                row = np.zeros(nv)
                row[pc0 + ui * n + t] = 1.0
                row[rc0 + (si * U + ui) * n + t] = 1.0
                A_ub.append(row); b_ub.append(P[ui])
                row = np.zeros(nv)
                row[pd0 + ui * n + t] = 1.0
                row[rd0 + (si * U + ui) * n + t] = 1.0
                A_ub.append(row); b_ub.append(P[ui])
        if cvar_weight:
            row = np.zeros(nv)
            for t in range(n):
                row[gi0 + si * n + t] = imp[t] * h
                row[ge0 + si * n + t] = -exp[t] * h
            row[a0] = -1.0
            row[u0 + si] = -1.0
            A_ub.append(row); b_ub.append(0.0)

    bounds = ([(0, None)] * n * 0
              + [(0, P[ui]) for ui in range(U) for _ in range(n)]
              + [(0, P[ui]) for ui in range(U) for _ in range(n)]
              + [(0, P[ui]) for si in range(S) for ui in range(U) for _ in range(n)]
              + [(0, P[ui]) for si in range(S) for ui in range(U) for _ in range(n)]
              + [(Ecap[ui] * 0.05, Ecap[ui] * 0.95) for si in range(S) for ui in range(U) for _ in range(n)]
              + [(0, None)] * (2 * S * n) + [(0, None)] + [(0, None)] * S)
    res = linprog(c, A_ub=np.array(A_ub), b_ub=np.array(b_ub),
                  A_eq=np.array(A_eq), b_eq=np.array(b_eq), bounds=bounds, method="highs")
    if not res.success:
        return {"ok": False, "message": f"多储能两阶段 LP 失败：{res.message}"}
    x = res.x
    p_total = np.zeros(n)
    per_unit = {}
    for ui, u in enumerate(units):
        pu = x[pc0 + ui * n:pc0 + ui * n + n] - x[pd0 + ui * n:pd0 + ui * n + n]
        per_unit[int(u)] = pu
        p_total += pu
    grid = loads[0] + p_total
    sc_cost = []
    for si in range(S):
        sc_cost.append(float((imp * x[gi0 + si * n:gi0 + si * n + n]).sum() * h
                             - (exp * x[ge0 + si * n:ge0 + si * n + n]).sum() * h) * 1000.0)
    exp_cost = float(np.mean(sc_cost))
    vs = np.sort(sc_cost)
    kk = int(np.ceil((1.0 - beta) * S))
    cvar = float(vs[-kk:].mean()) if kk > 0 else float(vs.max())
    df = pd.DataFrame({"时间": ts, "净负荷(MW)": np.round(loads[0], 3),
                       "电价(元/kWh)": imp, "上网功率(MW)": np.round(grid, 3),
                       "储能功率(MW)": np.round(p_total, 3)})
    for u in units:
        df[f"储能{u}功率(MW)"] = np.round(per_unit[int(u)], 3)
    etot = sum(Ecap)
    if etot > 0:
        e_agg = np.zeros(n)
        for ui in range(U):
            e_agg += x[e0 + (0 * U + ui) * n:e0 + (0 * U + ui) * n + n]
        df["SOC(%)"] = np.round(e_agg / etot * 100.0, 2)
    stats = {"目标": "多储能两阶段", "储能耗数": U, "场景数": S,
             "期望电费(元)": round(exp_cost, 1), "CVaR成本(元)": round(cvar, 1),
             "最坏成本(元)": round(float(max(sc_cost)), 1),
             "网络裕度约束": ("是" if p_limits is not None else "否"),
             "直流潮流约束": ("是" if dc is not None else "否"),
             "交流割条数": len(extra_cuts or []),
             "购电量(MWh)": round(float(sum(x[gi0 + si * n:gi0 + si * n + n].sum() for si in range(S)) / S * h), 1),
             "售电量(MWh)": round(float(sum(x[ge0 + si * n:ge0 + si * n + n].sum() for si in range(S)) / S * h), 1)}
    return {"ok": True, "schedule": df, "stats": stats}




def optimize_two_stage_ac(net, profiles: pd.DataFrame, scenarios: list, case: dict,
                          max_cut_rounds: int = 2, **kwargs) -> dict:
    """两阶段 + 交流可行性割：求解后校核 AC 潮流，违规则加线性割重解。"""
    from . import network
    cuts = []
    r = None
    for it in range(max_cut_rounds + 1):
        r = optimize_two_stage_multi(net, profiles, scenarios, extra_cuts=cuts, **kwargs)
        if not r.get("ok"):
            return r
        if it >= max_cut_rounds:
            break
        p_vec = r["schedule"]["储能功率(MW)"].values
        new_cuts = network.ac_operating_cuts(net, profiles, case, p_vec)
        if not new_cuts:
            break
        cuts = cuts + new_cuts
    if r:
        r["stats"]["交流割总条数"] = len(cuts)
        r["stats"]["割迭代轮数"] = it
    return r
