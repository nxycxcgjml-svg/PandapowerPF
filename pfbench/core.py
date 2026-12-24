# -*- coding: utf-8 -*-
"""工程 / 电网 / 算例 数据层：pandapower 网络的建表、校验、存取。"""
from __future__ import annotations

import copy
import json
import logging
import math
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

_LOGGER = logging.getLogger("pfbench.core")


class ProjectLoadError(RuntimeError):
    """工程文件无法读取或格式损坏。"""


class ProjectSaveError(RuntimeError):
    """工程文件无法写入。"""
import pandapower as pp

from .labels import SCHEMAS, ELEMENT_LABELS

WORKSPACE = Path(__file__).resolve().parents[1] / "workspace"
WORKSPACE.mkdir(parents=True, exist_ok=True)

DEFAULT_CASE: dict[str, Any] = {
    "name": "默认算例",
    "calc": "loadflow",
    "algorithm": "nr",
    "calculate_voltage_angles": True,
    "tolerance_mva": 1e-8,
    "max_iteration": 30,
    "init": "auto",
    "trafo_model": "t",
    "sc_fault": "3ph",
    "sc_case": "max",
    "sc_ip": False,
    "sc_ith": False,
    "min_vm_pu": 0.95,
    "max_vm_pu": 1.05,
    "max_loading_percent": 100.0,
}


def _f(v, default=0.0):
    try:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return default
        return float(v)
    except Exception:
        return default


def _b(v, default=True):
    try:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return default
        return bool(v)
    except Exception:
        return default


def _s(v, default=""):
    try:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return default
        return str(v)
    except Exception:
        return default


def _col(df: pd.DataFrame, name: str, default):
    if name in df.columns:
        return df[name]
    return pd.Series([default] * len(df), index=df.index)


def _zone_str(v) -> str:
    """分区显示：把 1.0 这类数值整理为 1，空值显示为空。"""
    try:
        if v is None or (isinstance(v, float) and math.isnan(v)):
            return ""
        f = float(v)
        return str(int(f)) if f == int(f) else str(f)
    except Exception:
        return str(v or "")


def empty_tables() -> dict[str, pd.DataFrame]:
    out = {}
    for key, schema in SCHEMAS.items():
        rows = []
        out[key] = pd.DataFrame(rows, columns=[c[0] for c in schema])
    return out


