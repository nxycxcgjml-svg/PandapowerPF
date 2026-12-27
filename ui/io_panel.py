# -*- coding: utf-8 -*-
"""界面导入/导出面板。"""
from __future__ import annotations

import logging
import tempfile
from pathlib import Path

import streamlit as st

from pfbench import io_formats
from pfbench.core import WORKSPACE, Project, safe_name, unique_project_name
from ui.session import can_edit, load_project

_LOGGER = logging.getLogger("pfbench.ui")


def _apply_import_meta(project, meta: dict) -> None:
    if not isinstance(meta, dict):
        return
    if meta.get("description"):
        project.description = str(meta.get("description"))
    cases = meta.get("cases")
    if isinstance(cases, list) and cases and all(isinstance(c, dict) for c in cases):
        project.cases = [dict(c) for c in cases]
        try:
            active = int(meta.get("active_case", 0))
        except (TypeError, ValueError):
            active = 0
        project.active_case = max(0, min(active, len(project.cases) - 1))


def render_io_panel(p, ss, output_dir):
    output_dir = str(output_dir)
    _can_edit = can_edit()
    st.subheader("导入 / 导出")
    st.caption("CSV 工程包可在本平台或其他工具间交换；CGMES 支持导入（需 CIM XML 文件）。")

    st.markdown("### 导出")
    c1, c2, c3 = st.columns(3)
    if c1.button("📦 导出 CSV 工程包", width="stretch"):
        try:
            path = io_formats.export_csv_zip(p, Path(output_dir) / f"{safe_name(p.name)}_csv.zip")
            ss["csv_zip"] = str(path)
            st.success(f"已生成：{path.name}")
        except Exception as exc:  # noqa: BLE001
            st.error(f"导出失败：{exc}")
            _LOGGER.warning("导出 CSV 工程包失败：%s", exc,
                            extra={"event": "ui_export_failed", "kind": "csv"})
    if c2.button("🗂 导出 pandapower JSON", width="stretch"):
        try:
            path = io_formats.export_json(p.net, Path(output_dir) / f"{safe_name(p.name)}.json")
            ss["json_path"] = str(path)
            st.success(f"已生成：{path.name}")
        except Exception as exc:  # noqa: BLE001
            st.error(f"导出失败：{exc}")
            _LOGGER.warning("导出 pandapower JSON 失败：%s", exc,
                            extra={"event": "ui_export_failed", "kind": "json"})
    ok_cim, reason = io_formats.cim_export_supported()
    if c3.button("🌐 导出 CGMES", width="stretch", disabled=not ok_cim):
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
        if up_zip is not None and st.button("导入 CSV 工程", key="do_csv", disabled=not _can_edit):
            try:
                with tempfile.TemporaryDirectory(prefix="pfbench_csv_") as _tmpdir:
                    tmp = Path(_tmpdir) / "upload.zip"
                    tmp.write_bytes(up_zip.getvalue())
                    net_csv, meta_csv = io_formats.import_csv_zip(tmp)
                base_name = new_name_csv or meta_csv.get("name", "CSV 导入工程")
                proj_new = Project.create(unique_project_name(str(base_name)), net_csv)
                _apply_import_meta(proj_new, meta_csv)
                proj_new.save(WORKSPACE / unique_project_name(proj_new.name))
                if load_project(proj_new.path):
                    st.success(f"导入成功：{proj_new.name}，已切换为当前工程。")
                    st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(f"导入失败：{exc}")
                _LOGGER.warning("导入 CSV 工程失败：%s", exc,
                                extra={"event": "ui_import_failed", "kind": "csv"})

    with imp2:
        st.markdown("**CGMES / CIM（.xml，可多选）**")
        up_xml = st.file_uploader("选择 CIM XML 文件", type=["xml"], accept_multiple_files=True, key="up_cim")
        new_name_cim = st.text_input("导入后的工程名", value="CGMES 导入工程", key="cim_name")
        if up_xml and st.button("导入 CGMES", key="do_cim", disabled=not _can_edit):
            try:
                with tempfile.TemporaryDirectory(prefix="pfbench_cim_") as _tmpdir:
                    files = []
                    for _idx, _f in enumerate(up_xml):
                        _safe = Path(str(getattr(_f, "name", "cim.xml"))).name
                        if not _safe.lower().endswith(".xml"):
                            _safe = _safe + ".xml"
                        fp = Path(_tmpdir) / f"cim_{_idx}_{_safe}"
                        fp.write_bytes(_f.getvalue())
                        files.append(str(fp))
                    net_cim = io_formats.import_cim(files)
                proj_new = Project.create(unique_project_name(new_name_cim), net_cim)
                proj_new.save(WORKSPACE / safe_name(proj_new.name))
                if load_project(proj_new.path):
                    st.success(f"CGMES 导入成功：{proj_new.name}，已切换为当前工程。")
                    st.rerun()
            except Exception as exc:  # noqa: BLE001
                st.error(f"导入失败：{exc}")
                _LOGGER.warning("导入 CGMES 工程失败：%s", exc,
                                extra={"event": "ui_import_failed", "kind": "cgmes"})

    st.divider()
    st.markdown("**pandapower JSON（.json）**")
    up_json = st.file_uploader("选择 JSON 文件", type=["json"], key="up_json")
    if up_json is not None and st.button("导入 JSON 工程", key="do_json", disabled=not _can_edit):
        try:
            with tempfile.TemporaryDirectory(prefix="pfbench_json_") as _tmpdir:
                fp = Path(_tmpdir) / "upload.json"
                fp.write_bytes(up_json.getvalue())
                net_json = io_formats.import_json(fp)
            proj_new = Project.create(unique_project_name("JSON 导入工程"), net_json)
            proj_new.save(WORKSPACE / safe_name(proj_new.name))
            if load_project(proj_new.path):
                st.success(f"JSON 导入成功：{proj_new.name}，已切换为当前工程。")
                st.rerun()
        except Exception as exc:  # noqa: BLE001
            st.error(f"导入失败：{exc}")
            _LOGGER.warning("导入 JSON 工程失败：%s", exc,
                            extra={"event": "ui_import_failed", "kind": "json"})
