# -*- coding: utf-8 -*-
"""电力系统仿真工作台 —— Streamlit 主界面。"""
from __future__ import annotations

import copy
import html
import hmac
import io
import logging
import os
import sys
import time
from pathlib import Path

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pfbench import (APP_EN, APP_NAME, __version__, compare, diagram, engine, geo, io_formats,  # noqa: E402
                    avc, maintenance, n1, network, optimize, protection, renewable, report, socp, solver_adapter, templates, timeseries)
from pfbench.core import (DEFAULT_CASE, WORKSPACE, Project, ProjectLoadError,  # noqa: E402
                          ProjectSaveError, list_projects, safe_name, validate_tables, build_net)
from pfbench.logging_utils import new_request_id, setup_logging  # noqa: E402
from pfbench.paths import OUTPUT_DIR  # noqa: E402
from pfbench import auth  # noqa: E402
from pfbench.labels import CALC_LABELS, ELEMENT_LABELS, SCHEMAS  # noqa: E402
from ui.parsers import (_parse_list,
                       _parse_crew_hours,
                       _parse_crew_skills,
                       _parse_slots,
                       _parse_crew_slots,
                       _parse_combos,
                       _parse_skill_reqs,
                       _parse_helper_costs,
                       _parse_ind_shifts,
                       _parse_ind_leave,
                       _parse_individuals,
                       _parse_rotations,
                       _parse_partial_vac,
                       _parse_skill_staff,
                       _parse_skill_counts,
                       _parse_crew_ranges,
                       _parse_crew_days,
                       _parse_slots_int,
                       _parse_windows)
from ui.session import (_init_state, can_edit, create_project, load_project,
                        reset_result_state, reset_workspace_state, save_project)
from ui.formatting import num_fmt
from ui.io_panel import render_io_panel
from ui.log_panel import render_log_panel
from ui.advanced_panel import render_advanced_panel
from ui.theme import hero, inject_theme, login_theme
from ui.dashboard import render_dashboard, render_welcome
from ui.renewable_panel import render_renewable_panel

OUTPUT = OUTPUT_DIR
OUTPUT.mkdir(parents=True, exist_ok=True)
setup_logging()
new_request_id("ui")
_LOGGER = logging.getLogger("pfbench.ui")

st.set_page_config(page_title=f"{APP_EN} · {APP_NAME}", page_icon="⚡", layout="wide",
                   initial_sidebar_state="expanded")

inject_theme()


# ----------------------------------------------------------------------------- 访问控制
_AUTH_ON = auth.auth_required()
if _AUTH_ON and not st.session_state.get("_pfbench_user"):
    login_theme()
    st.markdown(
        hero(
            "欢迎回到 PFBench",
            "登录后进入电力系统工程工作台：一键体验示例工程，完成潮流、短路、"
            "新能源接入、最优潮流与高级分析，并导出可交付的报告和图纸。",
            kicker="PFBENCH · SECURE WORKBENCH",
            pills=[("本地多用户", "cyan"), ("PBKDF2 密码存储", "violet"),
                   ("角色化访问", "amber"), (f"v{__version__}", "muted")],
        ),
        unsafe_allow_html=True,
    )
    _left, _mid, _right = st.columns([1.1, 1.0, 1.1])
    with _left:
        st.markdown(
            '<div class="pf-auth-aside"><strong>第一次使用？</strong><br/>'
            '登录后先点击「一键体验」，系统会打开 IEEE 9 示例工程并运行潮流计算，'
            '随后可在「结果」「单线图」「报告」查看并导出。</div>',
            unsafe_allow_html=True,
        )
    with _mid:
        st.markdown('<div class="pf-auth-title">用户登录</div>'
                    '<div class="pf-auth-sub">本地账户 · 管理员分配的凭据</div>',
                    unsafe_allow_html=True)
        with st.form("pfbench_login"):
            _user = st.text_input("用户名", key="login_user")
            _pass = st.text_input("密码", type="password", key="login_pass")
            _submitted = st.form_submit_button("登录", width="stretch")
        if _submitted:
            try:
                _rec = auth.authenticate(_user, _pass)
            except auth.AuthStoreError as _exc:
                st.error(str(_exc))
            else:
                if _rec:
                    st.session_state["_pfbench_user"] = _rec["username"]
                    st.session_state["_pfbench_role"] = _rec["role"]
                    st.session_state["_pfbench_auth_version"] = _rec.get("session_version", "")
                    st.rerun()
                else:
                    st.error("用户名或密码错误。")
    with _right:
        st.markdown(
            '<div class="pf-auth-aside"><strong>数据边界</strong><br/>'
            '工程数据默认保存在本机 workspace/，不会上传到外部服务；'
            '管理员可在侧栏创建用户并分配 admin / operator / viewer 角色。</div>',
            unsafe_allow_html=True,
        )
    st.stop()

