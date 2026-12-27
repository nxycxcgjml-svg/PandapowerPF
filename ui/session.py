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

_RESULT_STATE_KEYS = (
    "result", "summary", "diagram", "ts_result", "n1_result", "prot_result",
    "cmp_result", "opt_result", "eco_result", "avc_result", "pareto",
    "pareto_eps", "avc_ts", "opf_result", "socp_result", "socp_verify",
    "adapter_test", "policy_replay_result", "geo_path", "geojson_path",
    "csv_zip", "json_path", "xlsx_path", "html_path", "maint_plan",
    "integration_capacity", "integration_scan", "integration_impact",
    "_new_pass_once", "flash",
)


def reset_result_state() -> None:
    """Invalidate all calculation, advanced-analysis, and artifact state."""
    for key in _RESULT_STATE_KEYS:
        st.session_state[key] = None


def reset_workspace_state() -> None:
    """Clear project-scoped state (used on logout)."""
    reset_result_state()
    for key in ("project", "path", "tables", "dirty"):
        st.session_state.pop(key, None)
    st.session_state["_pending_project_select"] = "__CLEAR__"
    st.session_state.pop("_pending_case_select", None)




def _authenticated_or_local() -> bool:
    try:
        from pfbench import auth
        if auth.auth_required():
            return bool(st.session_state.get("_pfbench_user"))
    except Exception:
        pass
    return True


def can_edit() -> bool:
    if not _authenticated_or_local():
        return False
    role = st.session_state.get("_pfbench_role")
    return role in (None, "admin", "operator")


def is_admin() -> bool:
    if not _authenticated_or_local():
        return False
    return st.session_state.get("_pfbench_role") in (None, "admin")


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
    ss.setdefault("integration_capacity", None)
    ss.setdefault("integration_scan", None)
    ss.setdefault("integration_impact", None)
    ss.setdefault("_new_pass_once", None)

def load_project(path: Path):
    try:
        p = Project.load(path)
    except ProjectLoadError as exc:
        st.error(str(exc))
        _LOGGER.warning("界面打开工程失败：%s", exc)
        return False
    ss = st.session_state
    reset_result_state()
    ss.project = p
    ss.path = Path(path)
    ss["_pending_project_select"] = Path(path).name
    ss["_pending_case_select"] = p.case.get("name", "默认算例")
    ss.pop("_pending_delete_project", None)
    ss.tables = p.tables()
    ss.result = None
    ss.diagram = None
    ss.dirty = False
    ss.summary = None
    return True

def create_project(name: str, template: str):
    if not _require_edit():
        return False
    raw = str(name or "").strip()
    if not raw or raw in (".", "..") or any(ch in raw for ch in '<>:"/\\|?*'):
        st.error("工程名称无效：不能为空、不能是 . 或 ..，也不能包含路径或 Windows 保留字符。")
        return False
    clean = safe_name(raw)
    try:
        target = (WORKSPACE / clean).resolve()
        workspace_root = WORKSPACE.resolve()
        if target.parent != workspace_root:
            st.error("工程名称解析后超出工作区目录，已拒绝。")
            return False
    except OSError:
        st.error("工程名称无法解析。")
        return False
    if target.exists():
        st.error(f"工程目录「{clean}」已存在，请换一个名称；已有工程不会被覆盖。")
        return False
    net = templates.BUILDERS[template]()
    p = Project.create(name, net)
    try:
        p.save(target)
    except ProjectSaveError as exc:
        st.error(str(exc))
        _LOGGER.warning("界面创建工程保存失败：%s", exc,
                        extra={"event": "ui_project_save_failed"})
        return False
    if not load_project(p.path):
        return False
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
