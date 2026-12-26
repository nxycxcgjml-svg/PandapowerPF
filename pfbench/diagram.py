# -*- coding: utf-8 -*-
"""单线图：自绘布局，母线按电压着色，中文标注。"""
from __future__ import annotations

from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.colors import Normalize
from matplotlib.transforms import offset_copy
import networkx as nx
import numpy as np
import pandas as pd

plt.rcParams["font.sans-serif"] = ["Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False


def _positions(net) -> dict:
    pos = {}
    gd = net.get("bus_geodata")
    try:
        if gd is not None and len(gd) >= len(net.bus) and len(net.bus):
            xs = gd["x"].astype(float)
            ys = gd["y"].astype(float)
            if (xs.max() - xs.min()) > 1e-9 or (ys.max() - ys.min()) > 1e-9:
                pos = {i: (float(xs.loc[i]), float(ys.loc[i])) for i in net.bus.index}
    except Exception:
        pos = {}
    if pos:
        return pos
    G = nx.Graph()
    G.add_nodes_from(list(net.bus.index))
    for _, r in net.line.iterrows():
        G.add_edge(int(r.from_bus), int(r.to_bus))
    for _, r in net.trafo.iterrows():
        G.add_edge(int(r.hv_bus), int(r.lv_bus))
    if G.number_of_edges() == 0:
        return nx.circular_layout(G)
    return nx.kamada_kawai_layout(G)


def render(net, path: str | Path, title: str = "单线图", show_names: bool = True) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pos = _positions(net)
    many = len(net.bus) > 45
    labels = not many and show_names

    fig, ax = plt.subplots(figsize=(13, 8.6), dpi=160)
    ax.set_facecolor("#fbfcfe")

    for _, r in net.line.iterrows():
        a, b = int(r.from_bus), int(r.to_bus)
        if a in pos and b in pos:
            ax.plot([pos[a][0], pos[b][0]], [pos[a][1], pos[b][1]],
                    color="#8892a0", lw=1.8, zorder=1, solid_capstyle="round")
    for _, r in net.trafo.iterrows():
        a, b = int(r.hv_bus), int(r.lv_bus)
        if a in pos and b in pos:
            x1, y1 = pos[a]; x2, y2 = pos[b]
            ax.plot([x1, x2], [y1, y2], color="#5b6472", lw=2.2, zorder=1)
            ax.plot([(x1 + x2) / 2, (x1 + x2) / 2], [(y1 + y2) / 2, (y1 + y2) / 2],
                    marker="s", ms=9, mfc="white", mec="#5b6472", mew=1.6, zorder=3)

    if "vm_pu" in net.res_bus.columns and not net.res_bus["vm_pu"].isna().all():
        v = net.res_bus["vm_pu"].astype(float).reindex(net.bus.index)
        vmin, vmax = 0.95, 1.05
        cmap = plt.get_cmap("RdYlGn")
        colors = [cmap(Normalize(vmin, vmax)(np.clip(x, vmin, vmax))) for x in v.fillna(1.0)]
        label = "母线电压(p.u.)"
    else:
        colors = ["#4a90d9"] * len(net.bus)
        label = "母线"

    xs = [pos[i][0] for i in net.bus.index if i in pos]
    ys = [pos[i][1] for i in net.bus.index if i in pos]
    ax.scatter(xs, ys, s=110, c=colors, edgecolors="#31465e", linewidths=1.2, zorder=4, label=label)

    if labels:
        for i, r in net.bus.iterrows():
            if i not in pos:
                continue
            x, y = pos[i]
            nm = str(r.get("name", "") or i)
            ax.annotate(nm, (x, y), xytext=(0, 9), textcoords="offset points",
                        ha="center", va="bottom", fontsize=7.5, color="#22313f", zorder=6)
            vn = r.get("vn_kv", None)
            if vn is not None and not pd.isna(vn):
                ax.annotate(f"{float(vn):g} kV", (x, y), xytext=(0, -13), textcoords="offset points",
                            ha="center", va="top", fontsize=6.2, color="#6b7785", zorder=6)

    def _trans(dx, dy):
        return offset_copy(ax.transData, fig=fig, x=dx, y=dy, units="points")

    for _, r in net.load.iterrows():
        b = int(r.bus)
        if b in pos:
            x, y = pos[b]
            ax.plot(x, y, marker="v", ms=7, color="#c0392b", zorder=5,
                    transform=_trans(0, -36), clip_on=False)
            if labels:
                ax.annotate(f"{float(r.p_mw):g} MW", (x, y), xytext=(0, -44), textcoords="offset points",
                            ha="center", va="top", fontsize=6.2, color="#c0392b", zorder=6)
    for _, r in net.gen.iterrows():
        b = int(r.bus)
        if b in pos:
            x, y = pos[b]
            ax.plot(x, y, marker="o", ms=9, mfc="white", mec="#1f6f3f", mew=1.6, zorder=5,
                    transform=_trans(0, 30), clip_on=False)
            ax.annotate("G", (x, y), xytext=(0, 30), textcoords="offset points", ha="center", va="center",
                        fontsize=6, color="#1f6f3f", zorder=6)
    for _, r in net.storage.iterrows():
        b = int(r.bus)
        if b in pos:
            x, y = pos[b]
            ax.plot(x, y, marker="s", ms=9, mfc="#8e44ad", mec="#5b2c6f", mew=1.2, zorder=5,
                    transform=_trans(-26, 26), clip_on=False)
            ax.annotate("ESS", (x, y), xytext=(-26, 26), textcoords="offset points",
                        ha="center", va="center", fontsize=4.6, color="white", zorder=6)

    y_mid = (min(ys) + max(ys)) / 2 if ys else 0.0
    for _, r in net.sgen.iterrows():
        b = int(r.bus)
        if b in pos:
            x, y = pos[b]
            up = y < y_mid
            oy = 16 if up else -26
            typ = str(r.get("type", "")).upper()
            nm = str(r.get("name", ""))
            is_pv = (typ == "PV") or ("光伏" in nm) or ("PV" in nm.upper())
            marker = "s" if is_pv else "o"
            face = "#f1c40f" if is_pv else "#2980b9"
            edge = "#8a6d00" if is_pv else "#1a5276"
            txt = "#3d2c00" if is_pv else "white"
            ax.plot(x, y, marker=marker, ms=10, mfc=face, mec=edge, mew=1.2, zorder=5,
                    transform=_trans(22, oy), clip_on=False)
            ax.annotate("PV" if is_pv else "W", (x, y), xytext=(22, oy), textcoords="offset points",
                        ha="center", va="center", fontsize=5.2, color=txt, zorder=6)
            if labels:
                ax.annotate(f"{float(r.p_mw):g} MW", (x, y), xytext=(34, oy), textcoords="offset points",
                            ha="left", va="center", fontsize=6, color=edge, zorder=6)

    for _, r in net.ext_grid.iterrows():
        b = int(r.bus)
        if b in pos:
            x, y = pos[b]
            ax.plot(x, y, marker="s", ms=9, mfc="#34495e", mec="#34495e", zorder=5,
                    transform=_trans(-17, 0), clip_on=False)

    if len(net.bus) and "vm_pu" in net.res_bus.columns and not net.res_bus["vm_pu"].isna().all():
        sm = plt.cm.ScalarMappable(norm=Normalize(0.95, 1.05), cmap="RdYlGn")
        cb = fig.colorbar(sm, ax=ax, orientation="horizontal", fraction=0.035, pad=0.02, shrink=0.5)
        cb.set_label("母线电压 (p.u.)", fontsize=9)
        cb.ax.tick_params(labelsize=8)

    ax.set_title(title, fontsize=15, pad=10, color="#1f2d3d")
    ax.set_aspect("equal", adjustable="datalim")
    ax.axis("off")
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path
