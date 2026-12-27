# -*- coding: utf-8 -*-
"""导入导出：CSV 工程包、pandapower JSON、CGMES/CIM 导入。"""
from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pandas as pd
import pandapower as pp

from .core import build_net, tables_from_net, validate_tables

TABLES = ["bus", "line", "trafo", "load", "gen", "sgen", "ext_grid", "shunt", "switch", "storage", "charging"]


def export_csv_zip(project, path: str | Path) -> Path:
    """把工程导出为 CSV 压缩包（每个元件表一个 CSV + meta.json）。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tables = project.tables()
    meta = {"name": project.name, "description": project.description,
            "cases": project.cases, "active_case": project.active_case,
            "format": "pfbench-csv-v1"}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for key in TABLES:
            df = tables.get(key, pd.DataFrame())
            z.writestr(f"{key}.csv", df.to_csv(index=True).encode("utf-8-sig"))
        z.writestr("meta.json", json.dumps(meta, ensure_ascii=False, indent=2))
    return path


def import_csv_zip(path: str | Path):
    """从 CSV 压缩包重建工程，返回 (net, meta)。"""
    path = Path(path)
    tables = {}
    meta = {}
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        for key in TABLES:
            fn = f"{key}.csv"
            if fn in names:
                raw = z.read(fn).decode("utf-8-sig")
                tables[key] = pd.read_csv(pd.io.common.StringIO(raw), index_col=0)
            else:
                tables[key] = pd.DataFrame()
        if "meta.json" in names:
            meta = json.loads(z.read("meta.json").decode("utf-8"))
    for key in TABLES:
        if key not in tables:
            tables[key] = pd.DataFrame()
    errs = validate_tables(tables)
    if errs:
        raise ValueError("；".join(errs))
    net = build_net(tables, meta.get("name", "导入工程"))
    return net, meta


def export_json(net, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(pp.to_json(net), encoding="utf-8")
    return path


def import_json(path: str | Path):
    return pp.from_json(str(path))


def import_cim(files: list[str]):
    """导入 CGMES/CIM XML（pandapower 3.5 的 CIM 转换器，需要 lxml）。"""
    from pandapower.converter.cim import from_cim as cim_import
    net = cim_import.from_cim(file_list=files)
    return net


def cim_export_supported() -> tuple[bool, str]:
    return False, "当前 pandapower 3.5.6 只提供 CGMES 导入（from_cim），未提供导出（to_cim）。可改用 CSV/JSON 交换。"
