# -*- coding: utf-8 -*-
"""Welcome launchpad and project workbench dashboard."""
from __future__ import annotations

import html
from pathlib import Path

import pandas as pd
import streamlit as st

from pfbench import __version__, auth, engine
from pfbench.core import WORKSPACE, list_projects
from ui.session import load_project
from ui.theme import hero, pill, section_title


def _esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def _status_text(result: dict | None) -> str:
    if not result:
        return "待计算"
    if not result.get("ok"):
        return "计算失败"
    return "已求解"


def _run_current(p, case, ss) -> None:
    with st.spinner("正在求解，请稍候…"):
        res = engine.run_calculation(p.net, case)
    ss.result = res
    ss.summary = engine.summary(p.net) if res["ok"] else None
    ss.flash = (f"{res['calc_label']}完成，用时 {res['seconds']:.3f} s" if res["ok"]
                else f"计算失败：{res['message']}")
    st.rerun()


def _open_sample(path: Path) -> None:
    if load_project(path):
        st.rerun()


def _demo(ss) -> None:
    demo = WORKSPACE / "示例工程 - IEEE 9 节点"
    if not demo.exists():
        st.error("未找到 IEEE 9 示例工程，请在左侧新建工程。")
        return
    if not load_project(demo):
        return
    p = st.session_state.project
    if p is None:
        return
    _run_current(p, p.case, ss)


def _step_html(done: bool, active: bool, num: str, label: str) -> str:
    state = " done" if done else (" active" if active else "")
    return (f'<div class="pf-step{state}"><div class="num">{num}</div>'
            f'<div class="label">{_esc(label)}</div></div>')


def _steps(items: list[tuple[bool, bool, str, str]]) -> None:
    st.markdown('<div class="pf-steps">' + "".join(_step_html(*item) for item in items) + "</div>",
                unsafe_allow_html=True)


def _feature_card(icon: str, title: str, desc: str, tag: str = "") -> str:
    tag_html = f'<div class="pf-card-tag">{_esc(tag)}</div>' if tag else ""
    return (f'<div class="pf-card feature"><div class="pf-card-icon">{icon}</div>'
            f'{tag_html}<h3>{_esc(title)}</h3><p>{_esc(desc)}</p></div>')


