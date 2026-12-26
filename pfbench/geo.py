# -*- coding: utf-8 -*-
"""地理接线图：经纬度坐标绘制与 GeoJSON 导出。"""
from __future__ import annotations

import json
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


def has_geodata(net) -> bool:
    gd = net.get("bus_geodata")
    try:
        return gd is not None and len(gd) >= len(net.bus) and len(net.bus) > 0 and not gd[["x", "y"]].isna().all().all()
    except Exception:
        return False


def ensure_geodata(net) -> bool:
    """没有坐标时用 Kamada-Kawai 布局生成示意坐标，返回是否为示意坐标。"""
    if has_geodata(net):
        return False
    G = nx.Graph()
    G.add_nodes_from(list(net.bus.index))
    for _, r in net.line.iterrows():
        G.add_edge(int(r.from_bus), int(r.to_bus))
    for _, r in net.trafo.iterrows():
        G.add_edge(int(r.hv_bus), int(r.lv_bus))
    pos = nx.kamada_kawai_layout(G) if G.number_of_edges() else nx.circular_layout(G)
    net.bus_geodata = pd.DataFrame({i: {"x": float(pos[i][0]), "y": float(pos[i][1])}
                                    for i in net.bus.index}).T
    net.bus_geodata.index = net.bus.index
    return True


def set_geodata_from_frame(net, df: pd.DataFrame) -> tuple[int, int]:
    """df 列：母线编号、纬度、经度（或 lon/lat）。返回 (成功数, 跳过数)。"""
    cols = {c.lower(): c for c in df.columns}
    id_col = next((cols[c] for c in ("母线编号", "bus", "编号") if c in cols), None)
    lat_col = next((cols[c] for c in ("纬度", "lat", "latitude") if c in cols), None)
    lon_col = next((cols[c] for c in ("经度", "lon", "lng", "longitude") if c in cols), None)
    if not (id_col and lat_col and lon_col):
        raise ValueError("CSV 需包含列：母线编号、纬度、经度")
    ok = skip = 0
    gd = net.get("bus_geodata")
    if gd is None or len(gd) == 0:
        net.bus_geodata = pd.DataFrame(columns=["x", "y"])
    for _, r in df.iterrows():
        try:
            b = int(r[id_col])
        except Exception:
            skip += 1
            continue
        if b not in net.bus.index:
            skip += 1
            continue
        try:
            lat = float(r[lat_col]); lon = float(r[lon_col])
        except Exception:
            skip += 1
            continue
        net.bus_geodata.loc[b, "x"] = lon
        net.bus_geodata.loc[b, "y"] = lat
        ok += 1
    return ok, skip


def render(net, path: str | Path, title: str = "地理接线图", show_names: bool = True) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    synthetic = ensure_geodata(net)
    gd = net.bus_geodata
    pos = {i: (float(gd.at[i, "x"]), float(gd.at[i, "y"])) for i in net.bus.index}
    many = len(net.bus) > 40

    fig, ax = plt.subplots(figsize=(13, 8.6), dpi=160)
    for _, r in net.line.iterrows():
        a, b = int(r.from_bus), int(r.to_bus)
        ax.plot([pos[a][0], pos[b][0]], [pos[a][1], pos[b][1]], color="#7b8794", lw=1.8, zorder=1)
    for _, r in net.trafo.iterrows():
        a, b = int(r.hv_bus), int(r.lv_bus)
        ax.plot([pos[a][0], pos[b][0]], [pos[a][1], pos[b][1]], color="#4a5563", lw=2.4, zorder=1)

    if "vm_pu" in net.res_bus.columns and not net.res_bus["vm_pu"].isna().all():
        v = net.res_bus["vm_pu"].astype(float).reindex(net.bus.index)
        cmap = plt.get_cmap("RdYlGn")
        colors = [cmap(Normalize(0.95, 1.05)(np.clip(x, 0.95, 1.05))) for x in v.fillna(1.0)]
        sm = plt.cm.ScalarMappable(norm=Normalize(0.95, 1.05), cmap="RdYlGn")
        cb = fig.colorbar(sm, ax=ax, orientation="horizontal", fraction=0.035, pad=0.03, shrink=0.5)
        cb.set_label("母线电压 (p.u.)", fontsize=9)
    else:
        colors = ["#4a90d9"] * len(net.bus)

    xs = [pos[i][0] for i in net.bus.index]
    ys = [pos[i][1] for i in net.bus.index]
    ax.scatter(xs, ys, s=95, c=colors, edgecolors="#2c3e50", linewidths=1.1, zorder=4)

    if show_names and not many:
        for i, r in net.bus.iterrows():
            x, y = pos[i]
            ax.annotate(str(r.get("name", "") or i), (x, y), xytext=(0, 8),
                        textcoords="offset points", ha="center", fontsize=7.5, color="#1f2d3d", zorder=6)

    if len(net.sgen):
        trans = offset_copy(ax.transData, fig=fig, x=0, y=-16, units="points")
        for _, r in net.sgen.iterrows():
            b = int(r.bus)
            if b not in pos:
                continue
            x, y = pos[b]
            typ = str(r.get("type", "")).upper()
            nm = str(r.get("name", ""))
            is_pv = (typ == "PV") or ("光伏" in nm) or ("PV" in nm.upper())
            ax.plot(x, y, marker=("s" if is_pv else "o"), ms=8,
                    mfc=("#f1c40f" if is_pv else "#2980b9"),
                    mec=("#8a6d00" if is_pv else "#1a5276"), mew=1.0, zorder=6,
                    transform=trans, clip_on=False)
            ax.annotate("PV" if is_pv else "W", (x, y), xytext=(0, -16), textcoords="offset points",
                        ha="center", va="center", fontsize=4.8,
                        color=("#3d2c00" if is_pv else "white"), zorder=7)

    ax.set_title(title + ("（示意坐标）" if synthetic else ""), fontsize=15, pad=10)
    ax.grid(True, ls=":", lw=0.6, color="#cfd8e3")
    ax.set_xlabel("经度" if not synthetic else "X")
    ax.set_ylabel("纬度" if not synthetic else "Y")
    ax.set_aspect("equal", adjustable="datalim")
    fig.tight_layout()
    fig.savefig(path, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    return path


def export_geojson(net, path: str | Path) -> Path:
    path = Path(path)
    ensure_geodata(net)
    gd = net.bus_geodata
    feats = []
    for i, r in net.bus.iterrows():
        feats.append({"type": "Feature", "geometry": {"type": "Point",
                      "coordinates": [float(gd.at[i, "x"]), float(gd.at[i, "y"])]},
                      "properties": {"id": int(i), "name": str(r.get("name", "")),
                                     "vn_kv": float(r.get("vn_kv", 0))}})
    for i, r in net.line.iterrows():
        a, b = int(r.from_bus), int(r.to_bus)
        feats.append({"type": "Feature", "geometry": {"type": "LineString",
                      "coordinates": [[float(gd.at[a, "x"]), float(gd.at[a, "y"])],
                                      [float(gd.at[b, "x"]), float(gd.at[b, "y"])]]},
                      "properties": {"id": int(i), "name": str(r.get("name", "")),
                                     "from": a, "to": b, "length_km": float(r.get("length_km", 0))}})
    data = {"type": "FeatureCollection", "features": feats}
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path
