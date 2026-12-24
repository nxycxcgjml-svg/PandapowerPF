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

def _as_int(value, field: str, minimum: int | None = None) -> int:
    try:
        v = int(value)
    except Exception as exc:  # noqa: BLE001
        raise MaintenanceInputError(f"{field} 必须是整数") from exc
    if minimum is not None and v < minimum:
        raise MaintenanceInputError(f"{field} 不能小于 {minimum}")
    return v


def _check_intervals(items, field: str, max_end: int | None = None):
    if items is None:
        return
    if not isinstance(items, (list, tuple)):
        raise MaintenanceInputError(f"{field} 必须是区间列表")
    for i, item in enumerate(items):
        if not isinstance(item, (list, tuple)) or len(item) != 2:
            raise MaintenanceInputError(f"{field} 第 {i + 1} 段应为 (开始, 结束)")
        try:
            a, b = int(item[0]), int(item[1])
        except Exception as exc:  # noqa: BLE001
            raise MaintenanceInputError(f"{field} 第 {i + 1} 段不是整数") from exc
        if a < 0:
            raise MaintenanceInputError(f"{field} 第 {i + 1} 段开始时间为负")
        if a >= b:
            raise MaintenanceInputError(f"{field} 第 {i + 1} 段开始时间必须早于结束时间")
        if max_end is not None and b > max_end:
            raise MaintenanceInputError(f"{field} 第 {i + 1} 段超出当日长度 {max_end}")


