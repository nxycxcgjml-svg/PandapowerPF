# -*- coding: utf-8 -*-
"""工程化回归：接口拆分、输入校验、结构化错误与日志。"""
import os
import sys
import tempfile
import unittest
from pathlib import Path

BASE = os.environ.get("PF_BASE", r"D:\PandapowerPF")
sys.path.insert(0, BASE)
from pfbench.core import Project, ProjectLoadError, ProjectSaveError, WORKSPACE
from pfbench import certificates, engine, maintenance, solver_adapter
from pfbench.logging_utils import get_logger, setup_logging
from ui import parsers


class EngineeringTest(unittest.TestCase):
    def test_certificate_interface(self):
        self.assertTrue(callable(certificates.kkt_certificate))
        self.assertTrue(callable(certificates.milp_relaxation_certificate))
        self.assertTrue(callable(certificates._kkt))
        self.assertAlmostEqual(certificates._mip_gap(type("R", (), {"mip_gap": 0.25})()), 0.25)

    def test_engine_returns_structured_error(self):
        p = Project.load(WORKSPACE / "示例工程 - IEEE 9 节点")
        with self.assertLogs("pfbench.engine", level="ERROR"):
            res = engine.run_calculation(p.net, {**p.case, "calc": "unknown_method"})
        self.assertFalse(res["ok"])
        self.assertIn("未知计算类型", res["message"])
        self.assertTrue(res["detail"])

    def test_project_load_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertLogs("pfbench.core", level="ERROR"):
                with self.assertRaises(ProjectLoadError):
                    Project.load(Path(tmp))
            with self.assertLogs("pfbench.core", level="ERROR"):
                with self.assertRaises(ProjectLoadError):
                    Project.load(Path(tmp) / "missing")

    def test_project_save_error(self):
        p = Project.load(WORKSPACE / "示例工程 - IEEE 9 节点")
        with tempfile.TemporaryDirectory() as tmp:
            blocker = Path(tmp) / "blocker"
            blocker.write_text("x", encoding="utf-8")
            with self.assertLogs("pfbench.core", level="ERROR"):
                with self.assertRaises(ProjectSaveError):
                    p.save(blocker / "project")

    def test_all_maintenance_entry_validation(self):
        entries = [
            (maintenance.plan_maintenance, "基础排程"),
            (maintenance.plan_maintenance_milp, "MILP 排程"),
            (maintenance.plan_maintenance_shift, "平移排程"),
            (maintenance.plan_maintenance_ops, "操作票"),
            (maintenance.plan_maintenance_ops_multi, "跨班组多技能"),
            (maintenance.plan_maintenance_ops_slots, "分时人数"),
        ]
        for fn, label in entries:
            with self.subTest(fn=label, case="bad_window"):
                with self.assertLogs("pfbench.maintenance", level="WARNING"):
                    r = fn([(5, 5)])
                self.assertFalse(r.get("ok"), label)
                self.assertIn("输入无效", r.get("message", ""))
            with self.subTest(fn=label, case="dup_crews"):
                with self.assertLogs("pfbench.maintenance", level="WARNING"):
                    r = fn([(9, 11)], crews=["班组A", "班组A"])
                self.assertFalse(r.get("ok"), label)
                self.assertIn("班组名称不能重复", r.get("message", ""))
        with self.subTest(fn="two_stage", case="bad_window"):
            with self.assertLogs("pfbench.maintenance", level="WARNING"):
                r = maintenance.plan_maintenance_ops_individuals_two_stage(
                    [(5, 5)], [{"name": "张三", "crew": "班组A", "skills": {"高压": 2}}])
            self.assertFalse(r.get("ok"))
            self.assertIn("输入无效", r.get("message", ""))

    def test_maintenance_input_validation(self):
        with self.assertLogs("pfbench.maintenance", level="WARNING"):
            r = maintenance.plan_maintenance_ops([(5, 5)])
        self.assertFalse(r["ok"])
        self.assertIn("输入无效", r["message"])
        with self.assertLogs("pfbench.maintenance", level="WARNING"):
            r2 = maintenance.plan_maintenance_ops_individuals([(10, 14)], [])
        self.assertFalse(r2["ok"])
        self.assertIn("没有人员", r2["message"])
        with self.assertLogs("pfbench.maintenance", level="WARNING"):
            r3 = maintenance.plan_maintenance_ops_individuals([(0, 0)],
                [{"name": "张三", "crew": "班组A", "skills": {"高压": 2}}])
        self.assertFalse(r3["ok"])
        self.assertIn("开始时间必须早于结束时间", r3["message"])

    def test_policy_import_error(self):
        missing = str(Path(tempfile.gettempdir()) / "pfbench-missing-policy.json")
        with self.assertLogs("pfbench.solver_adapter", level="WARNING"):
            res = solver_adapter.import_solver_policy(missing, mode="merge")
        self.assertIn("_import", res)
        self.assertFalse(res["_import"]["ok"])
        self.assertIn("error", res["_import"])

    def test_ui_parser_interface(self):
        self.assertEqual(parsers._parse_windows("8-12,18-20"), [(8, 12), (18, 20)])
        self.assertIsNone(parsers._parse_windows("bad"))
        self.assertEqual(parsers._parse_list("1,2,3", 3), ["1", "2", "3"])
        inds = parsers._parse_individuals(
            "张三|班组A|高压:2,低压:2;李四|班组B|低压:2")
        self.assertEqual([x["name"] for x in inds], ["张三", "李四"])
        self.assertEqual(inds[0]["skills"]["高压"], 2.0)
        rules = parsers._parse_skill_reqs("默认=高压:1;边界:12=高压:2")
        self.assertIsInstance(rules, dict)
        self.assertIn("边界:12", rules)

    def test_logging_writes_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            log_path = Path(tmp) / "logs" / "pfbench.log"
            try:
                logger = setup_logging(level="INFO", log_file=str(log_path), force=True)
                get_logger("test").info("engineering-log-test")
                for h in logger.handlers:
                    h.flush()
                self.assertIn("engineering-log-test", log_path.read_text(encoding="utf-8"))
            finally:
                setup_logging(log_file=None, force=True)


if __name__ == "__main__":
    unittest.main()
