# -*- coding: utf-8 -*-
"""新能源与充电站接入分析。

提供资产汇总、单母线接入容量（二分搜索）、全母线接入容量扫描和
S 型场景（光伏/风电/充电负荷/常规负荷缩放）影响评估。
"""
from __future__ import annotations

import copy
import math

import pandas as pd
import pandapower as pp

from . import engine
from .core import charging_station_pq
from .renewable import _rated, _type_label

_KINDS = ("PV", "WP", "charging")


def _num(value, default=0.0) -> float:
    try:
        x = float(value)
        return default if math.isnan(x) else x
    except (TypeError, ValueError):
        return default


def _charging_table(net) -> pd.DataFrame:
    cs = net.get("charging_station")
    return cs if isinstance(cs, pd.DataFrame) else pd.DataFrame()


def asset_summary(net) -> dict:
    """Installed PV/wind/storage/charging capacity without running a study."""
    pv_count = wind_count = 0
    pv_mw = wind_mw = 0.0
    for i in net.sgen.index:
        kind = _type_label(net, i)
        rated = _rated(net, i)
        if kind == "光伏":
            pv_count += 1
            pv_mw += rated
        elif kind == "风电":
            wind_count += 1
            wind_mw += rated
    st = net.get("storage")
    storage_count = len(st) if st is not None else 0
    storage_mw = float(st["sn_mva"].fillna(0).sum()) if st is not None and len(st) else 0.0
    storage_mwh = float(st["max_e_mwh"].fillna(0).sum()) if st is not None and len(st) else 0.0
    cs = _charging_table(net)
    charging_count = len(cs)
    charging_p = charging_q = 0.0
    if charging_count:
        for _, row in cs.iterrows():
            if not bool(row.get("in_service", True)):
                continue
            p, q = charging_station_pq(row)
            charging_p += p
            charging_q += q
    return {
        "pv_count": pv_count, "pv_mw": round(pv_mw, 3),
        "wind_count": wind_count, "wind_mw": round(wind_mw, 3),
        "renewable_count": pv_count + wind_count,
        "renewable_mw": round(pv_mw + wind_mw, 3),
        "storage_count": storage_count, "storage_mw": round(storage_mw, 3),
        "storage_mwh": round(storage_mwh, 3),
        "charging_count": charging_count, "charging_mw": round(charging_p, 3),
        "charging_mvar": round(charging_q, 3),
    }


def asset_table(net) -> pd.DataFrame:
    """One row per PV/wind/storage/charging asset."""
    rows = []
    for i in net.sgen.index:
        kind = _type_label(net, i)
        if kind in ("光伏", "风电"):
            rows.append({"类型": kind, "编号": int(i), "名称": str(net.sgen.at[i, "name"]),
                         "母线": int(net.sgen.at[i, "bus"]), "容量": round(_rated(net, i), 3),
                         "单位": "MW"})
    st = net.get("storage")
    if st is not None:
        for i in st.index:
            rows.append({"类型": "储能", "编号": int(i), "名称": str(st.at[i, "name"]),
                         "母线": int(st.at[i, "bus"]),
                         "容量": round(_num(st.at[i, "sn_mva"]), 3), "单位": "MW"})
    cs = _charging_table(net)
    for i in cs.index:
        p, _ = charging_station_pq(cs.loc[i])
        rows.append({"类型": "充电站", "编号": int(i), "名称": str(cs.at[i, "name"]),
                     "母线": int(cs.at[i, "bus"]), "容量": round(p, 3), "单位": "MW"})
    return pd.DataFrame(rows)


def _with_added(net, bus: int, kind: str, mw: float):
    work = copy.deepcopy(net)
    mw = max(0.0, float(mw))
    if kind in ("PV", "WP"):
        i = pp.create_sgen(work, bus=bus, p_mw=mw, q_mvar=0.0,
                           name=f"接入评估-{kind}-{mw:g}MW", type=kind)
        work.sgen.at[i, "q_mode"] = "定无功"
    elif kind == "charging":
        q = mw * math.tan(math.acos(0.98))
        i = pp.create_load(work, bus=bus, p_mw=mw, q_mvar=q,
                           name=f"接入评估-充电-{mw:g}MW")
        work.load.at[i, "pf_component"] = "charging_station"
    else:
        raise ValueError(f"未知接入类型：{kind}")
    return work


