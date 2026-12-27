# -*- coding: utf-8 -*-
"""PFBench —— 基于 pandapower 的独立电力系统仿真工作台。"""
__version__ = "5.17.1"
APP_NAME = "电力系统仿真工作台"
APP_EN = "PFBench"

try:
    from .runtime_guard import install_runtime_guards as _install_runtime_guards
    _install_runtime_guards()
except Exception:
    pass