_ACCESS_TOKEN = os.environ.get("PFBENCH_UI_ACCESS_TOKEN", "")
if not _AUTH_ON and _ACCESS_TOKEN and not st.session_state.get("_pfbench_ui_authenticated", False):
    st.markdown("## 访问受控")
    st.caption("该界面设置了访问令牌；请向管理员获取。")
    _entered = st.text_input("访问令牌", type="password", key="ui_access_token")
    if st.button("进入系统", key="ui_login"):
        if hmac.compare_digest(_entered, _ACCESS_TOKEN):
            st.session_state["_pfbench_ui_authenticated"] = True
            st.rerun()
        else:
            st.error("访问令牌无效。")
    st.stop()

if _AUTH_ON and st.session_state.get("_pfbench_user"):
    try:
        _session_user = auth.get_user(str(st.session_state.get("_pfbench_user")))
    except auth.AuthStoreError as _exc:
        st.error(str(_exc))
        st.stop()
    _expected_version = st.session_state.get("_pfbench_auth_version", "")
    if _session_user is None or _session_user.get("session_version") != _expected_version:
        st.session_state.pop("_pfbench_user", None)
        st.session_state.pop("_pfbench_role", None)
        st.session_state.pop("_pfbench_auth_version", None)
        reset_workspace_state()
        st.warning("登录会话已失效（账户或角色已变更），请重新登录。")
        st.rerun()
    st.session_state["_pfbench_role"] = _session_user["role"]

# ----------------------------------------------------------------------------- 状态






_init_state()
ss = st.session_state
project: Project | None = ss.project


