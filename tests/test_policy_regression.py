# -*- coding: utf-8 -*-
"""策略迁移/校验和/签名回归测试（CI 可运行，路径由 PF_BASE 指定）。"""
import json
import os
import sys
from pathlib import Path
import tempfile
import unittest

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)
from pfbench import solver_adapter as sa


class PolicyRegressionTest(unittest.TestCase):
    def test_synthetic_migrations(self):
        res = sa.run_migration_replay_tests()
        self.assertTrue(res.get("ok"), res)

    def test_history_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            sa.snapshot_policy_history(tmp)
            with open(os.path.join(tmp, "v1.json"), "w", encoding="utf-8") as fh:
                json.dump({"prefer": "SCS", "fallback": "CLARABEL"}, fh)
            with open(os.path.join(tmp, "v2.json"), "w", encoding="utf-8") as fh:
                json.dump({"schema": 2, "global": {"prefer": "SCS"},
                           "projects": {}, "cases": {}}, fh)
            res = sa.run_policy_regression_tests(tmp)
            self.assertTrue(res.get("ok"), res)
            self.assertGreater(res.get("count", 0), 0)

    def test_current_policy_file(self):
        path = os.path.join(BASE, "solver_policy.json")
        if not os.path.exists(path):
            self.skipTest("solver_policy.json not present")
        res = sa.verify_policy_file(path)
        if res.get("key_unavailable") and not (os.environ.get("PF_POLICY_PASSPHRASE") or os.environ.get("PF_POLICY_KEY")):
            self.skipTest("policy signing key is protected by OS-specific DPAPI; configure PF_POLICY_PASSPHRASE/PF_POLICY_KEY to verify")
        self.assertTrue(res.get("ok"), res)


if __name__ == "__main__":
    unittest.main()
