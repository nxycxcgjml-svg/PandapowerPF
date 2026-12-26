# -*- coding: utf-8 -*-
"""两次计算（不同算例或不同工程）的结果对比。"""
from __future__ import annotations

import copy

import pandas as pd

from . import engine


def compare(net_a, case_a: dict, net_b=None, case_b: dict | None = None,
            name_a: str = "算例A", name_b: str = "算例B") -> dict:
    """分别对两个网络/算例做潮流并对比；母线按编号对齐。"""
    nb = net_b if net_b is not None else net_a
    cb = case_b if case_b is not None else case_a
    na_work = copy.deepcopy(net_a)
    nb_work = copy.deepcopy(nb)
    ra = engine.run_calculation(na_work, {**case_a, "calc": "loadflow"})
    rb = engine.run_calculation(nb_work, {**cb, "calc": "loadflow"})
    if not ra["ok"]:
        return {"ok": False, "message": f"{name_a} 计算失败：{ra['message']}"}
    if not rb["ok"]:
        return {"ok": False, "message": f"{name_b} 计算失败：{rb['message']}"}

    common = [int(i) for i in na_work.bus.index if i in set(nb_work.bus.index)]
    ba, bb = na_work.res_bus, nb_work.res_bus
    bus = pd.DataFrame({
        "编号": common,
        "名称": [str(na_work.bus.at[i, "name"]) if "name" in na_work.bus.columns else "" for i in common],
        f"电压-{name_a}(p.u.)": [float(ba.at[i, "vm_pu"]) for i in common],
        f"电压-{name_b}(p.u.)": [float(bb.at[i, "vm_pu"]) for i in common],
    })
    bus["Δ电压(p.u.)"] = bus[f"电压-{name_b}(p.u.)"] - bus[f"电压-{name_a}(p.u.)"]
    bus["相角差(°)"] = [float(bb.at[i, "va_degree"] - ba.at[i, "va_degree"]) for i in common]

    def branch_table(key):
        ea = na_work[key]
        eb = nb_work[key]
        ids = [int(i) for i in ea.index if i in set(eb.index)]
        if not ids:
            return pd.DataFrame()
        r_a = na_work["res_" + key]
        r_b = nb_work["res_" + key]
        return pd.DataFrame({
            "编号": ids,
            "名称": [str(ea.at[i, "name"]) if "name" in ea.columns else "" for i in ids],
            f"负载率-{name_a}(%)": [float(r_a.at[i, "loading_percent"]) for i in ids],
            f"负载率-{name_b}(%)": [float(r_b.at[i, "loading_percent"]) for i in ids],
            "Δ负载率(%)": [float(r_b.at[i, "loading_percent"] - r_a.at[i, "loading_percent"]) for i in ids],
        })

    sa, sb = engine.summary(na_work), engine.summary(nb_work)
    keys = ["网损(MW)", "网损率(%)", "最低电压(p.u.)", "最高电压(p.u.)", "最大负载率(%)", "平衡节点出力(MW)"]
    rows = []
    for k in keys:
        va, vb = sa.get(k), sb.get(k)
        delta = None
        try:
            delta = round(float(vb) - float(va), 4)
        except Exception:
            pass
        rows.append({"指标": k, name_a: va, name_b: vb, "差值(B-A)": delta})

    return {"ok": True, "bus": bus, "line": branch_table("line"),
            "trafo": branch_table("trafo"), "summary": pd.DataFrame(rows),
            "message": f"{name_a} {ra['seconds']:.3f}s；{name_b} {rb['seconds']:.3f}s"}
