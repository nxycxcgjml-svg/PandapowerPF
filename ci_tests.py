# -*- coding: utf-8 -*-
"""CI 入口：运行全部回归测试（策略、核心数值、优化、检修/AVC、界面流程）。"""
import os
import sys
import unittest

BASE = os.environ.get("PF_BASE", r"D:\PandapowerPF")
sys.path.insert(0, BASE)
loader = unittest.TestLoader()
suite = loader.discover(os.path.join(BASE, "tests"), pattern="test_*.py")
res = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(0 if res.wasSuccessful() else 1)
