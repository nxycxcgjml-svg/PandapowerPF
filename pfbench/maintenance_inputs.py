# -*- coding: utf-8 -*-
"""检修排班输入校验与规范化接口。"""
from __future__ import annotations


class MaintenanceInputError(ValueError):
    """检修排班输入非法。"""


def normalize_windows(windows) -> list[tuple[int, int]]:
    if not windows:
        raise MaintenanceInputError("没有检修窗口")
    out = []
    for i, w in enumerate(windows):
        if not isinstance(w, (tuple, list)) or len(w) != 2:
            raise MaintenanceInputError(f"第 {i + 1} 个检修窗口格式应为 (开始, 结束)")
        try:
            a, b = int(w[0]), int(w[1])
        except Exception as exc:  # noqa: BLE001
            raise MaintenanceInputError(f"第 {i + 1} 个检修窗口不是整数") from exc
        if a < 0:
            raise MaintenanceInputError(f"第 {i + 1} 个检修窗口开始时间为负")
        if a >= b:
            raise MaintenanceInputError(f"第 {i + 1} 个检修窗口开始时间必须早于结束时间")
        out.append((a, b))
    return out


def normalize_crews(crews, default=("班组A", "班组B")) -> list[str]:
    if not crews:
        return list(default)
    out = [str(c).strip() for c in crews if str(c).strip()]
    if not out:
        raise MaintenanceInputError("班组列表为空")
    if len(set(out)) != len(out):
        raise MaintenanceInputError("班组名称不能重复")
    return out


def normalize_individuals(individuals) -> list[dict]:
    if not individuals:
        raise MaintenanceInputError("没有人员")
    out = []
    names = set()
    for i, ind in enumerate(individuals):
        if not isinstance(ind, dict):
            raise MaintenanceInputError(f"第 {i + 1} 个人员不是字典")
        name = str(ind.get("name", "")).strip()
        crew = str(ind.get("crew", "")).strip()
        if not name:
            raise MaintenanceInputError(f"第 {i + 1} 个人员缺少姓名")
        if not crew:
            raise MaintenanceInputError(f"第 {i + 1} 个人员缺少班组")
        if name in names:
            raise MaintenanceInputError(f"人员姓名重复：{name}")
        skills = ind.get("skills")
        if skills is not None and not isinstance(skills, dict):
            raise MaintenanceInputError(f"人员 {name} 的技能必须是字典")
        item = dict(ind)
        item["name"] = name
        item["crew"] = crew
        out.append(item)
        names.add(name)
    return out


__all__ = ["MaintenanceInputError", "normalize_windows", "normalize_crews",
           "normalize_individuals"]
