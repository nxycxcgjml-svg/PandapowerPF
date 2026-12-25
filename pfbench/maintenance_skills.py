# -*- coding: utf-8 -*-
"""检修排班技能解析与班组/个人技能继承辅助。"""
from __future__ import annotations

def _effective_skills(ind, crew_skills=None, inherit: bool = False,
                      mode: str = "max"):
    sk = dict(ind.get("skills", {}) or {})
    if not inherit or not crew_skills:
        return sk
    cval = crew_skills.get(str(ind.get("crew", "")))
    csk = {}
    if cval:
        if isinstance(cval, dict):
            csk = {k_: float(v_) for k_, v_ in cval.items()}
        else:
            for item in cval:
                nm, lv = _split_skill(item)
                csk[nm] = float(lv)
    if not csk:
        return sk
    if mode == "individual":
        return sk
    if mode == "crew":
        return csk
    # max 合并
    out = dict(sk)
    for k_, v_ in csk.items():
        out[k_] = max(float(out.get(k_, -1.0)), v_)
    return out

def _split_skill(s):
    if isinstance(s, (tuple, list)) and len(s) >= 2:
        return str(s[0]), float(s[1])
    txt = str(s)
    if ":" in txt:
        a, b = txt.split(":", 1)
        try:
            return a.strip(), float(b)
        except Exception:
            return a.strip(), 1.0
    return txt.strip(), 1.0

def _crew_level(cval, name):
    if cval is None:
        return None
    if isinstance(cval, dict):
        if name in cval:
            return float(cval[name])
        return None
    for item in cval:
        n, lv = _split_skill(item)
        if n == name:
            return lv
    return None


__all__ = ["_effective_skills", "_split_skill", "_crew_level"]
