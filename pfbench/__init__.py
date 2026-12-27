# -*- coding: utf-8 -*-
"""PFBench —— 基于 pandapower 的独立电力系统仿真工作台。"""
__version__ = "5.19.0"
APP_NAME = "电力系统仿真工作台"
APP_EN = "PFBench"

try:
    from .runtime_guard import install_runtime_guards as _install_runtime_guards
    _install_runtime_guards()
except Exception as _exc:  # keep package importable if Pillow is absent
    import logging as _logging
    _logging.getLogger("pfbench.security").warning("runtime guard installation failed: %s", _exc)
