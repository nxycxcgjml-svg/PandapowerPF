# -*- coding: utf-8 -*-
"""新能源统计：装机、出力、发电量、利用小时、渗透率、弃电。"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd


def _type_label(net, i) -> str:
    row = net.sgen.loc[i]
    typ = str(row.get("type", "")).strip().upper()
    name = str(row.get("name", ""))
    if typ == "PV" or "光伏" in name or "PV" in name.upper() or "SOLAR" in name.upper():
        return "光伏"
    if typ == "WP" or "风" in name or "WIND" in name.upper():
        return "风电"
    return "其他"


def _rated(net, i) -> float:
    r = net.sgen.loc[i]
    try:
        sn = float(r.get("sn_mva", float("nan")))
    except Exception:
        sn = float("nan")
    p = float(r.get("p_mw", 0.0) or 0.0)
    return sn if (not math.isnan(sn) and sn > 0) else p


def snapshot(net) -> tuple[pd.DataFrame, dict]:
    """单时刻（潮流）新能源统计。"""
    if len(net.sgen) == 0:
        return pd.DataFrame(), {}
    has_res = "p_mw" in net.res_sgen.columns and len(net.res_sgen) > 0
    rows = []
    for i, r in net.sgen.iterrows():
        p_set = float(r.get("p_mw", 0.0) or 0.0)
        p_act = float(net.res_sgen.at[i, "p_mw"]) if has_res else p_set * float(r.get("scaling", 1.0) or 1.0)
        q_act = float(net.res_sgen.at[i, "q_mvar"]) if has_res and "q_mvar" in net.res_sgen.columns else float(r.get("q_mvar", 0.0) or 0.0)
        rows.append({
            "编号": int(i), "名称": str(r.get("name", "")), "类型": _type_label(net, i),
            "母线": int(r.get("bus", 0)), "装机(MW)": round(_rated(net, i), 2),
            "出力(MW)": round(p_act, 3), "无功(Mvar)": round(q_act, 3),
            "投运": bool(r.get("in_service", True)),
        })
    df = pd.DataFrame(rows)
    load = float((net.load["p_mw"] * net.load.get("scaling", 1.0)).fillna(0).sum()) if len(net.load) else 0.0
    re_p = float(df["出力(MW)"].sum())
    totals = {
        "新能源场站数": len(df),
        "光伏装机(MW)": round(float(df.loc[df["类型"] == "光伏", "装机(MW)"].sum()), 2),
        "风电装机(MW)": round(float(df.loc[df["类型"] == "风电", "装机(MW)"].sum()), 2),
        "新能源装机(MW)": round(float(df["装机(MW)"].sum()), 2),
        "新能源出力(MW)": round(re_p, 3),
        "负荷(MW)": round(load, 3),
        "瞬时渗透率(%)": round(100.0 * re_p / (load + re_p), 2) if (load + re_p) > 0 else 0.0,
    }
    return df, totals


def from_timeseries(net, ts_result: dict, step_hours: int = 1) -> tuple[pd.DataFrame, dict]:
    """基于时序结果统计新能源电量、利用小时与弃电。"""
    if len(net.sgen) == 0 or not ts_result:
        return pd.DataFrame(), {}
    sgen_p = ts_result.get("sgen_p")
    profiles = ts_result.get("profiles")
    if sgen_p is None or len(sgen_p) == 0 or profiles is None:
        return pd.DataFrame(), {}

    idx = list(range(0, len(profiles), max(1, int(step_hours))))
    hours = max(1, int(step_hours))
    rows = []
    for i, r in net.sgen.iterrows():
        typ = _type_label(net, i)
        col = "光伏系数" if typ == "光伏" else ("风电系数" if typ == "风电" else "负荷系数")
        factors = profiles[col].iloc[idx].values if col in profiles.columns else np.ones(len(idx))
        rated = float(r.get("p_mw", 0.0) or 0.0)
        theory = float(np.nansum(rated * factors)) * hours
        actual = float(np.nansum(sgen_p[i].values)) * hours if i in sgen_p.columns else 0.0
        rows.append({
            "编号": int(i), "名称": str(r.get("name", "")), "类型": typ,
            "装机(MW)": round(_rated(net, i), 2),
            "理论发电量(MWh)": round(theory, 1),
            "实际发电量(MWh)": round(actual, 1),
            "利用小时(h)": round(actual / rated, 1) if rated > 0 else 0.0,
            "弃电(MWh)": round(max(0.0, theory - actual), 1),
        })
    df = pd.DataFrame(rows)
    summary = ts_result.get("summary")
    load_energy = float(summary["负荷(MW)"].fillna(0).sum()) * hours if summary is not None else 0.0
    re_energy = float(df["实际发电量(MWh)"].sum())
    totals = {
        "新能源场站数": len(df),
        "光伏发电量(MWh)": round(float(df.loc[df["类型"] == "光伏", "实际发电量(MWh)"].sum()), 1),
        "风电发电量(MWh)": round(float(df.loc[df["类型"] == "风电", "实际发电量(MWh)"].sum()), 1),
        "新能源发电量(MWh)": round(re_energy, 1),
        "总用电量(MWh)": round(load_energy, 1),
        "电量渗透率(%)": round(100.0 * re_energy / (load_energy + re_energy), 2) if (load_energy + re_energy) > 0 else 0.0,
        "弃电(MWh)": round(float(df["弃电(MWh)"].sum()), 1),
        "平均利用小时(h)": round(float(df["利用小时(h)"].mean()), 1) if len(df) else 0.0,
    }
    return df, totals
