# -*- coding: utf-8 -*-
"""额外覆盖：界面文本解析、峰值/MISOCP 分支与求解器策略适配层。

只做进程内验证，持久化内容均写入临时目录；不修改生产代码、工程文件或仓库输出。
"""
import base64
import copy
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import pandas as pd

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)

from pfbench import cut_pool, optimize, peaks, solver_adapter, timeseries
from pfbench import socp_misocp
from pfbench.core import Project, WORKSPACE
from ui import parsers

try:
    import cvxpy as _cvxpy
except Exception:  # pragma: no cover - 环境缺依赖时跳过求解器相关测试
    _cvxpy = None

_CVXPY_SOLVERS = set(_cvxpy.installed_solvers()) if _cvxpy is not None else set()
HAS_CLARABEL = "CLARABEL" in _CVXPY_SOLVERS
HAS_BOTH_SOLVERS = {"CLARABEL", "SCS"}.issubset(_CVXPY_SOLVERS)


class _FakeSolverStats:
    def __init__(self, extra_stats=None):
        self.extra_stats = extra_stats


class _FakeSolution:
    def __init__(self, x, z, s):
        self.x = x
        self.z = z
        self.s = s


class _FakeClarabelSolver:
    def __init__(self, solution):
        self._solution = solution

    def get_solution(self):
        return self._solution


class _FakeProblem:
    """solver_adapter 的最小伪问题，用于覆盖各条提取/降级分支。"""

    def __init__(self, extra_stats=None, cache=None, fail_solvers=None, on_solve=None):
        self.solver_stats = _FakeSolverStats(extra_stats)
        self._solver_cache = cache or {}
        self.fail_solvers = set(fail_solvers or ())
        self.on_solve = on_solve
        self.calls = []
        self.data_error = None
        self._data_resp = None
        self.target = None

    def solve(self, solver=None, **kwargs):
        self.calls.append((solver, kwargs))
        if solver in self.fail_solvers:
            raise RuntimeError("solver failed")
        if self.on_solve is not None:
            self.on_solve(self, solver, kwargs)

    def get_problem_data(self, target):
        self.target = target
        if self.data_error is not None:
            raise self.data_error
        return self._data_resp, [], {}


def _valid_lp_data():
    # min x, A=[[1]], b=[1], c=[1]；原始/对偶最优分别为 x=1,s=0 与 y=-1。
    return {"A": np.array([[1.0]]), "b": np.array([1.0]), "c": np.array([1.0])}


class UIParsersExtraTest(unittest.TestCase):
    def test_parse_list_and_crew_hours(self):
        self.assertIsNone(parsers._parse_list("", 2))
        self.assertEqual(parsers._parse_list("a，b, c", 4), ["a", "b", "c", None])
        self.assertEqual(parsers._parse_list("a,b", 1), ["a"])
        self.assertIsNone(parsers._parse_crew_hours("", 3))
        self.assertEqual(parsers._parse_crew_hours("4；6;8", 3),
                         {"班组A": 4.0, "班组B": 6.0, "班组C": 8.0})
        self.assertEqual(parsers._parse_crew_hours("x;5", 3), {"班组B": 5.0})

    def test_parse_crew_skills_slots_and_combos(self):
        self.assertIsNone(parsers._parse_crew_skills("", 2))
        self.assertEqual(
            parsers._parse_crew_skills("a,b；c;d:e", 3),
            {"班组A": ["a", "b"], "班组B": ["c"], "班组C": ["d:e"]},
        )
        self.assertEqual(parsers._parse_slots("1-3，5, 7.0-8.9, bad, -1"),
                         [1, 2, 3, 5, 7, 8])
        self.assertEqual(parsers._parse_slots(""), [])
        self.assertIsNone(parsers._parse_crew_slots("", 2))
        self.assertEqual(
            parsers._parse_crew_slots("1-2；4;", 3),
            {"班组A": [1, 2], "班组B": [4], "班组C": []},
        )
        self.assertIsNone(parsers._parse_combos("", 3))
        self.assertEqual(parsers._parse_combos("a+b，c", 3),
                         [["a", "b"], ["c"], ["a", "b"]])

    def test_parse_skill_requirements_and_helper_costs(self):
        self.assertIsNone(parsers._parse_skill_reqs(""))
        self.assertEqual(parsers._parse_skill_reqs("焊工:2,电工"),
                         ["焊工:2", "电工:1"])
        self.assertEqual(
            parsers._parse_skill_reqs("焊工=2,3;电工=1"),
            {"焊工": ["2:1", "3:1"], "电工": ["1:1"]},
        )
        self.assertEqual(parsers._parse_skill_reqs("焊工=2;3"),
                         {"焊工": ["2:1"], "默认": ["3:1"]})
        self.assertIsNone(parsers._parse_helper_costs(""))
        self.assertEqual(
            parsers._parse_helper_costs("班组A:10；班组B:bad;班组C"),
            {"班组A": 10.0},
        )
        self.assertEqual(parsers._parse_helper_costs("A:1.5; B:2"),
                         {"A": 1.5, "B": 2.0})

    def test_parse_individual_shifts_and_leave(self):
        self.assertIsNone(parsers._parse_ind_shifts(""))
        self.assertEqual(
            parsers._parse_ind_shifts("张三:1-2,4-5；李四:3;王五:x-y,2-3"),
            {"张三": [(1, 2), (4, 5)], "王五": [(2, 3)]},
        )
        self.assertIsNone(parsers._parse_ind_leave(""))
        self.assertEqual(
            parsers._parse_ind_leave("张三:1-2,4；李四:3-3；王五:x"),
            {"张三": [1, 2, 4], "李四": [3]},
        )

    def test_parse_individuals_and_rotations(self):
        self.assertIsNone(parsers._parse_individuals(""))
        rows = parsers._parse_individuals(
            "张三|班组A|焊工:2,电工:1；李四|班组B|坏:xx;不完整|班组C"
        )
        self.assertEqual(len(rows), 2)
        self.assertEqual(
            rows[0],
            {"name": "张三", "crew": "班组A", "skills": {"焊工": 2.0, "电工": 1.0}},
        )
        self.assertEqual(rows[1], {"name": "李四", "crew": "班组B", "skills": {}})
        self.assertIsNone(parsers._parse_rotations("", 2))
        self.assertEqual(
            parsers._parse_rotations("1-2,4-4;3-3|5-5;6-6", 2),
            [{"班组A": [(1, 2), (4, 4)], "班组B": [(3, 3)]},
             {"班组A": [(5, 5)], "班组B": [(6, 6)]}],
        )

    def test_parse_partial_vac_skill_staff_and_counts(self):
        self.assertIsNone(parsers._parse_partial_vac("", 2))
        self.assertEqual(
            parsers._parse_partial_vac("1:2-4,3:5-6；2:7-8", 2),
            {"班组A": [(1, 2, 4), (3, 5, 6)], "班组B": [(2, 7, 8)]},
        )
        self.assertIsNone(parsers._parse_skill_staff("", 2))
        self.assertEqual(
            parsers._parse_skill_staff("焊工:2,电工:1；焊工:3", 2),
            {"班组A": {"焊工": 2, "电工": 1}, "班组B": {"焊工": 3}},
        )
        self.assertIsNone(parsers._parse_skill_counts("", 2))
        self.assertEqual(
            parsers._parse_skill_counts("焊工:2+电工:1，焊工:3", 3),
            [{"焊工": 2, "电工": 1}, {"焊工": 3}, {"焊工": 2, "电工": 1}],
        )

    def test_parse_crew_ranges_days_slots_int_and_windows(self):
        self.assertIsNone(parsers._parse_crew_ranges("", 2))
        self.assertEqual(
            parsers._parse_crew_ranges("1-2,4；3-3;x-y;5", 4),
            {"班组A": [(1, 2)], "班组B": [(3, 3)]},
        )
        self.assertIsNone(parsers._parse_crew_days("", 2))
        self.assertEqual(
            parsers._parse_crew_days("1-2,4；5", 2),
            {"班组A": [1, 2, 4], "班组B": [5]},
        )
        self.assertEqual(parsers._parse_slots_int("1，2, x, 3.9, -4"),
                         [1, 2, 3, -4])
        self.assertEqual(parsers._parse_slots_int(""), [])
        self.assertIsNone(parsers._parse_windows(""))
        self.assertEqual(
            parsers._parse_windows("8-12，18-20, x-3, 5, -1"),
            [(8, 12), (18, 20)],
        )

    def test_long_crew_names_fallback(self):
        hours = ";".join(str(i + 1) for i in range(11))
        self.assertEqual(parsers._parse_crew_hours(hours, 11)["班组11"], 11.0)
        self.assertIn("班组11",
                      parsers._parse_crew_skills(";".join("s" for _ in range(11)), 11))
        self.assertEqual(
            parsers._parse_crew_slots(";".join("1" for _ in range(11)), 11)["班组11"],
            [1],
        )
        rotations = parsers._parse_rotations(";".join("1-1" for _ in range(11)), 11)
        self.assertEqual(rotations[0]["班组11"], [(1, 1)])
        vac = parsers._parse_partial_vac(";".join("1:1-1" for _ in range(11)), 11)
        self.assertEqual(vac["班组11"], [(1, 1, 1)])
        staff = parsers._parse_skill_staff(";".join("s:1" for _ in range(11)), 11)
        self.assertEqual(staff["班组11"], {"s": 1})
        ranges = parsers._parse_crew_ranges(";".join("1-1" for _ in range(11)), 11)
        self.assertEqual(ranges["班组11"], [(1, 1)])
        days = parsers._parse_crew_days(";".join("1-1" for _ in range(11)), 11)
        self.assertEqual(days["班组11"], [1])


