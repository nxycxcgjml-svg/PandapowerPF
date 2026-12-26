# -*- coding: utf-8 -*-
"""检修排班与电压协调数值回归。"""
import os
import sys
from pathlib import Path
import unittest

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)
from pfbench.core import Project, WORKSPACE
from pfbench import maintenance, avc


class MaintenanceAvcTest(unittest.TestCase):
    def test_maintenance_ops_baseline(self):
        r = maintenance.plan_maintenance_ops(
            [(9, 11), (12, 14)], crews=["班组A", "班组B"],
            switching_steps=1, max_shift=0)
        self.assertTrue(r["ok"], r.get("message"))
        s = r["stats"]
        self.assertEqual(s["任务数"], 2)
        self.assertEqual(s["工序数"], 6)
        self.assertEqual(s["最大完工(步)"], 16)
        self.assertEqual(s["总平移量(步)"], 0)
        self.assertEqual(s["先后校验"], "通过")
        self.assertEqual(len(r["table"]), 6)
        for task in ("M1", "M2"):
            rows = r["table"][r["table"]["任务"] == task].set_index("工序")
            self.assertLess(rows.at["停电", "结束"], rows.at["送电", "开始"])
            self.assertLessEqual(rows.at["停电", "结束"], rows.at["检修", "开始"])
            self.assertLessEqual(rows.at["检修", "结束"], rows.at["送电", "开始"])

    def test_individual_two_stage_baseline(self):
        inds = [
            {"name": "张三", "crew": "班组A", "skills": {"高压": 2, "低压": 2}},
            {"name": "李四", "crew": "班组A", "skills": {"高压": 2, "低压": 2}},
            {"name": "王五", "crew": "班组B", "skills": {"低压": 2, "高压": 2}},
            {"name": "赵六", "crew": "班组B", "skills": {"低压": 2, "高压": 1}},
        ]
        r = maintenance.plan_maintenance_ops_individuals_two_stage(
            [(10, 14)], inds,
            individual_shifts={"张三": [(8, 12), (13, 17)],
                               "李四": [(8, 12), (13, 17)],
                               "王五": [(9, 13)], "赵六": [(9, 13)]},
            day_length=24, days=1,
            skill_combos=[["高压:2", "低压:1"], ["低压:2"], ["高压:2", "低压:1"]],
            op_staff=[1, 2, 1], handover_slots=1, handover_helper_count=1,
            helper_costs={"王五": 10.0, "赵六": 1.0},
            helper_required_skills={"工序:检修": ["低压:2"],
                                    "工序:停电": ["高压:2"]},
            headcount={"班组A": 2, "班组B": 2}, max_shift=0)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(r.get("stage"), "stage2")
        s = r["stats"]
        self.assertEqual(s["两阶段协助"], "已按实际跨班展开")
        self.assertEqual(s["协助变量数"], 4)
        self.assertEqual(s["候选跨班数"], 2)
        self.assertEqual(s["交接协助缺口"], 0)
        alloc = r["handover_allocation"]
        pairs = set(zip(alloc["主人员"], alloc["协助人员"]))
        self.assertEqual(pairs, {("张三", "赵六"), ("李四", "王五")})

    def test_avc_baseline(self):
        p = Project.load(WORKSPACE / "示例工程 - AVC协调")
        r = avc.coordinate(p.net, p.case)
        self.assertTrue(r["ok"], r.get("message"))
        s = r["stats"]
        self.assertEqual(s["可控对象数"], 2)
        self.assertEqual(s["监测母线数"], 3)
        self.assertEqual(s["迭代次数"], 6)
        self.assertLessEqual(abs(float(s["调整前最大偏差"]) - 0.0205), 2e-4)
        self.assertLessEqual(abs(float(s["调整后最大偏差"]) - 0.0093), 2e-4)
        self.assertLessEqual(abs(float(s["最高裕度利用率(%)"]) - 100.0), 0.5)
        self.assertEqual(len(r["table"]), 2)


if __name__ == "__main__":
    unittest.main()
