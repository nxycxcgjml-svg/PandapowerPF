# -*- coding: utf-8 -*-
"""8760 小时时序仿真：负荷/光伏/风电曲线 + 逐时潮流。"""
from __future__ import annotations

import copy
import time

import numpy as np
import pandas as pd
import pandapower as pp


def synthetic_profiles(n_hours: int = 8760, peak: float = 1.0, valley: float = 0.55,
                       weekend_factor: float = 0.88, pv_peak: float = 0.6,
                       wind_peak: float = 0.45, seed: int = 7) -> pd.DataFrame:
    """生成典型年曲线：日双峰负荷、周末降低、光伏正弦、风电平滑随机。"""
    rng = np.random.default_rng(seed)
    h = np.arange(n_hours)
    hod = h % 24
    dow = (h // 24) % 7

    shape = (0.62
             + 0.26 * np.exp(-((hod - 10.0) / 2.6) ** 2)
             + 0.34 * np.exp(-((hod - 19.0) / 2.2) ** 2)
             - 0.16 * np.exp(-((hod - 3.5) / 3.0) ** 2))
    shape = (shape - shape.min()) / (shape.max() - shape.min())
    load = valley + (peak - valley) * shape
    load = np.where(dow >= 5, load * weekend_factor, load)

    solar = np.clip(np.sin(np.pi * (hod - 6.0) / 12.0), 0, None) ** 1.3
    solar = solar * (0.75 + 0.25 * np.sin(2 * np.pi * (h // 24) / 365.0))

    wind = np.zeros(n_hours)
    v = 0.5
    for i in range(n_hours):
        v = 0.985 * v + 0.015 * rng.random()
        wind[i] = v
    wind = (wind - wind.min()) / max(1e-9, wind.max() - wind.min())
    wind = wind_peak * (0.35 + 0.65 * wind)

    index = pd.date_range("2024-01-01", periods=n_hours, freq="h")
    return pd.DataFrame({
        "时间": index,
        "负荷系数": np.round(load, 4),
        "光伏系数": np.round(solar, 4),
        "风电系数": np.round(wind, 4),
    })


def _classify_sgen(net):
    pv, wind, other = [], [], []
    for i, row in net.sgen.iterrows():
        name = str(row.get("name", "")).lower()
        typ = str(row.get("type", "")).strip().lower()
        is_pv = (typ in ("pv", "solar", "光伏", "光伏电站")
                 or any(k in name for k in ("pv", "solar", "光伏")))
        is_wp = (typ in ("wp", "wind", "风电", "风电场")
                 or any(k in name for k in ("wind", "wp", "风电", "风机")))
        if is_pv and not is_wp:
            pv.append(i)
        elif is_wp:
            wind.append(i)
        else:
            other.append(i)
    return pv, wind, other


def run_timeseries(net, profiles: pd.DataFrame, case: dict, step_hours: int = 1,
                   progress=None, storage_enabled: bool = True,
                   charge_th: float = 0.72, discharge_th: float = 0.92,
                   q_control: bool = True) -> dict:
    """逐时段潮流。profiles 需含 负荷系数/光伏系数/风电系数 三列。"""
    work = copy.deepcopy(net)
    load0 = work.load["scaling"].astype(float).copy() if len(work.load) else pd.Series(dtype=float)
    sgen0 = work.sgen["scaling"].astype(float).copy() if len(work.sgen) else pd.Series(dtype=float)
    pv, wind, other = _classify_sgen(work)
    q_modes = (work.sgen["q_mode"].astype(str) if len(work.sgen) and "q_mode" in work.sgen.columns
               else pd.Series(dtype=str))
    q_idx = [i for i in work.sgen.index if len(q_modes) and q_modes.at[i] == "Q(U)"] if q_control else []
    q_base = work.sgen["q_mvar"].astype(float).copy() if len(work.sgen) else pd.Series(dtype=float)
    q_prev = {i: float(q_base.at[i]) for i in q_idx}

    idx = list(range(0, len(profiles), max(1, int(step_hours))))
    n = len(idx)
    times, p_load, p_loss, vmin, vmax, loading, slack = [], [], [], [], [], [], []
    vm_rows = []
    sg_rows = []
    q_rows = []
    stg_rows = []
    soc_rows = []
    stg_idx = []
    soc = {}
    soc0 = {}
    cap = {}
    pmax = {}
    eta_ch = {}
    eta_dis = {}
    if storage_enabled and "storage" in work and len(work.storage):
        for i, r in work.storage.iterrows():
            stg_idx.append(int(i))
            soc[int(i)] = float(r.get("soc_percent", 50.0) or 50.0)
            soc0[int(i)] = soc[int(i)]
            cap[int(i)] = max(float(r.get("max_e_mwh", 0.0) or 0.0), 1e-6)
            pmax[int(i)] = abs(float(r.get("p_mw", 0.0) or 0.0)) or cap[int(i)]
            eta_ch[int(i)] = min(max(float(r.get("eta_ch", 0.95) or 0.95), 0.05), 1.0)
            eta_dis[int(i)] = min(max(float(r.get("eta_dis", 0.95) or 0.95), 0.05), 1.0)
    bus_index = list(work.bus.index)
    sgen_index = list(work.sgen.index)

    alg = case.get("algorithm", "nr")
    tol = float(case.get("tolerance_mva", 1e-8))
    maxit = int(case.get("max_iteration", 30))

    t0 = time.perf_counter()
    for k, i in enumerate(idx):
        row = profiles.iloc[i]
        lf = float(row.get("负荷系数", 1.0))
        pf = float(row.get("光伏系数", 0.0))
        wf = float(row.get("风电系数", 0.0))
        if len(work.load):
            work.load["scaling"] = load0.values * lf
        if len(work.sgen):
            sc = sgen0.copy()
            for j in pv:
                sc.at[j] = sgen0.at[j] * pf
            for j in wind:
                sc.at[j] = sgen0.at[j] * wf
            for j in other:
                sc.at[j] = sgen0.at[j] * lf
            work.sgen["scaling"] = sc.values
        if stg_idx:
            hours = max(1, int(step_hours))
            for i in stg_idx:
                s_ = soc[i]
                c_ = cap[i]
                pm_ = pmax[i]
                ec_ = eta_ch.get(i, 0.95)
                ed_ = eta_dis.get(i, 0.95)
                if lf < charge_th and s_ < 95.0:
                    p_ = min(pm_, (100.0 - s_) / 100.0 * c_ / max(ec_, 1e-6) / hours)
                elif lf > discharge_th and s_ > 5.0:
                    p_ = -min(pm_, s_ / 100.0 * c_ * ed_ / hours)
                else:
                    p_ = 0.0
                work.storage.at[i, "p_mw"] = p_
        try:
            pp.runpp(work, algorithm=alg, calculate_voltage_angles=True,
                     init=("results" if k > 0 else "auto"), tolerance_mva=tol,
                     max_iteration=maxit, check_connectivity=False,
                     voltage_depend_loads=True)
            if q_idx:
                worst = 0.0
                for i in q_idx:
                    b = int(work.sgen.at[i, "bus"])
                    vm_q = float(work.res_bus.at[b, "vm_pu"])
                    dev = float(work.sgen.at[i, "u_ref_pu"]) - vm_q
                    db = float(work.sgen.at[i, "q_deadband"]) if "q_deadband" in work.sgen.columns else 0.0
                    if db > 0 and abs(dev) <= db:
                        q = float(q_base.at[i])
                    else:
                        q = float(q_base.at[i]) + float(work.sgen.at[i, "q_droop"]) * (
                            dev - np.copysign(db, dev) if db > 0 else dev)
                    lo = float(work.sgen.at[i, "min_q_mvar"])
                    hi = float(work.sgen.at[i, "max_q_mvar"])
                    if not np.isnan(lo):
                        q = max(q, lo)
                    if not np.isnan(hi):
                        q = min(q, hi)
                    ramp = float(work.sgen.at[i, "q_ramp"]) if "q_ramp" in work.sgen.columns else 0.0
                    if ramp > 0:
                        lim = ramp * max(1, int(step_hours))
                        q = min(max(q, q_prev.get(i, q) - lim), q_prev.get(i, q) + lim)
                    q_prev[i] = q
                    worst = max(worst, abs(q - float(work.sgen.at[i, "q_mvar"])))
                    work.sgen.at[i, "q_mvar"] = q
                if worst > 0.05:
                    pp.runpp(work, algorithm=alg, calculate_voltage_angles=True,
                             init="results", tolerance_mva=tol, max_iteration=maxit,
                             check_connectivity=False, voltage_depend_loads=True)
            if len(work.sgen):
                q_rows.append(work.sgen["q_mvar"].astype(float).values)
            else:
                q_rows.append(np.array([]))
            vm = work.res_bus["vm_pu"].reindex(bus_index).astype(float)
            vm_rows.append(vm.values)
            p_load.append(float((work.load["p_mw"] * work.load["scaling"]).sum()) if len(work.load) else 0.0)
            loss = float(work.res_line["pl_mw"].sum()) if len(work.res_line) else 0.0
            loss += float(work.res_trafo["pl_mw"].sum()) if len(work.res_trafo) else 0.0
            p_loss.append(loss)
            vmin.append(float(vm.min()))
            vmax.append(float(vm.max()))
            ld = float(work.res_line["loading_percent"].max()) if len(work.res_line) else 0.0
            if len(work.res_trafo):
                ld = max(ld, float(work.res_trafo["loading_percent"].max()))
            loading.append(ld)
            slack.append(float(work.res_ext_grid["p_mw"].sum()) if len(work.res_ext_grid) else 0.0)
            if len(work.sgen):
                sg_rows.append((work.sgen["p_mw"] * work.sgen["scaling"]).reindex(sgen_index).astype(float).values)
            else:
                sg_rows.append(np.array([]))
            if stg_idx:
                vals = work.res_storage["p_mw"].reindex(stg_idx).astype(float).values
                stg_rows.append(vals)
                for i_, v_ in zip(stg_idx, vals):
                    ec_ = eta_ch.get(i_, 0.95)
                    ed_ = eta_dis.get(i_, 0.95)
                    if v_ >= 0:
                        delta = v_ * ec_ * max(1, int(step_hours)) / cap[i_] * 100.0
                    else:
                        delta = v_ * max(1, int(step_hours)) / max(ed_, 1e-6) / cap[i_] * 100.0
                    soc[i_] = float(np.clip(soc[i_] + delta, 0.0, 100.0))
                soc_rows.append([soc[i_] for i_ in stg_idx])
        except Exception:
            vm_rows.append(np.full(len(bus_index), np.nan))
            p_load.append(np.nan); p_loss.append(np.nan)
            vmin.append(np.nan); vmax.append(np.nan)
            loading.append(np.nan); slack.append(np.nan)
            sg_rows.append(np.full(len(sgen_index), np.nan))
            q_rows.append(np.full(len(sgen_index), np.nan))
            stg_rows.append(np.full(len(stg_idx), np.nan))
            soc_rows.append([soc[i_] for i_ in stg_idx])
        times.append(pd.Timestamp(row["时间"]))
        if progress and (k % max(1, n // 100) == 0 or k == n - 1):
            progress(k + 1, n)

    elapsed = time.perf_counter() - t0
    summary = pd.DataFrame({
        "时间": times, "负荷(MW)": p_load, "网损(MW)": p_loss,
        "最低电压(p.u.)": vmin, "最高电压(p.u.)": vmax,
        "最大负载率(%)": loading, "平衡节点(MW)": slack,
    })
    vdf = pd.DataFrame(np.vstack(vm_rows), columns=bus_index, index=summary["时间"]) if vm_rows else pd.DataFrame()

    hours = max(1, int(step_hours))
    ok = summary["网损(MW)"].notna()
    e_load = float(summary.loc[ok, "负荷(MW)"].sum() * hours)
    e_loss = float(summary.loc[ok, "网损(MW)"].sum() * hours)
    vmin_lim = float(case.get("min_vm_pu", 0.95))
    vmax_lim = float(case.get("max_vm_pu", 1.05))
    limb = float(case.get("max_loading_percent", 100.0))
    bad_v = int(((summary["最低电压(p.u.)"] < vmin_lim) | (summary["最高电压(p.u.)"] > vmax_lim)).sum())
    bad_l = int((summary["最大负载率(%)"] > limb).sum())

    stats = {
        "仿真时长(h)": int(len(profiles)),
        "有效时段": int(ok.sum()),
        "不收敛时段": int((~ok).sum()),
        "总用电量(MWh)": round(e_load, 1),
        "总网损(MWh)": round(e_loss, 1),
        "网损率(%)": round(100.0 * e_loss / (e_load + e_loss), 2) if (e_load + e_loss) else 0.0,
        "最低电压(p.u.)": round(float(summary["最低电压(p.u.)"].min()), 4),
        "最高电压(p.u.)": round(float(summary["最高电压(p.u.)"].max()), 4),
        "最大负载率(%)": round(float(summary["最大负载率(%)"].max()), 2),
        "电压越限时段": bad_v,
        "过载时段": bad_l,
        "耗时(s)": round(elapsed, 2),
    }

    sgen_p = (pd.DataFrame(np.vstack(sg_rows), columns=sgen_index, index=summary["时间"])
              if sg_rows and len(sgen_index) else pd.DataFrame())
    sgen_q = (pd.DataFrame(np.vstack(q_rows), columns=sgen_index, index=summary["时间"])
              if q_rows and len(sgen_index) else pd.DataFrame())

    storage_p = (pd.DataFrame(np.vstack(stg_rows), columns=stg_idx, index=summary["时间"])
                 if stg_rows and stg_idx else pd.DataFrame())
    storage_soc = (pd.DataFrame(np.vstack(soc_rows), columns=stg_idx, index=summary["时间"])
                   if soc_rows and stg_idx else pd.DataFrame())
    stg_stats = {}
    if len(storage_p):
        hours = max(1, int(step_hours))
        ch = float(storage_p.clip(lower=0).sum().sum()) * hours
        dis = float((-storage_p.clip(upper=0)).sum().sum()) * hours
        init_e = sum(soc0.get(i, 0.0) / 100.0 * cap[i] for i in stg_idx)
        final_e = sum(soc.get(i, 0.0) / 100.0 * cap[i] for i in stg_idx)
        stg_stats = {
            "储能数量": len(stg_idx),
            "充电量(MWh)": round(ch, 1),
            "放电量(MWh)": round(dis, 1),
            "放电/充电比(%)": round(100.0 * dis / ch, 1) if ch > 0 else 0.0,
            "储能损耗(MWh)": round(max(0.0, ch - dis - (final_e - init_e)), 1),
            "平均充电效率": round(float(np.mean([eta_ch[i] for i in stg_idx])), 3),
            "平均放电效率": round(float(np.mean([eta_dis[i] for i in stg_idx])), 3),
            "末SOC(%)": round(float(storage_soc.iloc[-1].mean()), 1) if len(storage_soc) else 0.0,
        }

    dur = summary[["最大负载率(%)"]].dropna().sort_values("最大负载率(%)", ascending=False).reset_index(drop=True)
    return {"summary": summary, "voltage": vdf, "stats": stats, "duration": dur,
            "profiles": profiles, "elapsed": elapsed, "sgen_p": sgen_p, "sgen_q": sgen_q,
            "storage_p": storage_p, "storage_soc": storage_soc, "storage_stats": stg_stats,
            "step_hours": int(step_hours)}
