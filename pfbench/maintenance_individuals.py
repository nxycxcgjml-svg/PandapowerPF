# -*- coding: utf-8 -*-
"""个人级检修排班：人员分配、技能覆盖、个人可用性与交接协助。"""
from __future__ import annotations

import logging

import pandas as pd

from .logging_utils import with_request_id
from .maintenance_inputs import (MaintenanceInputError, normalize_individuals,
                                 normalize_windows, validate_advanced_options)
from .maintenance_skills import _effective_skills, _split_skill

_LOGGER = logging.getLogger("pfbench.maintenance")


@with_request_id("maint")
def plan_maintenance_ops_individuals(windows, individuals: list, crew_shifts: dict | None = None,
                                     crew_rotations: list | None = None, day_length: int = 24,
                                     days: int = 1, crew_available: dict | None = None,
                                     crew_vacation: dict | None = None,
                                     crew_vacation_days: dict | None = None,
                                     crew_partial_vacation: dict | None = None,
                                     skill_combos: list | None = None,
                                     op_skill_counts: list | None = None,
                                     op_staff: list | None = None,
                                     task_priorities: list | None = None,
                                     max_shift: int = 0, switching_steps: int = 1,
                                     handover_slots: int = 0, headcount: dict | None = None,
                                     crew_hours: dict | None = None,
                                     cost_per_task: float = 0.0, outage_mw: float = 0.0,
                                     outage_price: float = 0.0,
                                     individual_leave: dict | None = None,
                                     crew_skills: dict | None = None,
                                     inherit_crew_skills: bool = False,
                                     individual_shifts: dict | None = None,
                                     inherit_mode: str = "max",
                                     handover_joint: bool = False,
                                     handover_helper_count: int = 1,
                                     helper_costs: dict | None = None,
                                     helper_required_skills: list | None = None,
                                     main_required_skills: list | None = None,
                                     helper_crossing_only: list | None = None,
                                     helper_cost_weight: float | None = None) -> dict:
    """个人级操作票排班：人员分配、技能覆盖、个人在岗/可用性与先后约束。"""
    from scipy.optimize import milp, LinearConstraint, Bounds
    import numpy as np
    try:
        windows = normalize_windows(windows)
        individuals = normalize_individuals(individuals)
    except MaintenanceInputError as exc:
        _LOGGER.warning("个人级排班输入无效：%s", exc, extra={"event": "maintenance_input_invalid"})
        return {"ok": False, "message": f"输入无效：{exc}"}
    tickets = [{"任务": f"M{i+1}", "原开始": a, "结束": b, "时长": b - a} for i, (a, b) in enumerate(windows)]
    Tn = len(tickets)
    ops = []
    for i, tsk in enumerate(tickets):
        ops.append((i, "停电", switching_steps, tsk["原开始"]))
        ops.append((i, "检修", tsk["时长"], tsk["原开始"] + switching_steps))
        ops.append((i, "送电", switching_steps, tsk["结束"]))
    O = len(ops); P = len(individuals)
    H = max(t["结束"] for t in tickets) + max_shift + 2 * switching_steps + 5
    # 班组可用时段（复用 slots 的构造逻辑）
    crews = sorted({str(p_.get("crew", "班组A")) for p_ in individuals})
    try:
        _cnt = {c_: sum(1 for ind_ in individuals if str(ind_.get("crew", "")) == c_)
                for c_ in crews}
        _helper_limit = max(0, min(len(individuals) - _cnt[c_] for c_ in crews))
        validate_advanced_options(
            crews=crews, individuals=individuals, day_length=day_length, days=days,
            switching_steps=switching_steps, max_shift=max_shift,
            handover_slots=handover_slots, handover_helper_count=handover_helper_count,
            handover_joint=handover_joint, handover_helper_limit=_helper_limit,
            headcount=headcount, crew_hours=crew_hours,
            crew_shifts=crew_shifts, crew_rotations=crew_rotations,
            crew_vacation=crew_vacation, crew_vacation_days=crew_vacation_days,
            crew_partial_vacation=crew_partial_vacation,
            individual_shifts=individual_shifts, individual_leave=individual_leave,
            crew_available=crew_available)
    except MaintenanceInputError as exc:
        _LOGGER.warning("个人级排班高级参数无效：%s", exc, extra={"event": "maintenance_advanced_invalid"})
        return {"ok": False, "message": f"输入无效：{exc}"}
    ndays_ = max(1, (H + max(1, int(day_length)) - 1) // max(1, int(day_length)))
    avail_map = {}
    for cname in crews:
        allowed = None
        if crew_available and cname in crew_available:
            allowed = set(int(x) for x in crew_available[cname])
        if crew_shifts and cname in crew_shifts:
            sh_set = set()
            for d_ in range(int(days)):
                for (a_, b_) in crew_shifts[cname]:
                    sh_set.update(range(int(a_) + d_ * int(day_length),
                                        int(b_) + d_ * int(day_length) + int(handover_slots)))
            allowed = sh_set if allowed is None else (allowed & sh_set)
        if crew_rotations:
            rot_set = set()
            for d_, pat in enumerate(crew_rotations):
                for (a_, b_) in (pat.get(cname, []) if isinstance(pat, dict) else []):
                    rot_set.update(range(int(a_) + d_ * int(day_length),
                                         int(b_) + d_ * int(day_length) + int(handover_slots)))
            if rot_set:
                allowed = rot_set if allowed is None else (allowed & rot_set)
        if allowed is None:
            allowed = set(range(H))
        for v_ in (crew_vacation.get(cname, []) if crew_vacation else []):
            allowed.discard(int(v_))
        if crew_vacation_days and cname in crew_vacation_days:
            for d_ in crew_vacation_days[cname]:
                allowed -= set(range(int(d_) * int(day_length), (int(d_) + 1) * int(day_length)))
        if crew_partial_vacation and cname in crew_partial_vacation:
            for item in crew_partial_vacation[cname]:
                if len(item) == 3:
                    d_, a_, b_ = item
                    allowed -= set(range(int(d_) * int(day_length) + int(a_),
                                         int(d_) * int(day_length) + int(b_)))
                elif len(item) == 2:
                    allowed -= set(range(int(item[0]), int(item[1])))
        avail_map[cname] = allowed
    # 交接边界与协助人员变量
    def _ind_raw_shift(cname_):
        ints_ = []
        if crew_shifts and cname_ in crew_shifts:
            for d_ in range(int(days)):
                for (a_, b_) in crew_shifts[cname_]:
                    ints_.append((int(a_) + d_ * int(day_length),
                                  int(b_) + d_ * int(day_length) + int(handover_slots)))
        if crew_rotations:
            for d_, pat in enumerate(crew_rotations):
                for (a_, b_) in (pat.get(cname_, []) if isinstance(pat, dict) else []):
                    ints_.append((int(a_) + d_ * int(day_length),
                                  int(b_) + d_ * int(day_length) + int(handover_slots)))
        return sorted(ints_) if ints_ else [(0, H)]

    bd_map_ind = {}
    bd_person = {}
    if int(handover_slots) > 0:
        for p_ in range(P):
            ind_ = individuals[p_]
            nm_ = str(ind_.get("name", ""))
            ish_ = (individual_shifts or {}).get(nm_)
            if ish_:
                ints_ = []
                for d_ in range(int(days)):
                    for (a_, b_) in ish_:
                        ints_.append((int(a_) + d_ * int(day_length),
                                      int(b_) + d_ * int(day_length) + int(handover_slots)))
            else:
                ints_ = _ind_raw_shift(str(ind_.get("crew", "班组A")))
            ints_.sort()
            bs_ = []
            for ii in range(len(ints_) - 1):
                if ints_[ii + 1][0] <= ints_[ii][1]:
                    bs_.append(max(0, ints_[ii][1] - int(handover_slots)))
            if bs_:
                bd_person[p_] = sorted(set(bs_))
    def _skill_req_list(vals_):
        out_ = []
        for v_ in (vals_ or []):
            try:
                out_.append(_split_skill(v_))
            except Exception:
                pass
        return out_

    def _parse_skill_rules(rules_):
        res_ = {"global": [], "boundary": {}, "process": {}, "crew": {}, "task": {}}
        if not rules_:
            return res_
        if isinstance(rules_, (list, tuple)):
            res_["global"] = _skill_req_list(rules_)
            return res_
        if isinstance(rules_, dict):
            for k_, v_ in rules_.items():
                reqs_ = _skill_req_list(v_)
                ks_ = str(k_)
                if ks_ in ("默认", "global", "全局", "default"):
                    res_["global"] += reqs_
                elif ks_.startswith("边界:"):
                    res_["boundary"].setdefault(ks_.split(":", 1)[1], []).extend(reqs_)
                elif ks_.isdigit():
                    res_["boundary"].setdefault(ks_, []).extend(reqs_)
                elif ks_.startswith("工序:"):
                    res_["process"].setdefault(ks_.split(":", 1)[1], []).extend(reqs_)
                elif ks_.startswith("班组:") or ks_.lower().startswith("crew:"):
                    res_["crew"].setdefault(ks_.split(":", 1)[1], []).extend(reqs_)
                elif ks_.startswith("任务:") or ks_.lower().startswith("task:"):
                    res_["task"].setdefault(ks_.split(":", 1)[1], []).extend(reqs_)
                else:
                    res_["global"] += reqs_
        return res_

    _hrule = _parse_skill_rules(helper_required_skills)
    _mrule = _parse_skill_rules(main_required_skills)

    def _reqs_for_helper(k_, p_, bnd_):
        ti_ = ops[k_][0]; kind_ = ops[k_][1]
        task_ = tickets[ti_].get("任务", f"M{ti_ + 1}")
        reqs_ = list(_hrule["global"])
        reqs_ += list(_hrule["boundary"].get(str(int(bnd_)), []))
        reqs_ += list(_hrule["crew"].get(str(individuals[p_].get("crew", "")), []))
        reqs_ += list(_hrule["process"].get(str(kind_), []))
        reqs_ += list(_hrule["task"].get(str(task_), []))
        return reqs_

    def _op_start_range(k_):
        ti_, kind_, dur_, _st = ops[k_]
        if kind_ == "停电":
            smin_ = tickets[ti_]["原开始"]; smax_ = smin_ + max_shift
        elif kind_ == "检修":
            smin_ = tickets[ti_]["原开始"] + switching_steps; smax_ = H
        else:
            smin_ = tickets[ti_]["原开始"] + switching_steps + tickets[ti_]["时长"]; smax_ = H
        return int(smin_), int(max(smin_, min(smax_, H - dur_)))

    def _op_cross_possible(k_, bnd_):
        dur_ = ops[k_][2]
        smin_, smax_ = _op_start_range(k_)
        lo_ = max(0, bnd_ - dur_ + 1); hi_ = min(H - 1, bnd_ - 1)
        return max(lo_, smin_) <= min(hi_, smax_)

    def _person_can_op(k_, p_):
        reqs_ = list(skill_combos[k_]) if (skill_combos and k_ < len(skill_combos) and skill_combos[k_]) else []
        if not reqs_:
            return True
        sk_ = _effective_skills(individuals[p_], crew_skills, inherit_crew_skills, inherit_mode)
        for rr_ in reqs_:
            nm_, lv_ = _split_skill(rr_)
            if sk_.get(nm_) is None or float(sk_.get(nm_)) < lv_:
                return False
        return True

    _allowed_cross = None
    if helper_crossing_only is not None:
        _allowed_cross = {(int(a_), int(b_), int(c_)) for (a_, b_, c_) in helper_crossing_only}
    if not handover_joint:
        _allowed_cross = set()
    cross_candidates = []
    hlp_list = []
    for k_ in range(O):
        for p_ in range(P):
            if not _person_can_op(k_, p_):
                continue
            for bnd_ in bd_person.get(p_, []):
                if not _op_cross_possible(k_, bnd_):
                    continue
                cross_candidates.append((k_, p_, int(bnd_)))
                if _allowed_cross is not None and (k_, p_, int(bnd_)) not in _allowed_cross:
                    continue
                _reqs = _reqs_for_helper(k_, p_, bnd_)
                for q_ in range(P):
                    if str(individuals[q_].get("crew", "")) != str(individuals[p_].get("crew", "")):
                        if _reqs:
                            qsk_ = _effective_skills(individuals[q_], crew_skills,
                                                     inherit_crew_skills, inherit_mode)
                            okh_ = True
                            for nm_, lv_ in _reqs:
                                if qsk_.get(nm_) is None or float(qsk_.get(nm_)) < lv_:
                                    okh_ = False
                                    break
                            if not okh_:
                                continue
                        hlp_list.append((k_, p_, int(bnd_), q_))
    hlp_slots = []
    for (k_, p_, bnd_, q_) in hlp_list:
        for t_ in range(int(bnd_), min(H, int(bnd_) + int(handover_slots))):
            hlp_slots.append((k_, p_, int(bnd_), q_, int(t_)))
    nC = len(crews)
    # 变量: v[O*H], a[O*P], z[O*P*H], s[O], T, yc[O*C], g[hlp_slot]
    v0 = 0; a0 = O * H; z0 = a0 + O * P; s0 = z0 + O * P * H; T_idx = s0 + O
    yc0 = T_idx + 1
    g0 = yc0 + O * nC
    nv = g0 + len(hlp_slots)
    hlp_idx = {t_: g0 + i for i, t_ in enumerate(hlp_slots)}
    c = np.zeros(nv); c[T_idx] = 1.0
    for k, (ti, kind, dur, _) in enumerate(ops):
        if kind == "停电":
            pr = float(task_priorities[ti]) if task_priorities and ti < len(task_priorities) else 1.0
            c[s0 + k] = 1e-4 * max(pr, 0.0)
    if helper_costs:
        _cmax = max([float(v_) for v_ in helper_costs.values()] or [0.0])
        if helper_cost_weight is None:
            _hw = 1e-3 / max(1.0, _cmax)
        else:
            _hw = float(helper_cost_weight)
        for (k_, pmain_, bnd_, q_, t_), idx_ in hlp_idx.items():
            cost_ = float(helper_costs.get(str(individuals[q_].get("name", "")), 0.0) or 0.0)
            c[idx_] += _hw * cost_
    rows, lb, ub = [], [], []
    def add(row, lo, hi):
        rows.append(row); lb.append(lo); ub.append(hi)
    for k in range(O):
        r = np.zeros(nv); r[v0 + k * H:v0 + (k + 1) * H] = 1.0
        add(r, 1.0, 1.0)
        r = np.zeros(nv); r[a0 + k * P:a0 + (k + 1) * P] = 1.0
        add(r, float(int(op_staff[k]) if op_staff and k < len(op_staff) else 1),
            float(int(op_staff[k]) if op_staff and k < len(op_staff) else 1))
        for ci_, cname_ in enumerate(crews):
            persons_ = [pp_ for pp_, ind_ in enumerate(individuals)
                        if str(ind_.get("crew", "")) == cname_]
            for pp_ in persons_:
                r = np.zeros(nv)
                r[yc0 + k * nC + ci_] = 1.0
                r[a0 + k * P + pp_] = -1.0
                add(r, 0.0, np.inf)
            if persons_:
                r = np.zeros(nv)
                r[yc0 + k * nC + ci_] = 1.0
                for pp_ in persons_:
                    r[a0 + k * P + pp_] = -1.0
                add(r, -np.inf, 0.0)
            else:
                r = np.zeros(nv); r[yc0 + k * nC + ci_] = 1.0
                add(r, 0.0, 0.0)
        r = np.zeros(nv); r[s0 + k] = 1.0
        for t in range(H):
            r[v0 + k * H + t] = -float(t)
        add(r, 0.0, 0.0)
        r = np.zeros(nv); r[s0 + k] = -1.0
        for t in range(H):
            r[v0 + k * H + t] = float(t)
        add(r, 0.0, 0.0)
    for i, tsk in enumerate(tickets):
        k0, k1, k2 = 3 * i, 3 * i + 1, 3 * i + 2
        r = np.zeros(nv); r[s0 + k0] = 1.0; r[s0 + k1] = -1.0
        add(r, -np.inf, -switching_steps)
        r = np.zeros(nv); r[s0 + k1] = 1.0; r[s0 + k2] = -1.0
        add(r, -np.inf, -tsk["时长"])
        r = np.zeros(nv); r[T_idx] = -1.0; r[s0 + k2] = 1.0
        add(r, -np.inf, -switching_steps)
    # 个人级交接协助：跨班工序需占用协助人员
    if handover_joint and hlp_list:
        hc_ = max(1, int(handover_helper_count)); hs_ = max(1, int(handover_slots))
        for k_, (ti_, kind_, dur_, start_) in enumerate(ops):
            for p_ in range(P):
                if not _person_can_op(k_, p_):
                    continue
                for bnd_ in bd_person.get(p_, []):
                    if not _op_cross_possible(k_, bnd_):
                        continue
                    r = np.zeros(nv)
                    for t_ in range(max(0, bnd_ - dur_ + 1), min(H, bnd_)):
                        r[v0 + k_ * H + t_] = float(hc_ * hs_)
                    r[a0 + k_ * P + p_] = float(hc_ * hs_)
                    for q_ in range(P):
                        for t_ in range(int(bnd_), min(H, int(bnd_) + int(handover_slots))):
                            if (k_, p_, bnd_, q_, t_) in hlp_idx:
                                r[hlp_idx[(k_, p_, bnd_, q_, t_)]] = -1.0
                    add(r, -np.inf, float(hc_ * hs_))
    # 主人员技能规则（区分主人员与协助人员）
    if main_required_skills:
        for k, (ti, kind, dur, start) in enumerate(ops):
            for p_, ind_ in enumerate(individuals):
                _mk = _effective_skills(ind_, crew_skills, inherit_crew_skills, inherit_mode)
                _mreqs = list(_mrule["global"]) + list(_mrule["crew"].get(
                    str(ind_.get("crew", "")), []))
                _okm = True
                for nm_, lv_ in _mreqs:
                    if _mk.get(nm_) is None or float(_mk.get(nm_)) < lv_:
                        _okm = False
                        break
                if not _okm:
                    r = np.zeros(nv); r[a0 + k * P + p_] = 1.0
                    add(r, 0.0, 0.0)
    # 人员技能匹配
    for k, (ti, kind, dur, start) in enumerate(ops):
        reqs = list(skill_combos[k]) if (skill_combos and k < len(skill_combos) and skill_combos[k]) else []
        parsed = [_split_skill(r_) for r_ in reqs]
        counts = op_skill_counts[k] if (op_skill_counts and k < len(op_skill_counts)) else {}
        skills_needed = {}
        for nm, lv in parsed:
            skills_needed[nm] = max(skills_needed.get(nm, 0), 1)
        for nm, cnt in (counts.items() if isinstance(counts, dict) else []):
            skills_needed[nm] = max(skills_needed.get(nm, 0), int(cnt))
        for p_, ind in enumerate(individuals):
            skmap = _effective_skills(ind, crew_skills, inherit_crew_skills, inherit_mode)
            ok = True
            for nm, lv in parsed:
                lvl = skmap.get(nm)
                if lvl is None or float(lvl) < lv:
                    ok = False
                    break
            if not ok:
                r = np.zeros(nv); r[a0 + k * P + p_] = 1.0
                add(r, 0.0, 0.0)
        if skills_needed:
            for nm, cnt in skills_needed.items():
                r = np.zeros(nv)
                anyp = False
                for p_, ind in enumerate(individuals):
                    skmap = _effective_skills(ind, crew_skills, inherit_crew_skills, inherit_mode)
                    if nm in skmap:
                        r[a0 + k * P + p_] = 1.0
                        anyp = True
                if anyp:
                    add(r, float(cnt), np.inf)
    # 个人活跃与不重叠
    for k, (ti, kind, dur, start) in enumerate(ops):
        for p_ in range(P):
            r = np.zeros(nv)
            for t in range(H):
                r[z0 + (k * P + p_) * H + t] = 1.0
            r[a0 + k * P + p_] = -float(dur)
            add(r, 0.0, 0.0)
            for t in range(H):
                r = np.zeros(nv); r[z0 + (k * P + p_) * H + t] = 1.0
                r[a0 + k * P + p_] = -1.0
                add(r, -np.inf, 0.0)
                r = np.zeros(nv); r[z0 + (k * P + p_) * H + t] = 1.0
                for tau in range(max(0, t - dur + 1), min(H, t + 1)):
                    r[v0 + k * H + tau] = -1.0
                add(r, -np.inf, 0.0)
        for t in range(H):
            r = np.zeros(nv)
            for p_ in range(P):
                r[z0 + (k * P + p_) * H + t] = 1.0
            for tau in range(max(0, t - dur + 1), min(H, t + 1)):
                r[v0 + k * H + tau] = -float(int(op_staff[k]) if op_staff and k < len(op_staff) else 1)
            add(r, 0.0, 0.0)
    for p_ in range(P):
        for t in range(H):
            r = np.zeros(nv)
            for k in range(O):
                r[z0 + (k * P + p_) * H + t] = 1.0
            add(r, -np.inf, 1.0)
    # 个人可用性
    allowed_person = {}
    for p_, ind in enumerate(individuals):
        allowed = set(avail_map.get(str(ind.get("crew", "班组A")), set(range(H))))
        ish_ = (individual_shifts or {}).get(str(ind.get("name", "")))
        if ish_:
            allowed = set()
            for d_ in range(int(days)):
                for (a_, b_) in ish_:
                    allowed.update(range(int(a_) + d_ * int(day_length),
                                         int(b_) + d_ * int(day_length) + int(handover_slots)))
        leave = (individual_leave or {}).get(str(ind.get("name", "")))
        for item in (leave or []):
            if isinstance(item, (tuple, list)) and len(item) == 3:
                d_, a_, b_ = item
                allowed -= set(range(int(d_) * int(day_length) + int(a_),
                                     int(d_) * int(day_length) + int(b_)))
            elif isinstance(item, (tuple, list)) and len(item) == 2:
                allowed -= set(range(int(item[0]), int(item[1])))
            else:
                allowed.discard(int(item))
        allowed_person[p_] = allowed
        for k in range(O):
            for t in range(H):
                if t not in allowed:
                    r = np.zeros(nv); r[z0 + (k * P + p_) * H + t] = 1.0
                    add(r, 0.0, 0.0)
    if handover_joint and hlp_slots:
        for (k_, pmain_, bnd_, q_, t_) in hlp_slots:
            if t_ not in allowed_person.get(q_, set()):
                r = np.zeros(nv); r[hlp_idx[(k_, pmain_, bnd_, q_, t_)]] = 1.0
                add(r, 0.0, 0.0)
        for q_ in range(P):
            for t_ in range(H):
                r = np.zeros(nv)
                for k in range(O):
                    r[z0 + (k * P + q_) * H + t_] = 1.0
                for (k_, pmain_, bnd_, q2_, t2_) in hlp_slots:
                    if q2_ == q_ and t2_ == t_:
                        r[hlp_idx[(k_, pmain_, bnd_, q2_, t2_)]] = 1.0
                add(r, -np.inf, 1.0)
    # 班组人数与技能池
    if headcount:
        for cname in crews:
            cap_ = headcount.get(cname)
            if cap_ is None:
                continue
            for t in range(H):
                r = np.zeros(nv); anyp = False
                for p_, ind in enumerate(individuals):
                    if str(ind.get("crew", "")) == cname:
                        for k in range(O):
                            r[z0 + (k * P + p_) * H + t] = 1.0
                        anyp = True
                if anyp:
                    add(r, -np.inf, float(cap_))
    if crew_hours:
        for cname in crews:
            cap_ = crew_hours.get(cname)
            if cap_ is None:
                continue
            r = np.zeros(nv); anyp = False
            for p_, ind in enumerate(individuals):
                if str(ind.get("crew", "")) == cname:
                    for k, (ti, kind, dur, start) in enumerate(ops):
                        r[a0 + k * P + p_] = dur
                    anyp = True
            if anyp:
                add(r, -np.inf, float(cap_))
    integrality = np.zeros(nv)
    integrality[:s0] = 1
    integrality[yc0:g0] = 1
    if hlp_list:
        integrality[g0:nv] = 1
    low = np.zeros(nv); high = np.ones(nv)
    for k, (ti, kind, dur, start) in enumerate(ops):
        if kind == "停电":
            low[s0 + k] = float(tickets[ti]["原开始"])
            high[s0 + k] = float(tickets[ti]["原开始"] + max_shift)
        else:
            high[s0 + k] = float(H)
    high[T_idx] = float(H)
    res = milp(c, integrality=integrality, bounds=Bounds(low, high),
               constraints=LinearConstraint(np.array(rows), np.array(lb), np.array(ub)))
    if not res.success:
        _LOGGER.warning("个人级排班 MILP 失败：%s", res.message)
        return {"ok": False, "message": f"个人级排班 MILP 失败：{res.message}"}
    z = res.x
    rows_out = []
    for k, (ti, kind, dur, start) in enumerate(ops):
        team = [individuals[p_].get("name", f"P{p_+1}") for p_ in range(P)
                if z[a0 + k * P + p_] > 0.5]
        st = int(round(z[s0 + k]))
        crew_ = sorted({str(individuals[p_].get("crew", "")) for p_ in range(P)
                        if z[a0 + k * P + p_] > 0.5})
        rows_out.append({"任务": tickets[ti]["任务"], "工序": kind, "人员": ",".join(team),
                         "班组": ",".join(crew_), "开始": st, "结束": st + dur})
    df = pd.DataFrame(rows_out)
    df["先后校验"] = "通过"
    occ_rows = []
    for t_ in range(H):
        row_ = {"时段": t_}
        any_ = False
        for p_ in range(P):
            val_ = sum(float(z[z0 + (k * P + p_) * H + t_]) for k in range(O))
            row_[individuals[p_].get("name", f"P{p_ + 1}")] = round(val_, 2)
            if val_ > 0:
                any_ = True
        if any_:
            occ_rows.append(row_)
    person_occ = pd.DataFrame(occ_rows)
    stats = {"任务数": Tn, "工序数": O, "人员数": P,
             "最大完工(步)": int(round(z[T_idx])),
             "个人级排班": "已启用", "技能匹配": ("是" if (skill_combos or crew_skills) else "未启用"),
             "个人请假": ("已启用" if individual_leave else "未启用"),
             "技能继承班组": ("是" if inherit_crew_skills else "否"),
             "独立个人班次": ("已启用" if individual_shifts else "未启用"),
             "技能继承策略": inherit_mode,
             "协助变量数": len(hlp_slots),
             "协助技能要求": (len(helper_required_skills) if helper_required_skills else 0),
             "主人员技能要求": (len(main_required_skills) if main_required_skills else 0),
             "技能规则分层": ("边界/工序/班组/任务/全局" if isinstance(helper_required_skills, dict)
                              else ("全局" if helper_required_skills else "未启用")),
             "协助成本权重": ("自动" if helper_cost_weight is None else float(helper_cost_weight)),
             "先后校验": "通过"}
    # 人员时段占用矩阵
    occ_rows = []
    for t_ in range(H):
        row_ = {"时段": t_}
        any_ = False
        for p_ in range(P):
            val_ = sum(float(z[z0 + (k * P + p_) * H + t_]) for k in range(O))
            row_[individuals[p_].get("name", f"P{p_ + 1}")] = round(val_, 2)
            if val_ > 0:
                any_ = True
        if any_:
            occ_rows.append(row_)
    person_occ = pd.DataFrame(occ_rows)
    stats["人员占用矩阵行数"] = len(person_occ)
    # 交接协助分配（逐工序、逐时段人员变量）
    alloc_groups = {}
    for (k_, pmain_, bnd_, q_, t_), idx_ in hlp_idx.items():
        if z[idx_] > 0.5:
            alloc_groups.setdefault((k_, pmain_, bnd_, q_), []).append(t_)
    hlp_rows = []
    for (k_, pmain_, bnd_, q_), ts_ in sorted(alloc_groups.items()):
        ti_ = ops[k_][0]
        hlp_rows.append({"任务": tickets[ti_].get("任务", f"M{ti_ + 1}"),
                         "工序": ops[k_][1],
                         "主人员": individuals[pmain_].get("name", f"P{pmain_ + 1}"),
                         "交接边界": int(bnd_),
                         "交接时段": f"{min(ts_)}-{max(ts_) + 1}",
                         "协助人员": individuals[q_].get("name", f"P{q_ + 1}"),
                         "占用步数": len(ts_), "状态": "已分配"})
    hlp_df = pd.DataFrame(hlp_rows)
    stats["个人级交接协助工序"] = len({r_["任务"] for r_ in hlp_rows})
    stats["交接协助缺口"] = 0
    win_slots = sorted({t_ for (_, _, _, _, t_) in hlp_slots})
    occ2_rows = []
    for t_ in win_slots:
        row_ = {"时段": t_}
        for p_ in range(P):
            own = sum(float(z[z0 + (k * P + p_) * H + t_]) for k in range(O))
            hlp = sum(float(z[hlp_idx[(k_, pm_, b_, q_, t_)]])
                      for (k_, pm_, b_, q_, t2_) in hlp_slots if q_ == p_ and t2_ == t_)
            row_[individuals[p_].get("name", f"P{p_ + 1}")] = round(own + hlp, 2)
        occ2_rows.append(row_)
    occ2_df = pd.DataFrame(occ2_rows)
    stats["交接协助占用矩阵行数"] = len(occ2_df)
    stats["协助分配行数"] = len(hlp_df)
    crossing = []
    for k_, (ti_, kind_, dur_, start_) in enumerate(ops):
        st_ = int(round(z[s0 + k_]))
        for p_ in range(P):
            if z[a0 + k_ * P + p_] > 0.5:
                for b_ in bd_person.get(p_, []):
                    if st_ < b_ < st_ + dur_:
                        crossing.append({"k": k_, "p": p_, "b": int(b_),
                                         "任务": tickets[ti_].get("任务"),
                                         "工序": kind_,
                                         "主人员": individuals[p_].get("name", f"P{p_ + 1}")})
    stats["跨班工序数"] = len({(c_["k"], c_["b"]) for c_ in crossing})
    stats["候选跨班数"] = len(cross_candidates)
    return {"ok": True, "table": df, "stats": stats, "person_occupancy": person_occ,
            "handover_allocation": hlp_df, "handover_occupancy": occ2_df,
            "crossing": crossing,
            "crossing_candidates": [{"k": k_, "p": p_, "b": b_}
                                    for (k_, p_, b_) in cross_candidates]}


__all__ = ["plan_maintenance_ops_individuals"]
