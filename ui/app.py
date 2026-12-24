# -*- coding: utf-8 -*-
"""电力系统仿真工作台 —— Streamlit 主界面。"""
from __future__ import annotations

import io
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
from pfbench.core import (DEFAULT_CASE, WORKSPACE, Project, list_projects,  # noqa: E402
                          safe_name, validate_tables, build_net)
from pfbench.labels import CALC_LABELS, ELEMENT_LABELS, SCHEMAS  # noqa: E402

OUTPUT = ROOT / "output"
OUTPUT.mkdir(parents=True, exist_ok=True)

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


# ----------------------------------------------------------------------------- 状态
def _init_state():
    ss = st.session_state
    ss.setdefault("project", None)
    ss.setdefault("path", None)
    ss.setdefault("tables", None)
    ss.setdefault("result", None)
    ss.setdefault("diagram", None)
    ss.setdefault("dirty", False)
    ss.setdefault("summary", None)
    ss.setdefault("flash", None)
    ss.setdefault("ts_result", None)
    ss.setdefault("n1_result", None)
    ss.setdefault("prot_result", None)
    ss.setdefault("cmp_result", None)
    ss.setdefault("geo_path", None)
    ss.setdefault("geojson_path", None)
    ss.setdefault("opt_result", None)
    ss.setdefault("eco_result", None)
    ss.setdefault("avc_result", None)
    ss.setdefault("pareto", None)
    ss.setdefault("pareto_eps", None)
    ss.setdefault("avc_ts", None)
    ss.setdefault("opf_result", None)
    ss.setdefault("socp_result", None)
    ss.setdefault("socp_verify", None)
    ss.setdefault("adapter_test", None)
    ss.setdefault("policy_replay_result", None)
    ss.setdefault("_new_pass_once", None)


def load_project(path: Path):
    p = Project.load(path)
    ss = st.session_state
    ss.project = p
    ss.path = Path(path)
    ss.tables = p.tables()
    ss.result = None
    ss.diagram = None
    ss.dirty = False
    ss.summary = None


def create_project(name: str, template: str):
    net = templates.BUILDERS[template]()
    p = Project.create(name, net)
    p.save(WORKSPACE / safe_name(name))
    load_project(p.path)
    st.session_state.result = None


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


def num_fmt(df, fmt: str = "%.2f"):
    """为浮点列生成统一的数字格式配置。"""
    return {c: st.column_config.NumberColumn(c, format=fmt)
            for c in df.columns if pd.api.types.is_float_dtype(df[c])}


def save_project():
    p = st.session_state.project
    if p is None:
        return
    p.save(st.session_state.path)


_init_state()
ss = st.session_state
project: Project | None = ss.project


# ----------------------------------------------------------------------------- 侧栏
with st.sidebar:
    st.markdown(f"## ⚡ {APP_NAME}")
    st.caption(f"v{__version__} · pandapower 计算内核")

    projects = list_projects()
    names = [p.name for p in projects]
    if names:
        cur = names.index(ss.path.name) if ss.path and ss.path.name in names else 0
        sel = st.selectbox("打开工程", names, index=cur, key="sel_project")
        c1, c2 = st.columns(2)
        if c1.button("打开", use_container_width=True):
            load_project(WORKSPACE / sel)
            st.rerun()
        if c2.button("删除", use_container_width=True):
            import shutil
            shutil.rmtree(WORKSPACE / sel, ignore_errors=True)
            if ss.path and ss.path.name == sel:
                ss.project = ss.path = ss.tables = None
            st.rerun()

    with st.expander("＋ 新建工程", expanded=not names):
        new_name = st.text_input("工程名称", value=f"新建工程 {len(names) + 1}", key="new_name")
        tpl = st.selectbox("起始模板", list(templates.BUILDERS), index=2, key="new_tpl")
        if st.button("创建工程", type="primary", use_container_width=True):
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
            if st.button("新建算例", use_container_width=True):
                project.cases.append({**DEFAULT_CASE, "name": nn})
                project.active_case = len(project.cases) - 1
                save_project()
                st.rerun()
            if len(project.cases) > 1 and st.button("删除当前算例", use_container_width=True):
                project.cases.pop(idx)
                project.active_case = 0
                save_project()
                st.rerun()
        st.divider()
        if st.button("💾 保存工程", use_container_width=True):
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

