# -*- coding: utf-8 -*-
"""电力系统仿真工作台 —— Streamlit 主界面。"""
from __future__ import annotations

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

from pfbench import (APP_NAME, __version__, compare, diagram, engine, geo, io_formats,  # noqa: E402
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
from ui.session import _init_state, can_edit, create_project, load_project, save_project
from ui.formatting import num_fmt
from ui.io_panel import render_io_panel
from ui.log_panel import render_log_panel
from ui.advanced_panel import render_advanced_panel

OUTPUT = OUTPUT_DIR
OUTPUT.mkdir(parents=True, exist_ok=True)
setup_logging()
new_request_id("ui")
_LOGGER = logging.getLogger("pfbench.ui")

st.set_page_config(page_title=APP_NAME, page_icon="⚡", layout="wide",
                   initial_sidebar_state="expanded")

st.markdown("""
<style>
.block-container{padding-top:2.2rem;padding-bottom:3rem;max-width:1500px}
h1,h2,h3{color:#1f3b57}
div[data-testid="stMetricValue"]{font-size:1.45rem}
.small-note{color:#6b7785;font-size:12.5px}
</style>
""", unsafe_allow_html=True)


# ----------------------------------------------------------------------------- 访问控制
_AUTH_ON = auth.auth_required()
if _AUTH_ON and not st.session_state.get("_pfbench_user"):
    st.markdown("## 用户登录")
    st.caption("该界面已启用多用户认证；请使用管理员分配的本地用户名和密码登录。")
    with st.form("pfbench_login"):
        _user = st.text_input("用户名", key="login_user")
        _pass = st.text_input("密码", type="password", key="login_pass")
        _submitted = st.form_submit_button("登录")
    if _submitted:
        _rec = auth.authenticate(_user, _pass)
        if _rec:
            st.session_state["_pfbench_user"] = _rec["username"]
            st.session_state["_pfbench_role"] = _rec["role"]
            st.rerun()
        else:
            st.error("用户名或密码错误。")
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


# ----------------------------------------------------------------------------- 状态






_init_state()
ss = st.session_state
project: Project | None = ss.project


# ----------------------------------------------------------------------------- 侧栏
with st.sidebar:
    st.markdown(f"## ⚡ {APP_NAME}")
    st.caption(f"v{__version__} · pandapower 计算内核")
    if _AUTH_ON and st.session_state.get("_pfbench_user"):
        st.caption(f"用户：{st.session_state.get('_pfbench_user')} · 角色：{st.session_state.get('_pfbench_role')}")
        if st.button("退出登录", key="ui_logout", use_container_width=True):
            st.session_state.pop("_pfbench_user", None)
            st.session_state.pop("_pfbench_role", None)
            st.rerun()
        if st.session_state.get("_pfbench_role") == "admin":
            with st.expander("用户管理"):
                for _u in auth.list_users():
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
    if names:
        cur = names.index(ss.path.name) if ss.path and ss.path.name in names else 0
        sel = st.selectbox("打开工程", names, index=cur, key="sel_project")
        c1, c2 = st.columns(2)
        if c1.button("打开", use_container_width=True):
            load_project(WORKSPACE / sel)
            st.rerun()
        if c2.button("删除", use_container_width=True, disabled=not can_edit()):
            import shutil
            shutil.rmtree(WORKSPACE / sel, ignore_errors=True)
            if ss.path and ss.path.name == sel:
                ss.project = ss.path = ss.tables = None
            st.rerun()

    with st.expander("＋ 新建工程", expanded=not names):
        new_name = st.text_input("工程名称", value=f"新建工程 {len(names) + 1}", key="new_name")
        tpl = st.selectbox("起始模板", list(templates.BUILDERS), index=2, key="new_tpl")
        if st.button("创建工程", type="primary", use_container_width=True, disabled=not can_edit()):
            create_project(new_name, tpl)
            st.rerun()

    if project is not None:
        st.divider()
        st.markdown("#### 算例")
        case_names = [c.get("name", f"算例 {i+1}") for i, c in enumerate(project.cases)]
        cur_case = st.selectbox("当前算例", case_names,
                                index=min(project.active_case, len(case_names) - 1),
                                key="sel_case")
        idx = case_names.index(cur_case)
        project.active_case = int(idx)
        with st.expander("算例管理"):
            nn = st.text_input("新算例名称", value=f"算例 {len(project.cases) + 1}", key="case_new_name")
            if st.button("新建算例", use_container_width=True, disabled=not can_edit()):
                project.cases.append({**DEFAULT_CASE, "name": nn})
                project.active_case = len(project.cases) - 1
                save_project()
                st.rerun()
            if len(project.cases) > 1 and st.button("删除当前算例", use_container_width=True, disabled=not can_edit()):
                project.cases.pop(idx)
                project.active_case = 0
                save_project()
                st.rerun()
        st.divider()
        if st.button("💾 保存工程", use_container_width=True, disabled=not can_edit()):
            save_project()
            st.success("工程已保存")
        st.caption(f"路径：{ss.path}")

    st.divider()
    st.caption("说明：本平台使用 pandapower（BSD-3）作为计算内核，"
               "独立于任何商业软件，结果仅供学习与研究参考。")


# ----------------------------------------------------------------------------- 欢迎页
if project is None:
    st.title(f"⚡ {APP_NAME}")
    st.markdown("基于 **pandapower** 的独立电力系统仿真平台：建电网、跑潮流/短路/最优潮流、出单线图与报告。")
    cols = st.columns(4)
    for col, (icon, title, desc) in zip(cols, [
        ("🧩", "图形化建模", "母线、线路、变压器、负荷、发电机、外部电网、并联补偿、开关"),
        ("⚙️", "三种计算", "牛顿-拉夫逊潮流、IEC 60909 短路、最优潮流"),
        ("📊", "结果与越限", "母线电压、支路负载率、电压/过载越限清单"),
        ("📄", "单线图与报告", "电压着色单线图，Excel / HTML 报告一键导出"),
    ]):
        with col:
            st.markdown(f"### {icon} {title}")
            st.caption(desc)
    st.divider()
    st.info("请在左侧「新建工程」中选择模板（推荐 **IEEE 9 节点**）开始，或打开已有工程。")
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
st.title(f"⚡ {p.name}")
st.caption(f"算例：{case.get('name')} · {CALC_LABELS.get(case.get('calc'), '')} · "
           f"模板工程创建于 {p.created}")

tabs = st.tabs(["概览", "建模", "计算", "结果", "单线图", "地理", "报告", "高级分析", "导入导出", "日志"])


# ----------------------------------------------------------------------------- 概览
with tabs[0]:
    s = ss.summary if ss.summary is not None else engine.summary(p.net)
    m = st.columns(5)
    m[0].metric("母线", s.get("母线", 0))
    m[1].metric("线路", s.get("线路", 0))
    m[2].metric("变压器", s.get("变压器", 0))
    m[3].metric("负荷总量", f"{s.get('负荷总量(MW)', 0):g} MW")
    m[4].metric("最大负载率", f"{s.get('最大负载率(%)', '—')} %" if "最大负载率(%)" in s else "—")
    if ss.flash:
        (st.success if (ss.result and ss.result.get("ok")) else st.error)(ss.flash)
        ss.flash = None

    left, right = st.columns([3, 2])
    with left:
        st.subheader("系统信息")
        info = pd.DataFrame({"指标": list(s.keys()), "数值": [str(v) for v in s.values()]})
        st.dataframe(info, hide_index=True, use_container_width=True, height=320)
    with right:
        st.subheader("快速操作")
        if st.button("▶ 运行当前算例", type="primary", use_container_width=True):
            with st.spinner("正在计算…"):
                res = engine.run_calculation(p.net, case)
            ss.result = res
            ss.summary = engine.summary(p.net) if res["ok"] else None
            ss.flash = (f"{res['calc_label']}完成，用时 {res['seconds']:.3f} s" if res["ok"]
                        else f"计算失败：{res['message']}")
            st.rerun()
        if ss.result:
            r = ss.result
            st.metric("上次求解用时", f"{r['seconds']:.3f} s")
            vio = engine.violations(p.net, case) if engine.has_results(p.net) else pd.DataFrame()
            st.metric("越限条数", len(vio))
        st.markdown("<p class='small-note'>提示：修改元件后需在「建模」页点击“应用修改”，"
                    "再运行计算。</p>", unsafe_allow_html=True)


# ----------------------------------------------------------------------------- 建模
with tabs[1]:
    st.subheader("元件建模")
    st.caption("表格可直接编辑、增删行；母线编号即元件编号，其他元件通过编号引用母线。改完点“应用修改”。")

    keys = ["bus", "line", "trafo", "load", "gen", "sgen", "ext_grid", "shunt", "switch", "storage"]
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
                            use_container_width=True, height=380, key=f"editor_{sel_key}")
    ss.tables[sel_key] = edited
    ss.dirty = True

    c1, c2, c3 = st.columns([1.2, 1, 2])
    if c1.button("✅ 应用修改并重建电网", type="primary", use_container_width=True, disabled=not can_edit()):
        errs = validate_tables(ss.tables)
        if errs:
            for e in errs:
                st.error(e)
        else:
            try:
                new_net = build_net(ss.tables, name=p.name)
                p.net = new_net
                ss.result = None
                ss.diagram = None
                ss.summary = None
                save_project()
                st.success("电网已重建并保存。")
            except Exception as exc:  # noqa: BLE001
                st.error(f"重建失败：{exc}")
    if c2.button("↩ 重置本表", use_container_width=True):
        ss.tables[sel_key] = p.tables()[sel_key]
        st.rerun()
    with c3:
        st.markdown("<p class='small-note'>提示：新增行时编号会自动补在末尾；删除母线前请先删除引用它的线路/负荷。</p>",
                    unsafe_allow_html=True)

    st.divider()
    st.subheader("元件统计")
    stats = pd.DataFrame({"元件": [ELEMENT_LABELS[k] for k in keys],
                          "数量": [len(ss.tables[k]) for k in keys]})
    st.dataframe(stats, hide_index=True, use_container_width=True, height=320)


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
    case["calc"] = calc_label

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
            init = c2.selectbox("初值", ["auto", "flat", "dc", "results"], index=0)
            tmodel = c3.selectbox("变压器模型", ["t", "pi"], index=0)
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

        submitted = st.form_submit_button("保存设置", use_container_width=False, disabled=not can_edit())

    if submitted:
        case.update({"algorithm": algo if calc_label == "loadflow" else case.get("algorithm", "nr"),
                     "init": init if calc_label == "loadflow" else case.get("init", "auto"),
                     "trafo_model": tmodel if calc_label == "loadflow" else case.get("trafo_model", "t"),
                     "tolerance_mva": tol if calc_label == "loadflow" else case.get("tolerance_mva", 1e-8),
                     "max_iteration": maxit if calc_label == "loadflow" else case.get("max_iteration", 30),
                     "calculate_voltage_angles": angles if calc_label == "loadflow" else True,
                     "sc_fault": fault if calc_label == "shortcircuit" else case.get("sc_fault", "3ph"),
                     "sc_case": sc_case if calc_label == "shortcircuit" else case.get("sc_case", "max"),
                     "sc_ip": ip if calc_label == "shortcircuit" else False,
                     "sc_ith": ith if calc_label == "shortcircuit" else False,
                     "min_vm_pu": vmin, "max_vm_pu": vmax, "max_loading_percent": limb})
        save_project()
        st.success("设置已保存")

    st.divider()
    c1, c2 = st.columns([1, 3])
    if c1.button("▶ 开始计算", type="primary", use_container_width=True):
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
            st.dataframe(vio, hide_index=True, use_container_width=True,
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
            st.dataframe(df, hide_index=True, use_container_width=True, height=430, column_config=cfg)
            st.download_button("下载该表 CSV", df.to_csv(index=False).encode("utf-8-sig"),
                               file_name=f"{names[r]}_结果.csv", mime="text/csv")


# ----------------------------------------------------------------------------- 单线图
with tabs[4]:
    st.subheader("单线图")
    st.caption("母线按电压着色（红=低、绿=高）；负荷为红色三角，发电机为绿色 G，外部电网为深色方块。")
    c1, c2 = st.columns([1, 3])
    if c1.button("🖼 生成单线图", type="primary", use_container_width=True):
        with st.spinner("绘制中…"):
            ss.diagram = diagram.render(p.net, OUTPUT / f"{safe_name(p.name)}.png",
                                        title=p.name, show_names=True)
    if ss.diagram and Path(ss.diagram).exists():
        st.image(str(ss.diagram), use_container_width=True)
        st.download_button("下载 PNG", Path(ss.diagram).read_bytes(),
                           file_name=Path(ss.diagram).name, mime="image/png")


# ----------------------------------------------------------------------------- 报告
with tabs[6]:
    st.subheader("报告导出")
    st.caption("报告包含：工程信息、系统概览、越限汇总、母线/线路/变压器结果，单线图可选嵌入 HTML。")
    if not engine.has_results(p.net):
        st.warning("建议先运行一次计算再导出，否则报告只有工程信息。")
    c1, c2 = st.columns(2)
    if c1.button("📊 生成 Excel 报告", use_container_width=True):
        path = report.export_excel(p, OUTPUT / f"{safe_name(p.name)}.xlsx", ss.result, ss.ts_result)
        ss["xlsx_path"] = str(path)
        st.success(f"已生成：{path}")
    if c2.button("🌐 生成 HTML 报告", use_container_width=True):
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
    if c1.button("🖼 生成地理接线图", type="primary", use_container_width=True):
        with st.spinner("绘制中…"):
            ss.geo_path = geo.render(p.net, OUTPUT / f"{safe_name(p.name)}_geo.png", p.name)
    if c2.button("🌐 导出 GeoJSON", use_container_width=True):
        ss.geojson_path = geo.export_geojson(p.net, OUTPUT / f"{safe_name(p.name)}.geojson")
        st.success(f"已导出：{Path(ss.geojson_path).name}")

    up = st.file_uploader("导入母线坐标 CSV（列：母线编号, 纬度, 经度）", type=["csv"], key="geo_csv")
    if up is not None:
        try:
            df_coord = pd.read_csv(up)
            ok, skip = geo.set_geodata_from_frame(p.net, df_coord)
            save_project()
            ss.geo_path = None
            st.success(f"已写入 {ok} 个母线坐标，跳过 {skip} 行。请重新生成地理图。")
        except Exception as exc:  # noqa: BLE001
            st.error(f"坐标导入失败：{exc}")

    if ss.geojson_path and Path(ss.geojson_path).exists():
        st.download_button("⬇ 下载 GeoJSON", Path(ss.geojson_path).read_bytes(),
                           file_name=Path(ss.geojson_path).name, mime="application/geo+json")

    if ss.geo_path and Path(ss.geo_path).exists():
        st.image(str(ss.geo_path), use_container_width=True)
        st.download_button("⬇ 下载 PNG", Path(ss.geo_path).read_bytes(),
                           file_name=Path(ss.geo_path).name, mime="image/png")


# ----------------------------------------------------------------------------- 高级分析
with tabs[7]:
    render_advanced_panel(p, case, ss, OUTPUT)

# ----------------------------------------------------------------------------- 导入导出
with tabs[8]:
    render_io_panel(p, ss, OUTPUT)

with tabs[9]:
    render_log_panel()