def validate_advanced_options(*, crews, individuals=None, day_length=24, days=1,
                              switching_steps=1, max_shift=0,
                              handover_slots=0, handover_helper_count=1,
                              handover_joint=False, handover_helper_limit=None,
                              headcount=None, crew_hours=None,
                              crew_shifts=None, crew_rotations=None,
                              crew_vacation=None, crew_vacation_days=None,
                              crew_partial_vacation=None,
                              individual_shifts=None, individual_leave=None,
                              crew_available=None, max_consecutive_days=None,
                              min_rest_days=None, min_rest_steps=0) -> None:
    """对排班高级参数做业务合法性校验；不改变传入对象。"""
    day_length = _as_int(day_length, "每日长度", 1)
    days = _as_int(days, "排班天数", 1)
    _as_int(switching_steps, "切换步数", 0)
    _as_int(max_shift, "最大平移", 0)
    h_slots = _as_int(handover_slots, "交接班步数", 0)
    if h_slots > day_length:
        raise MaintenanceInputError("交接班步数不能超过每日长度")
    h_count = _as_int(handover_helper_count, "协助班组数", 1)
    if handover_joint and h_slots > 0 and handover_helper_limit is not None:
        if h_count > int(handover_helper_limit):
            raise MaintenanceInputError(
                f"交接协助数 {h_count} 超过可用协助数 {int(handover_helper_limit)}")
    if headcount is not None:
        if not isinstance(headcount, dict):
            raise MaintenanceInputError("班组人数上限必须是字典")
        for cname, cap in headcount.items():
            try:
                capf = float(cap)
            except Exception as exc:  # noqa: BLE001
                raise MaintenanceInputError(f"班组 {cname} 人数上限不是数值") from exc
            if capf < 1 or abs(capf - round(capf)) > 1e-9:
                raise MaintenanceInputError(f"班组 {cname} 人数上限必须为正整数")
    if crew_hours is not None:
        if not isinstance(crew_hours, dict):
            raise MaintenanceInputError("班组工时上限必须是字典")
        for cname, cap in crew_hours.items():
            try:
                if float(cap) <= 0:
                    raise MaintenanceInputError(f"班组 {cname} 工时上限必须大于 0")
            except MaintenanceInputError:
                raise
            except Exception as exc:  # noqa: BLE001
                raise MaintenanceInputError(f"班组 {cname} 工时上限不是数值") from exc
    if crew_shifts is not None:
        if not isinstance(crew_shifts, dict):
            raise MaintenanceInputError("班次必须是字典")
        for cname, intervals in crew_shifts.items():
            _check_intervals(intervals, f"班组 {cname} 班次", day_length)
    if individual_shifts is not None:
        if not isinstance(individual_shifts, dict):
            raise MaintenanceInputError("个人班次必须是字典")
        for name, intervals in individual_shifts.items():
            _check_intervals(intervals, f"个人 {name} 班次", day_length)
    if crew_rotations is not None:
        if not isinstance(crew_rotations, (list, tuple)):
            raise MaintenanceInputError("轮班模式必须是按天排列的列表")
        for di, pat in enumerate(crew_rotations):
            if not isinstance(pat, dict):
                raise MaintenanceInputError(f"轮班模式第 {di + 1} 天必须是字典")
            for cname, intervals in pat.items():
                _check_intervals(intervals, f"轮班模式第 {di + 1} 天 {cname}", day_length)
    if crew_vacation is not None:
        if not isinstance(crew_vacation, dict):
            raise MaintenanceInputError("班组休假时段必须是字典")
        for cname, slots in crew_vacation.items():
            if not isinstance(slots, (list, tuple, set)):
                raise MaintenanceInputError(f"班组 {cname} 休假时段必须是列表")
            for s_ in slots:
                _as_int(s_, f"班组 {cname} 休假时段", 0)
    if crew_vacation_days is not None:
        if not isinstance(crew_vacation_days, dict):
            raise MaintenanceInputError("班组休假天必须是字典")
        for cname, ds in crew_vacation_days.items():
            if not isinstance(ds, (list, tuple, set)):
                raise MaintenanceInputError(f"班组 {cname} 休假天必须是列表")
            for d_ in ds:
                dv = _as_int(d_, f"班组 {cname} 休假天", 0)
                if dv >= days:
                    raise MaintenanceInputError(f"班组 {cname} 休假天 {dv} 超出排班天数")
    if crew_partial_vacation is not None:
        if not isinstance(crew_partial_vacation, dict):
            raise MaintenanceInputError("班组部分日休假必须是字典")
        for cname, items in crew_partial_vacation.items():
            if not isinstance(items, (list, tuple)):
                raise MaintenanceInputError(f"班组 {cname} 部分日休假必须是列表")
            for it in items:
                if not isinstance(it, (list, tuple)) or len(it) not in (2, 3):
                    raise MaintenanceInputError(f"班组 {cname} 部分日休假条目格式错误")
                if len(it) == 3:
                    dv = _as_int(it[0], f"班组 {cname} 部分日休假天", 0)
                    if dv >= days:
                        raise MaintenanceInputError(f"班组 {cname} 部分日休假天超出排班天数")
                    _check_intervals([it[1:]], f"班组 {cname} 部分日休假", day_length)
                else:
                    _check_intervals([it], f"班组 {cname} 部分日休假")
    if individual_leave is not None:
        if not isinstance(individual_leave, dict):
            raise MaintenanceInputError("个人休假必须是字典")
        for name, items in individual_leave.items():
            if not isinstance(items, (list, tuple)):
                raise MaintenanceInputError(f"个人 {name} 休假必须是列表")
            for it in items:
                if isinstance(it, (list, tuple)) and len(it) == 3:
                    dv = _as_int(it[0], f"个人 {name} 休假天", 0)
                    if dv >= days:
                        raise MaintenanceInputError(f"个人 {name} 休假天超出排班天数")
                    _check_intervals([it[1:]], f"个人 {name} 休假", day_length)
                elif isinstance(it, (list, tuple)) and len(it) == 2:
                    _check_intervals([it], f"个人 {name} 休假")
                else:
                    _as_int(it, f"个人 {name} 休假时段", 0)
    if crew_available is not None:
        if not isinstance(crew_available, dict):
            raise MaintenanceInputError("班组可用时段必须是字典")
        for cname, slots in crew_available.items():
            if not isinstance(slots, (list, tuple, set)):
                raise MaintenanceInputError(f"班组 {cname} 可用时段必须是列表")
            for s_ in slots:
                _as_int(s_, f"班组 {cname} 可用时段", 0)
    for label, val in (("连续班次上限", max_consecutive_days), ("最小休息间隔", min_rest_days)):
        if val is not None:
            _as_int(val, label, 0)
    _as_int(min_rest_steps, "最小休息步数", 0)


__all__ = ["MaintenanceInputError", "normalize_windows", "normalize_crews",
           "normalize_individuals", "validate_advanced_options"]
