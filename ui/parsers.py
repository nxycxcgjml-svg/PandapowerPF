# -*- coding: utf-8 -*-
"""Streamlit 界面的纯文本解析辅助函数（与 UI 渲染解耦，便于单测）。"""
from __future__ import annotations

def _parse_list(txt: str, n: int):
    parts = [x.strip() for x in str(txt or "").replace("，", ",").split(",") if x.strip()]
    if not parts:
        return None
    out = []
    for i in range(n):
        out.append(parts[i] if i < len(parts) else None)
    return out


def _parse_crew_hours(txt: str, n: int):
    parts = [x.strip() for x in str(txt or "").replace("；", ";").split(";") if x.strip()]
    if not parts:
        return None
    out = {}
    for i in range(n):
        name = f"班组{'ABCDEFGHIJ'[i]}" if i < 10 else f"班组{i+1}"
        if i < len(parts):
            try:
                val = float(parts[i])
            except Exception:
                continue
            out[name] = val
    return out or None


def _parse_crew_skills(txt: str, n: int):
    parts = [x.strip() for x in str(txt or "").replace("；", ";").split(";") if x.strip()]
    if not parts:
        return None
    out = {}
    for i in range(n):
        name = f"班组{'ABCDEFGHIJ'[i]}" if i < 10 else f"班组{i+1}"
        sk = parts[i].split(",") if i < len(parts) else []
        out[name] = [s.strip() for s in sk if s.strip()]
    return out


def _parse_slots(txt: str):
    out = []
    for part in str(txt or "").replace("，", ",").split(","):
        part = part.strip()
        if not part:
            continue
        try:
            if "-" in part:
                a, b = part.split("-", 1)
                out.extend(range(int(float(a)), int(float(b)) + 1))
            else:
                out.append(int(float(part)))
        except Exception:
            continue
    return out


def _parse_crew_slots(txt: str, n: int):
    parts = str(txt or "").replace("；", ";").split(";")
    if not any(p.strip() for p in parts):
        return None
    out = {}
    for i in range(n):
        name = f"班组{'ABCDEFGHIJ'[i]}" if i < 10 else f"班组{i+1}"
        seg = parts[i] if i < len(parts) else ""
        out[name] = _parse_slots(seg)
    return out or None


def _parse_combos(txt: str, n_ops: int):
    parts = [p.strip() for p in str(txt or "").replace("，", ",").split(",") if p.strip()]
    if not parts:
        return None
    combos = []
    for p in parts:
        combos.append([x.strip() for x in p.split("+") if x.strip()])
    return [combos[i % len(combos)] for i in range(n_ops)]


def _parse_skill_reqs(txt: str):
    raw = str(txt or "").replace("；", ";").strip()
    if not raw:
        return None
    def _vals(vtxt):
        out = []
        for part in str(vtxt or "").replace("，", ",").split(","):
            part = part.strip()
            if not part:
                continue
            out.append(part if ":" in part else part + ":1")
        return out
    if "=" not in raw:
        return _vals(raw) or None
    rules = {}
    for seg in raw.split(";"):
        if not seg.strip():
            continue
        if "=" in seg:
            k, v = seg.split("=", 1)
            rules[k.strip()] = _vals(v)
        else:
            rules.setdefault("默认", []).extend(_vals(seg))
    return rules or None


def _parse_helper_costs(txt: str):
    out = {}
    for part in str(txt or "").replace("；", ";").split(";"):
        if ":" not in part:
            continue
        name, val = part.split(":", 1)
        try:
            out[name.strip()] = float(val)
        except Exception:
            continue
    return out or None


def _parse_ind_shifts(txt: str):
    out = {}
    for part in str(txt or "").replace("；", ";").split(";"):
        if ":" not in part:
            continue
        name, rest = part.split(":", 1)
        ranges = []
        for item in rest.split(","):
            item = item.strip()
            if "-" in item:
                try:
                    a, b = item.split("-", 1)
                    ranges.append((int(float(a)), int(float(b))))
                except Exception:
                    continue
        if ranges:
            out[name.strip()] = ranges
    return out or None


def _parse_ind_leave(txt: str):
    out = {}
    for part in str(txt or "").replace("；", ";").split(";"):
        if ":" not in part:
            continue
        name, rest = part.split(":", 1)
        slots = _parse_slots(rest)
        if slots:
            out[name.strip()] = slots
    return out or None