def render_welcome() -> None:
    projects = list_projects()
    st.markdown(
        hero(
            "把电网算清楚，把结果讲明白",
            "PFBench 是一个独立、可复现的电力系统工程工作台：从母线建模到潮流、短路、"
            "新能源接入、N-1、时序与优化，再到单线图、报告和日志。首次使用建议直接打开示例工程。",
            kicker="PFBENCH · POWER SYSTEM WORKBENCH",
            pills=[("MIT 开源", "green"), ("pandapower 内核", "cyan"),
                   (f"v{__version__}", "violet"), ("本地优先", "amber")],
            extra_class="pf-welcome-hero",
        ),
        unsafe_allow_html=True,
    )
    c1, c2, c3 = st.columns([1.2, 1, 1])
    with c1:
        if st.button("⚡ 一键体验：打开 IEEE 9 并运行潮流", type="primary",
                     width="stretch", key="welcome_demo"):
            _demo(st.session_state)
    with c2:
        st.caption(f"工作区已有 **{len(projects)}** 个工程；可从左侧选择、打开或新建。")
    with c3:
        st.caption("无需登录外部服务；所有计算在本机 Python 环境中完成。")

    section_title("三步开始", "选择工程 → 运行计算 → 查看结果")
    steps = [("01", "打开示例或新建工程", "从已有示例开始，或在左侧创建空白工程。"),
             ("02", "运行一个算例", "潮流、IEC 60909 短路或最优潮流，结果即时刷新。"),
             ("03", "查看结果并导出", "电压/负载率越限、明细表、单线图、Excel/HTML 报告。")]
    cols = st.columns(3)
    for col, (num, title, desc) in zip(cols, steps):
        with col:
            st.markdown(
                f'<div class="pf-card"><div class="pf-card-tag">{num}</div>'
                f'<h3>{_esc(title)}</h3><p>{_esc(desc)}</p></div>',
                unsafe_allow_html=True,
            )

    section_title("示例工程", "点击打开，立即进入工作台")
    if projects:
        ordered = sorted(projects, key=lambda p: (0 if "IEEE 9" in p.name else 1, p.name))
        for row in range(0, min(9, len(ordered)), 3):
            cols = st.columns(3)
            for col, proj in zip(cols, ordered[row:row + 3]):
                mtime = ""
                try:
                    mtime = pd.Timestamp(proj.stat().st_mtime, unit="s").strftime("%Y-%m-%d %H:%M")
                except OSError:
                    pass
                with col:
                    st.markdown(
                        f'<div class="pf-card pf-project-card">'
                        f'<div class="pf-card-tag">EXAMPLE PROJECT</div>'
                        f'<div class="pf-project-title">{_esc(proj.name)}</div>'
                        f'<div class="pf-project-meta">本地工作区 · 最近修改 {_esc(mtime or "—")}</div>'
                        f'<div class="pf-project-spacer"></div></div>',
                        unsafe_allow_html=True,
                    )
                    if st.button("打开示例", key=f"welcome_open_{row}_{proj.name}",
                                 width="stretch"):
                        _open_sample(proj)
        if len(ordered) > 9:
            st.caption(f"还有 {len(ordered) - 9} 个工程可在左侧“打开工程”列表中选择。")
    else:
        st.info("工作区暂无工程。请在左侧「新建工程」输入名称并选择模板。")

    section_title("功能地图", "打开工程后，顶部标签页提供完整工作流")
    features = [
        ("🧩", "建模", "母线、线路、变压器、负荷、发电机、外部电网、并联补偿、开关", "MODEL"),
        ("⚙️", "计算", "潮流、短路、最优潮流，算例参数集中配置", "SOLVE"),
        ("📊", "结果", "越限清单、母线/支路明细、电压与负载率概览", "RESULT"),
        ("🖼", "单线图 / 地理", "电压着色单线图与基于经纬度的地理接线图", "VIEW"),
        ("📄", "报告", "Excel、HTML 报告与一键下载", "EXPORT"),
        ("🧠", "高级分析", "时序、N-1、保护配合、对比、储能优化、AVC、检修排班", "ADVANCED"),
        ("☀️", "新能源接入", "光伏/风电/储能/充电站建模、接入容量和影响评估", "CLEAN ENERGY"),
        ("🔌", "导入导出", "CSV/JSON/CGMES 导入，pandapower JSON 与工程包导出", "IO"),
        ("🧭", "日志", "请求 ID、级别、事件检索，支持轮转备份与远程日志", "OPS"),
    ]
    for row in range(0, len(features), 4):
        cols = st.columns(4)
        for col, (icon, title, desc, tag) in zip(cols, features[row:row + 4]):
            with col:
                st.markdown(_feature_card(icon, title, desc, tag), unsafe_allow_html=True)

    if auth.auth_required():
        st.caption("提示：当前界面已启用多用户登录；如无管理员账号，请联系本机管理员。"
                   "所有工程数据默认保存在 `workspace/`。")
    else:
        st.caption("提示：本机当前未启用登录模式；如需远程或多用户访问，请在启动配置中启用认证。"
                   "所有工程数据默认保存在 `workspace/`。")


