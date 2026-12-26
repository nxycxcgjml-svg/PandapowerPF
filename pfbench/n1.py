# -*- coding: utf-8 -*-
"""N-1 静态安全扫描：逐个停运支路/发电机并校核。"""
from __future__ import annotations

import copy
import time

import pandas as pd

from . import engine


def n1_scan(net, case: dict, include_gens: bool = False, include_sgen: bool = False,
            max_cases: int = 300, progress=None) -> dict:
    base = copy.deepcopy(net)
    items = []
    for i, row in base.line.iterrows():
        items.append(("线路", "line", int(i), str(row.get("name", ""))))
    for i, row in base.trafo.iterrows():
        items.append(("变压器", "trafo", int(i), str(row.get("name", ""))))
    if include_gens:
        for i, row in base.gen.iterrows():
            items.append(("发电机", "gen", int(i), str(row.get("name", ""))))
    if include_sgen:
        for i, row in base.sgen.iterrows():
            items.append(("新能源", "sgen", int(i), str(row.get("name", ""))))
    items = items[:max_cases]
    total = len(items)
    rows = []
    t0 = time.perf_counter()
    for k, (label, kind, idx, name) in enumerate(items):
        work = copy.deepcopy(base)
        try:
            work[kind].at[idx, "in_service"] = False
        except Exception:
            continue
        res = engine.run_calculation(work, {**case, "calc": "loadflow"})
        if res["ok"]:
            rb = work.res_bus
            vmin = float(rb["vm_pu"].min())
            vbus = int(rb["vm_pu"].idxmin())
            vmin_lim = float(case.get("min_vm_pu", 0.95))
            vmax_lim = float(case.get("max_vm_pu", 1.05))
            n_bad = int(((rb["vm_pu"] < vmin_lim) | (rb["vm_pu"] > vmax_lim)).sum())
            ld = 0.0
            if len(work.res_line):
                ld = max(ld, float(work.res_line["loading_percent"].max()))
            if len(work.res_trafo):
                ld = max(ld, float(work.res_trafo["loading_percent"].max()))
            limb = float(case.get("max_loading_percent", 100.0))
            n_over = 0
            if len(work.res_line):
                n_over += int((work.res_line["loading_percent"] > limb).sum())
            if len(work.res_trafo):
                n_over += int((work.res_trafo["loading_percent"] > limb).sum())
            lost = float(base.sgen.at[idx, "p_mw"]) if kind == "sgen" else 0.0
            rows.append({"类型": label, "编号": idx, "元件": name, "收敛": "是",
                         "损失出力(MW)": round(lost, 3),
                         "最低电压(p.u.)": round(vmin, 4), "最低电压母线": vbus,
                         "越限母线数": n_bad, "最大负载率(%)": round(ld, 2),
                         "过载支路数": n_over, "备注": ""})
        else:
            lost = float(base.sgen.at[idx, "p_mw"]) if kind == "sgen" else 0.0
            rows.append({"类型": label, "编号": idx, "元件": name, "收敛": "否",
                         "损失出力(MW)": round(lost, 3),
                         "最低电压(p.u.)": None, "最低电压母线": "",
                         "越限母线数": None, "最大负载率(%)": None,
                         "过载支路数": None, "备注": res["message"][:80]})
        if progress and (k % max(1, total // 100) == 0 or k == total - 1):
            progress(k + 1, total)

    df = pd.DataFrame(rows)
    if len(df):
        df["严重度"] = df.apply(_severity, axis=1)
        df = df.sort_values(["严重度", "最低电压(p.u.)"], ascending=[False, True]).reset_index(drop=True)
    ok = int((df["收敛"] == "是").sum()) if len(df) else 0
    stats = {
        "扫描故障数": len(df), "收敛": ok, "不收敛/孤岛": int(len(df) - ok),
        "严重故障数": int((df["严重度"] >= 2).sum()) if len(df) else 0,
        "耗时(s)": round(time.perf_counter() - t0, 2),
    }
    return {"table": df, "stats": stats}


def _severity(row) -> int:
    if row["收敛"] != "是":
        return 3
    score = 0
    if (row["越限母线数"] or 0) > 0:
        score += 2
    if (row["过载支路数"] or 0) > 0:
        score += 1
    if (row.get("损失出力(MW)") or 0) > 0:
        score += 0.5
    return score