def _parse_individuals(txt: str):
    out = []
    for part in str(txt or "").replace("；", ";").split(";"):
        seg = part.strip()
        if not seg:
            continue
        fields = seg.split("|")
        if len(fields) < 3:
            continue
        skills = {}
        for item in fields[2].replace("，", ",").split(","):
            item = item.strip()
            if ":" in item:
                k, v = item.split(":", 1)
                try:
                    skills[k.strip()] = float(v)
                except Exception:
                    continue
        out.append({"name": fields[0].strip(), "crew": fields[1].strip(), "skills": skills})
    return out or None


def _parse_rotations(txt: str, n: int):
    days_txt = [p for p in str(txt or "").split("|") if p.strip()]
    if not days_txt:
        return None
    out = []
    for day in days_txt:
        segs = day.replace("；", ";").split(";")
        d = {}
        for i in range(n):
            name = f"班组{'ABCDEFGHIJ'[i]}" if i < 10 else f"班组{i+1}"
            seg = segs[i] if i < len(segs) else ""
            ranges = []
            for part in seg.split(","):
                part = part.strip()
                if "-" in part:
                    try:
                        a, b = part.split("-", 1)
                        ranges.append((int(float(a)), int(float(b))))
                    except Exception:
                        continue
            if ranges:
                d[name] = ranges
        out.append(d)
    return out or None


def _parse_partial_vac(txt: str, n: int):
    parts = str(txt or "").replace("；", ";").split(";")
    if not any(p.strip() for p in parts):
        return None
    out = {}
    for i in range(n):
        name = f"班组{'ABCDEFGHIJ'[i]}" if i < 10 else f"班组{i+1}"
        seg = parts[i] if i < len(parts) else ""
        items = []
        for part in seg.split(","):
            part = part.strip()
            if ":" in part and "-" in part:
                try:
                    d_, rest = part.split(":", 1)
                    a_, b_ = rest.split("-", 1)
                    items.append((int(float(d_)), int(float(a_)), int(float(b_))))
                except Exception:
                    continue
        if items:
            out[name] = items
    return out or None


def _parse_skill_staff(txt: str, n: int):
    parts = str(txt or "").replace("；", ";").split(";")
    if not any(p.strip() for p in parts):
        return None
    out = {}
    for i in range(n):
        name = f"班组{'ABCDEFGHIJ'[i]}" if i < 10 else f"班组{i+1}"
        seg = parts[i] if i < len(parts) else ""
        d = {}
        for part in seg.split(","):
            part = part.strip()
            if ":" in part:
                k, v = part.split(":", 1)
                try:
                    d[k.strip()] = int(float(v))
                except Exception:
                    continue
        if d:
            out[name] = d
    return out or None


def _parse_skill_counts(txt: str, n_ops: int):
    parts = [p.strip() for p in str(txt or "").replace("，", ",").split(",") if p.strip()]
    if not parts:
        return None
    maps = []
    for p in parts:
        d = {}
        for part in p.split("+"):
            if ":" in part:
                k, v = part.split(":", 1)
                try:
                    d[k.strip()] = int(float(v))
                except Exception:
                    continue
        maps.append(d)
    return [maps[i % len(maps)] for i in range(n_ops)] or None


def _parse_crew_ranges(txt: str, n: int):
    parts = str(txt or "").replace("；", ";").split(";")
    if not any(p.strip() for p in parts):
        return None
    out = {}
    for i in range(n):
        name = f"班组{'ABCDEFGHIJ'[i]}" if i < 10 else f"班组{i+1}"
        seg = parts[i] if i < len(parts) else ""
        ranges = []
        for part in seg.split(","):
            part = part.strip()
            if not part or "-" not in part:
                continue
            try:
                a, b = part.split("-", 1)
                ranges.append((int(float(a)), int(float(b))))
            except Exception:
                continue
        if ranges:
            out[name] = ranges
    return out or None


def _parse_crew_days(txt: str, n: int):
    parts = str(txt or "").replace("；", ";").split(";")
    if not any(p.strip() for p in parts):
        return None
    out = {}
    for i in range(n):
        name = f"班组{'ABCDEFGHIJ'[i]}" if i < 10 else f"班组{i+1}"
        seg = parts[i] if i < len(parts) else ""
        vals = _parse_slots(seg)
        if vals:
            out[name] = vals
    return out or None


def _parse_slots_int(txt: str):
    out = []
    for p in str(txt or "").replace("，", ",").split(","):
        p = p.strip()
        if not p:
            continue
        try:
            out.append(int(float(p)))
        except Exception:
            continue
    return out


def _parse_windows(txt: str):
    """解析 '8-12,18-20' 形式的检修窗口。"""
    out = []
    for part in str(txt or "").replace("，", ",").split(","):
        part = part.strip()
        if not part or "-" not in part:
            continue
        try:
            a, b = part.split("-", 1)
            out.append((int(float(a)), int(float(b))))
        except Exception:
            continue
    return out or None
