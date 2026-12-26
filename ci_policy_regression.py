# -*- coding: utf-8 -*-
"""CI 入口：运行策略回归测试。可用 PF_BASE 指定工程根目录。"""
import os
import sys
from pathlib import Path
import unittest

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parent))
sys.path.insert(0, BASE)
loader = unittest.TestLoader()
suite = loader.discover(os.path.join(BASE, "tests"), pattern="test_policy*.py")
res = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(0 if res.wasSuccessful() else 1)