def _run_metrics(net, case: dict | None, limit_percent: float, vmin: float,
                 vmax: float, reverse_limit_mw: float | None = None) -> dict:
    work = copy.deepcopy(net)
    study_case = {**(case or {}), "calc": "loadflow"}
    res = engine.run_calculation(work, study_case)
    if not res.get("ok"):
        return {"ok": False, "message": res.get("message", "潮流计算失败"), "metrics": {}}
    vm = work.res_bus["vm_pu"].astype(float) if len(work.res_bus) else pd.Series(dtype=float)
    line_max = float(work.res_line["loading_percent"].max()) if len(work.res_line) else 0.0
    trafo_max = float(work.res_trafo["loading_percent"].max()) if len(work.res_trafo) else 0.0
    ext_p = float(work.res_ext_grid["p_mw"].sum()) if len(work.res_ext_grid) else 0.0
    line_viol = int((work.res_line["loading_percent"] > limit_percent).sum()) if len(work.res_line) else 0
    trafo_viol = int((work.res_trafo["loading_percent"] > limit_percent).sum()) if len(work.res_trafo) else 0
    volt_low = int((vm < vmin).sum()) if len(vm) else 0
    volt_high = int((vm > vmax).sum()) if len(vm) else 0
    reverse_viol = 0
    if reverse_limit_mw is not None and ext_p < -abs(reverse_limit_mw):
        reverse_viol = 1
    constraints = []
    if volt_low:
        constraints.append("电压下限")
    if volt_high:
        constraints.append("电压上限")
    if line_viol or trafo_viol:
        constraints.append("设备过载")
    if reverse_viol:
        constraints.append("反向送电")
    # Split charging-load results for the assessment summary.
    charging_mw = 0.0
    if "pf_component" in work.load.columns and len(work.res_load):
        mask = work.load["pf_component"].astype(str) == "charging_station"
        if bool(mask.any()):
            charging_mw = float(work.res_load.loc[mask[mask].index, "p_mw"].sum())
    return {
        "ok": True,
        "message": res.get("message", ""),
        "metrics": {
            "最低电压(p.u.)": round(float(vm.min()), 4) if len(vm) else 0.0,
            "最高电压(p.u.)": round(float(vm.max()), 4) if len(vm) else 0.0,
            "最大线路负载率(%)": round(line_max, 2),
            "最大变压器负载率(%)": round(trafo_max, 2),
            "外部电网有功(MW)": round(ext_p, 3),
            "反向送电(MW)": round(max(0.0, -ext_p), 3),
            "新能源出力(MW)": round(float(work.res_sgen["p_mw"].sum()), 3) if len(work.res_sgen) else 0.0,
            "充电站负荷(MW)": round(charging_mw, 3),
            "越限数": line_viol + trafo_viol + volt_low + volt_high + reverse_viol,
            "越限项": "、".join(constraints) if constraints else "满足",
        },
        "bus": pd.DataFrame({
            "母线": [int(b) for b in work.res_bus.index],
            "名称": [str(work.bus.at[b, "name"]) for b in work.res_bus.index],
            "电压(p.u.)": [round(float(v), 4) for v in work.res_bus["vm_pu"]],
        }),
    }