def tables_from_net(net) -> dict[str, pd.DataFrame]:
    """把 pandapower 网络导出为可编辑的中文表格。"""
    t: dict[str, pd.DataFrame] = {}
    b = net.bus
    t["bus"] = pd.DataFrame({
        "name": _col(b, "name", "").fillna("").astype(str),
        "vn_kv": _col(b, "vn_kv", 110.0).astype(float),
        "type": _col(b, "type", "b").fillna("b").astype(str),
        "zone": _col(b, "zone", "").map(_zone_str),
        "in_service": _col(b, "in_service", True).astype(bool),
        "min_vm_pu": _col(b, "min_vm_pu", 0.95).astype(float),
        "max_vm_pu": _col(b, "max_vm_pu", 1.05).astype(float),
    }, index=b.index)

    ln = net.line
    if len(ln):
        t["line"] = pd.DataFrame({
            "name": _col(ln, "name", "").fillna("").astype(str),
            "from_bus": _col(ln, "from_bus", 0).astype(int),
            "to_bus": _col(ln, "to_bus", 0).astype(int),
            "length_km": _col(ln, "length_km", 1.0).astype(float),
            "r_ohm_per_km": _col(ln, "r_ohm_per_km", 0.1).astype(float),
            "x_ohm_per_km": _col(ln, "x_ohm_per_km", 0.4).astype(float),
            "c_nf_per_km": _col(ln, "c_nf_per_km", 0.0).astype(float),
            "max_i_ka": _col(ln, "max_i_ka", 1.0).astype(float),
            "parallel": _col(ln, "parallel", 1).fillna(1).astype(int),
            "in_service": _col(ln, "in_service", True).astype(bool),
        }, index=ln.index)
    else:
        t["line"] = pd.DataFrame(columns=[c[0] for c in SCHEMAS["line"]])

    tr = net.trafo
    t["trafo"] = pd.DataFrame({
        "name": _col(tr, "name", "").fillna("").astype(str),
        "hv_bus": _col(tr, "hv_bus", 0).astype(int) if len(tr) else pd.Series(dtype=int),
        "lv_bus": _col(tr, "lv_bus", 0).astype(int) if len(tr) else pd.Series(dtype=int),
        "std_type": _col(tr, "std_type", "").fillna("").astype(str),
        "in_service": _col(tr, "in_service", True).astype(bool) if len(tr) else pd.Series(dtype=bool),
    }, index=tr.index)

    eg = net.ext_grid
    if len(eg):
        t["ext_grid"] = pd.DataFrame({
            "name": _col(eg, "name", "").fillna("").astype(str),
            "bus": _col(eg, "bus", 0).astype(int),
            "vm_pu": _col(eg, "vm_pu", 1.0).astype(float),
            "va_degree": _col(eg, "va_degree", 0.0).astype(float),
            "s_sc_max_mva": _col(eg, "s_sc_max_mva", 1000.0).fillna(1000.0).astype(float),
            "s_sc_min_mva": _col(eg, "s_sc_min_mva", 800.0).fillna(800.0).astype(float),
            "rx_max": _col(eg, "rx_max", 0.1).fillna(0.1).astype(float),
            "rx_min": _col(eg, "rx_min", 0.1).fillna(0.1).astype(float),
            "in_service": _col(eg, "in_service", True).astype(bool),
        }, index=eg.index)
    else:
        t["ext_grid"] = pd.DataFrame(columns=[c[0] for c in SCHEMAS["ext_grid"]])

    sg = net.sgen
    if len(sg):
        t["sgen"] = pd.DataFrame({
            "name": _col(sg, "name", "").fillna("").astype(str),
            "bus": _col(sg, "bus", 0).astype(int),
            "type": _col(sg, "type", "PV").fillna("PV").astype(str),
            "p_mw": _col(sg, "p_mw", 0.0).astype(float),
            "q_mvar": _col(sg, "q_mvar", 0.0).astype(float),
            "sn_mva": _col(sg, "sn_mva", float("nan")).astype(float),
            "k": _col(sg, "k", 1.2).fillna(1.2).astype(float),
            "min_q_mvar": _col(sg, "min_q_mvar", float("nan")).astype(float),
            "max_q_mvar": _col(sg, "max_q_mvar", float("nan")).astype(float),
            "q_mode": _col(sg, "q_mode", "定无功").fillna("定无功").astype(str),
            "cos_phi": _col(sg, "cos_phi", 0.95).fillna(0.95).astype(float),
            "u_ref_pu": _col(sg, "u_ref_pu", 1.0).fillna(1.0).astype(float),
            "q_droop": _col(sg, "q_droop", 20.0).fillna(20.0).astype(float),
            "q_deadband": _col(sg, "q_deadband", 0.01).fillna(0.01).astype(float),
            "q_ramp": _col(sg, "q_ramp", 0.0).fillna(0.0).astype(float),
            "in_service": _col(sg, "in_service", True).astype(bool),
        }, index=sg.index)
    else:
        t["sgen"] = pd.DataFrame(columns=[c[0] for c in SCHEMAS["sgen"]])

    st = net.get("storage")
    if st is not None and len(st):
        t["storage"] = pd.DataFrame({
            "name": _col(st, "name", "").fillna("").astype(str),
            "bus": _col(st, "bus", 0).astype(int),
            "p_mw": _col(st, "p_mw", 0.0).astype(float),
            "q_mvar": _col(st, "q_mvar", 0.0).astype(float),
            "sn_mva": _col(st, "sn_mva", float("nan")).astype(float),
            "max_e_mwh": _col(st, "max_e_mwh", 0.0).astype(float),
            "soc_percent": _col(st, "soc_percent", float("nan")).astype(float),
            "eta_ch": _col(st, "eta_ch", 0.95).fillna(0.95).astype(float),
            "eta_dis": _col(st, "eta_dis", 0.95).fillna(0.95).astype(float),
            "in_service": _col(st, "in_service", True).astype(bool),
        }, index=st.index)
    else:
        t["storage"] = pd.DataFrame(columns=[c[0] for c in SCHEMAS["storage"]])

    for key, net_key, cols in [
        ("load", "load", ["name", "bus", "p_mw", "q_mvar", "scaling", "in_service"]),
        ("gen", "gen", ["name", "bus", "p_mw", "vm_pu", "sn_mva", "in_service"]),


        ("shunt", "shunt", ["name", "bus", "q_mvar", "p_mw", "in_service"]),
        ("switch", "switch", ["name", "bus", "element", "et", "closed"]),
    ]:
        df = net[net_key]
        if len(df) == 0:
            t[key] = pd.DataFrame(columns=[c[0] for c in SCHEMAS[key]])
            continue
        data = {}
        for c in cols:
            if c == "name":
                data[c] = _col(df, "name", "").fillna("").astype(str)
            elif c in ("bus", "element"):
                data[c] = _col(df, c, 0).astype(int)
            elif c == "et":
                data[c] = _col(df, c, "b").fillna("b").astype(str)
            elif c in ("in_service", "closed"):
                data[c] = _col(df, c, True).astype(bool)
            elif c == "scaling":
                data[c] = _col(df, c, 1.0).fillna(1.0).astype(float)
            elif c == "sn_mva":
                data[c] = _col(df, c, float("nan")).astype(float)
            else:
                data[c] = _col(df, c, 0.0).astype(float)
        t[key] = pd.DataFrame(data, index=df.index)
    return t