@unittest.skipUnless(HAS_CLARABEL, "需要 cvxpy + CLARABEL 求解器")
class PeaksAndMisocpExtraTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.net = Project.load(WORKSPACE / "示例工程 - 储能与无功").net
        cls.ieee9 = Project.load(WORKSPACE / "示例工程 - IEEE 9 节点").net
        cls.profile = timeseries.synthetic_profiles(4)
        cls.sc1 = optimize.make_scenarios(cls.profile, n=1, seed=11)
        cls.sc2 = optimize.make_scenarios(cls.profile, n=2, seed=11)

    def test_peak_curve_adaptive_without_dual_derivatives(self):
        # 对偶斜率/分量均缺失时，区间界走弦误差与二阶差分兜底。
        calls = []

        def fake_min_peak(net, profile, step_hours=1, terminal_soc=None,
                          storage_scale=1.0):
            x = float(storage_scale)
            calls.append(x)
            return {"ok": True, "min_peak_mw": 10.0 + 4.0 * (1.0 - x) ** 2}

        with mock.patch.object(peaks, "_min_peak_socp",
                               side_effect=fake_min_peak):
            adaptive = peaks.peak_curve_adaptive(
                self.net, self.sc1, tol=0.0, max_points=3, step_hours=1
            )
        self.assertGreaterEqual(len(adaptive["scales"]), 3)
        self.assertTrue(calls)
        self.assertTrue(all(s["对偶证书"] is None
                            for s in adaptive["segments"]))
        cert = adaptive["certificate"]
        self.assertFalse(cert["dual_certified_all"])
        self.assertIsNone(cert["cone_residual_max"])
        self.assertIsNone(cert["kkt_all_ok"])
        self.assertFalse(cert["dual_infeasible_any"])
        self.assertGreater(adaptive["total_error"], 0.0)

    def test_peak_sensitivity_curve_and_adaptive_error_bounds(self):
        sens = peaks.peak_sensitivity(self.net, self.sc2, step_hours=1, low=0.8)
        self.assertEqual(len(sens), 2)
        for item in sens:
            self.assertIsNotNone(item["peak"])
            self.assertGreaterEqual(item["slope"], 0.0)

        curve = peaks.peak_curve(self.net, self.sc1, step_hours=1)
        self.assertEqual(curve["scales"], [0.0, 0.25, 0.5, 0.75, 1.0])
        self.assertEqual(len(curve["curves"]), 1)
        self.assertEqual(len(curve["curves"][0]), 5)
        self.assertTrue(all(v is not None for v in curve["curves"][0]))

        adaptive = peaks.peak_curve_adaptive(
            self.net, self.sc1, tol=0.0, max_points=4, step_hours=1
        )
        self.assertGreaterEqual(len(adaptive["scales"]), 3)
        self.assertEqual(adaptive["scales"], sorted(adaptive["scales"]))
        self.assertEqual(len(adaptive["segments"]), len(adaptive["scales"]) - 1)
        self.assertEqual(len(adaptive["curves"][0]), len(adaptive["scales"]))
        self.assertFalse(adaptive["certificate"]["meets_budget"])
        self.assertGreaterEqual(adaptive["total_error"], 0.0)
        self.assertGreaterEqual(adaptive["worst_error"], 0.0)

        budget = peaks.peak_curve_adaptive(
            self.net, self.sc1, max_points=4, step_hours=1, error_budget=1e9
        )
        self.assertEqual(budget["scales"], [0.0, 1.0])
        self.assertTrue(budget["certificate"]["meets_budget"])

    def test_misocp_empty_scenarios(self):
        for fn in (socp_misocp.solve_misocp_chance,
                   socp_misocp.solve_misocp_shared,
                   socp_misocp.solve_misocp_peaks,
                   socp_misocp.solve_misocp_pwl,
                   socp_misocp.solve_misocp_pwl_adaptive):
            with self.subTest(fn=fn.__name__):
                r = fn(self.net, [])
                self.assertFalse(r.get("ok"))
                self.assertIn("没有场景", r.get("message", ""))

    def test_misocp_success_paths_on_storage_project(self):
        shared = socp_misocp.solve_misocp_shared(
            self.net, self.sc2, epsilon=0.5, import_limit_mw=25.0,
            step_hours=1, max_iter=3,
        )
        self.assertTrue(shared["ok"], shared.get("message"))
        self.assertEqual(len(shared["table"]), 2)
        self.assertEqual(int((shared["table"]["选中"] == "是").sum()), 1)
        self.assertEqual(shared["stats"]["场景数"], 2)
        self.assertIn("联合目标值", shared["stats"])
        self.assertIn("松弛KKT", shared["stats"])
        self.assertIsNotNone(shared["relaxation_certificate"])

        peak_res = socp_misocp.solve_misocp_peaks(
            self.net, self.sc2, epsilon=0.5, import_limit_mw=25.0,
            step_hours=1, max_iter=3,
        )
        self.assertTrue(peak_res["ok"], peak_res.get("message"))
        self.assertEqual(len(peak_res["table"]), 2)
        self.assertIn("所需储能容量比例", peak_res["stats"])
        self.assertIn("峰值割轮数", peak_res["stats"])
        self.assertIsNotNone(peak_res["relaxation_certificate"])

        pwl = socp_misocp.solve_misocp_pwl(
            self.net, self.sc2, epsilon=0.5, import_limit_mw=25.0,
            step_hours=1, max_iter=2, scales=[0.0, 0.5, 1.0],
        )
        self.assertTrue(pwl["ok"], pwl.get("message"))
        self.assertEqual(pwl["stats"]["分段点"], 3)
        self.assertEqual(len(pwl["table"]), 2)
        self.assertIn("峰值割轮数", pwl["stats"])
        self.assertIsInstance(pwl["cut_pool"], list)

    def test_misocp_failure_paths_without_storage(self):
        kwargs = dict(epsilon=0.5, step_hours=1, max_iter=1,
                      import_limit_mw=25.0)
        for fn in (socp_misocp.solve_misocp_chance,
                   socp_misocp.solve_misocp_shared,
                   socp_misocp.solve_misocp_peaks):
            with self.subTest(fn=fn.__name__):
                r = fn(self.ieee9, self.sc2, **kwargs)
                self.assertFalse(r.get("ok"))
        pwl = socp_misocp.solve_misocp_pwl(
            self.ieee9, self.sc2, scales=[0.0, 1.0], **kwargs
        )
        self.assertFalse(pwl.get("ok"))
        adaptive = socp_misocp.solve_misocp_pwl_adaptive(
            self.ieee9, self.sc2, max_points=2, **kwargs
        )
        self.assertFalse(adaptive.get("ok"))

    def test_adaptive_cut_pool_persistence_and_refinement(self):
        with tempfile.TemporaryDirectory() as tmp:
            pool_path = os.path.join(tmp, "pool.json")
            with mock.patch.object(cut_pool, "_PWL_POOL_PATH", pool_path):
                r = socp_misocp.solve_misocp_pwl_adaptive(
                    self.net, self.sc2, epsilon=0.5, import_limit_mw=25.0,
                    step_hours=1, max_iter=2, max_points=4,
                    error_budget=1e9, use_cut_pool=True,
                )
                self.assertTrue(r["ok"], r.get("message"))
                fingerprint = cut_pool.network_fingerprint(self.net)
                key = f"{fingerprint}|2|25.0|0.5"
                saved = cut_pool.get_pwl_cut_pool()
                self.assertIn(key, saved)
                self.assertIsInstance(saved[key], list)
                self.assertTrue(r["stats"]["误差证书满足预算"])
                self.assertEqual(r["stats"]["割池版本"],
                                 cut_pool._PWL_POOL_VERSION)
                self.assertEqual(r["stats"]["网络指纹"], fingerprint)
                self.assertTrue(os.path.exists(pool_path))

                refine = socp_misocp.solve_misocp_pwl_adaptive(
                    self.net, self.sc1, epsilon=0.5, import_limit_mw=30.0,
                    step_hours=1, max_iter=2, max_points=3, tol=0.0,
                    use_cut_pool=False,
                )
                self.assertTrue(refine["ok"], refine.get("message"))
                self.assertGreaterEqual(refine["stats"]["分段点"], 3)
                self.assertFalse(refine["stats"]["误差证书满足预算"])
                self.assertEqual(len(refine["table"]), 1)


