# -*- coding: utf-8 -*-
"""优化与概率规划数值回归：储能 LP、SOCP、SDP、MISOCP 机会约束。"""
import os
import sys
from pathlib import Path
import unittest

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)
from pfbench.core import Project, WORKSPACE
from pfbench import timeseries, optimize, peaks, socp


class OptimizationNumericalTest(unittest.TestCase):
    def setUp(self):
        self.p = Project.load(WORKSPACE / "示例工程 - 储能与无功")
        self.prof = timeseries.synthetic_profiles(24)

    def test_storage_lp_baseline(self):
        r = optimize.optimize_storage(self.p.net, self.prof, step_hours=1)
        self.assertTrue(r["ok"], r.get("message"))
        s = r["stats"]
        self.assertEqual(s["目标"], "电价套利")
        self.assertLessEqual(abs(float(s["充电量(MWh)"]) - 4.7), 0.15)
        self.assertLessEqual(abs(float(s["放电量(MWh)"]) - 13.6), 0.15)
        self.assertLessEqual(abs(float(s["优化后电费(元)"]) - 199458.5), 1.0)
        self.assertLessEqual(abs(float(s["无储能电费(元)"]) - 208087.4), 1.0)
        self.assertLessEqual(abs(float(s["阈值策略电费(元)"]) - 202069.4), 1.0)
        self.assertLessEqual(abs(float(s["较无储能节省(元)"]) - 8628.9), 1.0)

    def test_distflow_socp_baseline(self):
        r = socp.solve_distflow_socp(self.p.net, self.prof, step_hours=1)
        self.assertTrue(r["ok"], r.get("message"))
        s = r["stats"]
        self.assertLessEqual(abs(float(s["目标值"]) - 215070.6), 2.0)
        self.assertLessEqual(abs(float(s["平均购电成本"]) - 8961.28), 0.1)
        kkt = r.get("kkt", {})
        self.assertTrue(kkt.get("full_kkt", {}).get("ok"))
        self.assertEqual(s.get("完整KKT"), "通过")
        self.assertEqual(len(r["table"]), 24)

    def test_sdp_baseline(self):
        r = socp.solve_meshed_sdp(self.p.net, self.prof, step_hours=1)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertIn(r["stats"].get("求解器"), ("SCS", "CLARABEL"))
        self.assertLessEqual(abs(float(r["stats"]["目标值"]) - 208478.8), 2500.0)
        self.assertEqual(r["stats"].get("完整KKT"), "通过")
        self.assertEqual(len(r["table"]), 24)

    def test_peaks_module_baseline(self):
        scenarios = optimize.make_scenarios(self.prof, n=1)
        curve = peaks.peak_curve(self.p.net, scenarios, scales=[0.0, 1.0])
        self.assertEqual(curve["scales"], [0.0, 1.0])
        self.assertEqual(len(curve["curves"]), 1)
        p0, p1 = curve["curves"][0]
        self.assertIsNotNone(p0)
        self.assertIsNotNone(p1)
        self.assertLessEqual(p1, p0 + 1e-6)
        sens = peaks.peak_sensitivity(self.p.net, scenarios, low=0.8)
        self.assertEqual(len(sens), 1)
        self.assertIsNotNone(sens[0]["peak"])

    def test_misocp_chance_baseline(self):
        scenarios = optimize.make_scenarios(self.prof, n=2)
        r = socp.solve_misocp_chance(self.p.net, scenarios, epsilon=0.3, max_iter=2)
        self.assertTrue(r["ok"], r.get("message"))
        s = r["stats"]
        self.assertEqual(s["选中场景数"], 2)
        self.assertLessEqual(abs(float(s["期望成本"]) - 8949.22), 1.0)
        self.assertLessEqual(abs(float(s["最坏峰值(MW)"]) - 23.21), 0.1)
        self.assertLessEqual(abs(float(s["求解器间隙"])), 1e-9)
        self.assertTrue(s["松弛KKT"])
        self.assertTrue(r["relaxation_certificate"]["ok"])


if __name__ == "__main__":
    unittest.main()
