# -*- coding: utf-8 -*-
"""补充回归：network / optimize / renewable 的公开入口与关键分支。

只使用 IEEE 9 节点示例工程与合成曲线，在内存中临时添加新能源与储能元件；
不落地任何工程文件，也不访问网络。断言以结构、维度与一致性为主。
"""
import copy
import os
import sys
from pathlib import Path
import unittest

import numpy as np
import pandas as pd
import pandapower as pp

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)
from pfbench.core import Project, WORKSPACE
from pfbench import network, optimize, renewable, timeseries


def _load_project():
    return Project.load(WORKSPACE / "示例工程 - IEEE 9 节点")


def _add_renewable_and_storage(net):
    """给示例网络补充光伏、风电、其他电源与一台储能，用于覆盖相关分支。"""
    pp.create_sgen(net, 5, p_mw=8.0, q_mvar=0.0, name="光伏电站 A",
                   type="PV", sn_mva=12.0)
    pp.create_sgen(net, 7, p_mw=6.0, q_mvar=0.0, name="Wind Farm B", type="WP")
    pp.create_sgen(net, 4, p_mw=2.0, q_mvar=0.0, name="柴油机组")
    pp.create_storage(net, 5, p_mw=10.0, q_mvar=0.0, max_e_mwh=40.0,
                      soc_percent=50.0, name="储能1")
    net.storage["eta_ch"] = 0.95
    net.storage["eta_dis"] = 0.95


class NetworkExtraTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._project = _load_project()

    def setUp(self):
        self.net = copy.deepcopy(self._project.net)
        _add_renewable_and_storage(self.net)
        self.case = dict(self._project.case)
        self.prof = timeseries.synthetic_profiles(4)

    def _base_net(self):
        return copy.deepcopy(self._project.net)

    def test_headroom_limits_feasible_with_power_cap(self):
        r = network.headroom_limits(self.net, self.prof.iloc[:2], self.case, max_p=2.0)
        self.assertEqual(len(r), 2)
        for col in ("充电上限(MW)", "放电上限(MW)"):
            self.assertIn(col, r.columns)
            self.assertTrue((r[col] >= 0.0).all())
            self.assertTrue((r[col] <= 2.0 + 1e-9).all())

    def test_headroom_limits_base_infeasible_branch(self):
        # 基态最低电压已低于 vmin，应直接返回 0 裕度而不做二分搜索。
        r = network.headroom_limits(self.net, self.prof.iloc[:1], self.case, vmin=0.99)
        self.assertEqual(len(r), 1)
        self.assertEqual(float(r["充电上限(MW)"].iloc[0]), 0.0)
        self.assertEqual(float(r["放电上限(MW)"].iloc[0]), 0.0)

    def test_headroom_limits_without_storage(self):
        r = network.headroom_limits(self._base_net(), self.prof.iloc[:1], self.case)
        self.assertTrue(r.empty)

    def test_check_schedule_feasible(self):
        schedule = pd.DataFrame({"储能功率(MW)": [0.0, 5.0]})
        r = network.check_schedule(self.net, self.prof.iloc[:2], schedule, self.case)
        self.assertTrue(r["ok"])
        self.assertEqual(r["stats"]["校核时段"], 2)
        self.assertEqual(len(r["table"]), 2)
        for col in ("最大负载率(%)", "最低电压", "最高电压", "越限"):
            self.assertIn(col, r["table"].columns)

    def test_check_schedule_missing_and_nonconvergent_branch(self):
        schedule = pd.DataFrame({"储能功率(MW)": [0.0, 5.0]})
        r0 = network.check_schedule(
            self._base_net(), self.prof.iloc[:2], schedule, self.case)
        self.assertFalse(r0["ok"])
        self.assertIn("缺少储能", r0["message"])

        bad_case = {**self.case, "algorithm": "bogus"}
        r = network.check_schedule(self.net, self.prof.iloc[:2], schedule, bad_case)
        self.assertTrue(r["ok"])
        self.assertEqual(r["violations"], 2)
        self.assertTrue(r["table"]["越限"].str.startswith("不收敛").all())

    def test_dc_constraints_basic_and_scenarios(self):
        r = network.dc_constraints(self.net, self.prof.iloc[:2], self.case)
        self.assertTrue(r["ok"])
        self.assertEqual(r["storage_buses"], [5])
        n_branch = len(r["branches"])
        self.assertGreater(n_branch, 0)
        self.assertEqual(r["A"].shape, (2 * n_branch, 1))
        self.assertEqual(r["rhs"].shape, (2 * n_branch,))

        seg = self.prof.iloc[:2]
        scenarios = optimize.make_scenarios(seg, n=2)
        rs = network.dc_constraints(self.net, seg, self.case, scenarios=scenarios)
        self.assertTrue(rs["ok"])
        self.assertEqual(len(rs["scenarios"]), 2)
        for sd in rs["scenarios"]:
            self.assertEqual(sd["A"].shape, (2 * n_branch, 1))
            self.assertEqual(sd["rhs"].shape, (2 * n_branch,))

    def test_dc_constraints_error_branches(self):
        self.assertFalse(network.dc_constraints(
            self._base_net(), self.prof.iloc[:1], self.case)["ok"])

        net = self.net
        net["ext_grid"].drop(net["ext_grid"].index, inplace=True)
        r = network.dc_constraints(net, self.prof.iloc[:1], self.case)
        self.assertFalse(r["ok"])
        self.assertIn("平衡节点", r["message"])

        net2 = self._base_net()
        _add_renewable_and_storage(net2)
        net2["line"].drop(net2["line"].index, inplace=True)
        r2 = network.dc_constraints(net2, self.prof.iloc[:1], self.case)
        self.assertFalse(r2["ok"])
        self.assertIn("没有支路", r2["message"])

    def test_ac_operating_cuts_violation_and_clean(self):
        r = network.ac_operating_cuts(
            self.net, self.prof.iloc[:2], self.case, [0.0, 5.0],
            vmin=0.99, vmax=1.01, limit_percent=30.0)
        self.assertIsInstance(r, list)
        self.assertGreater(len(r), 0)
        kinds = {c["kind"] for c in r}
        self.assertTrue(kinds)
        self.assertTrue(kinds.issubset({"vmin", "vmax", "load"}))
        for cut in r:
            self.assertIn(cut["t"], (0, 1))
            self.assertIn("sens", cut)
            self.assertIn("rhs", cut)

        clean = network.ac_operating_cuts(
            self.net, self.prof.iloc[:2], self.case, [0.0, 0.0])
        self.assertEqual(clean, [])

        self.assertEqual(network.ac_operating_cuts(
            self._base_net(), self.prof.iloc[:2], self.case, [0.0, 0.0]), [])

    def test_ac_opf_dispatch(self):
        r = network.ac_opf_dispatch(self.net, self.prof.iloc[:1])
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(r["stats"]["时段数"], 1)
        self.assertEqual(r["stats"]["OPF收敛"], 1)
        self.assertEqual(len(r["table"]), 1)
        for col in ("储能功率(MW)", "最低电压", "最高电压", "购电成本", "OPF"):
            self.assertIn(col, r["table"].columns)

        self.assertFalse(network.ac_opf_dispatch(
            self._base_net(), self.prof.iloc[:1])["ok"])

    def test_ac_opf_soc_with_soc_init_and_terminal(self):
        r = network.ac_opf_soc(
            self.net, self.prof.iloc[:2], soc_init={0: 60.0}, terminal_soc=60.0)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(r["stats"]["时段数"], 2)
        self.assertEqual(r["stats"]["OPF收敛"], 2)
        self.assertEqual(len(r["table"]), 2)
        self.assertEqual(len(r["soc_hist"]), 2)
        self.assertIn(0, r["soc_final"])
        self.assertIn("末SOC(%)", r["stats"])

        self.assertFalse(network.ac_opf_soc(
            self._base_net(), self.prof.iloc[:2])["ok"])

    def test_ac_opf_soc_rolling(self):
        r = network.ac_opf_soc_rolling(self.net, self.prof, horizon=2, step=2)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(len(r["table"]), len(self.prof))
        self.assertEqual(r["stats"]["滚动窗口(h)"], 2)
        self.assertEqual(r["stats"]["滚动步长(h)"], 2)
        self.assertIn("末SOC(%)", r["stats"])
        self.assertIn("平均购电成本", r["stats"])


class OptimizeExtraTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._project = _load_project()

    def setUp(self):
        self.net = copy.deepcopy(self._project.net)
        _add_renewable_and_storage(self.net)
        self.case = dict(self._project.case)
        self.prof = timeseries.synthetic_profiles(4)

    def _base_net(self):
        return copy.deepcopy(self._project.net)

    def test_tou_prices(self):
        idx = pd.date_range("2024-01-01", periods=24, freq="h")
        price = optimize.tou_prices(idx)
        self.assertEqual(len(price), 24)
        self.assertAlmostEqual(float(price[18]), 1.0)
        self.assertAlmostEqual(float(price[10]), 0.6)
        self.assertAlmostEqual(float(price[0]), 0.3)
        custom = optimize.tou_prices(idx, peak=2.0, flat=1.0, valley=0.5)
        self.assertAlmostEqual(float(custom[18]), 2.0)
        self.assertAlmostEqual(float(custom[10]), 1.0)
        self.assertAlmostEqual(float(custom[0]), 0.5)

    def test_optimize_storage_objectives(self):
        expected = {"cost": "电价套利", "peak": "削峰", "multi": "多目标"}
        for objective, label in expected.items():
            r = optimize.optimize_storage(self.net, self.prof, objective=objective)
            self.assertTrue(r["ok"], r.get("message"))
            self.assertEqual(r["stats"]["目标"], label)
            self.assertEqual(len(r["schedule"]), len(self.prof))
            for col in ("时间", "净负荷(MW)", "电价(元/kWh)", "储能功率(MW)",
                        "上网功率(MW)", "SOC(%)"):
                self.assertIn(col, r["schedule"].columns)
            self.assertIn("优化后电费(元)", r["stats"])
            self.assertIn("较无储能节省(元)", r["stats"])

    def test_optimize_storage_scenarios_robust_and_grid_limit(self):
        scenarios = optimize.make_scenarios(self.prof, n=3)
        r = optimize.optimize_storage(
            self.net, self.prof, objective="multi", scenarios=scenarios,
            robust=True, w_peak=1000.0)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(r["stats"]["场景数"], 3)
        self.assertEqual(r["stats"]["鲁棒"], "是")

        r2 = optimize.optimize_storage(self.net, self.prof, grid_limit_mw=500.0)
        self.assertTrue(r2["ok"], r2.get("message"))
        self.assertLessEqual(float(r2["stats"]["最大上网功率(MW)"]), 500.0 + 1e-6)

    def test_optimize_storage_validation(self):
        r0 = optimize.optimize_storage(self._base_net(), self.prof)
        self.assertFalse(r0["ok"])
        self.assertIn("message", r0)

        self.net.storage["max_e_mwh"] = 0.0
        r1 = optimize.optimize_storage(self.net, self.prof)
        self.assertFalse(r1["ok"])
        self.assertIn("储能电量容量", r1["message"])

    def test_economics(self):
        r = optimize.optimize_storage(self.net, self.prof)
        econ = optimize.economics(self.net, r["stats"])
        for key in ("投资(万元)", "年充电量(MWh)", "年放电量(MWh)",
                    "年运行收益(万元)", "年净收益(万元)", "静态回收期(年)",
                    "度电成本LCOS(元/kWh)", "设计寿命(年)"):
            self.assertIn(key, econ)
        self.assertEqual(econ["设计寿命(年)"], 10)

        econ5 = optimize.economics(self.net, r["stats"], life_years=5)
        self.assertEqual(econ5["设计寿命(年)"], 5)

        no_saving = optimize.economics(
            self.net, {"充电量(MWh)": 0.0, "放电量(MWh)": 0.0,
                       "较无储能节省(元)": 0.0})
        self.assertEqual(no_saving["静态回收期(年)"], "无法回收")

        self.assertEqual(optimize.economics(self._base_net(), r["stats"]), {})

    def test_optimize_rolling(self):
        r = optimize.optimize_rolling(self.net, self.prof, horizon=3, step=2)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(len(r["schedule"]), len(self.prof))
        self.assertEqual(r["stats"]["目标"], "滚动优化")
        self.assertEqual(r["stats"]["滚动窗口(h)"], 3)
        self.assertEqual(r["stats"]["滚动步长(h)"], 2)

    def test_make_scenarios_deterministic_and_bounded(self):
        s1 = optimize.make_scenarios(self.prof, n=3, seed=11)
        s2 = optimize.make_scenarios(self.prof, n=3, seed=11)
        self.assertEqual(len(s1), 3)
        for a, b in zip(s1, s2):
            pd.testing.assert_frame_equal(a, b)
            self.assertEqual(list(a.columns), list(self.prof.columns))
            for col in ("负荷系数", "光伏系数", "风电系数"):
                self.assertTrue((a[col] >= 0.0).all())
                self.assertTrue((a[col] <= 2.0).all())
        self.assertEqual(len(optimize.make_scenarios(self.prof, n=0)), 1)

    def test_pareto_front_and_knee_point(self):
        r = optimize.pareto_front(self.net, self.prof, n_points=3)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertGreaterEqual(len(r["table"]), 1)
        self.assertEqual(r["stats"]["扫描点数"], len(r["table"]))
        self.assertIn("knee", r)

        df = pd.DataFrame({"最大上网功率(MW)": [10.0, 8.0, 6.0],
                           "电费(元)": [100.0, 120.0, 200.0]})
        knee = optimize.knee_point(df)
        self.assertTrue(knee)
        self.assertTrue(knee.get("拐点"))

        empty = pd.DataFrame({"最大上网功率(MW)": [], "电费(元)": []})
        self.assertEqual(optimize.knee_point(empty), {})
        self.assertEqual(optimize.knee_point(df.iloc[:2]), df.iloc[0].to_dict())

        flat = pd.DataFrame({"最大上网功率(MW)": [1.0, 1.0, 1.0],
                             "电费(元)": [5.0, 5.0, 5.0]})
        self.assertEqual(optimize.knee_point(flat), {})

        self.assertFalse(optimize.pareto_front(self._base_net(), self.prof)["ok"])

    def test_evaluate_worst_case(self):
        r = optimize.optimize_storage(self.net, self.prof)
        wc = optimize.evaluate_worst_case(
            self.net, self.prof, r["schedule"], n_scenarios=3)
        self.assertEqual(wc["场景数"], 3)
        self.assertIn("最坏峰值(MW)", wc)
        self.assertIn("平均峰值(MW)", wc)

        self.assertEqual(optimize.evaluate_worst_case(
            self.net, self.prof, r["schedule"].iloc[0:0]), {})
        self.assertEqual(optimize.evaluate_worst_case(
            self._base_net(), self.prof, r["schedule"]), {})

    def test_optimize_mpc(self):
        r = optimize.optimize_mpc(
            self.net, self.prof, horizon=3, step=2, n_scenarios=3,
            objective="peak", risk="worst")
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(len(r["schedule"]), len(self.prof))
        self.assertEqual(r["stats"]["目标"], "场景MPC-worst")
        self.assertEqual(r["stats"]["场景数"], 3)
        self.assertIn("最坏评估场景数", r["stats"])
        self.assertIn("最坏峰值(MW)", r["stats"])

        single = optimize.optimize_mpc(
            self.net, self.prof, horizon=3, step=2, n_scenarios=1,
            robust=False, objective="cost")
        self.assertTrue(single["ok"], single.get("message"))
        self.assertEqual(single["stats"]["鲁棒"], "否")

        cvar = optimize.optimize_mpc(
            self.net, self.prof, horizon=3, step=2, n_scenarios=2,
            risk="cvar", grid_limit_mw=450.0)
        self.assertTrue(cvar["ok"], cvar.get("message"))
        self.assertEqual(cvar["stats"]["目标"], "场景MPC-cvar")
        self.assertIn("最坏峰值(MW)", cvar["stats"])

    def test_optimize_risk_validation(self):
        r0 = optimize.optimize_risk(self._base_net(), self.prof, [])
        self.assertFalse(r0["ok"])

        r1 = optimize.optimize_risk(self.net, self.prof, [], risk="cvar")
        self.assertFalse(r1["ok"])
        self.assertIn("至少一个", r1["message"])

    def test_optimize_risk_cvar_and_chance(self):
        scenarios = optimize.make_scenarios(self.prof, n=3)
        rc = optimize.optimize_risk(
            self.net, self.prof, scenarios, risk="cvar", grid_limit_mw=450.0,
            cost_weight=0.1)
        self.assertTrue(rc["ok"], rc.get("message"))
        self.assertEqual(rc["stats"]["目标"], "CVaR")
        self.assertEqual(rc["stats"]["场景数"], 3)
        self.assertEqual(len(rc["schedule"]), len(self.prof))
        for key in ("最坏峰值(MW)", "平均峰值(MW)", "CVaR峰值(MW)", "满足限值比例"):
            self.assertIn(key, rc["stats"])

        rch = optimize.optimize_risk(
            self.net, self.prof, scenarios, risk="chance", epsilon=0.3,
            grid_limit_mw=450.0)
        self.assertTrue(rch["ok"], rch.get("message"))
        self.assertEqual(rch["stats"]["目标"], "机会约束")
        self.assertEqual(len(rch["schedule"]), len(self.prof))
        self.assertIn("满足限值比例", rch["stats"])

    def test_pareto_epsilon(self):
        r = optimize.pareto_epsilon(self.net, self.prof, n_points=3)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertGreaterEqual(len(r["table"]), 1)
        self.assertIn("recommended_eps", r)
        self.assertIn("扫描点数", r["stats"])

        self.assertFalse(optimize.pareto_epsilon(self._base_net(), self.prof)["ok"])

    def test_optimize_two_stage(self):
        scenarios = optimize.make_scenarios(self.prof, n=3)
        r = optimize.optimize_two_stage(self.net, self.prof, scenarios)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(r["stats"]["目标"], "两阶段随机")
        self.assertEqual(r["stats"]["场景数"], 3)
        self.assertEqual(len(r["schedule"]), len(self.prof))
        for key in ("期望电费(元)", "CVaR成本(元)", "最坏成本(元)",
                    "首阶段充电(MWh)", "首阶段放电(MWh)"):
            self.assertIn(key, r["stats"])

        r2 = optimize.optimize_two_stage(
            self.net, self.prof, scenarios, cvar_weight=0.1, beta=0.8)
        self.assertTrue(r2["ok"], r2.get("message"))
        self.assertEqual(r2["stats"]["β"], 0.8)

    def test_optimize_two_stage_validation(self):
        self.assertFalse(optimize.optimize_two_stage(
            self._base_net(), self.prof, [])["ok"])
        r = optimize.optimize_two_stage(self.net, self.prof, [])
        self.assertFalse(r["ok"])
        self.assertIn("至少一个", r["message"])

    def test_optimize_chance_milp(self):
        seg = self.prof.iloc[:2]
        scenarios = optimize.make_scenarios(seg, n=2)
        r = optimize.optimize_chance_milp(
            self.net, seg, scenarios, epsilon=0.5, grid_limit_mw=450.0,
            weights=[0.5, 0.5])
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(len(r["schedule"]), 2)
        self.assertEqual(r["stats"]["目标"], "机会约束MILP")
        self.assertEqual(r["stats"]["场景数"], 2)
        self.assertIn("满足限值比例", r["stats"])
        self.assertIsNotNone(r["stats"]["加权违约率"])

        scenarios3 = optimize.make_scenarios(seg, n=3)
        r2 = optimize.optimize_chance_milp(
            self.net, seg, scenarios3, epsilon=0.5, grid_limit_mw=450.0,
            reduce_to=2)
        self.assertTrue(r2["ok"], r2.get("message"))
        self.assertEqual(len(r2["schedule"]), 2)

        self.assertFalse(optimize.optimize_chance_milp(
            self._base_net(), seg, scenarios, grid_limit_mw=450.0)["ok"])

    def test_optimize_two_stage_multi_with_limits(self):
        seg = self.prof.iloc[:2]
        scenarios = optimize.make_scenarios(seg, n=2)
        r = optimize.optimize_two_stage_multi(self.net, seg, scenarios)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertEqual(r["stats"]["目标"], "多储能两阶段")
        self.assertEqual(r["stats"]["储能耗数"], 1)
        self.assertEqual(r["stats"]["场景数"], 2)
        self.assertIn("SOC(%)", r["schedule"].columns)

        limits = network.headroom_limits(self.net, seg, self.case, max_p=3.0)
        dc = network.dc_constraints(self.net, seg, self.case)
        r2 = optimize.optimize_two_stage_multi(
            self.net, seg, scenarios, p_limits=limits, dc_constraints=dc)
        self.assertTrue(r2["ok"], r2.get("message"))
        self.assertEqual(r2["stats"]["网络裕度约束"], "是")
        self.assertEqual(r2["stats"]["直流潮流约束"], "是")

    def test_optimize_two_stage_ac(self):
        seg = self.prof.iloc[:2]
        scenarios = optimize.make_scenarios(seg, n=2)
        r = optimize.optimize_two_stage_ac(
            self.net, seg, scenarios, self.case, max_cut_rounds=1)
        self.assertTrue(r["ok"], r.get("message"))
        self.assertIn("交流割总条数", r["stats"])
        self.assertIn("割迭代轮数", r["stats"])

    def test_reduce_scenarios(self):
        scenarios = optimize.make_scenarios(self.prof, n=6)
        reps, weights = optimize.reduce_scenarios(scenarios, k=2)
        self.assertEqual(len(reps), 2)
        self.assertEqual(len(weights), 2)
        self.assertAlmostEqual(float(sum(weights)), 1.0, places=6)

        reps_all, weights_all = optimize.reduce_scenarios(scenarios, k=99)
        self.assertEqual(len(reps_all), len(scenarios))
        self.assertEqual(len(weights_all), len(scenarios))

        reps_ess, _ = optimize.reduce_scenarios(scenarios, k=1, ess_target=1.0)
        self.assertGreaterEqual(len(reps_ess), 1)
        reps_hi, _ = optimize.reduce_scenarios(scenarios, ess_target=1000.0)
        self.assertEqual(len(reps_hi), len(scenarios))

        self.assertEqual(optimize.reduce_scenarios([]), ([], []))

    def test_reduction_front_and_choose_k(self):
        scenarios = optimize.make_scenarios(self.prof, n=8)
        r = optimize.reduction_front(scenarios, max_k=4)
        self.assertTrue(r["ok"])
        self.assertEqual(len(r["table"]), 4)
        self.assertEqual(r["stats"]["总场景数"], 8)
        for col in ("K", "ESS", "均值偏差(%)", "CVaR偏差(%)"):
            self.assertIn(col, r["table"].columns)
        self.assertFalse(optimize.reduction_front([])["ok"])

        k = optimize.choose_k_by_target(scenarios, ess_target=2.0)
        self.assertIsInstance(k, int)
        self.assertGreaterEqual(k, 1)
        self.assertLessEqual(k, len(scenarios))

    def test_reduce_scenarios_tail_and_joint(self):
        scenarios = optimize.make_scenarios(self.prof, n=8)
        reps, weights, tail = optimize.reduce_scenarios_tail(
            scenarios, 3, beta=0.9)
        self.assertGreaterEqual(len(reps), 1)
        self.assertEqual(len(reps), len(weights))
        self.assertTrue(tail)
        self.assertAlmostEqual(float(sum(weights)), 1.0, places=6)

        self.assertEqual(optimize.reduce_scenarios_tail([], 3), ([], [], []))

        jr = optimize.reduce_scenarios_joint(scenarios, 3, beta=0.9, iters=2)
        self.assertTrue(jr["ok"])
        self.assertEqual(len(jr["reps"]), len(jr["weights"]))
        self.assertIsInstance(jr["history"], pd.DataFrame)
        self.assertIn("target_cvar", jr)


class RenewableExtraTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._project = _load_project()

    def setUp(self):
        self.net = copy.deepcopy(self._project.net)
        self.case = dict(self._project.case)
        self.prof = timeseries.synthetic_profiles(4)

    def _base_net(self):
        return copy.deepcopy(self._project.net)

    def test_snapshot_without_sgen(self):
        df, totals = renewable.snapshot(self.net)
        self.assertTrue(df.empty)
        self.assertEqual(totals, {})

    def test_snapshot_fallback_before_loadflow(self):
        _add_renewable_and_storage(self.net)
        # 新加 sgen 尚未潮流，res_sgen 为空，应退回 p_mw*scaling。
        df, totals = renewable.snapshot(self.net)
        self.assertEqual(len(df), 3)
        self.assertEqual(totals["新能源场站数"], 3)
        self.assertAlmostEqual(totals["新能源装机(MW)"], 20.0)
        self.assertIn("光伏", set(df["类型"]))
        self.assertIn("风电", set(df["类型"]))
        self.assertIn("其他", set(df["类型"]))
        for col in ("编号", "名称", "类型", "母线", "装机(MW)", "出力(MW)",
                    "无功(Mvar)", "投运"):
            self.assertIn(col, df.columns)
        self.assertIn("瞬时渗透率(%)", totals)

    def test_snapshot_with_loadflow_results(self):
        _add_renewable_and_storage(self.net)
        pp.runpp(self.net, algorithm="nr")
        df, totals = renewable.snapshot(self.net)
        self.assertEqual(len(df), 3)
        self.assertIn("p_mw", self.net.res_sgen.columns)
        self.assertGreaterEqual(float(df["出力(MW)"].sum()), 0.0)
        self.assertIn("负荷(MW)", totals)
        self.assertIn("新能源出力(MW)", totals)

    def test_from_timeseries(self):
        _add_renewable_and_storage(self.net)
        ts = timeseries.run_timeseries(self.net, self.prof, self.case)
        df, totals = renewable.from_timeseries(self.net, ts)
        self.assertEqual(len(df), 3)
        for col in ("编号", "名称", "类型", "装机(MW)", "理论发电量(MWh)",
                    "实际发电量(MWh)", "利用小时(h)", "弃电(MWh)"):
            self.assertIn(col, df.columns)
        for key in ("新能源场站数", "光伏发电量(MWh)", "风电发电量(MWh)",
                    "新能源发电量(MWh)", "总用电量(MWh)", "电量渗透率(%)",
                    "弃电(MWh)", "平均利用小时(h)"):
            self.assertIn(key, totals)
        self.assertEqual(totals["新能源场站数"], 3)

        # 缺少 summary 时总用电量按 0 处理，仍有新能源统计。
        minimal = {"sgen_p": ts["sgen_p"], "profiles": ts["profiles"]}
        df_min, totals_min = renewable.from_timeseries(self.net, minimal)
        self.assertEqual(len(df_min), 3)
        self.assertEqual(float(totals_min["总用电量(MWh)"]), 0.0)

        # sgen_p 缺列时该场站实际电量按 0 处理。
        partial = {**minimal, "sgen_p": ts["sgen_p"].iloc[:, :1]}
        df_part, _ = renewable.from_timeseries(self.net, partial)
        self.assertEqual(len(df_part), 3)

    def test_from_timeseries_step_hours_and_empty(self):
        _add_renewable_and_storage(self.net)
        ts = timeseries.run_timeseries(
            self.net, self.prof, self.case, step_hours=2)
        df, totals = renewable.from_timeseries(self.net, ts, step_hours=2)
        self.assertEqual(len(df), 3)
        self.assertIn("平均利用小时(h)", totals)

        df0, totals0 = renewable.from_timeseries(self._base_net(), {})
        self.assertTrue(df0.empty)
        self.assertEqual(totals0, {})
        df1, _ = renewable.from_timeseries(
            self.net, {"sgen_p": None, "profiles": self.prof})
        self.assertTrue(df1.empty)
        df2, _ = renewable.from_timeseries(
            self.net, {"sgen_p": pd.DataFrame(), "profiles": self.prof})
        self.assertTrue(df2.empty)
        df3, _ = renewable.from_timeseries(self.net, {"sgen_p": None})
        self.assertTrue(df3.empty)


if __name__ == "__main__":
    unittest.main()
