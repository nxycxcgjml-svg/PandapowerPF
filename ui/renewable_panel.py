# -*- coding: utf-8 -*-
"""新能源、储能与充电站建模，以及接入容量/影响分析面板。"""
from __future__ import annotations

import copy
import math

import pandas as pd
import streamlit as st

from pfbench import renewable_integration as ri
from pfbench.core import SCHEMAS, build_net, validate_tables
from ui.session import can_edit, reset_result_state, save_project


def _column_config(schema):
    cfg = {}
    for col, label, typ, _default, _ro in schema:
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
    return cfg


def _empty(key: str) -> pd.DataFrame:
    return pd.DataFrame(columns=[c[0] for c in SCHEMAS[key]])


def _defaults(key: str) -> dict:
    return {col: default for col, _label, _typ, default, _ro in SCHEMAS[key]}


def _next_index(df: pd.DataFrame) -> int:
    try:
        return (max(int(i) for i in df.index) + 1) if len(df) else 0
    except Exception:
        return len(df)


def _append_row(ss, key: str, values: dict) -> None:
    df = ss.tables.get(key)
    if df is None or not isinstance(df, pd.DataFrame):
        df = _empty(key)
    row = _defaults(key)
    row.update(values)
    row_df = pd.DataFrame([row], index=[_next_index(df)], columns=[c[0] for c in SCHEMAS[key]])
    ss.tables[key] = pd.concat([df, row_df]) if len(df) else row_df


def _merge_filtered(full: pd.DataFrame, edited: pd.DataFrame) -> pd.DataFrame:
    cols = [c[0] for c in SCHEMAS.get("sgen", [])]
    if not isinstance(edited, pd.DataFrame):
        edited = _empty("sgen")
    for col in cols:
        if col not in edited.columns:
            edited[col] = pd.NA
    if len(full) == 0:
        rest = full
    else:
        rest = full[~full.index.isin(edited.index)]
    merged = pd.concat([rest, edited]) if len(rest) else edited.copy()
    return merged.sort_index()


def _bus_labels(net) -> tuple[list[int], list[str]]:
    buses = [int(b) for b in net.bus.index]
    labels = [f"{b} · {net.bus.at[b, 'name']}" for b in buses]
    return buses, labels


def _bus_select(label: str, net, key: str, index: int = 0) -> int | None:
    buses, labels = _bus_labels(net)
    if not buses:
        st.warning("当前工程没有母线，请先建模。")
        return None
    idx = min(max(0, index), len(buses) - 1)
    choice = st.selectbox(label, labels, index=idx, key=key)
    return buses[labels.index(choice)]


def _apply_asset_changes(p, ss) -> None:
    if not can_edit():
        st.error("当前用户为只读角色，不能应用新能源模型修改。")
        return
    errs = validate_tables(ss.tables)
    if errs:
        for err in errs:
            st.error(err)
        return
    old_net = p.net
    try:
        p.net = build_net(ss.tables, name=p.name)
        reset_result_state()
        if save_project():
            ss.tables = p.tables()
            st.success("新能源与充电站模型已重建并保存。")
        else:
            p.net = old_net
    except Exception as exc:  # noqa: BLE001
        p.net = old_net
        st.error(f"重建失败：{exc}")