def validate_tables(tables: dict[str, pd.DataFrame]) -> list[str]:
    errs: list[str] = []
    bus = tables["bus"]
    if len(bus) == 0:
        errs.append("电网中没有任何母线，请先添加母线。")
        return errs
    try:
        ids = [int(i) for i in bus.index]
    except Exception:
        errs.append("母线编号必须为整数。")
        return errs
    if len(set(ids)) != len(ids):
        errs.append("母线编号存在重复。")
    bus_ids = set(ids)

    def check_ref(df, col, label):
        for idx, v in df[col].items():
            try:
                iv = int(v)
            except Exception:
                errs.append(f"{label} 第 {idx} 行的母线编号无效：{v}")
                continue
            if iv not in bus_ids:
                errs.append(f"{label} 第 {idx} 行引用了不存在的母线 {iv}")

    if len(tables["line"]):
        check_ref(tables["line"], "from_bus", "线路")
        check_ref(tables["line"], "to_bus", "线路")
        bad = tables["line"][tables["line"]["from_bus"] == tables["line"]["to_bus"]]
        if len(bad):
            errs.append(f"有 {len(bad)} 条线路首末端为同一母线。")
    if len(tables["trafo"]):
        check_ref(tables["trafo"], "hv_bus", "变压器")
        check_ref(tables["trafo"], "lv_bus", "变压器")
    for key in ("load", "gen", "sgen", "ext_grid", "shunt", "switch", "storage"):
        if len(tables[key]):
            check_ref(tables[key], "bus", ELEMENT_LABELS[key])
    if len(tables["ext_grid"]) == 0:
        errs.append("缺少外部电网（平衡节点），潮流计算无法进行。")
    return errs


