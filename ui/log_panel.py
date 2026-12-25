# -*- coding: utf-8 -*-
"""界面结构化日志检索面板。"""
from __future__ import annotations

import pandas as pd
import streamlit as st

from pfbench.logging_utils import get_request_id, get_structured_log_file, search_logs


def render_log_panel():
    st.subheader("运行日志")
    path = get_structured_log_file()
    st.caption(f"结构化日志：{path or '尚未初始化'} · 当前请求：{get_request_id() or '-'}")
    c1, c2, c3 = st.columns(3)
    query = c1.text_input("关键字", key="log_query")
    level = c2.selectbox("级别", ["全部", "INFO", "WARNING", "ERROR"], key="log_level")
    event = c3.text_input("事件名", key="log_event")
    c4, c5, c6 = st.columns(3)
    request_id = c4.text_input("请求 ID", key="log_rid")
    limit = c5.number_input("返回条数", 10, 500, 50, 10, key="log_limit")
    rotated = c6.checkbox("包含轮转备份", value=True, key="log_rotated")
    rows = search_logs(query=query or None,
                       level=None if level == "全部" else level,
                       event=event or None, request_id=request_id or None,
                       limit=int(limit), include_rotated=bool(rotated))
    if not rows:
        st.info("没有匹配的结构化日志。")
        return
    st.caption(f"匹配 {len(rows)} 条")
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)
