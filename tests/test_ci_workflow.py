# -*- coding: utf-8 -*-
"""CI 工作流与测试分组一致性验证。"""
import os
import sys
import unittest
from pathlib import Path

BASE = os.environ.get("PF_BASE", r"D:\PandapowerPF")
sys.path.insert(0, BASE)
import ci_tests
import yaml


class CIWorkflowTest(unittest.TestCase):
    def _workflow(self):
        path = Path(BASE) / ".github" / "workflows" / "regression.yml"
        with open(path, "r", encoding="utf-8") as fh:
            return yaml.safe_load(fh)

    def test_matrix_and_groups_cover_all_tests(self):
        data = self._workflow()
        job = next(iter(data["jobs"].values()))
        matrix = job["strategy"]["matrix"]
        self.assertEqual(set(matrix["os"]), {"ubuntu-latest", "windows-latest"})
        self.assertEqual(set(matrix["group"]), {"core", "ui", "policy", "engineering"})
        self.assertEqual(matrix["python-version"], ["3.12"])
        covered = set()
        for group in matrix["group"]:
            for pattern in ci_tests.GROUPS.get(group, []):
                covered.update(p.name for p in (Path(BASE) / "tests").glob(pattern))
        all_tests = {p.name for p in (Path(BASE) / "tests").glob("test_*.py")}
        self.assertEqual(covered, all_tests)

    def test_workflow_runs_group_runner(self):
        data = self._workflow()
        job = next(iter(data["jobs"].values()))
        runs = [s.get("run", "") for s in job["steps"]]
        self.assertTrue(any("ci_tests.py --group" in r for r in runs))


if __name__ == "__main__":
    unittest.main()