def build_net(tables: dict[str, pd.DataFrame], name: str = "电网") -> "pp.pandapowerNet":
    """由可编辑表格重建 pandapower 网络（保留表格索引作为元件编号）。"""
    net = pp.create_empty_network(name=name, f_hz=50.0)
    for idx, row in tables["bus"].iterrows():
        i = int(idx)
        pp.create_bus(
            net, vn_kv=_f(row["vn_kv"], 110.0), name=_s(row["name"]), index=i,
            type=_s(row["type"], "b"), zone=_s(row["zone"]), in_service=_b(row["in_service"]),
        )
        net.bus.at[i, "min_vm_pu"] = _f(row["min_vm_pu"], 0.95)
        net.bus.at[i, "max_vm_pu"] = _f(row["max_vm_pu"], 1.05)

    for idx, row in tables["line"].iterrows():
        i, fb, tb = int(idx), int(_f(row["from_bus"], 0)), int(_f(row["to_bus"], 0))
        pp.create_line_from_parameters(
            net, from_bus=fb, to_bus=tb, length_km=_f(row["length_km"], 1.0),
            r_ohm_per_km=_f(row["r_ohm_per_km"], 0.1), x_ohm_per_km=_f(row["x_ohm_per_km"], 0.4),
            c_nf_per_km=_f(row["c_nf_per_km"], 0.0), max_i_ka=_f(row["max_i_ka"], 1.0),
            name=_s(row["name"]), index=i, parallel=max(1, int(_f(row["parallel"], 1))),
            in_service=_b(row["in_service"]),
        )

    for idx, row in tables["trafo"].iterrows():
        i, hv, lv = int(idx), int(_f(row["hv_bus"], 0)), int(_f(row["lv_bus"], 0))
        std = _s(row["std_type"], "")
        try:
            pp.create_transformer(net, hv_bus=hv, lv_bus=lv, std_type=std, name=_s(row["name"]),
                                  index=i, in_service=_b(row["in_service"]))
            net.trafo.at[i, "tap_pos"] = int(_f(row.get("tap_pos"), 0))
        except Exception:
            pp.create_transformer_from_parameters(
                net, hv_bus=hv, lv_bus=lv, sn_mva=25.0, vn_hv_kv=_f(net.bus.at[hv, "vn_kv"], 110.0),
                vn_lv_kv=_f(net.bus.at[lv, "vn_kv"], 20.0), vk_percent=12.0, vkr_percent=0.5,
                pfe_kw=20.0, i0_percent=0.1, name=_s(row["name"]), index=i,
                in_service=_b(row["in_service"]),
            )

    for idx, row in tables["load"].iterrows():
        pp.create_load(net, bus=int(_f(row["bus"], 0)), p_mw=_f(row["p_mw"]), q_mvar=_f(row["q_mvar"]),
                       scaling=_f(row["scaling"], 1.0), name=_s(row["name"]), index=int(idx),
                       in_service=_b(row["in_service"]))
    for idx, row in tables["gen"].iterrows():
        pp.create_gen(net, bus=int(_f(row["bus"], 0)), p_mw=_f(row["p_mw"]), vm_pu=_f(row["vm_pu"], 1.0),
                      sn_mva=_f(row["sn_mva"], float("nan")), name=_s(row["name"]), index=int(idx),
                      in_service=_b(row["in_service"]))
    for idx, row in tables["sgen"].iterrows():
        i = int(idx)
        typ = _s(row.get("type"), "PV") or "PV"
        pp.create_sgen(net, bus=int(_f(row["bus"], 0)), p_mw=_f(row["p_mw"]), q_mvar=_f(row["q_mvar"]),
                       name=_s(row["name"]), index=i, in_service=_b(row["in_service"]), type=typ)
        net.sgen.at[i, "sn_mva"] = _f(row.get("sn_mva"), float("nan"))
        net.sgen.at[i, "k"] = _f(row.get("k"), 1.2)
        net.sgen.at[i, "min_q_mvar"] = _f(row.get("min_q_mvar"), float("nan"))
        net.sgen.at[i, "max_q_mvar"] = _f(row.get("max_q_mvar"), float("nan"))
        net.sgen.at[i, "q_mode"] = _s(row.get("q_mode"), "定无功")
        net.sgen.at[i, "cos_phi"] = _f(row.get("cos_phi"), 0.95)
        net.sgen.at[i, "u_ref_pu"] = _f(row.get("u_ref_pu"), 1.0)
        net.sgen.at[i, "q_droop"] = _f(row.get("q_droop"), 20.0)
        net.sgen.at[i, "q_deadband"] = _f(row.get("q_deadband"), 0.01)
        net.sgen.at[i, "q_ramp"] = _f(row.get("q_ramp"), 0.0)
    for idx, row in tables["ext_grid"].iterrows():
        pp.create_ext_grid(net, bus=int(_f(row["bus"], 0)), vm_pu=_f(row["vm_pu"], 1.0),
                           va_degree=_f(row["va_degree"], 0.0), name=_s(row["name"]), index=int(idx),
                           in_service=_b(row["in_service"]),
                           s_sc_max_mva=_f(row.get("s_sc_max_mva"), 1000.0),
                           s_sc_min_mva=_f(row.get("s_sc_min_mva"), 800.0),
                           rx_max=_f(row.get("rx_max"), 0.1), rx_min=_f(row.get("rx_min"), 0.1))
    for idx, row in tables["shunt"].iterrows():
        pp.create_shunt(net, bus=int(_f(row["bus"], 0)), q_mvar=_f(row["q_mvar"]), p_mw=_f(row["p_mw"]),
                        name=_s(row["name"]), index=int(idx), in_service=_b(row["in_service"]))
        net.shunt.at[idx, "step"] = int(_f(row.get("step"), 0))
        net.shunt.at[idx, "max_step"] = int(_f(row.get("max_step"), 1))
    st = tables.get("storage")
    if st is not None:
        for idx, row in st.iterrows():
            pp.create_storage(net, bus=int(_f(row["bus"], 0)), p_mw=_f(row["p_mw"]),
                              max_e_mwh=_f(row["max_e_mwh"], 0.0), q_mvar=_f(row["q_mvar"]),
                              sn_mva=_f(row.get("sn_mva"), float("nan")),
                              soc_percent=_f(row.get("soc_percent"), float("nan")),
                              name=_s(row.get("name")), index=int(idx),
                              in_service=_b(row.get("in_service")))
            net.storage.at[int(idx), "eta_ch"] = _f(row.get("eta_ch"), 0.95)
            net.storage.at[int(idx), "eta_dis"] = _f(row.get("eta_dis"), 0.95)
    for idx, row in tables["switch"].iterrows():
        et = _s(row["et"], "b")
        if et not in ("b", "l", "t"):
            et = "b"
        pp.create_switch(net, bus=int(_f(row["bus"], 0)), element=int(_f(row["element"], 0)), et=et,
                         closed=_b(row["closed"]), name=_s(row["name"]), index=int(idx))
    return net


