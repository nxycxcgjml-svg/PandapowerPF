# -*- coding: utf-8 -*-
"""Advanced-panel maintenance planning controls."""
from __future__ import annotations

import streamlit as st

from pfbench import maintenance
from ui.parsers import (_parse_combos, _parse_crew_days, _parse_crew_hours, _parse_crew_ranges, _parse_crew_skills, _parse_crew_slots, _parse_helper_costs, _parse_ind_leave, _parse_ind_shifts, _parse_individuals, _parse_list, _parse_partial_vac, _parse_rotations, _parse_skill_counts, _parse_skill_reqs, _parse_skill_staff, _parse_slots_int, _parse_windows)


def render_maintenance_controls(avc_units, ss) -> dict:
    """Render maintenance controls and return parameters used by AVC time series."""
    u1, u2, u3 = st.columns(3)
    wq = u1.number_input("磨损二次项(元/次²)", 0.0, 1000.0, 20.0, 5.0, key="avc_wq")
    maxr = u2.number_input("每步最大轮数", 1, 10, 2, 1, key="avc_maxr")
    mnt = u3.number_input("检修预算(次/周期，0=不限)", 0, 200, 0, 1, key="avc_mnt")
    u4, u5 = st.columns(2)
    mint = u4.number_input("检修周期(步，0=无周期)", 0, 500, 0, 1, key="avc_mint")
    mcost = u5.number_input("每次检修成本(元)", 0.0, 100000.0, 0.0, 100.0, key="avc_mcost")
    u6, u7, u8 = st.columns(3)
    mwin_txt = u6.text_input("检修窗口(如 8-12,18-20)", value="", key="avc_mwin")
    s1, s2, s3 = st.columns(3)
    crew_txt = s1.text_input("班组技能(如 高压;低压)", value="", key="avc_crewwskill")
    task_txt = s2.text_input("任务技能(逗号分隔)", value="", key="avc_taskskill")
    prio_txt = s3.text_input("任务优先级(逗号分隔)", value="", key="avc_prio")
    wear_label = u7.selectbox("磨损模型", ["二次", "指数"], key="avc_wear")
    wear_beta = u8.number_input("指数磨损 β", 0.05, 2.0, 0.50, 0.05, key="avc_wbeta")
    c1, c2, c3, c4 = st.columns(4)
    n_crew = c1.number_input("检修班组数", 1, 10, 2, 1, key="avc_crew")
    out_mw = c2.number_input("停电负荷(MW)", 0.0, 5000.0, 0.0, 5.0, key="avc_outmw")
    out_price = c3.number_input("停电损失(元/MWh)", 0.0, 100000.0, 0.0, 100.0, key="avc_outprice")
    pc1, pc2 = st.columns(2)
    if pc1.button("生成检修排程", key="avc_plan") and avc_units:
        ss["maint_plan"] = maintenance.plan_maintenance(
            _parse_windows(mwin_txt), crews=[f"班组{c}" for c in "ABCDEFGHIJ"[:int(n_crew)]],
            cost_per_task=float(mcost), outage_mw=float(out_mw), outage_price=float(out_price))
        st.rerun()
    if pc2.button("MILP 检修排程", key="avc_plan_milp") and avc_units:
        ss["maint_plan"] = maintenance.plan_maintenance_milp(
            _parse_windows(mwin_txt), crews=[f"班组{c}" for c in "ABCDEFGHIJ"[:int(n_crew)]],
            cost_per_task=float(mcost), outage_mw=float(out_mw), outage_price=float(out_price))
        st.rerun()
    pc3, pc4 = st.columns(2)
    max_shift = pc3.number_input("任务可平移步数", 0, 10, 2, 1, key="avc_shift")
    if pc4.button("MILP 平移排程", key="avc_plan_shift") and avc_units:
        ss["maint_plan"] = maintenance.plan_maintenance_shift(
            _parse_windows(mwin_txt), crews=[f"班组{c}" for c in "ABCDEFGHIJ"[:int(n_crew)]],
            max_shift=int(max_shift), cost_per_task=float(mcost),
            outage_mw=float(out_mw), outage_price=float(out_price),
            crew_skills=_parse_crew_skills(crew_txt, n_crew),
            task_skills=_parse_list(task_txt, len(_parse_windows(mwin_txt) or [])),
            task_priorities=[float(x) for x in (_parse_list(prio_txt, 0) or [])] if prio_txt else None)
        st.rerun()
    op_skill_txt = st.text_input("工序技能(停电,检修,送电循环)", value="", key="avc_ops_kill")
    crew_hour_txt = st.text_input("班组工时容量(如 8;10)", value="", key="avc_crewhours")
    head_txt = st.text_input("班组人数上限(如 1;2)", value="", key="avc_headcount")
    av_txt = st.text_input("班次可用(如 0-18;2-14)", value="", key="avc_avail")
    vac_txt = st.text_input("休假时段(按班组;如 12,13;;)", value="", key="avc_vac")
    combo_txt = st.text_input("工序技能组合(如 高压:2+低压:1,低压:2)", value="", key="avc_combo")
    md1, md2 = st.columns(2)
    shift_txt = md1.text_input("多日班次(如 8-12,13-17;9-16)", value="", key="avc_shifts")
    ndays = md2.number_input("排班天数", 1, 30, 1, 1, key="avc_days")
    md3, md4, md5, md6 = st.columns(4)
    vacd_txt = md3.text_input("连续休假天(如 1;;)", value="", key="avc_vacdays")
    staff_txt = md4.text_input("班组人员数(如 3;2)", value="", key="avc_staff")
    opstaff_txt = md5.text_input("工序人员数(如 1,2,1)", value="", key="avc_opstaff")
    handover_n = md6.number_input("交接班步数", 0, 12, 0, 1, key="avc_handover")
    consec_n = st.number_input("连续班次上限(天, 0=不限)", 0, 60, 0, 1, key="avc_consec")
    rest_n = st.number_input("最小休息间隔(天, 0=不限)", 0, 30, 0, 1, key="avc_rest")
    resth_n = st.number_input("最小休息(小时, 0=不限)", 0, 48, 0, 1, key="avc_resth")
    hardhand_ck = st.checkbox("交接班硬约束（工序不跨班）", value=False, key="avc_hardhand")
    hmerge_ck = st.checkbox("交接班合并重叠窗口", value=False, key="avc_hmerge")
    hjoint_ck = st.checkbox("交接双方班组同时在场的硬约束", value=False, key="avc_hjoint")
    hcount_n = st.number_input("交接协助班组数", 1, 5, 1, 1, key="avc_hcount")
    twostage_ck = st.checkbox("两阶段协助(先排班后展开)", value=False, key="avc_twostage")
    hitems_txt = st.text_input("交接班检查项(分号分隔)", value="", key="avc_hitems")
    rot_txt = st.text_input("轮班模式(天用|分隔;如 8-12;9-16|9-16;8-12)", value="", key="avc_rot")
    pv_txt = st.text_input("部分日休假(如 1:14-16,2:14-16;;)", value="", key="avc_partvac")
    sks_txt = st.text_input("技能人员池(如 高压:2,低压:1;高压:2,低压:2)", value="", key="avc_skillstaff")
    opcnt_txt = st.text_input("工序技能人数(如 高压:1,低压:2,高压:1)", value="", key="avc_opcnt")
    if st.button("操作票时序排程", key="avc_plan_ops") and avc_units:
        ss["maint_plan"] = maintenance.plan_maintenance_ops(
            _parse_windows(mwin_txt), crews=[f"班组{c}" for c in "ABCDEFGHIJ"[:int(n_crew)]],
            crew_skills=_parse_crew_skills(crew_txt, n_crew),
            task_skills=_parse_list(task_txt, len(_parse_windows(mwin_txt) or [])),
            task_priorities=[float(x) for x in (_parse_list(prio_txt, 0) or [])] if prio_txt else None,
            max_shift=int(max_shift), cost_per_task=float(mcost),
            outage_mw=float(out_mw), outage_price=float(out_price))
        st.rerun()
    ind_txt = st.text_input("个人列表(姓名|班组|技能:等级;...)", value="", key="avc_individuals")
    ind_leave_txt = st.text_input("个人休假(姓名:时段;如 张三:10-11)", value="", key="avc_indleave")
    hcost_txt = st.text_input("协助成本(姓名:数值;如 王五:10;赵六:1)", value="", key="avc_hcost")
    hreq_txt = st.text_input("协助技能规则(如 边界:12=高压:1;工序:检修=低压:1)", value="", key="avc_hreq")
    mreq_txt = st.text_input("主人员技能规则(如 班组:班组A=高压:2)", value="", key="avc_mreq")
    hcw = st.number_input("协助成本权重(0=自动)", 0.0, 1.0, 0.0, 0.001, key="avc_hcw")
    ind_shift_txt = st.text_input("个人班次(姓名:8-12;...)", value="", key="avc_indshifts")
    inherit_ck = st.checkbox("个人继承班组技能", value=False, key="avc_inherit")
    inherit_mode_sel = st.selectbox("技能继承策略", ["max", "individual", "crew"], key="avc_inhmode")
    if st.button("个人级排班", key="avc_plan_individuals") and avc_units:
        inds = _parse_individuals(ind_txt)
        if not inds:
            st.warning("请按“姓名|班组|高压:2,低压:1;…”填写个人列表。")
        else:
            n_win_i = len(_parse_windows(mwin_txt) or [])
            base_ops_i = _parse_list(op_skill_txt, 0) or []
            ops_sk_i = [base_ops_i[i % len(base_ops_i)] for i in range(n_win_i * 3)] if base_ops_i else None
            _ind_plan_func = (maintenance.plan_maintenance_ops_individuals_two_stage
                              if twostage_ck else maintenance.plan_maintenance_ops_individuals)
            ss["maint_plan"] = _ind_plan_func(
                _parse_windows(mwin_txt), inds,
                crew_shifts=_parse_crew_ranges(shift_txt, n_crew),
                crew_rotations=_parse_rotations(rot_txt, n_crew),
                days=int(ndays), day_length=24,
                crew_available=_parse_crew_slots(av_txt, n_crew),
                crew_vacation=_parse_crew_slots(vac_txt, n_crew),
                crew_vacation_days=_parse_crew_days(vacd_txt, n_crew),
                crew_partial_vacation=_parse_partial_vac(pv_txt, n_crew),
                skill_combos=_parse_combos(combo_txt, n_win_i * 3) if combo_txt else None,
                op_skill_counts=_parse_skill_counts(opcnt_txt, n_win_i * 3),
                op_staff=[int(x) for x in _parse_slots_int(opstaff_txt)] or None,
                task_priorities=[float(x) for x in (_parse_list(prio_txt, 0) or [])] if prio_txt else None,
                max_shift=int(max_shift), cost_per_task=float(mcost),
                outage_mw=float(out_mw), outage_price=float(out_price),
                handover_slots=int(handover_n),
                headcount=_parse_crew_hours(head_txt, n_crew),
                crew_hours=_parse_crew_hours(crew_hour_txt, n_crew),
                individual_leave=_parse_ind_leave(ind_leave_txt),
                crew_skills=_parse_crew_skills(crew_txt, n_crew),
                inherit_crew_skills=bool(inherit_ck),
                inherit_mode=inherit_mode_sel,
                individual_shifts=_parse_ind_shifts(ind_shift_txt),
                handover_joint=bool(hjoint_ck),
                handover_helper_count=int(hcount_n),
                helper_costs=_parse_helper_costs(hcost_txt),
                helper_required_skills=_parse_skill_reqs(hreq_txt),
                main_required_skills=_parse_skill_reqs(mreq_txt),
                helper_cost_weight=(float(hcw) if hcw > 0 else None))
        st.rerun()
    if st.button("分时人数操作票（并行班组）", key="avc_plan_ops_slots") and avc_units:
        n_win = len(_parse_windows(mwin_txt) or [])
        base_ops = _parse_list(op_skill_txt, 0) or []
        ops_skills = [base_ops[i % len(base_ops)] for i in range(n_win * 3)] if base_ops else None
        ss["maint_plan"] = maintenance.plan_maintenance_ops_slots(
            _parse_windows(mwin_txt), crews=[f"班组{c}" for c in "ABCDEFGHIJ"[:int(n_crew)]],
            crew_skills=_parse_crew_skills(crew_txt, n_crew),
            task_skills=_parse_list(task_txt, n_win) if task_txt else None,
            op_skills=ops_skills,
            task_priorities=[float(x) for x in (_parse_list(prio_txt, 0) or [])] if prio_txt else None,
            max_shift=int(max_shift), cost_per_task=float(mcost),
            outage_mw=float(out_mw), outage_price=float(out_price),
            headcount=_parse_crew_hours(head_txt, n_crew),
            crew_hours=_parse_crew_hours(crew_hour_txt, n_crew),
            crew_available=_parse_crew_slots(av_txt, n_crew),
            crew_vacation=_parse_crew_slots(vac_txt, n_crew),
            skill_combos=_parse_combos(combo_txt, n_win * 3),
            crew_shifts=_parse_crew_ranges(shift_txt, n_crew),
            days=int(ndays), day_length=24,
            crew_vacation_days=_parse_crew_days(vacd_txt, n_crew),
            crew_staff=_parse_crew_hours(staff_txt, n_crew),
            op_staff=[int(x) for x in _parse_slots_int(opstaff_txt)] or None,
            crew_rotations=_parse_rotations(rot_txt, n_crew),
            crew_partial_vacation=_parse_partial_vac(pv_txt, n_crew),
            crew_skill_staff=_parse_skill_staff(sks_txt, n_crew),
            op_skill_counts=_parse_skill_counts(opcnt_txt, n_win * 3),
            handover_slots=int(handover_n),
            max_consecutive_days=(int(consec_n) if consec_n > 0 else None),
            min_rest_days=(int(rest_n) if rest_n > 0 else None),
            min_rest_steps=int(resth_n),
            handover_hard=bool(hardhand_ck),
            handover_items=[x.strip() for x in str(hitems_txt or "").replace("；", ";").split(";") if x.strip()] or None,
            handover_merge=bool(hmerge_ck),
            handover_joint=bool(hjoint_ck),
            handover_helper_count=int(hcount_n))
        st.rerun()
    if st.button("跨班组操作票（多技能）", key="avc_plan_ops_multi") and avc_units:
        n_win = len(_parse_windows(mwin_txt) or [])
        base_ops = _parse_list(op_skill_txt, 0) or []
        ops_skills = None
        if base_ops:
            ops_skills = [base_ops[i % len(base_ops)] for i in range(n_win * 3)]
        ss["maint_plan"] = maintenance.plan_maintenance_ops_multi(
            _parse_windows(mwin_txt), crews=[f"班组{c}" for c in "ABCDEFGHIJ"[:int(n_crew)]],
            crew_skills=_parse_crew_skills(crew_txt, n_crew),
            task_skills=_parse_list(task_txt, n_win) if task_txt else None,
            op_skills=ops_skills,
            task_priorities=[float(x) for x in (_parse_list(prio_txt, 0) or [])] if prio_txt else None,
            max_shift=int(max_shift), cost_per_task=float(mcost),
            outage_mw=float(out_mw), outage_price=float(out_price),
            crew_hours=_parse_crew_hours(crew_hour_txt, n_crew))
        st.rerun()
    mp = ss.get("maint_plan")
    if mp:
        if not mp.get("ok"):
            st.warning(mp.get("message"))
        else:
            st.caption("　".join(f"{k}：{v}" for k, v in mp["stats"].items()))
            st.dataframe(mp["table"], hide_index=True, use_container_width=True)
            if mp.get("handover_check") is not None:
                st.caption("交接班检查")
                st.dataframe(mp["handover_check"], hide_index=True, use_container_width=True)
            if mp.get("handover_allocation") is not None and len(mp["handover_allocation"]):
                st.caption("交接协助班组分配")
                st.dataframe(mp["handover_allocation"], hide_index=True, use_container_width=True)
            if mp.get("handover_occupancy") is not None and len(mp["handover_occupancy"]):
                st.caption("交接交叠占用矩阵")
                st.dataframe(mp["handover_occupancy"], hide_index=True, use_container_width=True)
            if mp.get("person_occupancy") is not None and len(mp["person_occupancy"]):
                st.caption("人员占用矩阵")
                st.dataframe(mp["person_occupancy"], hide_index=True, use_container_width=True)
    return {
        "wq": wq,
        "maxr": maxr,
        "mnt": mnt,
        "mint": mint,
        "mcost": mcost,
        "mwin_txt": mwin_txt,
        "wear_label": wear_label,
        "wear_beta": wear_beta,
    }
