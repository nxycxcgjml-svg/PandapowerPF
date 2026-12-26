# -*- coding: utf-8 -*-
"""计算引擎：潮流、短路、最优潮流与结果整理。"""
from __future__ import annotations

import logging
import math
import time
import traceback

import numpy as np
import pandas as pd
import pandapower as pp
from pandapower.shortcircuit import calc_sc

from .labels import CALC_LABELS
from .core import ensure_sc_params
from .logging_utils import with_request_id

_LOGGER = logging.getLogger("pfbench.engine")


def _runpp(net, case: dict, init: str = "auto"):
    pp.runpp(
        net,
        algorithm=case.get("algorithm", "nr"),
        calculate_voltage_angles=bool(case.get("calculate_voltage_angles", True)),
        init=init,
        max_iteration=int(case.get("max_iteration", 30)),
        tolerance_mva=float(case.get("tolerance_mva", 1e-8)),
        trafo_model=case.get("trafo_model", "t"),
        voltage_depend_loads=True,
        check_connectivity=True,
    )


def _solve_with_q_control(net, case: dict, max_iter: int = 8, tol: float = 0.05) -> int:
    """定功率因数直接给定；Q(U) 通过电压-无功迭代直到收敛。返回迭代次数。"""
    sg = net.get("sgen")
    if sg is None or len(sg) == 0:
        _runpp(net, case, "auto")
        return 1
    modes = sg["q_mode"].astype(str) if "q_mode" in sg.columns else pd.Series("定无功", index=sg.index)
    if (modes == "定无功").all():
        _runpp(net, case, "auto")
        return 1

    q0 = sg["q_mvar"].astype(float).copy()
    for i, row in sg.iterrows():
        if modes.at[i] == "定功率因数":
            p = float(row.get("p_mw", 0.0) or 0.0)
            cos = min(max(float(row.get("cos_phi", 0.95) or 0.95), 0.1), 1.0)
            net.sgen.at[i, "q_mvar"] = p * math.tan(math.acos(cos))

    q_idx = [i for i in sg.index if modes.at[i] == "Q(U)"]
    if not q_idx:
        _runpp(net, case, "auto")
        return 1

    for it in range(1, max_iter + 1):
        _runpp(net, case, "auto" if it == 1 else "results")
        worst = 0.0
        for i in q_idx:
            bus = int(net.sgen.at[i, "bus"])
            vm = float(net.res_bus.at[bus, "vm_pu"])
            uref = float(net.sgen.at[i, "u_ref_pu"])
            droop = float(net.sgen.at[i, "q_droop"])
            dev = uref - vm
            db = float(net.sgen.at[i, "q_deadband"]) if "q_deadband" in net.sgen.columns else 0.0
            if db > 0 and abs(dev) <= db:
                q = float(q0.at[i])
            else:
                q = float(q0.at[i]) + droop * (dev - math.copysign(db, dev) if db > 0 else dev)
            lo = float(net.sgen.at[i, "min_q_mvar"])
            hi = float(net.sgen.at[i, "max_q_mvar"])
            if not math.isnan(lo):
                q = max(q, lo)
            if not math.isnan(hi):
                q = min(q, hi)
            worst = max(worst, abs(q - float(net.sgen.at[i, "q_mvar"])))
            net.sgen.at[i, "q_mvar"] = q
        if worst <= tol:
            return it
    return max_iter