SC_DEFAULTS = {"s_sc_max_mva": 1000.0, "s_sc_min_mva": 800.0, "rx_max": 0.1, "rx_min": 0.1}


def ensure_sc_params(net):
    """为外部电网补齐短路计算所需参数（缺失或 NaN 时使用默认值）。"""
    eg = net.ext_grid
    for col, default in SC_DEFAULTS.items():
        if col not in eg.columns:
            eg[col] = float("nan")
        eg[col] = eg[col].fillna(default).astype(float)
    # 短路计算所需发电机参数：额定电压、次暂态电抗/电阻、功率因数
    gen = net["gen"]
    if len(gen):
        if "vn_kv" not in gen.columns:
            gen["vn_kv"] = float("nan")
        gen["vn_kv"] = gen["vn_kv"].fillna(gen["bus"].map(net.bus["vn_kv"])).astype(float)
        if "sn_mva" not in gen.columns:
            gen["sn_mva"] = float("nan")
        gen["sn_mva"] = gen["sn_mva"].fillna(
            (gen["p_mw"].abs() / 0.8).clip(lower=1.0)
        ).astype(float)
        for col, default in [("rdss_ohm", 0.0), ("xdss_pu", 0.2), ("pg_percent", 0.0), ("cos_phi", 0.8)]:
            if col not in gen.columns:
                gen[col] = default
            gen[col] = gen[col].fillna(default).astype(float)
    sgen = net["sgen"]
    if len(sgen):
        if "vn_kv" not in sgen.columns:
            sgen["vn_kv"] = float("nan")
        sgen["vn_kv"] = sgen["vn_kv"].fillna(sgen["bus"].map(net.bus["vn_kv"])).astype(float)
        # 短路计算需要逆变型电源的容量与短路电流倍数
        if "sn_mva" not in sgen.columns:
            sgen["sn_mva"] = float("nan")
        sgen["sn_mva"] = sgen["sn_mva"].fillna(
            (sgen["p_mw"].abs() / 0.9).clip(lower=0.1)
        ).astype(float)
        if "k" not in sgen.columns:
            sgen["k"] = 1.2
        sgen["k"] = sgen["k"].fillna(1.2).astype(float)
        if "rx" not in sgen.columns:
            sgen["rx"] = 0.1
        sgen["rx"] = sgen["rx"].fillna(0.1).astype(float)
    return net