# ----------------------------------------------------------------------------- 侧栏
with st.sidebar:
    st.markdown(
        f'<div class="pf-brand"><div class="pf-brand-mark">⚡</div>'
        f'<div><div class="pf-brand-name">{APP_NAME}</div>'
        f'<div class="pf-brand-sub">PFBENCH · v{__version__}</div></div></div>',
        unsafe_allow_html=True,
    )
    st.caption(f"pandapower 计算内核 · {APP_EN}")
    if _AUTH_ON and st.session_state.get("_pfbench_user"):
        _username = html.escape(str(st.session_state.get("_pfbench_user")))
        _role = html.escape(str(st.session_state.get("_pfbench_role")))
        st.markdown(
            f'<div class="pf-side-card"><div class="pf-side-label">SIGNED IN</div>'
            f'<div class="pf-user-row"><div class="pf-avatar">{_username[:1].upper()}</div>'
            f'<div class="pf-side-value">{_username}</div><span class="pf-role">{_role}</span></div></div>',
            unsafe_allow_html=True,
        )
        if st.button("退出登录", key="ui_logout", width="stretch"):
            st.session_state.pop("_pfbench_user", None)
            st.session_state.pop("_pfbench_role", None)
            st.session_state.pop("_pfbench_auth_version", None)
            reset_workspace_state()
            st.rerun()
        with st.expander("修改我的密码", expanded=False):
            with st.form("pfbench_change_password"):
                _pw_old = st.text_input("当前密码", type="password", key="pw_old")
                _pw_new = st.text_input("新密码（至少 8 位）", type="password", key="pw_new")
                _pw_confirm = st.text_input("确认新密码", type="password", key="pw_confirm")
                _pw_submit = st.form_submit_button("更新密码", width="stretch")
            if _pw_submit:
                _current_user = str(st.session_state.get("_pfbench_user"))
                try:
                    _check = auth.authenticate(_current_user, _pw_old)
                    if _check is None:
                        st.error("当前密码不正确。")
                    elif str(_pw_new) != str(_pw_confirm):
                        st.error("两次输入的新密码不一致。")
                    elif len(str(_pw_new)) < 8:
                        st.error("新密码长度至少为 8 位。")
                    else:
                        auth.set_password(_current_user, _pw_new)
                        _fresh = auth.authenticate(_current_user, _pw_new)
                        if _fresh:
                            st.session_state["_pfbench_auth_version"] = _fresh.get("session_version", "")
                        st.success("密码已更新；其他会话将失效。")
                except ValueError as _exc:
                    st.error(str(_exc))
        if st.session_state.get("_pfbench_role") == "admin":
            with st.expander("用户管理"):
                try:
                    _users = auth.list_users()
                except auth.AuthStoreError as _exc:
                    st.error(str(_exc))
                    _users = []
                for _u in _users:
                    st.caption(f"{_u['username']} · {_u['role']}")
                with st.form("pfbench_add_user"):
                    _nu = st.text_input("新用户名", key="new_user_name")
                    _np = st.text_input("初始密码（至少 8 位）", type="password", key="new_user_pass")
                    _nr = st.selectbox("角色", auth.ROLES, index=1, key="new_user_role")
                    _add = st.form_submit_button("创建用户")
                if _add:
                    try:
                        auth.create_user(_nu, _np, role=_nr)
                        st.success("用户已创建")
                        st.rerun()
                    except ValueError as _exc:
                        st.error(str(_exc))

    projects = list_projects()
    names = [p.name for p in projects]
    _pending_project = st.session_state.pop("_pending_project_select", None)
    if names:
        if _pending_project == "__CLEAR__":
            st.session_state.pop("sel_project", None)
            cur = names.index(ss.path.name) if ss.path and ss.path.name in names else 0
            sel = st.selectbox("打开工程", names, index=cur, key="sel_project")
        elif _pending_project in names:
            st.session_state["sel_project"] = _pending_project
            sel = st.selectbox("打开工程", names, key="sel_project")
        else:
            cur = names.index(ss.path.name) if ss.path and ss.path.name in names else 0
            sel = st.selectbox("打开工程", names, index=cur, key="sel_project")
        c1, c2 = st.columns(2)
        if c1.button("打开", width="stretch"):
            if load_project(WORKSPACE / sel):
                st.rerun()
        if c2.button("删除", width="stretch", disabled=not can_edit()):
            st.session_state["_pending_delete_project"] = sel
            st.rerun()
        _delete_target = st.session_state.get("_pending_delete_project")
        if _delete_target in names:
            st.warning(f"确认删除工程「{_delete_target}」？该操作不可撤销。")
            _dc1, _dc2 = st.columns(2)
            if _dc1.button("确认删除", key="confirm_delete_project", disabled=not can_edit()):
                import shutil
                try:
                    shutil.rmtree(WORKSPACE / _delete_target)
                except OSError as _exc:
                    st.error(f"删除工程失败：{_exc}")
                else:
                    st.session_state.pop("_pending_delete_project", None)
                    st.session_state["_pending_project_select"] = "__CLEAR__"
                    if ss.path and ss.path.name == _delete_target:
                        ss.project = ss.path = ss.tables = None
                        st.session_state.pop("sel_case", None)
                    st.rerun()
            if _dc2.button("取消删除", key="cancel_delete_project"):
                st.session_state.pop("_pending_delete_project", None)
                st.rerun()

    with st.expander("＋ 新建工程", expanded=not names):
        new_name = st.text_input("工程名称", value=f"新建工程 {len(names) + 1}", key="new_name")
        tpl = st.selectbox("起始模板", list(templates.BUILDERS), index=2, key="new_tpl")
        if st.button("创建工程", type="primary", width="stretch", disabled=not can_edit()):
            if create_project(new_name, tpl):
                st.rerun()

    if project is not None:
        st.divider()
        st.markdown("#### 算例")
        case_names = [c.get("name", f"算例 {i+1}") for i, c in enumerate(project.cases)]
        _pending_case = st.session_state.pop("_pending_case_select", None)
        if _pending_case in case_names:
            st.session_state["sel_case"] = _pending_case
            cur_case = st.selectbox("当前算例", case_names, key="sel_case")
        else:
            _case_index = min(project.active_case, len(case_names) - 1)
            cur_case = st.selectbox("当前算例", case_names,
                                    index=_case_index,
                                    key="sel_case")
        idx = case_names.index(cur_case)
        if int(idx) != int(project.active_case):
            project.active_case = int(idx)
            reset_result_state()
        with st.expander("算例管理"):
            nn = st.text_input("新算例名称", value=f"算例 {len(project.cases) + 1}", key="case_new_name")
            if st.button("新建算例", width="stretch", disabled=not can_edit()):
                _old_cases = copy.deepcopy(project.cases)
                _old_active = project.active_case
                project.cases.append({**DEFAULT_CASE, "name": nn})
                project.active_case = len(project.cases) - 1
                if save_project():
                    st.session_state["_pending_case_select"] = nn
                    reset_result_state()
                    st.rerun()
                else:
                    project.cases = _old_cases
                    project.active_case = _old_active
            if len(project.cases) > 1 and st.button("删除当前算例", width="stretch", disabled=not can_edit()):
                _old_cases = copy.deepcopy(project.cases)
                _old_active = project.active_case
                project.cases.pop(idx)
                project.active_case = 0
                if save_project():
                    st.session_state["_pending_case_select"] = project.cases[0].get("name", "默认算例")
                    reset_result_state()
                    st.rerun()
                else:
                    project.cases = _old_cases
                    project.active_case = _old_active
        st.divider()
        if st.button("💾 保存工程", width="stretch", disabled=not can_edit()):
            if save_project():
                st.success("工程已保存")
        st.caption(f"路径：{ss.path}")

    st.divider()
    st.caption("说明：本平台使用 pandapower（BSD-3）作为计算内核，"
               "独立于任何商业软件，结果仅供学习与研究参考。")


