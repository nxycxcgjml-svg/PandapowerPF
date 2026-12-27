# -*- coding: utf-8 -*-
"""CI 入口：运行全部或指定分组的回归测试。

用法: python ci_tests.py [--group all|core|ui|policy|engineering]
"""
import argparse
import os
import sys
from pathlib import Path
import unittest

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parent))
sys.path.insert(0, BASE)

GROUPS = {
    "all": ["test_*.py"],
    "core": ["test_core_numerical.py", "test_optimization_numerical.py",
             "test_maintenance_avc_numerical.py", "test_maintenance_workflows.py",
             "test_network_optimize_extra.py", "test_renewable_integration.py"],
    "ui": ["test_ui_flows.py", "test_ui_socp_extra.py"],
    "policy": ["test_policy*.py"],
    "engineering": ["test_engineering.py", "test_ci_workflow.py", "test_io_report_extra.py"],
}


def main(argv=None):
    ap = argparse.ArgumentParser(description="PFBench regression test runner")
    ap.add_argument("--group", choices=sorted(GROUPS), default="all")
    args = ap.parse_args(argv)
    loader = unittest.TestLoader()
    suite = unittest.TestSuite()
    tests_dir = os.path.join(BASE, "tests")
    for pattern in GROUPS[args.group]:
        suite.addTests(loader.discover(tests_dir, pattern=pattern))
    res = unittest.TextTestRunner(verbosity=2).run(suite)
    return 0 if res.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