def _render_modeling(p, ss) -> None:
    st.caption("在这里集中管理光伏/风电（sgen）、储能和充电站。修改后点击「应用新能源模型并重建电网」。")
    sub = st.tabs(["光伏 / 风电", "储能", "充电站"])

    with sub[0]:
        df = ss.tables.get("sgen", _empty("sgen"))
        mask = df["type"].astype(str).str.upper().isin(["PV", "WP"]) if len(df) else pd.Series(dtype=bool)
        pvwind = df[mask].copy() if len(df) else _empty("sgen")
        st.caption("光伏使用 type=PV，风电使用 type=WP；无功控制、Q(U)、AVC 等字段沿用 sgen 模型。")
        if len(pvwind):
            edited = st.data_editor(
                pvwind, num_rows="dynamic", column_config=_column_config(SCHEMAS["sgen"]),
                width="stretch", height=300, key="renew_pvwind", disabled=not can_edit(),
            )
            ss.tables["sgen"] = _merge_filtered(df, edited)
        else:
            st.info("当前工程暂无光伏或风电资产；可使用下方快速添加表单。")
        with st.expander("快速添加光伏 / 风电", expanded=not len(pvwind)):
            with st.form("renew_add_sgen"):
                c1, c2, c3, c4 = st.columns(4)
                name = c1.text_input("名称", value="光伏电站", key="r_pv_name")
                bus = _bus_select("并网母线", p.net, key="r_pv_bus")
                kind = c2.selectbox("类型", ["PV", "WP"], format_func=lambda x: "光伏" if x == "PV" else "风电",
                                    key="r_pv_kind")
                p_mw = c3.number_input("有功(MW)", 0.0, 10000.0, 10.0, 1.0, key="r_pv_mw")
                q_mode = c4.selectbox("无功控制", ["定无功", "定功率因数", "Q(U)", "AVC"],
                                      key="r_pv_qmode")
                add = st.form_submit_button("添加到新能源表", width="content", disabled=not can_edit())
            if add and bus is not None:
                _append_row(ss, "sgen", {
                    "name": name, "bus": bus, "type": kind, "p_mw": float(p_mw),
                    "q_mvar": 0.0, "sn_mva": max(float(p_mw), 0.1) / 0.9,
                    "min_q_mvar": -max(float(p_mw), 0.1) / 2,
                    "max_q_mvar": max(float(p_mw), 0.1) / 2,
                    "q_mode": q_mode, "in_service": True,
                })
                st.rerun()

    with sub[1]:
        df = ss.tables.get("storage", _empty("storage"))
        st.caption("储能保留 pandapower 的功率、电量、SOC 与充放电效率字段；正功率表示充电。")
        if len(df):
            edited = st.data_editor(
                df, num_rows="dynamic", column_config=_column_config(SCHEMAS["storage"]),
                width="stretch", height=300, key="renew_storage", disabled=not can_edit(),
            )
            ss.tables["storage"] = edited
        else:
            st.info("当前工程暂无储能资产；可使用下方快速添加表单。")
        with st.expander("快速添加储能", expanded=not len(df)):
            with st.form("renew_add_storage"):
                c1, c2, c3, c4 = st.columns(4)
                name = c1.text_input("名称", value="储能电站", key="r_st_name")
                bus = _bus_select("并网母线", p.net, key="r_st_bus")
                power = c2.number_input("功率容量(MW)", 0.0, 10000.0, 10.0, 1.0, key="r_st_power")
                energy = c3.number_input("电量容量(MWh)", 0.0, 100000.0, 20.0, 1.0, key="r_st_energy")
                soc = c4.number_input("初始SOC(%)", 0.0, 100.0, 50.0, 1.0, key="r_st_soc")
                add = st.form_submit_button("添加到储能表", width="content", disabled=not can_edit())
            if add and bus is not None:
                _append_row(ss, "storage", {
                    "name": name, "bus": bus, "p_mw": 0.0, "q_mvar": 0.0,
                    "sn_mva": float(power), "max_e_mwh": float(energy),
                    "soc_percent": float(soc), "in_service": True,
                })
                st.rerun()

    with sub[2]:
        df = ss.tables.get("charging", _empty("charging"))
        st.caption("充电站按 单桩功率 × 充电桩数 × 同时率 计算接入负荷，功率因数决定无功。")
        if len(df):
            edited = st.data_editor(
                df, num_rows="dynamic", column_config=_column_config(SCHEMAS["charging"]),
                width="stretch", height=280, key="renew_charging", disabled=not can_edit(),
            )
            ss.tables["charging"] = edited
        else:
            st.info("当前工程暂无充电站；可使用下方快速添加表单。")
        with st.expander("快速添加充电站", expanded=not len(df)):
            with st.form("renew_add_charging"):
                c1, c2, c3, c4 = st.columns(4)
                name = c1.text_input("名称", value="公共充电站", key="r_ch_name")
                bus = _bus_select("接入母线", p.net, key="r_ch_bus")
                kw = c2.number_input("单桩功率(kW)", 0.0, 2000.0, 120.0, 10.0, key="r_ch_kw")
                count = c3.number_input("充电桩数", 1, 1000, 4, 1, key="r_ch_count")
                sim = c4.number_input("同时率", 0.0, 1.0, 0.4, 0.05, key="r_ch_sim")
                add = st.form_submit_button("添加到充电站表", width="content", disabled=not can_edit())
            if add and bus is not None:
                _append_row(ss, "charging", {
                    "name": name, "bus": bus, "charger_kw": float(kw),
                    "charger_count": int(count), "simultaneous_factor": float(sim),
                    "cos_phi": 0.98, "in_service": True,
                })
                st.rerun()

    st.caption("编辑后的表格暂存于当前会话；点击下方按钮才会重建 pandapower 电网并持久化。")
    if st.button("✅ 应用新能源模型并重建电网", type="primary", width="stretch",
                 disabled=not can_edit(), key="renew_apply"):
        _apply_asset_changes(p, ss)