# ----------------------------------------------------------------------------- 欢迎页
if project is None:
    render_welcome()
    st.stop()


# ----------------------------------------------------------------------------- 主界面
p = project
try:
    solver_adapter.set_current_project(getattr(p, "name", ""))
except Exception:
    pass
case = p.case
try:
    solver_adapter.set_current_case(case.get("name"))
except Exception:
    pass
# ----------------------------------------------------------------------------- 标题与工作台
tabs = st.tabs(["工作台", "建模", "计算", "结果", "单线图", "地理", "报告", "高级分析", "新能源接入", "导入导出", "日志"])


# ----------------------------------------------------------------------------- 工作台
with tabs[0]:
    render_dashboard(p, case, ss)


# ----------------------------------------------------------------------------- 建模
with tabs[1]:
    st.subheader("元件建模")
    st.caption("表格可直接编辑、增删行；母线编号即元件编号，其他元件通过编号引用母线。改完点“应用修改”。")

    keys = ["bus", "line", "trafo", "load", "gen", "sgen", "ext_grid", "shunt", "switch", "storage", "charging"]
    el_names = [f"{ELEMENT_LABELS[k]}（{len(ss.tables[k])}）" for k in keys]
    sel_name = st.radio("元件类型", el_names, horizontal=True, key="el_type")
    sel_key = keys[el_names.index(sel_name)]

    schema = SCHEMAS[sel_key]
    df = ss.tables[sel_key]
    cfg = {}
    for col, label, typ, default, _ro in schema:
        if typ == "float":
            cfg[col] = st.column_config.NumberColumn(label, format="%.4f")
        elif typ == "int":
            cfg[col] = st.column_config.NumberColumn(label, format="%d", step=1)
        elif typ == "bool":
            cfg[col] = st.column_config.CheckboxColumn(label)
        elif typ.startswith("choice:"):
            cfg[col] = st.column_config.SelectboxColumn(label, options=typ.split(":", 1)[1].split("/"))
        else:
            cfg[col] = st.column_config.TextColumn(label)

    edited = st.data_editor(df, num_rows="dynamic", column_config=cfg,
                            width="stretch", height=380, key=f"editor_{sel_key}",
                            disabled=not can_edit())
    if not edited.equals(df):
        ss.tables[sel_key] = edited
        ss.dirty = True

    c1, c2, c3 = st.columns([1.2, 1, 2])
    if c1.button("✅ 应用修改并重建电网", type="primary", width="stretch", disabled=not can_edit()):
        errs = validate_tables(ss.tables)
        if errs:
            for e in errs:
                st.error(e)
        else:
            try:
                new_net = build_net(ss.tables, name=p.name)
                _old_net = p.net
                p.net = new_net
                if save_project():
                    reset_result_state()
                    st.success("电网已重建并保存。")
                else:
                    p.net = _old_net
            except Exception as exc:  # noqa: BLE001
                st.error(f"重建失败：{exc}")
    if c2.button("↩ 重置本表", width="stretch"):
        ss.tables[sel_key] = p.tables()[sel_key]
        st.rerun()
    with c3:
        st.markdown("<p class='small-note'>提示：新增行时编号会自动补在末尾；删除母线前请先删除引用它的线路/负荷。</p>",
                    unsafe_allow_html=True)

    st.divider()
    st.subheader("元件统计")
    stats = pd.DataFrame({"元件": [ELEMENT_LABELS[k] for k in keys],
                          "数量": [len(ss.tables[k]) for k in keys]})
    st.dataframe(stats, hide_index=True, width="stretch", height=320)