@dataclass
class Project:
    """一个工程：一张电网 + 若干算例。"""
    name: str
    net: Any
    cases: list[dict] = field(default_factory=list)
    active_case: int = 0
    path: Path | None = None
    created: str = field(default_factory=lambda: time.strftime("%Y-%m-%d %H:%M:%S"))
    description: str = ""

    def __post_init__(self):
        if not self.cases:
            self.cases = [dict(DEFAULT_CASE)]

    @property
    def case(self) -> dict:
        return self.cases[self.active_case]

    def tables(self) -> dict[str, pd.DataFrame]:
        return tables_from_net(self.net)

    def save(self, path: Path | None = None) -> Path:
        path = Path(path) if path else self.path
        if path is None:
            raise ProjectSaveError("未指定工程保存路径")
        try:
            path = path.with_suffix("") if path.suffix == ".json" else path
            path.mkdir(parents=True, exist_ok=True)
            net_clean = copy.deepcopy(self.net)
            for key in [k for k in list(net_clean.keys()) if k.startswith("res_")]:
                del net_clean[key]
            net_json = pp.to_json(net_clean)
            (path / "net.json").write_text(net_json, encoding="utf-8")
            meta = {
                "name": self.name, "created": self.created, "description": self.description,
                "cases": self.cases, "active_case": self.active_case,
            }
            (path / "project.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
            self.path = path
            return path
        except Exception as exc:  # noqa: BLE001
            _LOGGER.exception("保存工程失败：%s", path,
                              extra={"event": "project_save_failed", "path": str(path)})
            raise ProjectSaveError(f"保存工程失败（{path.name}）：{exc}") from exc

    @classmethod
    def load(cls, path: Path) -> "Project":
        path = Path(path)
        try:
            meta = json.loads((path / "project.json").read_text(encoding="utf-8"))
            net = pp.from_json(str(path / "net.json"))
            ensure_sc_params(net)
            return cls(name=meta.get("name", path.name), net=net, cases=meta.get("cases") or [dict(DEFAULT_CASE)],
                       active_case=int(meta.get("active_case", 0)), path=path,
                       created=meta.get("created", ""), description=meta.get("description", ""))
        except Exception as exc:  # noqa: BLE001
            _LOGGER.exception("打开工程失败：%s", path,
                              extra={"event": "project_load_failed", "path": str(path)})
            raise ProjectLoadError(f"打开工程失败（{path.name}）：{exc}") from exc

    @classmethod
    def create(cls, name: str, net=None, path: Path | None = None) -> "Project":
        net = net if net is not None else pp.create_empty_network(name=name, f_hz=50.0)
        ensure_sc_params(net)
        return cls(name=name, net=net, path=path)


def list_projects() -> list[Path]:
    return sorted([p for p in WORKSPACE.iterdir() if p.is_dir() and (p / "project.json").exists()],
                  key=lambda p: p.name)


def safe_name(name: str) -> str:
    bad = '<>:"/\\|?*'
    out = "".join(ch for ch in name if ch not in bad).strip()
    return out or "未命名工程"