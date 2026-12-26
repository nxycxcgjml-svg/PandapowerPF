# -*- coding: utf-8 -*-
"""基础计算数值回归：潮流、短路、时序、N-1、保护配合。"""
import os
import sys
from pathlib import Path
import unittest

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)
from pfbench.core import Project, WORKSPACE
from pfbench import engine, timeseries, n1, protection


def load(name):
    return Project.load(WORKSPACE / name)


class CoreNumericalTest(unittest.TestCase):
    def setUp(self):
        self.p = load("示例工程 - IEEE 9 节点")

    def test_loadflow_baseline(self):
        res = engine.run_calculation(self.p.net, {**self.p.case, "calc": "loadflow"})
        self.assertTrue(res["ok"], res.get("message"))
        s = engine.summary(self.p.net)
        self.assertEqual(s["母线"], 9)
        self.assertEqual(s["线路"], 9)
        self.assertEqual(s["变压器"], 0)
        self.assertEqual(s["负荷"], 3)
        self.assertEqual(s["发电机"], 2)
        expect = {
            "负荷总量(MW)": (315.0, 1e-6),
            "网损(MW)": (4.9547, 5e-3),
            "平衡节点出力(MW)": (71.9547, 5e-3),
            "网损率(%)": (1.55, 0.02),
            "最低电压(p.u.)": (0.9576, 5e-4),
            "最高电压(p.u.)": (1.0034, 5e-4),
            "最大负载率(%)": (65.46, 0.05),
        }
        for key, (val, tol) in expect.items():
            self.assertLessEqual(abs(float(s[key]) - val), tol, f"{key}={s[key]}")
        tables = engine.result_tables(self.p.net)
        self.assertIn("bus", tables)
        self.assertEqual(len(tables["bus"]), 9)

    def test_shortcircuit_baseline(self):
        engine.run_calculation(self.p.net, {**self.p.case, "calc": "loadflow"})
        res = engine.run_calculation(self.p.net, {**self.p.case, "calc": "shortcircuit"})
        self.assertTrue(res["ok"], res.get("message"))
        sc = self.p.net.res_bus_sc
        self.assertIn("ikss_ka", sc.columns)
        self.assertLessEqual(abs(float(sc["ikss_ka"].max()) - 2.59575), 2e-3)

    def test_timeseries_baseline(self):
        prof = timeseries.synthetic_profiles(24)
        ts = timeseries.run_timeseries(self.p.net, prof, self.p.case, step_hours=1)
        self.assertIn("stats", ts)
        s = ts["stats"]
        self.assertEqual(s["仿真时长(h)"], 24)
        self.assertEqual(s["不收敛时段"], 0)
        self.assertEqual(s["电压越限时段"], 0)
        self.assertEqual(s["过载时段"], 0)
        self.assertLessEqual(abs(float(s["总用电量(MWh)"]) - 5710.4), 0.2)
        self.assertLessEqual(abs(float(s["总网损(MWh)"]) - 138.5), 0.2)
        self.assertLessEqual(abs(float(s["最低电压(p.u.)"]) - 0.9576), 5e-4)
        self.assertLessEqual(abs(float(s["最大负载率(%)"]) - 65.46), 0.05)
        self.assertEqual(len(ts["summary"]), 24)

    def test_n1_baseline(self):
        r = n1.n1_scan(self.p.net, self.p.case)
        s = r["stats"]
        self.assertEqual(s["扫描故障数"], 9)
        self.assertEqual(s["收敛"], 9)
        self.assertEqual(s["不收敛/孤岛"], 0)
        self.assertEqual(s["严重故障数"], 7)
        self.assertEqual(len(r["table"]), 9)

    def test_protection_baseline(self):
        engine.run_calculation(self.p.net, {**self.p.case, "calc": "shortcircuit"})
        r = protection.check_coordination(self.p.net, self.p.case)
        s = r["stats"]
        self.assertEqual(s["线路数"], 9)
        self.assertEqual(s["配合对"], 8)
        self.assertEqual(s["不满足"], 1)
        self.assertEqual(len(r["pairs"]), 8)


if __name__ == "__main__":
    unittest.main()