def hosting_capacity(net, bus: int, kind: str = "PV", max_mw: float = 50.0,
                     case: dict | None = None, limit_percent: float = 100.0,
                     vmin: float = 0.95, vmax: float = 1.05,
                     reverse_limit_mw: float | None = None,
                     iterations: int = 12) -> dict:
    """Binary-search the maximal incremental PV/wind/charging MW at one bus."""
    if kind not in _KINDS:
        return {"ok": False, "message": f"接入类型无效：{kind}"}
    if int(bus) not in set(int(b) for b in net.bus.index):
        return {"ok": False, "message": f"母线 {bus} 不存在"}
    max_mw = max(0.0, float(max_mw))
    base = _run_metrics(net, case, limit_percent, vmin, vmax, reverse_limit_mw)
    if not base.get("ok"):
        return {"ok": False, "message": base.get("message", "基准潮流失败"), "base": base}
    base_ok = int(base["metrics"].get("越限数", 0)) == 0
    if not base_ok:
        return {"ok": True, "bus": int(bus), "kind": kind, "capacity_mw": 0.0,
                "max_mw": max_mw, "binding": "基准方式已越限",
                "base": base, "result": base, "base_feasible": False}
    hi = max_mw
    top = _run_metrics(_with_added(net, int(bus), kind, hi), case,
                       limit_percent, vmin, vmax, reverse_limit_mw)
    if top.get("ok") and int(top["metrics"].get("越限数", 0)) == 0:
        return {"ok": True, "bus": int(bus), "kind": kind, "capacity_mw": round(hi, 3),
                "max_mw": max_mw, "binding": "达到评估上限", "base": base,
                "result": top, "base_feasible": True}
    lo = 0.0
    last_bad = top if not (top.get("ok") and int(top["metrics"].get("越限数", 0)) == 0) else {}
    for _ in range(max(4, int(iterations))):
        mid = (lo + hi) / 2.0
        trial = _run_metrics(_with_added(net, int(bus), kind, mid), case,
                             limit_percent, vmin, vmax, reverse_limit_mw)
        feasible = trial.get("ok") and int(trial["metrics"].get("越限数", 0)) == 0
        if feasible:
            lo = mid
        else:
            hi = mid
            last_bad = trial
    result = _run_metrics(_with_added(net, int(bus), kind, lo), case,
                          limit_percent, vmin, vmax, reverse_limit_mw)
    binding = result.get("metrics", {}).get("越限项", "")
    if binding in ("", "满足"):
        binding = last_bad.get("metrics", {}).get("越限项", "满足")
    return {"ok": True, "bus": int(bus), "kind": kind,
            "capacity_mw": round(lo, 3), "max_mw": max_mw,
            "binding": binding,
            "base": base, "result": result, "base_feasible": True}


def hosting_scan(net, buses=None, kind: str = "PV", max_mw: float = 50.0,
                 case: dict | None = None, limit_percent: float = 100.0,
                 vmin: float = 0.95, vmax: float = 1.05,
                 reverse_limit_mw: float | None = None) -> pd.DataFrame:
    """Hosting capacity for every requested bus (or all buses)."""
    targets = list(buses) if buses is not None else list(net.bus.index)
    rows = []
    for bus in targets:
        res = hosting_capacity(net, int(bus), kind=kind, max_mw=max_mw, case=case,
                               limit_percent=limit_percent, vmin=vmin, vmax=vmax,
                               reverse_limit_mw=reverse_limit_mw)
        rows.append({
            "母线": int(bus),
            "名称": str(net.bus.at[int(bus), "name"]) if int(bus) in net.bus.index else "",
            "可接入容量(MW)": res.get("capacity_mw", 0.0) if res.get("ok") else None,
            "约束": res.get("binding", res.get("message", "")),
        })
    return pd.DataFrame(rows)


def impact_assessment(net, case: dict | None = None, pv_scale: float = 1.0,
                      wind_scale: float = 1.0, charging_scale: float = 1.0,
                      load_scale: float = 1.0, limit_percent: float = 100.0,
                      vmin: float = 0.95, vmax: float = 1.05,
                      reverse_limit_mw: float | None = None) -> dict:
    """Scale PV/wind/charging/load and report voltage, thermal and reverse-flow impact."""
    work = copy.deepcopy(net)
    for i, row in work.sgen.iterrows():
        kind = _type_label(work, i)
        factor = float(pv_scale) if kind == "光伏" else (float(wind_scale) if kind == "风电" else 1.0)
        if factor != 1.0:
            work.sgen.at[i, "p_mw"] = _num(row.get("p_mw")) * factor
            work.sgen.at[i, "q_mvar"] = _num(row.get("q_mvar")) * factor
    if "pf_component" in work.load.columns:
        mask = work.load["pf_component"].astype(str) == "charging_station"
        work.load.loc[mask, "p_mw"] = work.load.loc[mask, "p_mw"].astype(float) * float(charging_scale)
        work.load.loc[mask, "q_mvar"] = work.load.loc[mask, "q_mvar"].astype(float) * float(charging_scale)
        other = ~mask
    else:
        other = pd.Series(True, index=work.load.index)
    if float(load_scale) != 1.0 and len(work.load):
        work.load.loc[other, "p_mw"] = work.load.loc[other, "p_mw"].astype(float) * float(load_scale)
        work.load.loc[other, "q_mvar"] = work.load.loc[other, "q_mvar"].astype(float) * float(load_scale)
    result = _run_metrics(work, case, limit_percent, vmin, vmax, reverse_limit_mw)
    result["scales"] = {"pv": pv_scale, "wind": wind_scale, "charging": charging_scale,
                        "load": load_scale}
    return result


__all__ = ["asset_summary", "asset_table", "hosting_capacity", "hosting_scan",
           "impact_assessment"]
