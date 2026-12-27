# -*- coding: utf-8 -*-
"""CI 工作流与测试分组一致性验证。"""
import os
import sys
import unittest
from pathlib import Path

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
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

    def test_workflow_governance(self):
        data = self._workflow()
        self.assertEqual(data.get("permissions", {}).get("contents"), "read")
        for job in data["jobs"].values():
            for step in job.get("steps", []):
                uses = step.get("uses")
                if uses and "@" in uses:
                    ref = uses.split("@", 1)[1]
                    self.assertRegex(ref, r"^[0-9a-f]{40}$")
        self.assertIn("security", data["jobs"])
        security_runs = "\n".join(
            s.get("run", "") for s in data["jobs"]["security"].get("steps", []))
        self.assertIn("pip_audit", security_runs)
        self.assertIn("bandit", security_runs)
        self.assertIn("secret_scan.py", security_runs)
        self.assertIn("quality", data["jobs"])
        quality_runs = "\n".join(
            s.get("run", "") for s in data["jobs"]["quality"].get("steps", []))
        self.assertIn("ruff check", quality_runs)
        self.assertIn("mypy", quality_runs)
        self.assertIn("coverage", data["jobs"])
        coverage_runs = "\n".join(
            s.get("run", "") for s in data["jobs"]["coverage"].get("steps", []))
        self.assertIn("coverage run", coverage_runs)
        self.assertIn("coverage report", coverage_runs)

    def test_package_metadata_and_required_files(self):
        import tomllib

        data = tomllib.loads((Path(BASE) / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(data["project"]["name"], "pfbench")
        self.assertEqual(data["project"]["license"], "MIT")
        self.assertIn("pfbench = \"pfbench.cli:main\"",
                      (Path(BASE) / "pyproject.toml").read_text(encoding="utf-8"))
        for name in ("LICENSE", "CHANGELOG.md", "CONTRIBUTING.md", "SECURITY.md",
                     "docs/ARCHITECTURE.md", "docs/OPERATIONS.md",
                     "docs/KNOWN_LIMITATIONS.md", "docs/DELIVERY_CHECKLIST.md"):
            self.assertTrue((Path(BASE) / name).exists(), name)

    def test_comfortable_daylight_theme_configuration(self):
        import tomllib

        data = tomllib.loads((Path(BASE) / ".streamlit" / "config.toml").read_text(encoding="utf-8"))
        theme = data["theme"]
        self.assertEqual(theme["base"], "light")
        self.assertEqual(theme["backgroundColor"].upper(), "#F4F7FB")
        self.assertEqual(theme["textColor"].upper(), "#1F2937")
        self.assertNotEqual(theme["backgroundColor"], "#07111F")

    def test_release_workflow_governance(self):
        path = Path(BASE) / ".github" / "workflows" / "release.yml"
        with open(path, "r", encoding="utf-8") as fh:
            data = yaml.safe_load(fh)
        triggers = data.get("on") or data.get(True) or {}
        self.assertIn("v*", triggers["push"]["tags"])
        job = next(iter(data["jobs"].values()))
        self.assertEqual(job["permissions"]["contents"], "write")
        for step in job.get("steps", []):
            uses = step.get("uses")
            if uses and "@" in uses:
                ref = uses.split("@", 1)[1]
                self.assertRegex(ref, r"^[0-9a-f]{40}$")
        runs = "\n".join(s.get("run", "") for s in job["steps"])
        self.assertIn("python -m build", runs)
        self.assertIn("gh release create", runs)


if __name__ == "__main__":
    unittest.main()
