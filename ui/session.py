# -*- coding: utf-8 -*-
"""界面会话辅助：状态初始化、工程打开/创建/保存。"""
from __future__ import annotations

import logging
from pathlib import Path

import streamlit as st

from pfbench import templates
from pfbench.core import (WORKSPACE, Project, ProjectLoadError, ProjectSaveError,
                          safe_name)

_LOGGER = logging.getLogger("pfbench.ui")



def can_edit() -> bool:
    role = st.session_state.get("_pfbench_role")
    return role in (None, "admin", "operator")


def _require_edit() -> bool:
    if can_edit():
        return True
    st.error("当前用户为只读角色（viewer），不能创建、修改、保存或删除工程。")
    return False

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
    try:
        p = Project.load(path)
    except ProjectLoadError as exc:
        st.error(str(exc))
        _LOGGER.warning("界面打开工程失败：%s", exc)
        return False
    ss = st.session_state
    ss.project = p
    ss.path = Path(path)
    ss.tables = p.tables()
    ss.result = None
    ss.diagram = None
    ss.dirty = False
    ss.summary = None
    return True

def create_project(name: str, template: str):
    if not _require_edit():
        return False
    net = templates.BUILDERS[template]()
    p = Project.create(name, net)
    try:
        p.save(WORKSPACE / safe_name(name))
    except ProjectSaveError as exc:
        st.error(str(exc))
        _LOGGER.warning("界面创建工程保存失败：%s", exc,
                        extra={"event": "ui_project_save_failed"})
        return False
    load_project(p.path)
    st.session_state.result = None
    return True

def save_project():
    if not _require_edit():
        return False
    p = st.session_state.project
    if p is None:
        return False
    try:
        p.save(st.session_state.path)
        return True
    except ProjectSaveError as exc:
        st.error(str(exc))
        _LOGGER.warning("界面保存工程失败：%s", exc,
                        extra={"event": "ui_project_save_failed"})
        return False