class CutPoolExtraTest(unittest.TestCase):
    def test_network_fingerprint_branches(self):
        net_ok = {
            "bus": pd.DataFrame({"vn_kv": [110.0, 20.0],
                                 "vm_pu": [1.0, 1.0],
                                 "ignored": [1, 2]}),
            "line": pd.DataFrame({"from_bus": [0], "to_bus": [1],
                                  "r_ohm_per_km": [0.1],
                                  "ignored": [9]}),
            "load": pd.DataFrame({"bus": [], "p_mw": []}),
            "trafo": pd.DataFrame({"foo": [1]}),
        }
        fp = cut_pool.network_fingerprint(net_ok)
        self.assertRegex(fp, r"^[0-9a-f]{12}$")
        self.assertEqual(fp, cut_pool.network_fingerprint(net_ok))
        changed = {k: v.copy() for k, v in net_ok.items()}
        changed["bus"].loc[0, "vn_kv"] = 220.0
        self.assertNotEqual(fp, cut_pool.network_fingerprint(changed))
        self.assertRegex(cut_pool.network_fingerprint({}), r"^[0-9a-f]{12}$")

    def test_pool_persistence_migration_and_clear(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "pool.json")
            with mock.patch.object(cut_pool, "_PWL_POOL_PATH", path):
                self.assertEqual(cut_pool.get_pwl_cut_pool(), {})
                self.assertEqual(cut_pool.pwl_cut_pool_version(),
                                 cut_pool._PWL_POOL_VERSION)
                cut_pool._save_pool_file({"k": [[0, 1]]})
                with open(path, encoding="utf-8") as fh:
                    raw = json.load(fh)
                self.assertEqual(raw["version"], cut_pool._PWL_POOL_VERSION)
                self.assertEqual(raw["entries"], {"k": [[0, 1]]})
                self.assertEqual(cut_pool._load_pool_file(), {"k": [[0, 1]]})
                self.assertEqual(cut_pool.get_pwl_cut_pool(), {"k": [[0, 1]]})

                # 旧格式键迁移：fp|S|scales|L|eps|sumP -> fp|S|L|eps
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump({"fp|2|3|25.0|0.5|99": [[0, 1]],
                               "short": [[1]]}, fh)
                self.assertEqual(cut_pool._load_pool_file(),
                                 {"fp|2|25.0|0.5": [[0, 1]],
                                  "short": [[1]]})
                self.assertEqual(cut_pool._migrate_pool_entries(None), {})
                self.assertEqual(cut_pool._migrate_pool_entries({}), {})
                self.assertEqual(
                    cut_pool._migrate_pool_entries({"a|b|c|d|e|f": []}),
                    {"a|b|d|e": []},
                )

                with open(path, "w", encoding="utf-8") as fh:
                    fh.write("{bad")
                self.assertEqual(cut_pool._load_pool_file(), {})
                cut_pool._save_pool_file({"x": []})
                self.assertEqual(cut_pool.get_pwl_cut_pool(), {"x": []})
                cut_pool.clear_pwl_cut_pool()
                self.assertFalse(os.path.exists(path))
                self.assertEqual(cut_pool.get_pwl_cut_pool(), {})
                # 目标路径为目录时保存/清理异常被吞掉。
                with mock.patch.object(cut_pool, "_PWL_POOL_PATH", tmp):
                    cut_pool._save_pool_file({"x": []})
                    cut_pool.clear_pwl_cut_pool()
                self.assertFalse(os.path.exists(path))