@with_request_id("calc")
def run_calculation(net, case: dict) -> dict:
    """执行一个算例，返回 {ok, calc, seconds, message}。"""
    calc = case.get("calc", "loadflow")
    t0 = time.perf_counter()
    try:
        ensure_sc_params(net)
    except Exception:
        pass
    try:
        if calc == "loadflow":
            if bool(case.get("q_control", True)):
                _solve_with_q_control(net, case)
            else:
                _runpp(net, case, case.get("init", "auto"))
        elif calc == "shortcircuit":
            for col, default in [("s_sc_max_mva", 1000.0), ("s_sc_min_mva", 800.0),
                                 ("rx_max", 0.1), ("rx_min", 0.1)]:
                if col not in net.ext_grid.columns:
                    net.ext_grid[col] = default
                net.ext_grid[col] = net.ext_grid[col].fillna(default)
            for key in ("res_bus", "res_line", "res_trafo"):
                if key in net:
                    net[key] = net[key].iloc[0:0]
            calc_sc(
                net,
                fault=case.get("sc_fault", "3ph"),
                case=case.get("sc_case", "max"),
                ip=bool(case.get("sc_ip", False)),
                ith=bool(case.get("sc_ith", False)),
                check_connectivity=True,
            )
        elif calc == "opf":
            pp.runopp(net, verbose=False)
        else:
            raise ValueError(f"未知计算类型：{calc}")
        ok, msg = True, "计算成功"
    except Exception as exc:  # noqa: BLE001
        ok = False
        msg = f"{type(exc).__name__}: {exc}"
        detail = traceback.format_exc()
        _LOGGER.error("计算失败 calc=%s: %s", calc, msg,
                      extra={"event": "calc_failed", "calc": calc, "error": msg})
    seconds = time.perf_counter() - t0
    return {
        "ok": ok, "calc": calc, "calc_label": CALC_LABELS.get(calc, calc),
        "seconds": seconds, "message": msg,
        "detail": detail if not ok else "",
        "time": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def has_results(net) -> bool:
    try:
        rb = net.res_bus
        if len(rb) and "vm_pu" in rb.columns and rb["vm_pu"].notna().any():
            return True
        sc = net.get("res_bus_sc")
        if sc is not None and len(sc):
            return True
        return False
    except Exception:
        return False


def result_tables(net) -> dict[str, pd.DataFrame]:
    """整理结果表（中文列名）。"""
    out: dict[str, pd.DataFrame] = {}

    b = net.bus
    rb = net.res_bus
    df = pd.DataFrame({
        "编号": b.index,
        "名称": b.get("name", pd.Series("", index=b.index)).fillna("").astype(str),
        "额定电压(kV)": b["vn_kv"].astype(float),
        "电压(p.u.)": rb.get("vm_pu", pd.Series(dtype=float)).astype(float),
        "相角(°)": rb.get("va_degree", pd.Series(dtype=float)).astype(float),
        "有功(MW)": rb.get("p_mw", pd.Series(dtype=float)).astype(float),
        "无功(Mvar)": rb.get("q_mvar", pd.Series(dtype=float)).astype(float),
    })
    if "ikss_ka" in rb.columns:
        df["短路电流(kA)"] = rb["ikss_ka"].astype(float)
    elif "res_bus_sc" in net and len(net.res_bus_sc):
        rsc = net.res_bus_sc
        df["短路电流(kA)"] = rsc["ikss_ka"].reindex(b.index).astype(float)
        if "skss_mw" in rsc.columns:
            df["短路容量(MVA)"] = rsc["skss_mw"].reindex(b.index).astype(float)
            df = df.rename(columns={"短路容量(MVA)": "短路容量(MVA)"})
    out["bus"] = df.reset_index(drop=True)

    ln = net.line
    if len(ln):
        rl = net.res_line
        out["line"] = pd.DataFrame({
            "编号": ln.index,
            "名称": ln.get("name", pd.Series("", index=ln.index)).fillna("").astype(str),
            "首端母线": ln["from_bus"].astype(int),
            "末端母线": ln["to_bus"].astype(int),
            "负载率(%)": rl.get("loading_percent", pd.Series(dtype=float)).astype(float),
            "电流(kA)": rl.get("i_ka", pd.Series(dtype=float)).astype(float),
            "首端有功(MW)": rl.get("p_from_mw", pd.Series(dtype=float)).astype(float),
            "首端无功(Mvar)": rl.get("q_from_mvar", pd.Series(dtype=float)).astype(float),
            "有功损耗(MW)": rl.get("pl_mw", pd.Series(dtype=float)).astype(float),
        }).reset_index(drop=True)
        if ("res_line_sc" in net and len(net.res_line_sc)
                and "ikss_ka" in net.res_line_sc.columns):
            out["line"]["短路电流(kA)"] = net.res_line_sc["ikss_ka"].reindex(ln.index).astype(float).values

    tr = net.trafo
    if len(tr):
        rt = net.res_trafo
        out["trafo"] = pd.DataFrame({
            "编号": tr.index,
            "名称": tr.get("name", pd.Series("", index=tr.index)).fillna("").astype(str),
            "高压侧母线": tr["hv_bus"].astype(int),
            "低压侧母线": tr["lv_bus"].astype(int),
            "负载率(%)": rt.get("loading_percent", pd.Series(dtype=float)).astype(float),
            "高压侧有功(MW)": rt.get("p_hv_mw", pd.Series(dtype=float)).astype(float),
            "高压侧无功(Mvar)": rt.get("q_hv_mvar", pd.Series(dtype=float)).astype(float),
        }).reset_index(drop=True)

    for key, label, net_key, res_key in [
        ("load", "负荷", "load", "res_load"), ("gen", "发电机", "gen", "res_gen"),
        ("sgen", "新能源", "sgen", "res_sgen"), ("ext_grid", "外部电网", "ext_grid", "res_ext_grid"),
        ("storage", "储能", "storage", "res_storage"),
    ]:
        el = net[net_key]
        if len(el) == 0:
            continue
        re_ = net[res_key]
        out[key] = pd.DataFrame({
            "编号": el.index,
            "名称": el.get("name", pd.Series("", index=el.index)).fillna("").astype(str),
            "母线": el["bus"].astype(int),
            "有功(MW)": re_.get("p_mw", pd.Series(dtype=float)).astype(float),
            "无功(Mvar)": re_.get("q_mvar", pd.Series(dtype=float)).astype(float),
        }).reset_index(drop=True)
    if "sgen" in out and "q_mode" in net.sgen.columns:
        out["sgen"]["无功控制"] = net.sgen["q_mode"].reindex(net.sgen.index).astype(str).values
    return out


def violations(net, case: dict) -> pd.DataFrame:
    """返回越限清单。"""
    rows = []
    if not has_results(net):
        return pd.DataFrame(columns=["类型", "元件", "指标", "数值", "限值"])
    vmin = float(case.get("min_vm_pu", 0.95))
    vmax = float(case.get("max_vm_pu", 1.05))
    limb = float(case.get("max_loading_percent", 100.0))

    b = net.bus
    rb = net.res_bus
    lo = b["min_vm_pu"].astype(float) if "min_vm_pu" in b.columns else pd.Series(vmin, index=b.index)
    hi = b["max_vm_pu"].astype(float) if "max_vm_pu" in b.columns else pd.Series(vmax, index=b.index)
    lo = lo.fillna(vmin); hi = hi.fillna(vmax)
    if "vm_pu" in rb.columns:
        for i, v in rb["vm_pu"].items():
            if pd.isna(v):
                continue
            if v < lo.loc[i] - 1e-9:
                rows.append({"类型": "母线电压越下限", "元件": f"{i} {b.at[i,'name'] if 'name' in b.columns else ''}",
                             "指标": "电压(p.u.)", "数值": round(float(v), 4), "限值": round(float(lo.loc[i]), 4)})
            elif v > hi.loc[i] + 1e-9:
                rows.append({"类型": "母线电压越上限", "元件": f"{i} {b.at[i,'name'] if 'name' in b.columns else ''}",
                             "指标": "电压(p.u.)", "数值": round(float(v), 4), "限值": round(float(hi.loc[i]), 4)})

    for key, label, col in [("line", "线路", "res_line"), ("trafo", "变压器", "res_trafo")]:
        el = net[key]
        if len(el) == 0:
            continue
        res = net[col]
        if "loading_percent" not in res.columns:
            continue
        for i, v in res["loading_percent"].items():
            if pd.isna(v):
                continue
            if v > limb + 1e-9:
                nm = el.at[i, "name"] if "name" in el.columns else ""
                rows.append({"类型": f"{label}过载", "元件": f"{i} {nm}", "指标": "负载率(%)",
                             "数值": round(float(v), 2), "限值": limb})
    return pd.DataFrame(rows, columns=["类型", "元件", "指标", "数值", "限值"])


def summary(net) -> dict:
    """系统规模与运行指标。"""
    s = {
        "母线": len(net.bus),
        "线路": len(net.line),
        "变压器": len(net.trafo),
        "负荷": len(net.load),
        "发电机": len(net.gen),
        "新能源": len(net.sgen),
        "外部电网": len(net.ext_grid),
    }
    if "storage" in net and len(net.storage):
        s["储能"] = len(net.storage)
        try:
            s["储能容量(MWh)"] = round(float(net.storage["max_e_mwh"].fillna(0).sum()), 2)
        except Exception:
            pass
    if "p_mw" in net.load.columns:
        s["负荷总量(MW)"] = round(float(net.load["p_mw"].fillna(0).sum()), 3)
        s["负荷总量(Mvar)"] = round(float(net.load["q_mvar"].fillna(0).sum()), 3)
    sc = net.get("res_bus_sc")
    if sc is not None and len(sc) and "ikss_ka" in sc.columns:
        s["最大短路电流(kA)"] = round(float(sc["ikss_ka"].max()), 3)
        s["最小短路电流(kA)"] = round(float(sc["ikss_ka"].min()), 3)
    if has_results(net) and "vm_pu" in net.res_bus.columns and net.res_bus["vm_pu"].notna().any():
        p_loss = 0.0
        if "pl_mw" in net.res_line.columns:
            p_loss += float(net.res_line["pl_mw"].fillna(0).sum())
        if "pl_mw" in net.res_trafo.columns:
            p_loss += float(net.res_trafo["pl_mw"].fillna(0).sum())
        s["网损(MW)"] = round(p_loss, 4)
        p_slack = float(net.res_ext_grid["p_mw"].fillna(0).sum()) if "p_mw" in net.res_ext_grid.columns else 0.0
        s["平衡节点出力(MW)"] = round(p_slack, 4)
        p_demand = float((net.load["p_mw"] * net.load.get("scaling", 1.0)).fillna(0).sum()) if len(net.load) else 0.0
        if p_demand > 1e-6:
            s["网损率(%)"] = round(100.0 * p_loss / (p_demand + p_loss), 2)
        if "vm_pu" in net.res_bus.columns:
            s["最低电压(p.u.)"] = round(float(net.res_bus["vm_pu"].min()), 4)
            s["最高电压(p.u.)"] = round(float(net.res_bus["vm_pu"].max()), 4)
        load_cols = [c for c in ("res_line", "res_trafo") if "loading_percent" in net[c].columns]
        if load_cols:
            vals = [net[c]["loading_percent"].max() for c in load_cols]
            vals = [v for v in vals if not pd.isna(v)]
            if vals:
                s["最大负载率(%)"] = round(float(max(vals)), 2)
    return s