def _render_capacity(p, case, ss) -> None:
    st.caption("二分搜索在满足电压、设备和反向送电约束时，选定母线可增加的 PV/风电/充电负荷容量。")
    buses, labels = _bus_labels(p.net)
    if not buses:
        st.warning("当前工程没有母线，无法评估接入容量。")
        return
    c1, c2, c3, c4 = st.columns(4)
    bus_choice = c1.selectbox("评估母线", labels, key="ri_bus")
    bus = buses[labels.index(bus_choice)]
    kind_name = c2.selectbox("新增类型", ["光伏 PV", "风电 WP", "充电站"], key="ri_kind")
    kind = {"光伏 PV": "PV", "风电 WP": "WP", "充电站": "charging"}[kind_name]
    max_mw = c3.number_input("评估上限(MW)", 1.0, 10000.0, 50.0, 5.0, key="ri_max")
    limit = c4.number_input("设备负载率上限(%)", 10.0, 200.0,
                            float(case.get("max_loading_percent", 100.0)), 5.0, key="ri_limit")
    c5, c6, c7 = st.columns(3)
    vmin = c5.number_input("电压下限(p.u.)", 0.80, 1.00, float(case.get("min_vm_pu", 0.95)), 0.01, key="ri_vmin")
    vmax = c6.number_input("电压上限(p.u.)", 1.00, 1.20, float(case.get("max_vm_pu", 1.05)), 0.01, key="ri_vmax")
    reverse_ck = c7.checkbox("限制反向送电", value=False, key="ri_rev_ck")
    reverse_limit = c7.number_input("反向送电上限(MW)", 0.0, 5000.0, 50.0, 5.0,
                                    key="ri_rev_mw", disabled=not reverse_ck) if reverse_ck else None
    run = st.button("评估单母线接入容量", type="primary", width="stretch", key="ri_run")
    if run:
        with st.spinner("逐点潮流与二分搜索中…"):
            result = ri.hosting_capacity(
                p.net, bus, kind=kind, max_mw=float(max_mw), case=case,
                limit_percent=float(limit), vmin=float(vmin), vmax=float(vmax),
                reverse_limit_mw=reverse_limit,
            )
        ss["integration_capacity"] = result
    result = ss.get("integration_capacity")
    if result:
        if not result.get("ok"):
            st.error(result.get("message", "接入容量评估失败。"))
        else:
            m = st.columns(4)
            m[0].metric("可接入容量", f"{result.get('capacity_mw', 0):.2f} MW")
            m[1].metric("新增类型", {"PV": "光伏", "WP": "风电", "charging": "充电站"}.get(kind, kind))
            m[2].metric("约束", result.get("binding", "—"))
            m[3].metric("评估上限", f"{result.get('max_mw', 0):.0f} MW")
            base = result.get("base", {}).get("metrics", {})
            after = result.get("result", {}).get("metrics", {})
            if base and after:
                comp = pd.DataFrame([base, after], index=["基准", "接入后"]).T
                st.dataframe(comp, width="stretch")
            if result.get("result", {}).get("bus") is not None:
                with st.expander("接入后母线电压", expanded=False):
                    st.dataframe(result["result"]["bus"], hide_index=True, width="stretch")
    if st.button("扫描全部母线", width="stretch", key="ri_scan_run"):
        with st.spinner("全母线接入容量扫描中…"):
            scan = ri.hosting_scan(
                p.net, kind=kind, max_mw=float(max_mw), case=case,
                limit_percent=float(limit), vmin=float(vmin), vmax=float(vmax),
                reverse_limit_mw=reverse_limit,
            )
        ss["integration_scan"] = scan
    scan = ss.get("integration_scan")
    if isinstance(scan, pd.DataFrame) and len(scan):
        st.markdown("##### 全母线接入容量")
        st.dataframe(scan, hide_index=True, width="stretch")
        chart_df = scan.dropna(subset=["可接入容量(MW)"])
        if len(chart_df):
            st.bar_chart(chart_df.set_index("名称")["可接入容量(MW)"], color="#2563EB", height=260)