# ----------------------------------------------------------------------------- 计算
with tabs[2]:
    if ss.flash:
        (st.success if (ss.result and ss.result.get("ok")) else st.error)(ss.flash)
        ss.flash = None
    st.subheader("计算设置")
    calc = case.get("calc", "loadflow")
    calc_keys = list(CALC_LABELS)
    calc_names = [CALC_LABELS[k] for k in calc_keys]
    calc_name = st.selectbox("计算类型", calc_names, index=calc_keys.index(calc), key="calc_type")
    calc_label = calc_keys[calc_names.index(calc_name)]

    algo = case.get("algorithm", "nr")
    init = case.get("init", "auto")
    tmodel = case.get("trafo_model", "t")
    tol = float(case.get("tolerance_mva", 1e-8))
    maxit = int(case.get("max_iteration", 30))
    angles = bool(case.get("calculate_voltage_angles", True))
    fault = case.get("sc_fault", "3ph")
    sc_case = case.get("sc_case", "max")
    ip = bool(case.get("sc_ip", False))
    ith = bool(case.get("sc_ith", False))

    with st.form("calc_form"):
        if calc_label == "loadflow":
            c1, c2, c3 = st.columns(3)
            algo = c1.selectbox("算法", ["nr", "bfsw", "gs", "iwamoto_nr", "fdbx"],
                                index=["nr", "bfsw", "gs", "iwamoto_nr", "fdbx"].index(case.get("algorithm", "nr")),
                                help="nr 牛顿-拉夫逊；bfsw 前推回代；fdbx 快速解耦")
            _init_opts = ["auto", "flat", "dc", "results"]
            _tmodel_opts = ["t", "pi"]
            init = c2.selectbox("初值", _init_opts,
                                index=_init_opts.index(init) if init in _init_opts else 0)
            tmodel = c3.selectbox("变压器模型", _tmodel_opts,
                                  index=_tmodel_opts.index(tmodel) if tmodel in _tmodel_opts else 0)
            c4, c5, c6 = st.columns(3)
            tol = c4.number_input("收敛精度(MVA)", value=float(case.get("tolerance_mva", 1e-8)),
                                  format="%.1e", min_value=1e-12, max_value=1.0)
            maxit = c5.number_input("最大迭代次数", value=int(case.get("max_iteration", 30)), min_value=1, max_value=200)
            angles = c6.checkbox("计算电压相角", value=bool(case.get("calculate_voltage_angles", True)))
        elif calc_label == "shortcircuit":
            c1, c2, c3, c4 = st.columns(4)
            fault_names = ["三相短路", "两相短路", "单相接地"]
            fault_codes = ["3ph", "2ph", "1ph"]
            fn = c1.selectbox("故障类型", fault_names, index=fault_codes.index(fault))
            fault = fault_codes[fault_names.index(fn)]
            sc_names = ["最大短路电流", "最小短路电流"]
            scn = c2.selectbox("计算场景", sc_names, index=sc_names.index("最大短路电流" if sc_case == "max" else "最小短路电流"))
            sc_case = "max" if scn == sc_names[0] else "min"
            ip = c3.checkbox("计算冲击电流 ip", value=bool(case.get("sc_ip", False)))
            ith = c4.checkbox("计算热稳定电流 ith", value=bool(case.get("sc_ith", False)))
        else:
            st.caption("最优潮流使用 pandapower 内建 OPF（基于 PYPOWER），以发电成本最小为目标。")

        c1, c2, c3 = st.columns(3)
        vmin = c1.number_input("电压下限(p.u.)", value=float(case.get("min_vm_pu", 0.95)), step=0.01, format="%.3f")
        vmax = c2.number_input("电压上限(p.u.)", value=float(case.get("max_vm_pu", 1.05)), step=0.01, format="%.3f")
        limb = c3.number_input("负载率上限(%)", value=float(case.get("max_loading_percent", 100.0)), step=5.0)

        submitted = st.form_submit_button("保存设置", width="content", disabled=not can_edit())

    _settings = {
        "calc": calc_label,
        "algorithm": algo if calc_label == "loadflow" else case.get("algorithm", "nr"),
        "init": init if calc_label == "loadflow" else case.get("init", "auto"),
        "trafo_model": tmodel if calc_label == "loadflow" else case.get("trafo_model", "t"),
        "tolerance_mva": tol if calc_label == "loadflow" else case.get("tolerance_mva", 1e-8),
        "max_iteration": maxit if calc_label == "loadflow" else case.get("max_iteration", 30),
        "calculate_voltage_angles": angles if calc_label == "loadflow" else True,
        "sc_fault": fault if calc_label == "shortcircuit" else case.get("sc_fault", "3ph"),
        "sc_case": sc_case if calc_label == "shortcircuit" else case.get("sc_case", "max"),
        "sc_ip": ip if calc_label == "shortcircuit" else False,
        "sc_ith": ith if calc_label == "shortcircuit" else False,
        "min_vm_pu": vmin, "max_vm_pu": vmax, "max_loading_percent": limb,
    }
    _previous_case = copy.deepcopy(case)
    if any(case.get(k) != v for k, v in _settings.items()):
        case.update(_settings)
        reset_result_state()
    if submitted:
        if save_project():
            st.success("设置已保存")
        else:
            case.clear()
            case.update(_previous_case)

    st.divider()
    c1, c2 = st.columns([1, 3])
    if c1.button("▶ 开始计算", type="primary", width="stretch"):
        with st.spinner("求解中…"):
            res = engine.run_calculation(p.net, case)
        ss.result = res
        ss.diagram = None
        ss.summary = engine.summary(p.net) if res["ok"] else None
        ss.flash = (f"{res['calc_label']}完成，用时 {res['seconds']:.3f} s" if res["ok"]
                    else f"计算失败：{res['message']}")
        st.rerun()
    with c2:
        if ss.result:
            st.info(f"最近一次：{ss.result['calc_label']} · {ss.result['message']} · "
                    f"{ss.result['seconds']:.3f} s · {ss.result['time']}")

    if engine.has_results(p.net):
        st.subheader("求解摘要")
        s = engine.summary(p.net)
        cols = st.columns(4)
        cols[0].metric("网损(MW)", s.get("网损(MW)", "—"))
        cols[1].metric("网损率(%)", s.get("网损率(%)", "—"))
        cols[2].metric("最低电压", s.get("最低电压(p.u.)", "—"))
        cols[3].metric("最大负载率(%)", s.get("最大负载率(%)", "—"))


