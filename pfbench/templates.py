# -*- coding: utf-8 -*-
"""标准算例模板（来自 pandapower.networks 的公开测试系统）。"""
from __future__ import annotations

import pandapower as pp
import pandapower.networks as pn


def _rename(net, brand: str):
    """把元件名称改为中文并统一编号，便于在平台里阅读。"""
    if "name" not in net.bus.columns:
        net.bus["name"] = ""
    for i in net.bus.index:
        net.bus.at[i, "name"] = f"母线 {i + 1}"
    for key, prefix in [("line", "线路"), ("trafo", "变压器"), ("load", "负荷"),
                        ("gen", "发电机"), ("sgen", "新能源"), ("ext_grid", "外部电网"),
                        ("shunt", "并联补偿"), ("switch", "开关")]:
        el = net[key]
        if len(el) == 0:
            continue
        if "name" not in el.columns:
            el["name"] = ""
        for i in el.index:
            el.at[i, "name"] = f"{prefix} {i + 1}"
    net.name = brand
    return net


def blank():
    return pp.create_empty_network(name="新建电网", f_hz=50.0)


BUILDERS = {
    "空白电网": blank,
    "IEEE 5 节点": lambda: _rename(pn.case5(), "IEEE 5 节点"),
    "IEEE 9 节点": lambda: _rename(pn.case9(), "IEEE 9 节点"),
    "IEEE 14 节点": lambda: _rename(pn.case14(), "IEEE 14 节点"),
    "IEEE 30 节点": lambda: _rename(pn.case30(), "IEEE 30 节点"),
    "IEEE 39 节点（新英格兰）": lambda: _rename(pn.case39(), "IEEE 39 节点"),
    "IEEE 57 节点": lambda: _rename(pn.case57(), "IEEE 57 节点"),
    "IEEE 118 节点": lambda: _rename(pn.case118(), "IEEE 118 节点"),
}