tabs = st.tabs(["概览", "建模", "计算", "结果", "单线图", "地理", "报告", "高级分析", "导入导出"])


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
    if c1.button("✅ 应用修改并重建电网", type="primary", use_container_width=True):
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

        submitted = st.form_submit_button("保存设置", use_container_width=False)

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
    sub = st.tabs(["时序仿真（8760h）", "N-1 扫描", "保护配合", "结果对比", "优化调度", "电压协调"])

    # ---------------- 时序
    with sub[0]:
        st.subheader("时序仿真")
        st.caption("按小时叠加负荷/光伏/风电曲线，逐时段做潮流，统计电量、网损与越限时长。")
        c1, c2, c3 = st.columns(3)
        hours_labels = ["24 小时（典型日）", "168 小时（一周）", "8760 小时（全年）"]
        hours_map = {hours_labels[0]: 24, hours_labels[1]: 168, hours_labels[2]: 8760}
        n_hours = hours_map[c1.selectbox("仿真时长", hours_labels, index=1, key="ts_hours")]
        step_h = c2.selectbox("时间步长(h)", [1, 2, 4, 6], index=2, key="ts_step")
        peak = c3.slider("负荷峰值系数", 0.8, 1.3, 1.0, 0.05)
        c4, c5, c6 = st.columns(3)
        valley = c4.slider("负荷谷值系数", 0.3, 0.9, 0.55, 0.05)
        pv_peak = c5.slider("光伏峰值系数", 0.0, 1.0, 0.6, 0.05)
        wind_peak = c6.slider("风电峰值系数", 0.0, 1.0, 0.4, 0.05)
        weekend = st.slider("周末负荷系数", 0.6, 1.0, 0.88, 0.02)
        use_storage = st.checkbox("启用储能削峰填谷（低充高放）",
                                  value=bool(len(p.net.storage)), key="ts_storage",
                                  disabled=len(p.net.storage) == 0)
        if len(p.net.storage) == 0:
            st.caption("当前工程无储能元件，可在「建模」页添加后再运行。")

        if n_hours == 8760 and step_h == 1:
            st.caption("⚠ 全年逐时约需数分钟；可把步长改为 2~6 小时显著加速（电量仍按步长折算）。")

        if st.button("▶ 运行时序仿真", type="primary", key="ts_run"):
            prof = timeseries.synthetic_profiles(n_hours, peak=peak, valley=valley,
                                                 weekend_factor=weekend,
                                                 pv_peak=pv_peak, wind_peak=wind_peak)
            bar = st.progress(0.0, text="准备中…")
            def _prog(i, t):
                bar.progress(min(1.0, i / max(1, t)), text=f"求解 {i}/{t} 时段")
            with st.spinner("时序计算中…"):
                ss.ts_result = timeseries.run_timeseries(p.net, prof, case, step_hours=step_h,
                                                         progress=_prog, storage_enabled=use_storage)
            bar.empty()
            st.rerun()

        ts_res = ss.ts_result
        if ts_res:
            st.divider()
            st_data = ts_res["stats"]
            m = st.columns(5)
            m[0].metric("总用电量(MWh)", f"{st_data['总用电量(MWh)']:,.0f}")
            m[1].metric("总网损(MWh)", f"{st_data['总网损(MWh)']:,.0f}")
            m[2].metric("网损率(%)", st_data["网损率(%)"])
            m[3].metric("最低电压(p.u.)", st_data["最低电压(p.u.)"])
            m[4].metric("越限时段", f"{st_data['电压越限时段']} / {st_data['过载时段']}")
            st.caption(f"有效时段 {st_data['有效时段']}，不收敛 {st_data['不收敛时段']}，"
                       f"耗时 {st_data['耗时(s)']} s")

            sm = ts_res["summary"].set_index("时间")
            st.markdown("**功率与网损曲线**")
            st.line_chart(sm[["负荷(MW)", "网损(MW)"]], height=260)
            st.markdown("**电压包络**")
            st.line_chart(sm[["最低电压(p.u.)", "最高电压(p.u.)"]], height=240)

            c1, c2 = st.columns(2)
            with c1:
                st.markdown("**负载率持续曲线**")
                st.line_chart(ts_res["duration"]["最大负载率(%)"], height=240)
            with c2:
                st.markdown("**逐时结果（前 200 行）**")
                _ts_show = ts_res["summary"].head(200)
                st.dataframe(_ts_show, hide_index=True, use_container_width=True, height=240,
                             column_config=num_fmt(_ts_show, "%.3f"))
            st.download_button("⬇ 下载逐时结果 CSV",
                               ts_res["summary"].to_csv(index=False).encode("utf-8-sig"),
                               file_name="时序结果.csv", mime="text/csv")

            if len(p.net.sgen):
                st.markdown("**新能源时序统计**")
                df_ts, tot_ts = renewable.from_timeseries(p.net, ts_res,
                                                          ts_res.get("step_hours", 1))
                if len(df_ts):
                    st.dataframe(df_ts, hide_index=True, use_container_width=True,
                                 column_config=num_fmt(df_ts, "%.1f"))
                st.caption("　".join(f"{k}：{v}" for k, v in tot_ts.items()))

            if ts_res.get("storage_stats"):
                st.markdown("**储能运行统计**")
                st.dataframe(pd.DataFrame([ts_res["storage_stats"]]), hide_index=True,
                             use_container_width=True)
                soc_df = ts_res.get("storage_soc")
                if soc_df is not None and len(soc_df):
                    st.line_chart(soc_df, height=220)

    # ---------------- N-1
    with sub[1]:
        st.subheader("N-1 静态安全扫描")
        st.caption("逐个停运线路/变压器（可选发电机），检查是否失负荷、电压越限或支路过载。")
        c1, c2, c3, c4 = st.columns(4)
        inc_gen = c1.checkbox("同时扫描发电机 N-1", value=False)
        inc_sgen = c2.checkbox("同时扫描新能源脱网", value=False)
        max_cases = c3.number_input("最多扫描数", 1, 2000, 300, 10)
        if c4.button("▶ 开始 N-1 扫描", type="primary", key="n1_run"):
            bar = st.progress(0.0, text="扫描中…")
            def _p(i, t):
                bar.progress(min(1.0, i / max(1, t)), text=f"故障 {i}/{t}")
            with st.spinner("N-1 扫描中…"):
                ss.n1_result = n1.n1_scan(p.net, case, include_gens=inc_gen,
                                          include_sgen=inc_sgen,
                                          max_cases=int(max_cases), progress=_p)
            bar.empty()
            st.rerun()

        n1r = ss.n1_result
        if n1r:
            st_data = n1r["stats"]
            m = st.columns(4)
            m[0].metric("扫描故障数", st_data["扫描故障数"])
            m[1].metric("收敛", st_data["收敛"])
            m[2].metric("不收敛/孤岛", st_data["不收敛/孤岛"])
            m[3].metric("严重故障", st_data["严重故障数"])
            st.caption(f"耗时 {st_data['耗时(s)']} s；按严重度排序，前几项即最需要关注的 N-1。")

            df_n1 = n1r["table"]
            st.dataframe(df_n1, hide_index=True, use_container_width=True, height=380,
                         column_config=num_fmt(df_n1))
            st.download_button("⬇ 下载 N-1 结果 CSV", df_n1.to_csv(index=False).encode("utf-8-sig"),
                               file_name="N1扫描结果.csv", mime="text/csv")

    # ---------------- 保护配合
    with sub[2]:
        st.subheader("过流保护配合校核")
        st.caption("按 IEC 60255 反时限曲线计算动作时间，校核上下级线路的时间级差。")
        c1, c2, c3, c4 = st.columns(4)
        curve_labels = [protection.CURVE_LABELS[c] for c in protection.CURVES]
        curve_label = c1.selectbox("曲线类型", curve_labels, key="prot_curve")
        curve = next(c for c in protection.CURVES if protection.CURVE_LABELS[c] == curve_label)
        tms = c2.number_input("基础时间倍数 TMS", 0.01, 5.0, 0.10, 0.01, format="%.2f")
        pickup = c3.number_input("定值倍数（×额定载流）", 1.0, 3.0, 1.2, 0.1)
        margin = c4.number_input("要求级差(s)", 0.1, 1.0, 0.3, 0.05)
        c5, c6 = st.columns(2)
        auto_grade = c5.checkbox("按距电源层级自动分级 TMS", value=True)
        grade_step = c6.number_input("每级递增比例", 0.1, 1.0, 0.5, 0.05, disabled=not auto_grade)

        if st.button("▶ 校验保护配合", type="primary", key="prot_run"):
            with st.spinner("计算短路电流并校核…"):
                ss.prot_result = protection.check_coordination(
                    p.net, case, pickup_factor=pickup, tms=tms, curve=curve,
                    safety_margin=margin, auto_grade=auto_grade, grade_step=grade_step)
            st.rerun()

        pr = ss.prot_result
        if pr:
            if not pr.get("ok"):
                st.error(pr.get("message", "校核失败"))
            else:
                st_data = pr["stats"]
                m = st.columns(4)
                m[0].metric("线路数", st_data["线路数"])
                m[1].metric("配合对", st_data["配合对"])
                m[2].metric("不满足", st_data["不满足"])
                m[3].metric("曲线/TMS", f"{curve} / {tms}")
                st.info(pr["message"])
                st.markdown("**线路整定表**")
                st.dataframe(pr["lines"], hide_index=True, use_container_width=True, height=260,
                             column_config=num_fmt(pr["lines"]))
                st.markdown("**配合校核**")
                if len(pr["pairs"]):
                    st.dataframe(pr["pairs"], hide_index=True, use_container_width=True, height=300,
                                 column_config=num_fmt(pr["pairs"]))
                    st.download_button("⬇ 下载配合校核 CSV",
                                       pr["pairs"].to_csv(index=False).encode("utf-8-sig"),
                                       file_name="保护配合校核.csv", mime="text/csv")

    # ---------------- 对比
    with sub[3]:
        st.subheader("两次计算对比")
        st.caption("选择另一个工程/算例，与当前工程的结果逐母线、逐支路比较。")
        others = [q for q in list_projects() if ss.path is None or q.name != ss.path.name]
        c1, c2, c3 = st.columns(3)
        cur_case_name = case.get("name", "当前算例")
        name_a = c1.text_input("A 名称", value=f"当前·{cur_case_name}")
        other_name = c2.selectbox("B 工程", [q.name for q in others] if others else ["（无其他工程）"])
        case_b_idx = 0
        if others:
            proj_b = Project.load(WORKSPACE / other_name)
            case_b_names = [x.get("name", f"算例{i+1}") for i, x in enumerate(proj_b.cases)]
            cb_name = c3.selectbox("B 算例", case_b_names)
            case_b_idx = case_b_names.index(cb_name)
        else:
            proj_b = None
            cb_name = ""

        if st.button("▶ 运行对比", type="primary", key="cmp_run", disabled=proj_b is None):
            with st.spinner("分别计算并对比…"):
                ss.cmp_result = compare.compare(
                    p.net, case, proj_b.net, proj_b.cases[case_b_idx],
                    name_a=name_a, name_b=f"{other_name}·{cb_name}")
            st.rerun()

        cr = ss.cmp_result
        if cr:
            if not cr.get("ok"):
                st.error(cr["message"])
            else:
                st.caption(cr["message"])
                st.markdown("**汇总指标**")
                st.dataframe(cr["summary"], hide_index=True, use_container_width=True,
                             column_config=num_fmt(cr["summary"]))
                st.markdown("**母线电压对比**")
                bus_df = cr["bus"]
                st.dataframe(bus_df, hide_index=True, use_container_width=True, height=280,
                             column_config=num_fmt(bus_df, "%.4f"))
                if len(bus_df):
                    top = bus_df.reindex(bus_df["Δ电压(p.u.)"].abs().sort_values(ascending=False).index).head(12)
                    st.bar_chart(top.set_index("名称")["Δ电压(p.u.)"], height=260)
                if len(cr["line"]):
                    st.markdown("**线路负载率对比**")
                    st.dataframe(cr["line"], hide_index=True, use_container_width=True, height=260,
                             column_config=num_fmt(cr["line"]))
                if len(cr["trafo"]):
                    st.markdown("**变压器负载率对比**")
                    st.dataframe(cr["trafo"], hide_index=True, use_container_width=True, height=220,
                             column_config=num_fmt(cr["trafo"]))


    # ---------------- 优化调度 + 经济性
    with sub[4]:
        st.subheader("储能优化调度（线性规划）")
        st.caption("以电价套利或削峰为目标，联合优化充放电与 SOC；并与无储能、阈值策略对比。")
        prof_opt = timeseries.synthetic_profiles(168)
        c1, c2, c3, c4 = st.columns(4)
        dur = c1.selectbox("优化时长(h)", [24, 168], index=0, key="opt_dur")
        step_o = c2.selectbox("步长(h)", [1, 2, 4], index=0, key="opt_step")
        obj_label = c3.selectbox("目标", ["电价套利", "削峰", "多目标"], key="opt_obj")
        grid_lim = c4.number_input("上网功率上限(MW，0=不限)", 0.0, 5000.0, 0.0, 10.0, key="opt_grid")
        c5, c6, c7 = st.columns(3)
        pk = c5.number_input("峰电价(元/kWh)", 0.0, 10.0, 1.0, 0.05, key="opt_pk")
        fl = c6.number_input("平电价(元/kWh)", 0.0, 10.0, 0.6, 0.05, key="opt_fl")
        vl = c7.number_input("谷电价(元/kWh)", 0.0, 10.0, 0.3, 0.05, key="opt_vl")
        c8, c9, c10, c11 = st.columns(4)
        w_pk = c8.number_input("削峰权重(元/MW)", 0.0, 100000.0, 3000.0, 500.0, key="opt_wpk")
        w_cy = c9.number_input("循环惩罚(元/MWh)", 0.0, 1000.0, 30.0, 5.0, key="opt_wcy")
        rolling = c10.checkbox("滚动优化", value=False, key="opt_roll")
        hz = c11.number_input("滚动窗口(h)", 6, 168, 24, 6, key="opt_hz", disabled=not rolling)
        mpc = st.checkbox("场景 MPC（每窗口 N 个场景，鲁棒决策）", value=False, key="opt_mpc")
        r1, r2, r3 = st.columns(3)
        risk_label = r1.selectbox("MPC 风险度量", ["最坏场景", "CVaR", "机会约束"], key="opt_risk")
        beta = r2.number_input("CVaR β", 0.5, 0.99, 0.90, 0.01, key="opt_beta")
        eps_chance = r3.number_input("机会约束 ε", 0.01, 0.5, 0.10, 0.01, key="opt_eps")
        c12, c13, c14 = st.columns(3)
        n_sc = c12.number_input("预测场景数", 1, 100, 20, 5, key="opt_nsc")
        robust = c13.checkbox("鲁棒削峰（最坏场景）", value=False, key="opt_robust")
        c15, c16 = st.columns(2)
        if c14.button("生成 Pareto 前沿（权重扫描）", key="opt_pareto"):
            with st.spinner("权重扫描中…"):
                ss.pareto = optimize.pareto_front(p.net, prof_opt.iloc[:dur], n_points=6,
                                                  step_hours=step_o)
            st.rerun()
        if c15.button("生成 ε-约束前沿", key="opt_pareto_eps"):
            with st.spinner("ε 扫描中…"):
                ss.pareto_eps = optimize.pareto_epsilon(p.net, prof_opt.iloc[:dur], n_points=6,
                                                        step_hours=step_o)
            st.rerun()

        q1, q2, q3, q4 = st.columns(4)
        milp_lim = q1.number_input("MILP 峰值限值(MW)", 0.0, 5000.0, 22.0, 1.0, key="opt_milp_lim")
        exp_price = q2.number_input("上网电价(元/kWh)", 0.0, 5.0, 0.2, 0.05, key="opt_exp")
        reduce_k = q3.number_input("MILP 场景削减 K", 2, 100, 8, 1, key="opt_redk")
        q4.write("")
        e1, e2, e3, e4 = st.columns(4)
        dc_lim = e1.checkbox("两阶段加入直流潮流约束", value=False, key="opt_dclim")
        ac_lim = e2.checkbox("两阶段加入交流可行性割", value=False, key="opt_aclim")
        ess_target = e3.number_input("场景削减目标 ESS（0=按 K）", 0.0, 100.0, 0.0, 0.5, key="opt_ess")
        bias_target = e4.number_input("削减均值偏差目标(%)", 0.0, 20.0, 1.0, 0.1, key="opt_bias")
        e5, e6 = st.columns(2)
        cvar_target = e5.number_input("削减 CVaR 偏差目标(%, 0=不限)", 0.0, 50.0, 0.0, 0.5, key="opt_cvar")
        tail_keep = e6.checkbox("尾部场景单独保留（CVaR 聚类）", value=False, key="opt_tail")
        o1, o2, o3, o4 = st.columns(4)
        ac_opf = o1.button("逐时段 AC-OPF", key="opt_acopf")
        ac_opf_soc = o2.button("跨时段 AC-OPF（SOC）", key="opt_acopfsoc")
        ac_opf_roll = o3.button("滚动 SOC-OPF", key="opt_acopfroll")
        term_soc = o4.number_input("末端SOC(%)", 0.0, 100.0, 20.0, 5.0, key="opt_termsoc")
        if ac_opf:
            with st.spinner("AC-OPF 逐时段求解中…"):
                ss.opf_result = network.ac_opf_dispatch(p.net, prof_opt.iloc[:dur], step_hours=step_o)
            st.rerun()
        if ac_opf_soc:
            with st.spinner("SOC 耦合 AC-OPF 求解中…"):
                ss.opf_result = network.ac_opf_soc(p.net, prof_opt.iloc[:dur], step_hours=step_o,
                                                   terminal_soc=term_soc)
            st.rerun()
        if ac_opf_roll:
            with st.spinner("滚动 SOC-OPF 求解中…"):
                ss.opf_result = network.ac_opf_soc_rolling(p.net, prof_opt.iloc[:dur],
                                                           horizon=int(hz), step=step_o,
                                                           step_hours=step_o,
                                                           terminal_soc=term_soc)
            st.rerun()
        dual_ck = st.checkbox("SDP 使用 SCS 并提取对偶下界", value=False, key="opt_dual")
        cert_ck = st.checkbox("导出对偶证书 JSON", value=False, key="opt_certfile")
        c_s1, c_s2, c_s3 = st.columns(3)
        if c_s1.button("多时段 SOCP（DistFlow）", key="opt_socp"):
            with st.spinner("SOCP 松弛求解中…"):
                ss.socp_result = socp.solve_distflow_socp(p.net, prof_opt.iloc[:dur],
                                                          step_hours=step_o,
                                                          terminal_soc=term_soc)
            st.rerun()
        if c_s2.button("环网 SDP 松弛", key="opt_sdp"):
            with st.spinner("SDP 松弛求解中…"):
                ss.socp_result = socp.solve_meshed_sdp(p.net, prof_opt.iloc[:dur],
                                                       step_hours=step_o,
                                                       terminal_soc=term_soc,
                                                       want_dual=bool(dual_ck or cert_ck),
                                                       cert_path=(r"D:\PandapowerPF\output\sdp_dual_cert.json" if cert_ck else None))
            st.rerun()
        if c_s3.button("多场景 SOCP 机会", key="opt_msocp"):
            sc_s = optimize.make_scenarios(prof_opt.iloc[:dur], n=max(2, int(n_sc)))
            with st.spinner("多场景 SOCP 求解中…"):
                ss.socp_result = socp.solve_multiscenario_socp(
                    p.net, sc_s, epsilon=eps_chance, import_limit_mw=float(milp_lim),
                    step_hours=step_o, terminal_soc=term_soc)
            st.rerun()
        try:
            _curpol = solver_adapter.get_effective_policy(getattr(p, "name", ""))
        except Exception:
            _curpol = {"prefer": "CLARABEL", "fallback": "SCS"}
        _prefs = ["CLARABEL", "SCS"]
        pp1, pp2 = st.columns(2)
        pol_pref_sel = pp1.selectbox("求解器策略-优先", _prefs,
                                     index=_prefs.index(_curpol.get("prefer", "CLARABEL")) if _curpol.get("prefer", "CLARABEL") in _prefs else 0,
                                     key="pol_pref")
        pol_fb_sel = pp2.selectbox("求解器策略-降级", _prefs,
                                   index=_prefs.index(_curpol.get("fallback", "SCS")) if _curpol.get("fallback", "SCS") in _prefs else 1,
                                   key="pol_fb")
        pp3, pp4 = st.columns(2)
        if pp3.button("保存当前工程求解器策略", key="pol_save"):
            solver_adapter.set_solver_policy(project=getattr(p, "name", ""),
                                             prefer=pol_pref_sel, fallback=pol_fb_sel,
                                             routes={"sdp": {"prefer": pol_pref_sel, "fallback": pol_fb_sel}})
            st.rerun()
        if pp4.button("清除当前工程策略", key="pol_clear"):
            solver_adapter.reset_solver_policy(project=getattr(p, "name", ""))
            st.rerun()
        if st.button("历史策略持续回放", key="pol_replay"):
            ss.policy_replay_result = solver_adapter.continuous_policy_replay()
            st.rerun()
        if ss.policy_replay_result:
            _rp = ss.policy_replay_result
            st.caption("历史回放：" + str({"ok": _rp.get("result", {}).get("ok"),
                                          "count": _rp.get("result", {}).get("count"),
                                          "report": _rp.get("report_path")}))
        pc1, pc2 = st.columns(2)
        if pc1.button("保存当前算例策略", key="pol_save_case"):
            solver_adapter.set_solver_policy(project=getattr(p, "name", ""),
                                             case=case.get("name"),
                                             prefer=pol_pref_sel, fallback=pol_fb_sel,
                                             routes={"sdp": {"prefer": pol_pref_sel, "fallback": pol_fb_sel}})
            st.rerun()
        if pc2.button("清除当前算例策略", key="pol_clear_case"):
            solver_adapter.reset_solver_policy(project=getattr(p, "name", ""),
                                               case=case.get("name"))
            st.rerun()
        pol_path = st.text_input("策略导出/导入路径", value=r"D:\PandapowerPF\output\solver_policy_export.json", key="pol_path")
        pol_imode = st.selectbox("导入模式", ["replace", "merge", "conflict"], key="pol_imode")
        pe1, pe2 = st.columns(2)
        if pe1.button("导出求解器策略", key="pol_export"):
            solver_adapter.export_solver_policy(pol_path)
            st.caption("已导出：" + pol_path)
        if ss.get("_new_pass_once"):
            st.warning("新口令（仅显示一次，请保存）：" + str(ss.get("_new_pass_once")))
            ss._new_pass_once = None
        try:
            st.caption("策略密钥：" + str(solver_adapter.get_policy_key_info()))
        except Exception:
            pass
        np_txt = st.text_input("密钥库新口令(空=随机)", value="", key="pol_newpass")
        if st.button("轮换密钥库口令", key="pol_rotate_pass"):
            try:
                _pr_ = solver_adapter.rotate_policy_key_passphrase(np_txt or None)
                ss._new_pass_once = _pr_.get("new_passphrase")
                st.rerun()
            except Exception as exc:
                st.warning("口令轮换失败：" + str(exc))
        nk_txt = st.text_input("策略新密钥(空=随机)", value="", key="pol_newkey")
        if st.button("轮换求解器策略密钥", key="pol_rotate"):
            try:
                solver_adapter.rotate_policy_key(nk_txt or None)
                st.caption("已轮换策略密钥")
                st.rerun()
            except Exception as exc:
                st.warning("轮换失败：" + str(exc))
        if pe2.button("导入求解器策略", key="pol_import"):
            try:
                _imp = solver_adapter.import_solver_policy(pol_path, mode=pol_imode)
                st.caption("已导入：" + pol_path + " · " + str(_imp.get("_import", {})))
            except Exception as exc:
                st.warning("导入失败：" + str(exc))
        try:
            st.caption("策略加载信息：" + str(solver_adapter.get_policy_load_info()))
        except Exception:
            pass
        if st.button("求解器适配自检", key="opt_adtest"):
            ss.adapter_test = {"probe": solver_adapter.probe_adapters(),
                               "selftest": solver_adapter.adapter_selftest(),
                               "compat": solver_adapter.compatibility_matrix(),
                               "replay": solver_adapter.run_migration_replay_tests()}
            st.rerun()
        if ss.adapter_test:
            at_ = ss.adapter_test
            st.caption("适配器探测：" + str(at_.get("probe")))
            st.caption("对偶自检：" + str(at_.get("selftest")))
            st.caption("兼容矩阵：" + str(at_.get("compat")))
            st.caption("迁移回放：" + str(at_.get("replay")))
            try:
                st.caption("策略回归：" + str(solver_adapter.run_policy_regression_tests()))
            except Exception:
                pass
        sp = ss.socp_result
        if sp:
            if not sp.get("ok"):
                st.warning(sp.get("message", "SOCP 不可用"))
            else:
                st.caption("　".join(f"{k}：{v}" for k, v in sp["stats"].items()))
                st.dataframe(sp["table"], hide_index=True, use_container_width=True)

        m1, m2 = st.columns(2)
        if m1.button("AC 校核 SOCP/SDP 调度", key="opt_acverify"):
            if ss.socp_result and ss.socp_result.get("ok"):
                target = ss.socp_result["stats"].get("目标值")
                with st.spinner("AC 潮流校核中…"):
                    ss.socp_verify = socp.verify_with_ac(
                        p.net, prof_opt.iloc[:dur], ss.socp_result["table"], sdp_cost=target,
                        lower_bound=ss.socp_result["stats"].get("对偶下界"))
            else:
                st.warning("请先求解 SOCP/SDP。")
            st.rerun()
        if m2.button("MISOCP 机会约束", key="opt_misocp"):
            sc_m = optimize.make_scenarios(prof_opt.iloc[:dur], n=max(2, int(n_sc)))
            with st.spinner("MISOCP 主问题+子问题求解中…"):
                ss.socp_result = socp.solve_misocp_chance(
                    p.net, sc_m, epsilon=eps_chance, import_limit_mw=float(milp_lim),
                    step_hours=step_o, terminal_soc=term_soc)
            st.rerun()
        if st.button("MISOCP 共享储能（联合 SOCP）", key="opt_misocp_shared"):
            sc_m = optimize.make_scenarios(prof_opt.iloc[:dur], n=max(2, int(n_sc)))
            with st.spinner("共享储能 MISOCP 求解中…"):
                ss.socp_result = socp.solve_misocp_shared(
                    p.net, sc_m, epsilon=eps_chance, import_limit_mw=float(milp_lim),
                    step_hours=step_o, terminal_soc=term_soc)
            st.rerun()
        if st.button("MISOCP 峰值割（储能容量灵敏度）", key="opt_misocp_peaks"):
            sc_m = optimize.make_scenarios(prof_opt.iloc[:dur], n=max(2, int(n_sc)))
            with st.spinner("峰值灵敏度割求解中…"):
                ss.socp_result = socp.solve_misocp_peaks(
                    p.net, sc_m, epsilon=eps_chance, import_limit_mw=float(milp_lim),
                    step_hours=step_o, terminal_soc=term_soc)
            st.rerun()
        adapt_ck = st.checkbox("峰值割自适应加密", value=False, key="opt_adapt")
        err_budget = st.number_input("峰值割误差预算(0=按容差)", 0.0, 1.0, 0.0, 0.005, key="opt_ebudget")
        if st.button("MISOCP 分段峰值割（多点线性化）", key="opt_misocp_pwl"):
            sc_m = optimize.make_scenarios(prof_opt.iloc[:dur], n=max(2, min(int(n_sc), 8)))
            with st.spinner("分段峰值割求解中…"):
                if adapt_ck:
                    ss.socp_result = socp.solve_misocp_pwl_adaptive(
                        p.net, sc_m, epsilon=eps_chance, import_limit_mw=float(milp_lim),
                        step_hours=step_o, terminal_soc=term_soc, tol=0.02, max_points=8,
                        error_budget=(float(err_budget) if err_budget > 0 else None))
                else:
                    ss.socp_result = socp.solve_misocp_pwl(
                        p.net, sc_m, epsilon=eps_chance, import_limit_mw=float(milp_lim),
                        step_hours=step_o, terminal_soc=term_soc)
            st.rerun()
        sv = ss.socp_verify
        if sv:
            if not sv.get("ok"):
                st.warning(sv.get("message", "AC 校核失败"))
            else:
                st.caption("　".join(f"{k}：{v}" for k, v in sv["stats"].items()))
                st.dataframe(sv["table"], hide_index=True, use_container_width=True)
        opf = ss.opf_result
        if opf:
            if not opf.get("ok"):
                st.error(opf.get("message", "AC-OPF 失败"))
            else:
                st.caption("　".join(f"{k}：{v}" for k, v in opf["stats"].items()))
                st.dataframe(opf["table"], hide_index=True, use_container_width=True)
        b0, b1, b2 = st.columns(3)
        net_lim = b0.checkbox("两阶段加入网络裕度约束", value=False, key="opt_netlim")
        two_stage = b1.button("两阶段随机优化（多储能+分段电价）", key="opt_2stage")
        chance_milp = b2.button("机会约束 MILP（场景削减）", key="opt_milp")

        if two_stage:
            sc2 = optimize.make_scenarios(prof_opt.iloc[:dur], n=max(2, int(n_sc)))
            lim_df = None
            if net_lim and len(p.net.storage):
                with st.spinner("计算网络裕度…"):
                    lim_df = network.headroom_limits(p.net, prof_opt.iloc[:dur], case, margin=0.95)
            dc_df = None
            if dc_lim and len(p.net.storage):
                with st.spinner("计算直流潮流约束（逐场景）…"):
                    dc_df = network.dc_constraints(p.net, prof_opt.iloc[:dur], case,
                                                   margin=0.95, scenarios=sc2)
            with st.spinner("多储能两阶段 LP 求解中…"):
                if ac_lim:
                    ss.opt_result = optimize.optimize_two_stage_ac(
                        p.net, prof_opt.iloc[:dur], sc2, case, beta=beta,
                        export_price=float(exp_price), p_limits=lim_df,
                        dc_constraints=dc_df)
                else:
                    ss.opt_result = optimize.optimize_two_stage_multi(
                        p.net, prof_opt.iloc[:dur], sc2, beta=beta,
                        export_price=float(exp_price), p_limits=lim_df,
                        dc_constraints=dc_df)
            st.rerun()
        if chance_milp:
            sc2 = optimize.make_scenarios(prof_opt.iloc[:dur], n=max(2, int(n_sc)))
            with st.spinner("机会约束 MILP 求解中…"):
                ess_v = float(ess_target) if ess_target > 0 else None
                bias_v = float(bias_target) if bias_target > 0 else None
                cvar_v = float(cvar_target) if cvar_target > 0 else None
                if ess_v is not None or bias_v is not None or cvar_v is not None:
                    k_sel = optimize.choose_k_by_target(sc2, ess_target=ess_v,
                                                        bias_target=bias_v, cvar_target=cvar_v)
                else:
                    k_sel = int(reduce_k)
                ss.opt_result = optimize.optimize_chance_milp(
                    p.net, prof_opt.iloc[:dur], sc2, epsilon=eps_chance,
                    grid_limit_mw=float(milp_lim), reduce_to=k_sel,
                    tail_beta=(0.9 if tail_keep else None),
                    joint_tail=bool(tail_keep))
            st.rerun()

        if st.button("▶ 运行优化调度", type="primary", key="opt_run"):
            obj = {"电价套利": "cost", "削峰": "peak", "多目标": "multi"}[obj_label]
            kw = dict(step_hours=step_o, objective=obj, price_peak=pk, price_flat=fl,
                      price_valley=vl, grid_limit_mw=(grid_lim if grid_lim > 0 else None),
                      w_peak=w_pk, w_cycle=w_cy)
            if int(n_sc) > 1:
                kw["scenarios"] = optimize.make_scenarios(prof_opt.iloc[:dur], n=int(n_sc))
                kw["robust"] = bool(robust)
            with st.spinner("LP 求解中…"):
                if mpc:
                    kw2 = {k: v for k, v in kw.items()
                           if k not in ("scenarios", "robust", "grid_limit_mw",
                                        "w_peak", "w_cycle", "objective")}
                    risk_key = {"最坏场景": "worst", "CVaR": "cvar", "机会约束": "chance"}[risk_label]
                    ss.opt_result = optimize.optimize_mpc(
                        p.net, prof_opt.iloc[:dur], horizon=int(hz), step=step_o,
                        n_scenarios=int(n_sc), robust=bool(robust), risk=risk_key,
                        beta=beta, epsilon=eps_chance, grid_limit_mw=(grid_lim if grid_lim > 0 else None),
                        **kw2)
                elif rolling:
                    ss.opt_result = optimize.optimize_rolling(
                        p.net, prof_opt.iloc[:dur], horizon=int(hz), step=step_o, **kw)
                else:
                    ss.opt_result = optimize.optimize_storage(p.net, prof_opt.iloc[:dur], **kw)
            st.rerun()

        opt = ss.opt_result
        if opt:
            if not opt.get("ok"):
                st.error(opt["message"])
            else:
                s_ = opt["stats"]
                m = st.columns(4)
                if "期望电费(元)" in s_:
                    m[0].metric("期望电费", f"{s_['期望电费(元)']:,.0f} 元")
                    m[1].metric("CVaR 成本", f"{s_.get('CVaR成本(元)', 0):,.0f} 元")
                    m[2].metric("最坏成本", f"{s_.get('最坏成本(元)', 0):,.0f} 元")
                    m[3].metric("购/售电量", f"{s_.get('购电量(MWh)', 0)}/{s_.get('售电量(MWh)', 0)} MWh")
                else:
                    m[0].metric("优化后电费", f"{s_.get('优化后电费(元)', 0):,.0f} 元")
                    m[1].metric("无储能电费", f"{s_.get('无储能电费(元)', 0):,.0f} 元")
                    m[2].metric("较阈值策略节省", f"{s_.get('较阈值策略节省(元)', 0):,.0f} 元")
                    m[3].metric("最大上网功率", f"{s_.get('最大上网功率(MW)', '—')} MW")
                if "CVaR峰值(MW)" in s_:
                    cc = st.columns(3)
                    cc[0].metric("CVaR 峰值", f"{s_['CVaR峰值(MW)']} MW")
                    cc[1].metric("最坏峰值", f"{s_.get('最坏峰值(MW)', '—')} MW")
                    cc[2].metric("机会约束满足率", s_.get("满足限值比例", "—"))
                st.caption(f"充电 {s_.get('充电量(MWh)', 0)} MWh · 放电 {s_.get('放电量(MWh)', 0)} MWh · "
                           f"较无储能节省 {s_.get('较无储能节省(元)', 0):,.0f} 元 · "
                           f"{s_.get('求解状态', s_.get('目标', ''))}")

                if ss.pareto and ss.pareto.get("ok"):
                    st.markdown("**Pareto 前沿（电费-峰值）**")
                    st.caption(ss.pareto["stats"])
                    pdf_ = ss.pareto["table"]
                    st.dataframe(pdf_, hide_index=True, use_container_width=True)
                    st.scatter_chart(pdf_, x="最大上网功率(MW)", y="电费(元)", height=240)
                    knee = ss.pareto.get("knee") or {}
                    if knee:
                        st.info(f"拐点：峰值 {knee['最大上网功率(MW)']} MW、电费 {knee['电费(元)']:,.0f} 元")
                    else:
                        st.caption("前沿平坦，无显著拐点（削峰不需要额外成本）。")

                if ss.pareto_eps and ss.pareto_eps.get("ok"):
                    st.markdown("**ε-约束前沿**")
                    st.caption(ss.pareto_eps["stats"])
                    df_e = ss.pareto_eps["table"]
                    st.dataframe(df_e, hide_index=True, use_container_width=True)
                    st.scatter_chart(df_e, x="峰值上限(MW)", y="电费(元)", height=240)
                    kk = ss.pareto_eps.get("knee") or {}
                    if kk:
                        st.success(f"拐点推荐峰值上限：{kk.get('峰值上限(MW)')} MW（电费 {kk.get('电费(元)'):,.0f} 元）")

                df_opt = opt["schedule"]
                st.markdown("**调度结果**")
                st.dataframe(df_opt.head(300), hide_index=True, use_container_width=True,
                             height=280, column_config=num_fmt(df_opt, "%.2f"))
                ch = df_opt.set_index("时间")[["净负荷(MW)", "上网功率(MW)"]]
                st.line_chart(ch, height=240)
                st.line_chart(df_opt.set_index("时间")["SOC(%)"], height=200)

                labels_, vals_ = [], []
                for label_, key_ in [("无储能", "无储能电费(元)"), ("阈值策略", "阈值策略电费(元)"),
                                     ("优化后", "优化后电费(元）".replace("）", ")")),
                                     ("期望", "期望电费(元)")]:
                    if key_ in s_:
                        labels_.append(label_); vals_.append(s_[key_])
                bars = pd.DataFrame({"方案": labels_, "电费(元)": vals_}) if labels_ else pd.DataFrame()
                if len(bars):
                    st.bar_chart(bars.set_index("方案"), height=220)
                st.download_button("⬇ 下载调度 CSV", df_opt.to_csv(index=False).encode("utf-8-sig"),
                                   file_name="储能优化调度.csv", mime="text/csv")

                st.divider()
                st.markdown("**经济性估算**")
                e1, e2, e3, e4 = st.columns(4)
                cape = e1.number_input("单位电量投资(元/kWh)", 0.0, 10000.0, 1200.0, 100.0, key="eco_cape")
                capp = e2.number_input("单位功率投资(元/kW)", 0.0, 10000.0, 600.0, 50.0, key="eco_capp")
                omr = e3.number_input("年运维费率", 0.0, 0.2, 0.02, 0.005, key="eco_om")
                life = e4.number_input("寿命(年)", 1, 30, 10, 1, key="eco_life")
                if st.button("计算经济性", key="eco_run"):
                    ss.eco_result = optimize.economics(p.net, s_, cape, capp, omr, int(life), hours_simulated=dur)
                if ss.eco_result:
                    eco = ss.eco_result
                    st.dataframe(pd.DataFrame([eco]), hide_index=True, use_container_width=True,
                                 column_config=num_fmt(pd.DataFrame([eco]), "%.2f"))

    # ---------------- 电压协调
    with sub[5]:
        st.subheader("多场站无功电压协调（AVC）")
        st.caption("对无功控制方式为 AVC 的新能源场站，按灵敏度分配无功，使监测母线电压逼近目标。")
        avc_units = [i for i in p.net.sgen.index
                     if str(p.net.sgen.at[i, "q_mode"]).upper() == "AVC"] if len(p.net.sgen) else []
        if not avc_units:
            st.info("当前工程没有 AVC 场站。请在「建模 → 新能源/静止发电机」把无功控制改为 AVC。")
        else:
            st.caption(f"参与场站：{len(avc_units)} 个 · " +
                       "、".join(str(p.net.sgen.at[i, "name"]) for i in avc_units))
        c1, c2, c3, c4 = st.columns(4)
        vt = c1.number_input("目标电压(p.u.)", 0.90, 1.10, 1.01, 0.005, key="avc_vt")
        wt = c2.number_input("正则权重", 0.0, 1.0, 0.01, 0.01, key="avc_w")
        ms = c3.number_input("单步无功上限(Mvar)", 0.5, 50.0, 8.0, 0.5, key="avc_ms")
        mi = c4.number_input("最大迭代", 1, 12, 8, 1, key="avc_iter")
        t1, t2, t3 = st.columns(3)
        inc_tap = t1.checkbox("联合调节变压器分接头", value=True, key="avc_tap")
        inc_sh = t2.checkbox("联合调节并联补偿", value=True, key="avc_sh")
        maxt = t3.number_input("分接头最大档位", 1, 20, 8, 1, key="avc_maxt")
        t4, t5, t6 = st.columns(3)
        db = t4.number_input("电压死区(p.u.)", 0.0, 0.05, 0.005, 0.001, key="avc_db")
        tsl = t5.number_input("每步最多调档", 1, 5, 1, 1, key="avc_tsl")
        fair = t6.checkbox("无功裕度公平分配", value=True, key="avc_fair")
        t7, t8 = st.columns(2)
        tdl = t7.number_input("分接头动作延时(轮)", 1, 10, 2, 1, key="avc_tdl")
        tmax = t8.number_input("单台最多动作次数", 0, 20, 3, 1, key="avc_tmax")
        t9, t10 = st.columns(2)
        tac = t9.number_input("分接头动作成本(元/次)", 0.0, 10000.0, 0.0, 50.0, key="avc_tac")
        qc = t10.number_input("无功考核(元/Mvar)", 0.0, 1000.0, 0.0, 5.0, key="avc_qc")
        if st.button("▶ 执行电压协调", type="primary", key="avc_run", disabled=not avc_units):
            with st.spinner("灵敏度计算与迭代中…"):
                ss.avc_result = avc.coordinate(p.net, case, v_target=vt, weight=wt,
                                               max_iter=int(mi), max_step=ms,
                                               include_taps=inc_tap, include_shunts=inc_sh,
                                               max_tap=int(maxt), deadband=db,
                                               tap_step_limit=int(tsl), fair_q=fair,
                                               tap_delay=int(tdl), tap_max_actions=int(tmax),
                                               tap_action_cost=tac, q_cost=qc)
            st.rerun()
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
        if st.button("▶ 时域 AVC 仿真（24h）", key="avc_ts_run", disabled=not avc_units):
            prof_avc = timeseries.synthetic_profiles(24)
            with st.spinner("逐时段仿真中…"):
                ss.avc_ts = avc.coordinate_timeseries(
                    p.net, prof_avc, v_target=vt, deadband=db,
                    delay_steps=int(tdl), max_actions=int(tmax),
                    include_taps=inc_tap, include_shunts=inc_sh,
                    tap_step_limit=int(tsl), fair_q=fair,
                    tap_action_cost=tac, wear_quad=wq, max_rounds=int(maxr),
                    maintenance_budget=(int(mnt) if mnt > 0 else None),
                    maintenance_interval_steps=(int(mint) if mint > 0 else None),
                    maintenance_cost=mcost,
                    maintenance_windows=_parse_windows(mwin_txt),
                    wear_mode=("exponential" if wear_label == "指数" else "quadratic"),
                    wear_exp_beta=wear_beta)
            st.rerun()

        ats = ss.avc_ts
        if ats:
            if not ats.get("ok"):
                st.error(ats["message"])
            else:
                s_ = ats["stats"]
                m = st.columns(4)
                m[0].metric("动作总次数", s_["分接头动作总次数"])
                m[1].metric("磨损成本", f"{s_['分接头磨损成本(元)']:,.0f} 元")
                m[2].metric("超标时段", s_["超标时段数"])
                m[3].metric("最大偏差", s_["最大电压偏差(仿真中)"])
                st.caption(f"动作成本 {s_['分接头动作成本(元)']:,.0f} 元 + 二次项 "
                           f"{s_['磨损二次项(元)']:,.0f} 元 · 检修 {s_.get('检修次数', 0)} 次 / "
                           f"{s_.get('检修成本(元)', 0):,.0f} 元 · 预算阻止 {s_.get('因预算阻止次数', 0)}")
                st.dataframe(ats["table"].head(200), hide_index=True, use_container_width=True,
                             height=300, column_config=num_fmt(ats["table"], "%.4f"))

        ar = ss.avc_result
        if ar:
            if not ar.get("ok"):
                st.error(ar["message"])
            else:
                s_ = ar["stats"]
                m = st.columns(4)
                m[0].metric("调整前最大偏差", s_["调整前最大偏差"])
                m[1].metric("调整后最大偏差", s_["调整后最大偏差"])
                m[2].metric("迭代次数", s_["迭代次数"])
                m[3].metric("监测母线数", s_["监测母线数"])
                st.caption(f"电压范围：{s_['调整前电压范围']} → {s_['调整后电压范围']}")
                if "考核总成本(元)" in s_:
                    cc = st.columns(3)
                    cc[0].metric("分接头动作次数", s_.get("分接头动作次数", 0))
                    cc[1].metric("无功考核成本", f"{s_.get('无功考核成本(元)', 0):,.1f} 元")
                    cc[2].metric("考核总成本", f"{s_['考核总成本(元)']:,.1f} 元")
                st.dataframe(ar["table"], hide_index=True, use_container_width=True,
                             column_config=num_fmt(ar["table"], "%.3f"))
                if len(ar["history"]):
                    st.dataframe(ar["history"], hide_index=True, use_container_width=True)