# ----------------------------------------------------------------------------- 结果
with tabs[3]:
    if not engine.has_results(p.net):
        st.info("尚无计算结果，请先在「计算」页运行。")
    else:
        vio = engine.violations(p.net, case)
        st.subheader("越限汇总")
        if len(vio):
            st.dataframe(vio, hide_index=True, width="stretch",
                         height=min(360, 60 + 35 * len(vio)))
        elif case.get("calc") == "shortcircuit":
            st.info("短路计算不进行电压/负载率越限判定；请在「结果」页查看各母线短路电流。")
        else:
            st.success("未发现电压或负载率越限。")

        st.subheader("明细结果")
        tables = engine.result_tables(p.net)
        names = {"bus": "母线", "line": "线路", "trafo": "变压器",
                 "load": "负荷", "gen": "发电机", "sgen": "新能源",
                 "ext_grid": "外部电网", "storage": "储能"}
        avail = [(k, names[k]) for k in names if k in tables and len(tables[k])]
        if avail:
            res_names = [names[k] for k, _ in avail]
            rn = st.radio("结果表", res_names, horizontal=True, key="res_tab")
            r = [k for k, _ in avail][res_names.index(rn)]
            df = tables[r]
            cfg = {c: st.column_config.NumberColumn(c, format="%.4f")
                   for c in df.columns if pd.api.types.is_float_dtype(df[c])}
            st.dataframe(df, hide_index=True, width="stretch", height=430, column_config=cfg)
            st.download_button("下载该表 CSV", df.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"{names[r]}_结果.csv", mime="text/csv")
            if r == "bus" and "电压(p.u.)" in df.columns and len(df):
                st.caption("母线电压分布（p.u.）")
                st.bar_chart(df.set_index("名称")["电压(p.u.)"], color="#3CE6FF", height=260)
            elif r == "line" and "负载率(%)" in df.columns and len(df):
                st.caption("线路负载率（%）")
                st.bar_chart(df.set_index("名称")["负载率(%)"], color="#FFC857", height=260)