def render_dashboard(p, case, ss) -> None:
    result = ss.result
    violations = 0
    try:
        if engine.has_results(p.net):
            violations = len(engine.violations(p.net, case))
    except Exception:  # noqa: BLE001
        violations = 0
    status = _status_text(result)
    status_tone = "green" if result and result.get("ok") else ("red" if result else "amber")
    pills = [(f"算例 · {case.get('name', '默认算例')}", "cyan"),
             (f"计算 · {case.get('calc', 'loadflow')}", "violet"),
             (f"状态 · {status}", status_tone)]
    if violations:
        pills.append((f"越限 · {violations} 项", "red"))
    if ss.get("_pfbench_user"):
        pills.append((f"用户 · {ss.get('_pfbench_user')}（{ss.get('_pfbench_role')}）", "muted"))

    st.markdown(
        hero(
            p.name,
            f"算例：{case.get('name', '默认算例')} · 模板创建于 {p.created} · "
            f"当前工程路径 {p.path.name if p.path else '未保存'}",
            kicker="PROJECT WORKSPACE · CURRENT PROJECT",
            pills=pills,
        ),
        unsafe_allow_html=True,
    )

    if ss.flash:
        (st.success if (result and result.get("ok")) else st.error)(ss.flash)
        ss.flash = None

    _steps([
        (True, False, "01", "打开工程"),
        (True, False, "02", "配置算例"),
        (bool(result), not bool(result), "03", "运行计算"),
        (bool(result), not bool(result), "04", "查看结果"),
    ])

    s = ss.summary if ss.summary is not None else engine.summary(p.net)
    metrics = st.columns(5)
    metrics[0].metric("母线", s.get("母线", 0))
    metrics[1].metric("线路", s.get("线路", 0))
    metrics[2].metric("变压器", s.get("变压器", 0))
    metrics[3].metric("负荷总量", f"{s.get('负荷总量(MW)', 0):g} MW")
    metrics[4].metric("最大负载率", f"{s.get('最大负载率(%)', '—')} %"
                      if "最大负载率(%)" in s else "—")

    left, right = st.columns([1.45, 1])
    with left:
        section_title("运行控制台", "当前算例")
        c1, c2 = st.columns([1, 1])
        with c1:
            if st.button("▶ 运行当前算例", type="primary", width="stretch", key="dashboard_run"):
                _run_current(p, case, ss)
        with c2:
            if st.button("↻ 刷新摘要", width="stretch", key="dashboard_refresh"):
                ss.summary = engine.summary(p.net)
                st.rerun()
        if result:
            c3, c4 = st.columns(2)
            c3.metric("上次求解用时", f"{result['seconds']:.3f} s")
            c4.metric("越限条数", violations)
            st.caption(f"最近一次：{result.get('calc_label', '')} · "
                       f"{result.get('message', '') or '无错误信息'}")
        else:
            st.markdown(
                '<div class="pf-note">尚未运行计算。点击「运行当前算例」后，这里会显示求解用时、'
                '越限数量与最近结果；也可在下方「系统摘要」检查当前电网规模。</div>',
                unsafe_allow_html=True,
            )

        st.markdown(
            f'''<div class="pf-card"><div class="pf-card-tag">NEXT ACTION</div>
            <h3>{'查看结果并导出' if result and result.get('ok') else '运行计算，生成第一份结果'}</h3>
            <p>{'结果已在顶部「结果」标签页生成：可查看越限、明细表、单线图和报告。'
                 if result and result.get('ok') else
                 '选择「计算」标签页可调整算法、收敛精度、短路类型与限值，然后再次运行。'
                 '示例工程已准备好潮流和短路算例。'}</p></div>''',
            unsafe_allow_html=True,
        )
    with right:
        section_title("工程快照", "当前状态")
        path_text = str(p.path) if p.path else "未保存"
        rows = [
            ("工程", p.name),
            ("算例数", str(len(p.cases))),
            ("当前算例", str(case.get("name", "—"))),
            ("计算类型", str(case.get("calc", "—"))),
            ("最近结果", status),
            ("越限", str(violations) if result and result.get("ok") else "—"),
        ]
        st.markdown(
            '<div class="pf-card">'
            + "".join(f'<div class="pf-kv"><span class="k">{_esc(k)}</span>'
                      f'<span class="v">{_esc(v)}</span></div>' for k, v in rows)
            + "</div>",
            unsafe_allow_html=True,
        )
        with st.expander("查看完整系统摘要", expanded=False):
            info = pd.DataFrame({"指标": list(s.keys()), "数值": [str(v) for v in s.values()]})
            st.dataframe(info, hide_index=True, width="stretch", height=260)

    section_title("下一步可以做什么", "所有模块已按标签页组织")
    feature_cards = [
        ("🧩", "检查电网", "在「建模」编辑元件，点击应用修改并重建电网。", "MODEL"),
        ("⚙️", "调参计算", "在「计算」选择潮流/短路/最优潮流与算例限值。", "SOLVE"),
        ("📊", "结果分析", "在「结果」查看电压、负载率与越限明细。", "RESULT"),
        ("📄", "生成交付物", "在「单线图」「报告」导出 PNG、HTML、Excel。", "DELIVER"),
    ]
    cols = st.columns(4)
    for col, (icon, title, desc, tag) in zip(cols, feature_cards):
        with col:
            st.markdown(_feature_card(icon, title, desc, tag), unsafe_allow_html=True)


__all__ = ["render_welcome", "render_dashboard"]
