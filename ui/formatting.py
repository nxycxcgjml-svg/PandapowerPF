# -*- coding: utf-8 -*-
"""界面表格数字格式辅助。"""
from __future__ import annotations

import pandas as pd
import streamlit as st


def num_fmt(df, fmt: str = "%.2f"):
    """为浮点列生成统一的数字格式配置。"""
    return {c: st.column_config.NumberColumn(c, format=fmt)
            for c in df.columns if pd.api.types.is_float_dtype(df[c])}