# ----------------------------------------------------------------------------- 单线图
with tabs[4]:
    st.subheader("单线图")
    st.caption("母线按电压着色（红=低、绿=高）；负荷为红色三角，发电机为绿色 G，外部电网为深色方块。")
    c1, c2 = st.columns([1, 3])
    if c1.button("🖼 生成单线图", type="primary", width="stretch"):
        with st.spinner("绘制中…"):
            ss.diagram = diagram.render(p.net, OUTPUT / f"{safe_name(p.name)}.png",
                                        title=p.name, show_names=True)
    if ss.diagram and Path(ss.diagram).exists():
        st.image(str(ss.diagram), width="stretch")
        st.download_button("下载 PNG", Path(ss.diagram).read_bytes(),
                           file_name=Path(ss.diagram).name, mime="image/png")


# ----------------------------------------------------------------------------- 报告
with tabs[6]:
    st.subheader("报告导出")
    st.caption("报告包含：工程信息、系统概览、越限汇总、母线/线路/变压器结果，单线图可选嵌入 HTML。")
    if not engine.has_results(p.net):
        st.warning("建议先运行一次计算再导出，否则报告只有工程信息。")
    c1, c2 = st.columns(2)
    if c1.button("📊 生成 Excel 报告", width="stretch"):
        path = report.export_excel(p, OUTPUT / f"{safe_name(p.name)}.xlsx", ss.result, ss.ts_result)
        ss["xlsx_path"] = str(path)
        st.success(f"已生成：{path}")
    if c2.button("🌐 生成 HTML 报告", width="stretch"):
        img = ss.diagram
        if not img or not Path(img).exists():
            img = diagram.render(p.net, OUTPUT / f"{safe_name(p.name)}.png", title=p.name)
            ss.diagram = img
        path = report.export_html(p, OUTPUT / f"{safe_name(p.name)}.html", ss.result, img, ss.ts_result)
        ss["html_path"] = str(path)
        st.success(f"已生成：{path}")

    if ss.get("xlsx_path") and Path(ss["xlsx_path"]).exists():
        st.download_button("⬇ 下载 Excel", Path(ss["xlsx_path"]).read_bytes(),
                           file_name=Path(ss["xlsx_path"]).name,
                           mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    if ss.get("html_path") and Path(ss["html_path"]).exists():
        st.download_button("⬇ 下载 HTML", Path(ss["html_path"]).read_bytes(),
                           file_name=Path(ss["html_path"]).name, mime="text/html")

    st.divider()
    st.markdown(f"<p class='small-note'>输出目录：{OUTPUT}</p>", unsafe_allow_html=True)

# ----------------------------------------------------------------------------- 地理接线图
with tabs[5]:
    st.subheader("地理接线图")
    st.caption("优先使用母线的经纬度坐标；无坐标时自动生成示意布局。可导入坐标 CSV 或导出 GeoJSON。")

    c1, c2, c3 = st.columns([1, 1, 2])
    if c1.button("🖼 生成地理接线图", type="primary", width="stretch"):
        with st.spinner("绘制中…"):
            ss.geo_path = geo.render(p.net, OUTPUT / f"{safe_name(p.name)}_geo.png", p.name)
    if c2.button("🌐 导出 GeoJSON", width="stretch"):
        ss.geojson_path = geo.export_geojson(p.net, OUTPUT / f"{safe_name(p.name)}.geojson")
        st.success(f"已导出：{Path(ss.geojson_path).name}")

    up = st.file_uploader("导入母线坐标 CSV（列：母线编号, 纬度, 经度）", type=["csv"], key="geo_csv", disabled=not can_edit())
    if up is not None:
        try:
            _geo_old_net = copy.deepcopy(p.net)
            df_coord = pd.read_csv(up)
            ok, skip = geo.set_geodata_from_frame(p.net, df_coord)
            if save_project():
                ss.geo_path = None
                st.success(f"已写入 {ok} 个母线坐标，跳过 {skip} 行。请重新生成地理图。")
            else:
                p.net = _geo_old_net
        except Exception as exc:  # noqa: BLE001
            st.error(f"坐标导入失败：{exc}")

    if ss.geojson_path and Path(ss.geojson_path).exists():
        st.download_button("⬇ 下载 GeoJSON", Path(ss.geojson_path).read_bytes(),
                           file_name=Path(ss.geojson_path).name, mime="application/geo+json")

    if ss.geo_path and Path(ss.geo_path).exists():
        st.image(str(ss.geo_path), width="stretch")
        st.download_button("⬇ 下载 PNG", Path(ss.geo_path).read_bytes(),
                           file_name=Path(ss.geo_path).name, mime="image/png")


# ----------------------------------------------------------------------------- 高级分析
with tabs[7]:
    render_advanced_panel(p, case, ss, OUTPUT)

# ----------------------------------------------------------------------------- 新能源接入
with tabs[8]:
    render_renewable_panel(p, case, ss, OUTPUT)

# ----------------------------------------------------------------------------- 导入导出
with tabs[9]:
    render_io_panel(p, ss, OUTPUT)

with tabs[10]:
    render_log_panel()