# ----------------------------------------------------------------------------- 导入导出
with tabs[8]:
    st.subheader("导入 / 导出")
    st.caption("CSV 工程包可在本平台或其他工具间交换；CGMES 支持导入（需 CIM XML 文件）。")

    st.markdown("### 导出")
    c1, c2, c3 = st.columns(3)
    if c1.button("📦 导出 CSV 工程包", use_container_width=True):
        path = io_formats.export_csv_zip(p, OUTPUT / f"{safe_name(p.name)}_csv.zip")
        ss["csv_zip"] = str(path)
        st.success(f"已生成：{path.name}")
    if c2.button("🗂 导出 pandapower JSON", use_container_width=True):
        path = io_formats.export_json(p.net, OUTPUT / f"{safe_name(p.name)}.json")
        ss["json_path"] = str(path)
        st.success(f"已生成：{path.name}")
    ok_cim, reason = io_formats.cim_export_supported()
    if c3.button("🌐 导出 CGMES", use_container_width=True, disabled=not ok_cim):
        st.info(reason)
    if not ok_cim:
        st.caption(f"CGMES 导出：{reason}")

    d1, d2 = st.columns(2)
    if ss.get("csv_zip") and Path(ss["csv_zip"]).exists():
        d1.download_button("⬇ 下载 CSV 工程包", Path(ss["csv_zip"]).read_bytes(),
                           file_name=Path(ss["csv_zip"]).name, mime="application/zip")
    if ss.get("json_path") and Path(ss["json_path"]).exists():
        d2.download_button("⬇ 下载 JSON", Path(ss["json_path"]).read_bytes(),
                           file_name=Path(ss["json_path"]).name, mime="application/json")

    st.divider()
    st.markdown("### 导入")
    imp1, imp2 = st.columns(2)
    with imp1:
        st.markdown("**CSV 工程包（.zip）**")
        up_zip = st.file_uploader("选择 CSV 压缩包", type=["zip"], key="up_csv")
        new_name_csv = st.text_input("导入后的工程名", value="CSV 导入工程", key="csv_name")
        if up_zip is not None and st.button("导入 CSV 工程", key="do_csv"):
            try:
                tmp = OUTPUT / "_upload_csv.zip"
                tmp.write_bytes(up_zip.read())
                net_csv, meta_csv = io_formats.import_csv_zip(tmp)
                proj_new = Project.create(new_name_csv or meta_csv.get("name", "CSV 导入工程"), net_csv)
                proj_new.save(WORKSPACE / safe_name(proj_new.name))
                load_project(proj_new.path)
                st.success("导入成功，已切换为当前工程。")
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(f"导入失败：{exc}")

    with imp2:
        st.markdown("**CGMES / CIM（.xml，可多选）**")
        up_xml = st.file_uploader("选择 CIM XML 文件", type=["xml"], accept_multiple_files=True, key="up_cim")
        new_name_cim = st.text_input("导入后的工程名", value="CGMES 导入工程", key="cim_name")
        if up_xml and st.button("导入 CGMES", key="do_cim"):
            try:
                files = []
                for f in up_xml:
                    fp = OUTPUT / f"_cim_{f.name}"
                    fp.write_bytes(f.read())
                    files.append(str(fp))
                net_cim = io_formats.import_cim(files)
                proj_new = Project.create(new_name_cim, net_cim)
                proj_new.save(WORKSPACE / safe_name(proj_new.name))
                load_project(proj_new.path)
                st.success("CGMES 导入成功，已切换为当前工程。")
                st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(f"导入失败：{exc}")

    st.divider()
    st.markdown("**pandapower JSON（.json）**")
    up_json = st.file_uploader("选择 JSON 文件", type=["json"], key="up_json")
    if up_json is not None and st.button("导入 JSON 工程", key="do_json"):
        try:
            fp = OUTPUT / "_upload.json"
            fp.write_bytes(up_json.read())
            net_json = io_formats.import_json(fp)
            proj_new = Project.create("JSON 导入工程", net_json)
            proj_new.save(WORKSPACE / safe_name(proj_new.name))
            load_project(proj_new.path)
            st.success("JSON 导入成功，已切换为当前工程。")
            st.rerun()
        except Exception as exc:  # noqa: BLE001
            st.error(f"导入失败：{exc}")