class SolverAdapterExtraTest(unittest.TestCase):
    _ENV_KEYS = ("PF_POLICY_KEY_PATH", "PF_POLICY_ENV_PATH",
                 "PF_POLICY_PASSPHRASE", "PF_POLICY_KEY")
    _ATTRS = ("SOLVER_POLICY", "PROJECT_POLICIES", "CASE_POLICIES",
              "_POLICY_LOADED", "_LOAD_INFO", "MIGRATION_POLICY",
              "_MIGRATION_CHAIN", "_CURRENT_PROJECT", "_CURRENT_CASE",
              "_POLICY_KEYS", "POLICY_HMAC_KEY", "POLICY_PASSPHRASE",
              "_POLICY_PATH", "_POLICY_KEY_PATH", "_POLICY_ENV_PATH")

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._env = {k: os.environ.get(k) for k in self._ENV_KEYS}
        self.addCleanup(self._restore_env)
        self._saved = {name: copy.deepcopy(getattr(solver_adapter, name))
                       for name in self._ATTRS}
        self.addCleanup(self._restore_attrs)
        os.environ["PF_POLICY_KEY_PATH"] = os.path.join(self._tmp.name, "keys.json")
        os.environ["PF_POLICY_ENV_PATH"] = os.path.join(self._tmp.name, "env.json")
        os.environ.pop("PF_POLICY_PASSPHRASE", None)
        os.environ.pop("PF_POLICY_KEY", None)
        solver_adapter._POLICY_PATH = os.path.join(
            self._tmp.name, "solver_policy.json"
        )
        solver_adapter._POLICY_KEY_PATH = os.path.join(self._tmp.name, "keys.json")
        solver_adapter._POLICY_ENV_PATH = os.path.join(self._tmp.name, "env.json")
        solver_adapter.SOLVER_POLICY.clear()
        solver_adapter.SOLVER_POLICY.update(solver_adapter._default_policy())
        solver_adapter.PROJECT_POLICIES.clear()
        solver_adapter.CASE_POLICIES.clear()
        solver_adapter._POLICY_LOADED = False
        solver_adapter._LOAD_INFO = {}
        solver_adapter._MIGRATION_CHAIN.clear()
        solver_adapter._CURRENT_PROJECT = ""
        solver_adapter._CURRENT_CASE = ""
        solver_adapter._POLICY_KEYS.clear()
        solver_adapter.POLICY_HMAC_KEY = "PF-policy-passphrase-2026"
        solver_adapter.POLICY_PASSPHRASE = "PF-policy-passphrase-2026"
        solver_adapter.MIGRATION_POLICY.clear()
        solver_adapter.MIGRATION_POLICY.update({
            "unknown": "best_effort", "checksum_mismatch": "warn",
            "signature_failure": "warn",
        })
        self.policy_path = solver_adapter._POLICY_PATH

    def _restore_env(self):
        for k, v in self._env.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    def _restore_attrs(self):
        for name, val in self._saved.items():
            cur = getattr(solver_adapter, name)
            if isinstance(cur, dict) and isinstance(val, dict):
                cur.clear()
                cur.update(copy.deepcopy(val))
            elif isinstance(cur, list) and isinstance(val, list):
                cur.clear()
                cur.extend(copy.deepcopy(val))
            else:
                setattr(solver_adapter, name, val)

    def _write_policy(self, data):
        with open(self.policy_path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def test_default_merge_routes_and_case_resolution(self):
        default = solver_adapter._default_policy()
        self.assertEqual(default, {"prefer": "CLARABEL", "fallback": "SCS",
                                   "allow_fallback": True, "routes": {}})
        merged = solver_adapter._merge_policy(
            default, {"prefer": "SCS",
                      "routes": {"sdp": {"prefer": "SCS"}, "lp": "HIGHS"}}
        )
        self.assertEqual(merged["prefer"], "SCS")
        self.assertEqual(merged["routes"]["sdp"], {"prefer": "SCS"})
        self.assertEqual(merged["routes"]["lp"], "HIGHS")
        nested = solver_adapter._merge_policy(
            {"routes": {"sdp": {"prefer": "CLARABEL", "fallback": "SCS"}}},
            {"routes": {"sdp": {"fallback": "CLARABEL"}}},
        )
        self.assertEqual(nested["routes"]["sdp"],
                         {"prefer": "CLARABEL", "fallback": "CLARABEL"})

        out = solver_adapter.set_solver_policy(
            prefer="SCS", fallback="CLARABEL", allow_fallback=False,
            routes={"sdp": {"prefer": "SCS", "fallback": "CLARABEL"}},
            save=False,
        )
        self.assertEqual(out["prefer"], "SCS")
        self.assertFalse(out["allow_fallback"])
        self.assertFalse(os.path.exists(self.policy_path))
        solver_adapter.set_solver_policy(
            project="P", prefer="CLARABEL", fallback="SCS",
            routes={"opf": {"prefer": "SCS"}}, save=False,
        )
        solver_adapter.set_solver_policy(
            project="P", case="C", routes={"opf": {"fallback": "CLARABEL"}},
            save=False,
        )
        eff = solver_adapter.get_effective_policy("P", "C")
        self.assertEqual(eff["project"], "P")
        self.assertEqual(eff["case"], "C")
        self.assertEqual(eff["routes"]["opf"],
                         {"prefer": "SCS", "fallback": "CLARABEL"})
        self.assertEqual(
            solver_adapter.route_solver("opf", "P", "C"),
            {"prefer": "SCS", "fallback": "CLARABEL",
             "allow_fallback": False},
        )
        self.assertEqual(
            solver_adapter.route_solver("unknown", "P", "C"),
            {"prefer": "CLARABEL", "fallback": "SCS",
             "allow_fallback": False},
        )
        self.assertEqual(solver_adapter._case_key("P", "C"), "P::C")
        solver_adapter.set_current_project("P")
        solver_adapter.set_current_case("C")
        self.assertEqual(solver_adapter.get_current_project(), "P")
        self.assertEqual(solver_adapter.get_current_case(), "C")
        self.assertEqual(solver_adapter.get_solver_policy()["case"], "C")

        solver_adapter.reset_solver_policy(save=False, project="P", case="C")
        self.assertNotIn("P::C", solver_adapter.CASE_POLICIES)
        solver_adapter.reset_solver_policy(save=False, project="P")
        self.assertNotIn("P", solver_adapter.PROJECT_POLICIES)
        solver_adapter.reset_solver_policy(save=False)
        self.assertEqual(solver_adapter.SOLVER_POLICY,
                         solver_adapter._default_policy())

    def test_policy_save_load_checksum_signature_and_cache(self):
        solver_adapter.set_solver_policy(
            prefer="SCS", fallback="CLARABEL", allow_fallback=True,
            routes={"sdp": {"prefer": "SCS"}}, save=False,
        )
        solver_adapter.set_solver_policy(project="P", prefer="CLARABEL",
                                         save=False)
        solver_adapter.set_solver_policy(project="P", case="C",
                                         fallback="SCS", save=False)
        path = solver_adapter.save_solver_policy()
        self.assertEqual(path, self.policy_path)
        self.assertTrue(os.path.exists(path))
        with open(path, encoding="utf-8") as fh:
            raw = json.load(fh)
        self.assertEqual(raw["schema"], solver_adapter.POLICY_SCHEMA_VERSION)
        self.assertEqual(raw["signature_alg"], "HMAC-SHA256")
        self.assertEqual(raw["key_id"], solver_adapter._policy_key_id())
        self.assertEqual(
            raw["checksum"],
            solver_adapter._policy_checksum({
                "global": raw["global"], "projects": raw["projects"],
                "cases": raw["cases"],
            }),
        )
        self.assertIn("P", raw["projects"])
        self.assertIn("P::C", raw["cases"])

        solver_adapter.SOLVER_POLICY.clear()
        solver_adapter.PROJECT_POLICIES.clear()
        solver_adapter.CASE_POLICIES.clear()
        solver_adapter._POLICY_LOADED = False
        loaded = solver_adapter.load_solver_policy(force=True)
        self.assertEqual(loaded["prefer"], "SCS")
        self.assertEqual(loaded["routes"]["sdp"]["prefer"], "SCS")
        info = solver_adapter.get_policy_load_info()
        self.assertTrue(info["checksum_ok"])
        self.assertTrue(info["signature_ok"])
        self.assertFalse(info["migrated"])
        self.assertEqual(info["migrations"], [])
        self.assertEqual(info["schema"], solver_adapter.POLICY_SCHEMA_VERSION)
        self.assertEqual(
            solver_adapter.solver_policy_schema_version(),
            solver_adapter.POLICY_SCHEMA_VERSION,
        )
        # 非 force 路径直接使用内存策略，不重新读取已变化的文件。
        self._write_policy({"schema": 3, "global": {"prefer": "CLARABEL"},
                            "projects": {}, "cases": {}})
        cached = solver_adapter.load_solver_policy()
        self.assertEqual(cached["prefer"], "SCS")
        # 保存/版本探测失败路径。
        with mock.patch.object(solver_adapter, "_POLICY_PATH", self._tmp.name):
            self.assertEqual(solver_adapter.save_solver_policy(), "")
            self.assertEqual(
                solver_adapter.solver_policy_schema_version(),
                solver_adapter.POLICY_SCHEMA_VERSION,
            )

    def test_policy_load_missing_invalid_and_migrations(self):
        r = solver_adapter.load_solver_policy(force=True)
        self.assertEqual(r["prefer"], "CLARABEL")
        self.assertTrue(solver_adapter.get_policy_load_info()["warnings"])

        with open(self.policy_path, "w", encoding="utf-8") as fh:
            fh.write("{")
        r = solver_adapter.load_solver_policy(force=True)
        self.assertEqual(r["prefer"], "CLARABEL")

        with open(self.policy_path, "w", encoding="utf-8") as fh:
            json.dump([], fh)
        r = solver_adapter.load_solver_policy(force=True)
        self.assertEqual(r["prefer"], "CLARABEL")

        # 扁平 v1 -> 3
        with open(self.policy_path, "w", encoding="utf-8") as fh:
            json.dump({"prefer": "SCS", "fallback": "CLARABEL"}, fh)
        r = solver_adapter.load_solver_policy(force=True)
        info = solver_adapter.get_policy_load_info()
        self.assertEqual(r["prefer"], "SCS")
        self.assertEqual(info["migrations"], ["1->2", "2->3"])
        self.assertTrue(info["migrated"])
        self.assertIn("2->3", info["migration_chain"])

        # v2 携带历史迁移链与迁移策略
        with open(self.policy_path, "w", encoding="utf-8") as fh:
            json.dump({
                "schema": 2, "global": {"prefer": "SCS"},
                "projects": {"P": {"prefer": "CLARABEL"}},
                "cases": {"P::C": {"fallback": "SCS"}},
                "migration_chain": ["0->1"],
                "migration_policy": {"checksum_mismatch": "reject"},
            }, fh)
        solver_adapter.load_solver_policy(force=True)
        info = solver_adapter.get_policy_load_info()
        self.assertEqual(info["migrations"], ["2->3"])
        self.assertEqual(info["migration_chain"], ["0->1", "2->3"])
        self.assertEqual(
            solver_adapter.get_migration_policy()["checksum_mismatch"],
            "reject",
        )
        self.assertEqual(
            solver_adapter.get_effective_policy("P", "C")["fallback"], "SCS"
        )

        # 无版本字段且无可识别结构：schema=0 不迁移。
        with open(self.policy_path, "w", encoding="utf-8") as fh:
            json.dump({"foo": "bar"}, fh)
        r = solver_adapter.load_solver_policy(force=True)
        info = solver_adapter.get_policy_load_info()
        self.assertEqual(info["schema"], 0)
        self.assertEqual(info["migrations"], [])
        self.assertEqual(r["prefer"], "CLARABEL")

        mp = solver_adapter.set_migration_policy(
            unknown="reject", checksum_mismatch="warn"
        )
        self.assertEqual(mp["unknown"], "reject")
        self.assertEqual(
            solver_adapter.get_migration_policy()["checksum_mismatch"], "warn"
        )

    def test_pure_migration_helpers(self):
        m12 = solver_adapter._migrate_1_to_2({"prefer": "SCS"})
        self.assertEqual(m12["schema"], 2)
        self.assertEqual(m12["global"]["prefer"], "SCS")
        self.assertEqual(m12["projects"], {})
        self.assertEqual(m12["cases"], {})
        m12b = solver_adapter._migrate_1_to_2({
            "global": {"prefer": "SCS"}, "projects": {"P": {}},
            "cases": {"P::C": {}},
        })
        self.assertEqual(m12b["projects"], {"P": {}})
        self.assertEqual(m12b["cases"], {"P::C": {}})
        m23 = solver_adapter._migrate_2_to_3({"schema": 2,
                                               "global": {"prefer": "SCS"}})
        self.assertEqual(m23["schema"], 3)
        self.assertEqual(m23["projects"], {})
        self.assertEqual(m23["cases"], {})

        d, sf, chain = solver_adapter._pure_migrate(
            {"prefer": "SCS", "fallback": "CLARABEL"}
        )
        self.assertEqual(sf, 1)
        self.assertEqual(chain, ["1->2", "2->3"])
        self.assertEqual(d["schema"], 3)
        d, sf, chain = solver_adapter._pure_migrate({"foo": "bar"})
        self.assertEqual(sf, 0)
        self.assertEqual(chain, [])
        self.assertIsNone(d.get("schema"))
        d, sf, chain = solver_adapter._pure_migrate(
            {"schema": 3, "global": {}, "projects": {}, "cases": {}}
        )
        self.assertEqual(sf, 3)
        self.assertEqual(chain, [])

    def test_policy_checksum_and_signature_failure_paths(self):
        payload = {
            "global": {"prefer": "SCS"},
            "projects": {"P": {"prefer": "CLARABEL"}},
            "cases": {"P::C": {"fallback": "SCS"}},
        }
        chk = solver_adapter._policy_checksum(payload)
        good_sig = solver_adapter._policy_hmac(3, chk)

        def write(checksum=chk, signature=good_sig, alg="HMAC-SHA256",
                  key_id=None):
            data = {"schema": 3, **payload, "checksum": checksum,
                    "signature_alg": alg, "signature": signature,
                    "key_id": key_id or solver_adapter._policy_key_id()}
            self._write_policy(data)

        write()
        r = solver_adapter.load_solver_policy(force=True)
        info = solver_adapter.get_policy_load_info()
        self.assertTrue(info["checksum_ok"])
        self.assertTrue(info["signature_ok"])
        self.assertEqual(r["prefer"], "SCS")

        # 非 HMAC 的 sha256 签名字段分支
        write(alg="sha256",
              signature=solver_adapter._policy_signature(3, chk),
              key_id="irrelevant")
        r = solver_adapter.load_solver_policy(force=True)
        info = solver_adapter.get_policy_load_info()
        self.assertTrue(info["signature_ok"])
        self.assertEqual(r["prefer"], "SCS")

        # 模拟拒绝加载前进程内仍是默认策略，以验证“使用默认值”分支。
        solver_adapter.SOLVER_POLICY.clear()
        solver_adapter.SOLVER_POLICY.update(solver_adapter._default_policy())
        solver_adapter.PROJECT_POLICIES.clear()
        solver_adapter.CASE_POLICIES.clear()

        # 校验和不匹配：签名字段对“被改坏的校验和”仍然有效，才能走到不匹配拒绝分支。
        solver_adapter.MIGRATION_POLICY["checksum_mismatch"] = "reject"
        bad_chk = "0" * 64
        write(checksum=bad_chk,
              signature=solver_adapter._policy_hmac(3, bad_chk))
        r = solver_adapter.load_solver_policy(force=True)
        info = solver_adapter.get_policy_load_info()
        self.assertFalse(info["checksum_ok"])
        self.assertTrue(info["signature_ok"])
        self.assertEqual(r["prefer"], "CLARABEL")
        self.assertTrue(any("校验和不匹配" in w for w in info["warnings"]))

        # 签名失败拒绝加载
        solver_adapter.MIGRATION_POLICY["checksum_mismatch"] = "warn"
        solver_adapter.MIGRATION_POLICY["signature_failure"] = "reject"
        write(signature="bad")
        r = solver_adapter.load_solver_policy(force=True)
        info = solver_adapter.get_policy_load_info()
        self.assertTrue(info["checksum_ok"])
        self.assertFalse(info["signature_ok"])
        self.assertEqual(r["prefer"], "CLARABEL")
        self.assertTrue(any("签名" in w for w in info["warnings"]))

        # 未知未来 schema 的拒绝策略
        solver_adapter.MIGRATION_POLICY["signature_failure"] = "warn"
        solver_adapter.MIGRATION_POLICY["unknown"] = "reject"
        self._write_policy({"schema": 99, "global": {"prefer": "SCS"}})
        r = solver_adapter.load_solver_policy(force=True)
        info = solver_adapter.get_policy_load_info()
        self.assertEqual(info["schema"], 99)
        self.assertEqual(r["prefer"], "CLARABEL")
        self.assertTrue(any("未知 schema" in w for w in info["warnings"]))

        # verify_policy_file：正常、校验和错误、未知 key、缺失文件
        solver_adapter.MIGRATION_POLICY["unknown"] = "best_effort"
        write()
        v = solver_adapter.verify_policy_file(self.policy_path)
        self.assertTrue(v["ok"], v)
        self.assertTrue(v["checksum_ok"])
        self.assertTrue(v["signature_ok"])

        self._write_policy({"schema": 3, **payload, "checksum": "0" * 64})
        v = solver_adapter.verify_policy_file(self.policy_path)
        self.assertFalse(v["ok"])
        self.assertFalse(v["checksum_ok"])

        unknown_key = "absent-key-xyz"
        unknown_sig = solver_adapter._policy_hmac(3, chk, key=unknown_key)
        self._write_policy({
            "schema": 3, **payload, "checksum": chk,
            "signature_alg": "HMAC-SHA256",
            "key_id": solver_adapter._key_id_for(unknown_key),
            "signature": unknown_sig,
        })
        v = solver_adapter.verify_policy_file(self.policy_path)
        self.assertTrue(v["key_unavailable"])
        self.assertFalse(v["signature_ok"])
        self.assertFalse(v["ok"], v)

        v = solver_adapter.verify_policy_file(
            os.path.join(self._tmp.name, "missing.json")
        )
        self.assertFalse(v["ok"])
        self.assertIn("error", v)

    def test_policy_import_rejects_tampered_signed_file(self):
        path = solver_adapter.snapshot_policy_history(self._tmp.name)
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        data["checksum"] = "0" * 64
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        res = solver_adapter.import_solver_policy(path, mode="merge")
        self.assertFalse(res["_import"]["ok"])
        self.assertIn("verify", res["_import"])

    def test_policy_import_export_modes(self):
        solver_adapter.set_solver_policy(
            prefer="SCS", fallback="CLARABEL",
            routes={"sdp": {"prefer": "SCS"}}, save=False,
        )
        solver_adapter.set_solver_policy(project="P", prefer="CLARABEL",
                                         save=False)
        solver_adapter.set_solver_policy(project="P", case="C",
                                         prefer="SCS", save=False)
        path = os.path.join(self._tmp.name, "export.json")
        self.assertEqual(solver_adapter.export_solver_policy(path), path)
        with open(path, encoding="utf-8") as fh:
            exported = json.load(fh)
        self.assertTrue({"global", "projects", "cases", "schema", "checksum",
                         "signature", "signature_alg", "key_id"} <= set(exported))
        self.assertEqual(exported["projects"]["P"]["prefer"], "CLARABEL")

        # 缺失文件 -> 保留当前策略并记录导入失败
        res = solver_adapter.import_solver_policy(
            os.path.join(self._tmp.name, "missing.json")
        )
        self.assertFalse(res["_import"]["ok"])
        self.assertEqual(res["_import"]["mode"], "replace")

        # 非 dict JSON -> 直接返回当前策略
        nd = os.path.join(self._tmp.name, "nondict.json")
        with open(nd, "w", encoding="utf-8") as fh:
            json.dump([], fh)
        res = solver_adapter.import_solver_policy(nd)
        self.assertNotIn("_import", res)

        # replace 模式
        replace_path = os.path.join(self._tmp.name, "replace.json")
        with open(replace_path, "w", encoding="utf-8") as fh:
            json.dump({
                "global": {"prefer": "SCS", "fallback": "CLARABEL",
                           "routes": {"sdp": {"prefer": "SCS"}}},
                "projects": {"Q": {"prefer": "CLARABEL"}},
                "cases": {"Q::X": {"prefer": "SCS"}},
            }, fh)
        res = solver_adapter.import_solver_policy(replace_path, mode="replace")
        imp = res["_import"]
        self.assertEqual(imp["projects_added"], 1)
        self.assertEqual(imp["cases_added"], 1)
        self.assertEqual(
            solver_adapter.get_effective_policy("Q", "X")["prefer"], "SCS"
        )

        # replace=False -> merge 模式（含 routes 合并与非 dict route）
        merge_path = os.path.join(self._tmp.name, "merge.json")
        with open(merge_path, "w", encoding="utf-8") as fh:
            json.dump({
                "global": {"prefer": "CLARABEL",
                           "routes": {"sdp": {"fallback": "CLARABEL"},
                                      "lp": "HIGHS"}},
                "projects": {"Q": {"fallback": "SCS"},
                             "R": {"prefer": "SCS"}},
                "cases": {"Q::X": {"allow_fallback": False},
                          "Q::Y": {"prefer": "CLARABEL"}},
            }, fh)
        res = solver_adapter.import_solver_policy(merge_path, replace=False)
        imp = res["_import"]
        self.assertEqual(imp["mode"], "merge")
        self.assertEqual(imp["applied"], 5)
        eff = solver_adapter.get_effective_policy("Q", "X")
        self.assertEqual(eff["prefer"], "SCS")
        self.assertFalse(eff["allow_fallback"])
        self.assertEqual(eff["routes"]["sdp"],
                         {"prefer": "SCS", "fallback": "CLARABEL"})
        self.assertEqual(eff["routes"]["lp"], "HIGHS")

        # conflict 模式：逐键合并并保留冲突项
        solver_adapter.SOLVER_POLICY.clear()
        solver_adapter.SOLVER_POLICY.update(solver_adapter._default_policy())
        solver_adapter.SOLVER_POLICY.update({
            "prefer": "SCS", "routes": {"sdp": {"prefer": "SCS"}},
        })
        solver_adapter.PROJECT_POLICIES.clear()
        solver_adapter.CASE_POLICIES.clear()
        solver_adapter.PROJECT_POLICIES["Q"] = {
            "prefer": "CLARABEL",
            "routes": {"opf": {"prefer": "CLARABEL"}},
        }
        solver_adapter.CASE_POLICIES["Q::X"] = {"prefer": "SCS"}
        conflict_path = os.path.join(self._tmp.name, "conflict.json")
        with open(conflict_path, "w", encoding="utf-8") as fh:
            json.dump({
                "global": {
                    "prefer": "CLARABEL", "fallback": "SCS",
                    "allow_fallback": False,
                    "routes": {"sdp": {"prefer": "CLARABEL"},
                               "lp": {"prefer": "HIGHS"}},
                },
                "projects": {
                    "Q": {
                        "prefer": "SCS", "fallback": "CLARABEL",
                        "routes": {"opf": {"prefer": "SCS"},
                                   "newp": {"prefer": "CLARABEL"}},
                    },
                    "R": {"prefer": "SCS"},
                },
                "cases": {
                    "Q::X": {"prefer": "CLARABEL", "fallback": "SCS"},
                    "Q::Y": {"prefer": "SCS"},
                },
            }, fh)
        res = solver_adapter.import_solver_policy(conflict_path,
                                                  mode="conflict")
        imp = res["_import"]
        self.assertEqual(imp["applied"], 7)
        self.assertEqual(imp["projects_added"], 1)
        self.assertEqual(imp["cases_added"], 1)
        for expected in ("global.prefer", "global.routes.sdp",
                         "project:Q.prefer", "project:Q.routes.opf",
                         "case:Q::X.prefer"):
            self.assertIn(expected, imp["conflicts"])
        self.assertEqual(solver_adapter.PROJECT_POLICIES["R"],
                         {"prefer": "SCS"})
        self.assertEqual(solver_adapter.PROJECT_POLICIES["Q"]["fallback"],
                         "CLARABEL")
        self.assertEqual(
            solver_adapter.PROJECT_POLICIES["Q"]["routes"]["newp"],
            {"prefer": "CLARABEL"},
        )
        self.assertEqual(solver_adapter.CASE_POLICIES["Q::X"]["fallback"],
                         "SCS")
        self.assertEqual(solver_adapter.CASE_POLICIES["Q::Y"],
                         {"prefer": "SCS"})

        # _policy_diff 的 routes 分支
        diff = solver_adapter._policy_diff(
            {"prefer": "SCS", "routes": {"sdp": {"prefer": "SCS"}}},
            {"prefer": "CLARABEL",
             "routes": {"sdp": {"prefer": "CLARABEL"},
                        "lp": {"prefer": "SCS"}}},
        )
        self.assertEqual(diff, ["prefer", "routes.sdp"])

    def test_policy_key_store_legacy_env_rotation_and_encryption(self):
        keyid = solver_adapter._key_id_for("legacy-key")
        with open(solver_adapter._key_store_path(), "w",
                  encoding="utf-8") as fh:
            json.dump({"current": keyid, "keys": {keyid: "legacy-key"}}, fh)
        solver_adapter._POLICY_KEYS.clear()
        solver_adapter.POLICY_HMAC_KEY = "other-key"
        solver_adapter._load_policy_keys()
        self.assertEqual(solver_adapter.POLICY_HMAC_KEY, "legacy-key")
        self.assertIn(keyid, solver_adapter._POLICY_KEYS)

        os.environ["PF_POLICY_KEY"] = "env-key"
        solver_adapter._POLICY_KEYS.clear()
        solver_adapter._load_policy_keys()
        self.assertEqual(solver_adapter.POLICY_HMAC_KEY, "env-key")
        self.assertEqual(
            solver_adapter.get_policy_key_info()["current_key_id"],
            solver_adapter._key_id_for("env-key"),
        )
        os.environ.pop("PF_POLICY_KEY", None)

        res = solver_adapter.rotate_policy_key("rotated-key")
        self.assertEqual(res["key_id"],
                         solver_adapter._key_id_for("rotated-key"))
        self.assertEqual(solver_adapter.POLICY_HMAC_KEY, "rotated-key")
        self.assertIn(res["previous_key_id"], solver_adapter._POLICY_KEYS)
        solver_adapter.set_policy_key("")
        self.assertEqual(solver_adapter.POLICY_HMAC_KEY, "rotated-key")

        # 不持久化环境配置的口令轮换
        rot = solver_adapter.rotate_policy_key_passphrase(
            "no-env-pass", persist_env=False
        )
        self.assertTrue(rot["passphrase_rotated"])
        self.assertFalse(rot["env_config_saved"])
        self.assertFalse(rot["env_config_protected"])
        self.assertEqual(solver_adapter._passphrase(), "no-env-pass")

        # 损坏的加密密钥库应被安全忽略
        with open(solver_adapter._key_store_path(), encoding="utf-8") as fh:
            store = json.load(fh)
        store["blob"]["token"] = "invalid-token"
        with open(solver_adapter._key_store_path(), "w",
                  encoding="utf-8") as fh:
            json.dump(store, fh)
        solver_adapter._POLICY_KEYS.clear()
        solver_adapter.POLICY_HMAC_KEY = "fallback-key"
        solver_adapter._load_policy_keys()
        self.assertIn(solver_adapter._key_id_for("fallback-key"),
                      solver_adapter._POLICY_KEYS)

    def test_store_encryption_fernet_and_legacy_fallback(self):
        os.environ["PF_POLICY_PASSPHRASE"] = "unit-pass"
        obj = {"current": "abc", "keys": {"k": "v"}}
        blob = solver_adapter._encrypt_store(obj)
        self.assertEqual(blob["aead"], "fernet")
        self.assertEqual(solver_adapter._decrypt_store(blob), obj)

        with mock.patch.object(solver_adapter, "_fernet_for",
                               side_effect=RuntimeError("no fernet")):
            blob_v1 = solver_adapter._encrypt_store(obj)
        self.assertEqual(blob_v1["v"], 1)
        self.assertNotIn("aead", blob_v1)
        self.assertEqual(solver_adapter._decrypt_store(blob_v1), obj)

        tampered = dict(blob_v1)
        tampered["tag"] = base64.b64encode(b"\x00" * 32).decode("ascii")
        with self.assertRaises(ValueError):
            solver_adapter._decrypt_store(tampered)

    def test_migration_replay_helpers_and_continuous_report(self):
        history = os.path.join(self._tmp.name, "history")
        os.makedirs(history)
        v1 = os.path.join(history, "v1.json")
        with open(v1, "w", encoding="utf-8") as fh:
            json.dump({"prefer": "SCS", "fallback": "CLARABEL"}, fh)
        v2 = os.path.join(history, "v2.json")
        with open(v2, "w", encoding="utf-8") as fh:
            json.dump({"schema": 2, "global": {"prefer": "SCS"},
                       "projects": {}, "cases": {}}, fh)
        bad = os.path.join(history, "bad.json")
        with open(bad, "w", encoding="utf-8") as fh:
            fh.write("{bad")

        r = solver_adapter.replay_migration_file(v1)
        self.assertTrue(r["ok"])
        self.assertEqual(r["schema_from"], 1)
        self.assertEqual(r["chain"], ["1->2", "2->3"])
        r_bad = solver_adapter.replay_migration_file(bad)
        self.assertFalse(r_bad["ok"])
        self.assertIn("error", r_bad)

        all_res = solver_adapter.replay_migration_files(history)
        self.assertEqual(all_res["count"], 3)
        self.assertFalse(all_res["ok"])
        self.assertTrue(solver_adapter.replay_migration_files([v1])["ok"])
        self.assertTrue(solver_adapter.replay_migration_files(v1)["ok"])
        empty = os.path.join(self._tmp.name, "empty")
        os.makedirs(empty)
        empty_res = solver_adapter.replay_migration_files(empty)
        self.assertIsNone(empty_res["ok"])
        self.assertEqual(empty_res["count"], 0)

        report_path = os.path.join(self._tmp.name, "report.json")
        rep = solver_adapter.continuous_policy_replay(history, report_path)
        self.assertTrue(os.path.exists(report_path))
        self.assertEqual(rep["report_path"], report_path)
        with open(report_path, encoding="utf-8") as fh:
            report = json.load(fh)
        self.assertEqual(report["history_dir"], history)
        self.assertEqual(report["result"]["count"], 3)

    def test_adapter_dual_vector_extraction_and_reconstruct(self):
        p = _FakeProblem(extra_stats={"x": [1, 2], "y": [3], "s": [4]})
        raw = solver_adapter.raw_dual_vectors(p)
        self.assertEqual(raw["solver"], "SCS")
        np.testing.assert_allclose(raw["x"], [1, 2])
        np.testing.assert_allclose(raw["y"], [3])
        np.testing.assert_allclose(raw["s"], [4])

        p = _FakeProblem(cache={"CLARABEL": _FakeClarabelSolver(
            _FakeSolution([1], [2], [3]))})
        raw = solver_adapter.raw_dual_vectors(p)
        self.assertEqual(raw["solver"], "CLARABEL")
        np.testing.assert_allclose(raw["x"], [1])
        np.testing.assert_allclose(raw["y"], [2])
        np.testing.assert_allclose(raw["s"], [3])

        self.assertEqual(
            solver_adapter.raw_dual_vectors(
                _FakeProblem(cache={"CLARABEL": _FakeClarabelSolver(None)})
            ),
            {},
        )
        self.assertEqual(solver_adapter.raw_dual_vectors(_FakeProblem()), {})

        class _BadSolver:
            def get_solution(self):
                raise RuntimeError("boom")

        self.assertEqual(
            solver_adapter.raw_dual_vectors(
                _FakeProblem(cache={"CLARABEL": _BadSolver()})
            ),
            {},
        )

        # 直接读取已有 SCS 向量
        p = _FakeProblem(extra_stats={"x": [1.0], "y": [-1.0], "s": [0.0]})
        p._data_resp = _valid_lp_data()
        rec = solver_adapter.reconstruct_dual(p)
        self.assertTrue(rec["ok"], rec)
        self.assertEqual(rec["solver"], "SCS")
        self.assertFalse(rec["fallback"])
        self.assertEqual(rec["checks"], {"rel_gap": True, "res_pri": True,
                                         "res_dual": True})
        if _cvxpy is not None:
            self.assertEqual(p.target, _cvxpy.SCS)

        # 残差超限
        p = _FakeProblem(extra_stats={"x": [0.0], "y": [0.0], "s": [0.0]})
        p._data_resp = _valid_lp_data()
        rec = solver_adapter.reconstruct_dual(p)
        self.assertFalse(rec["ok"])
        self.assertFalse(rec["checks"]["res_pri"])
        self.assertFalse(rec["checks"]["res_dual"])

        # 无向量且允许降级：SCS 求解后取得向量
        def populate(prob, solver, kwargs):
            prob.solver_stats.extra_stats = {"x": [1.0], "y": [-1.0],
                                             "s": [0.0]}

        p = _FakeProblem(on_solve=populate)
        p._data_resp = _valid_lp_data()
        rec = solver_adapter.reconstruct_dual(p)
        self.assertTrue(rec["ok"], rec)
        self.assertTrue(rec["fallback"])
        self.assertEqual(len(p.calls), 1)

        # 无向量、禁止降级
        p = _FakeProblem()
        rec = solver_adapter.reconstruct_dual(p, allow_fallback=False)
        self.assertFalse(rec["ok"])
        self.assertIn("无可用原始对偶向量", rec["message"])
        self.assertEqual(p.calls, [])

        # 降级求解失败
        def solve_raises(prob, solver, kwargs):
            raise RuntimeError("solver down")

        p = _FakeProblem(on_solve=solve_raises)
        rec = solver_adapter.reconstruct_dual(p)
        self.assertFalse(rec["ok"])
        self.assertIn("降级 SCS 失败", rec["message"])
        self.assertEqual(len(p.calls), 1)

        # 降级成功但仍无向量
        p = _FakeProblem()
        rec = solver_adapter.reconstruct_dual(p)
        self.assertFalse(rec["ok"])
        self.assertIn("无可用原始对偶向量", rec["message"])
        self.assertEqual(len(p.calls), 1)

        # 取问题数据失败
        p = _FakeProblem(extra_stats={"x": [1.0], "y": [-1.0], "s": [0.0]})
        p.data_error = ValueError("no data")
        rec = solver_adapter.reconstruct_dual(p)
        self.assertFalse(rec["ok"])
        self.assertIn("no data", rec["message"])

    def test_solve_with_fallback_unified_kkt_and_probe(self):
        if _cvxpy is None:
            self.skipTest("cvxpy 不可用")

        p = _FakeProblem()
        self.assertEqual(
            solver_adapter.solve_with_fallback(p, prefer="GOOD",
                                               fallback="BAD"),
            "GOOD",
        )
        self.assertEqual([c[0] for c in p.calls], ["GOOD"])

        p = _FakeProblem(fail_solvers={"BAD"})
        self.assertEqual(
            solver_adapter.solve_with_fallback(p, prefer="BAD",
                                               fallback="GOOD"),
            "GOOD",
        )
        self.assertEqual([c[0] for c in p.calls], ["BAD", "GOOD"])

        p = _FakeProblem(fail_solvers={"BAD"})
        with self.assertRaises(RuntimeError):
            solver_adapter.solve_with_fallback(
                p, prefer="BAD", fallback="GOOD", allow_fallback=False
            )
        self.assertEqual([c[0] for c in p.calls], ["BAD"])

        p = _FakeProblem()
        self.assertEqual(solver_adapter.solve_with_fallback(p),
                         str(_cvxpy.CLARABEL))
        self.assertEqual(p.calls[0][0], _cvxpy.CLARABEL)

        # unified_kkt_certificate 成功分支
        p = _FakeProblem(extra_stats={"x": [1.0], "y": [-1.0], "s": [0.0],
                                      "info": {"gap": 0.0}})
        p._data_resp = _valid_lp_data()
        kkt = solver_adapter.unified_kkt_certificate(p)
        self.assertTrue(kkt["available"])
        self.assertTrue(kkt["ok"])
        self.assertEqual(kkt["solver"], "SCS")
        self.assertEqual(kkt["cones"], 0)
        self.assertIsNone(kkt["cone_residual"])
        self.assertEqual(kkt["gap"], 0.0)

        # unified_kkt_certificate 无向量/异常分支
        self.assertFalse(
            solver_adapter.unified_kkt_certificate(_FakeProblem())["available"]
        )
        p = _FakeProblem(extra_stats={"x": [1.0], "y": [-1.0], "s": [0.0]})
        p.data_error = RuntimeError("no data")
        kkt = solver_adapter.unified_kkt_certificate(p)
        self.assertFalse(kkt["available"])
        self.assertIn("error", kkt)

        # probe_adapters
        info = solver_adapter.probe_adapters()
        self.assertEqual(info["cvxpy"], _cvxpy.__version__)
        self.assertIn("CLARABEL", info["solvers"])
        self.assertEqual(info["scs_extra_stats"], "SCS" in info["solvers"])
        self.assertIsInstance(info["clarabel_cache"], bool)
        self.assertIsInstance(info["probed_at"], str)
        with mock.patch.object(solver_adapter, "cp", None):
            none_info = solver_adapter.probe_adapters()
            self.assertIsNone(none_info["cvxpy"])
            self.assertEqual(none_info["solvers"], [])
            self.assertFalse(solver_adapter.adapter_selftest()["ok"])

        if HAS_BOTH_SOLVERS:
            selftest = solver_adapter.adapter_selftest()
            self.assertTrue(selftest["ok"], selftest)
            for name in ("CLARABEL", "SCS"):
                self.assertEqual(selftest[name]["status"], "optimal")
                self.assertTrue(selftest[name]["reconstruct_ok"], selftest)
            compat = solver_adapter.compatibility_matrix()
            self.assertTrue(compat["compatible"], compat)
            self.assertIn("CLARABEL", compat["solvers"])
            self.assertIn("versions", compat)
            self.assertIn("policy", compat)


if __name__ == "__main__":
    unittest.main()