def _render_impact(p, case, ss) -> None:
    st.caption("同时缩放光伏、风电、充电站与常规负荷，评估接入后的电压、设备负载和反向送电影响。")
    c1, c2, c3, c4 = st.columns(4)
    pv = c1.slider("光伏出力倍数", 0.0, 3.0, 1.0, 0.1, key="ri_pv_scale")
    wind = c2.slider("风电出力倍数", 0.0, 3.0, 1.0, 0.1, key="ri_wind_scale")
    charging = c3.slider("充电站负荷倍数", 0.0, 3.0, 1.0, 0.1, key="ri_ch_scale")
    load = c4.slider("常规负荷倍数", 0.5, 2.5, 1.0, 0.1, key="ri_load_scale")
    if st.button("评估接入影响", type="primary", width="stretch", key="ri_impact_run"):
        with st.spinner("场景潮流计算中…"):
            result = ri.impact_assessment(
                p.net, case=case, pv_scale=float(pv), wind_scale=float(wind),
                charging_scale=float(charging), load_scale=float(load),
                limit_percent=float(case.get("max_loading_percent", 100.0)),
                vmin=float(case.get("min_vm_pu", 0.95)),
                vmax=float(case.get("max_vm_pu", 1.05)),
            )
        ss["integration_impact"] = result
    result = ss.get("integration_impact")
    if result:
        if not result.get("ok"):
            st.error(result.get("message", "接入影响评估失败。"))
        else:
            metrics = result.get("metrics", {})
            m = st.columns(5)
            m[0].metric("最低电压", f"{metrics.get('最低电压(p.u.)', 0):.4f}")
            m[1].metric("最高电压", f"{metrics.get('最高电压(p.u.)', 0):.4f}")
            m[2].metric("最大负载率", f"{metrics.get('最大线路负载率(%)', 0):.2f}%")
            m[3].metric("反向送电", f"{metrics.get('反向送电(MW)', 0):.2f} MW")
            m[4].metric("越限项", metrics.get("越限项", "—"))
            st.dataframe(pd.DataFrame([metrics]).T.rename(columns={0: "结果"}), width="stretch")
            if result.get("bus") is not None:
                with st.expander("母线电压", expanded=False):
                    st.dataframe(result["bus"], hide_index=True, width="stretch")


def render_renewable_panel(p, case, ss, output_dir=None) -> None:
    st.subheader("新能源与充电站接入")
    st.caption("光伏、风电、储能与充电站建模；接入容量评估；电压/设备/反向送电影响分析。")
    summary = ri.asset_summary(p.net)
    m = st.columns(6)
    m[0].metric("光伏装机(MW)", f"{summary['pv_mw']:.2f}")
    m[1].metric("风电装机(MW)", f"{summary['wind_mw']:.2f}")
    m[2].metric("储能功率(MW)", f"{summary['storage_mw']:.2f}")
    m[3].metric("储能电量(MWh)", f"{summary['storage_mwh']:.1f}")
    m[4].metric("充电站负荷(MW)", f"{summary['charging_mw']:.2f}")
    m[5].metric("新能源场站(个)", f"{summary['renewable_count']}")
    tabs = st.tabs(["资产建模", "接入容量", "接入影响"])
    with tabs[0]:
        _render_modeling(p, ss)
    with tabs[1]:
        _render_capacity(p, case, ss)
    with tabs[2]:
        _render_impact(p, case, ss)
