# -*- coding: utf-8 -*-
"""Renewable / storage / charging-station modeling and integration analysis tests."""
import os
import sys
import tempfile
import unittest
from pathlib import Path

import pandas as pd
import pandapower as pp

BASE = os.environ.get("PF_BASE", str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, BASE)
from pfbench import io_formats  # noqa: E402
from pfbench import renewable_integration as ri  # noqa: E402
from pfbench.core import (WORKSPACE, Project, build_net, charging_station_pq,  # noqa: E402
                          empty_tables, tables_from_net, validate_tables)


def _with_assets():
    project = Project.load(WORKSPACE / "示例工程 - IEEE 9 节点")
    tables = project.tables()
    tables["sgen"] = pd.DataFrame([{
        "name": "PV1", "bus": 7, "type": "PV", "p_mw": 10.0, "q_mvar": 0.0,
        "sn_mva": 11.0, "k": 1.2, "min_q_mvar": -5.0, "max_q_mvar": 5.0,
        "q_mode": "定无功", "cos_phi": 0.95, "u_ref_pu": 1.0,
        "q_droop": 20.0, "q_deadband": 0.01, "q_ramp": 0.0, "in_service": True,
    }])
    tables["charging"] = pd.DataFrame([{
        "name": "EV1", "bus": 5, "charger_kw": 120.0, "charger_count": 10,
        "simultaneous_factor": 0.5, "cos_phi": 0.98, "in_service": True,
    }])
    return project, tables


class RenewableIntegrationTest(unittest.TestCase):
    def test_charging_model_persistence_and_load_mapping(self):
        project, tables = _with_assets()
        self.assertEqual(validate_tables(tables), [])
        net = build_net(tables, name="资产测试")
        self.assertIn("charging_station", net)
        marked = net.load[net.load["pf_component"] == "charging_station"]
        self.assertEqual(len(marked), 1)
        p, q = charging_station_pq(tables["charging"].iloc[0])
        self.assertAlmostEqual(p, 0.6, places=6)
        self.assertAlmostEqual(float(marked["p_mw"].sum()), p, places=6)
        self.assertAlmostEqual(float(marked["q_mvar"].sum()), q, places=6)
        self.assertEqual(len(tables_from_net(net)["load"]), len(project.net.load))
        self.assertEqual(len(tables_from_net(net)["charging"]), 1)

        net2 = pp.from_json_string(pp.to_json(net))
        self.assertEqual(len(tables_from_net(net2)["charging"]), 1)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "asset"
            Project.create("资产测试", net2).save(path)
            loaded = Project.load(path)
            self.assertEqual(len(loaded.tables()["charging"]), 1)
            zip_path = io_formats.export_csv_zip(loaded, Path(tmp) / "asset.zip")
            net_csv, meta_csv = io_formats.import_csv_zip(zip_path)
            self.assertEqual(len(tables_from_net(net_csv)["charging"]), 1)

    def test_asset_summary_and_table(self):
        _, tables = _with_assets()
        net = build_net(tables)
        pp.create_storage(net, bus=3, p_mw=0.0, max_e_mwh=8.0, sn_mva=4.0,
                          name="ESS1", in_service=True)
        summary = ri.asset_summary(net)
        self.assertEqual(summary["pv_count"], 1)
        self.assertEqual(summary["charging_count"], 1)
        self.assertEqual(summary["storage_count"], 1)
        self.assertAlmostEqual(summary["charging_mw"], 0.6, places=3)
        self.assertGreaterEqual(summary["storage_mwh"], 8.0)
        table = ri.asset_table(net)
        self.assertEqual(set(table["类型"]), {"光伏", "储能", "充电站"})

    def test_hosting_capacity_and_scan(self):
        project = Project.load(WORKSPACE / "示例工程 - IEEE 9 节点")
        res = ri.hosting_capacity(project.net, 7, kind="PV", max_mw=50.0,
                                  case=project.case, vmin=0.955, vmax=1.05,
                                  limit_percent=100.0)
        self.assertTrue(res["ok"])
        self.assertTrue(res["base_feasible"])
        self.assertGreater(res["capacity_mw"], 0.0)
        self.assertLess(res["capacity_mw"], 50.0)
        self.assertIn(res["binding"], {"电压下限", "设备过载", "反向送电"})
        self.assertIn("metrics", res["result"])
        scan = ri.hosting_scan(project.net, buses=[7, 8], kind="PV", max_mw=20.0,
                               case=project.case, vmin=0.955, vmax=1.05,
                               limit_percent=100.0)
        self.assertEqual(len(scan), 2)
        self.assertTrue(scan["可接入容量(MW)"].notna().all())

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "scratch.marker"
            path.write_text("x", encoding="utf-8")

    def test_hosting_base_violation(self):
        project = Project.load(WORKSPACE / "示例工程 - IEEE 9 节点")
        res = ri.hosting_capacity(project.net, 7, kind="PV", max_mw=20.0,
                                  case=project.case, vmin=0.98, vmax=1.05,
                                  limit_percent=100.0)
        self.assertTrue(res["ok"])
        self.assertFalse(res["base_feasible"])
        self.assertEqual(res["capacity_mw"], 0.0)
        self.assertIn("基准方式已越限", res["binding"])

    def test_impact_assessment_scaling(self):
        _, tables = _with_assets()
        net = build_net(tables)
        base = ri.impact_assessment(net, case={"calc": "loadflow"}, pv_scale=1.0,
                                    charging_scale=1.0, load_scale=1.0)
        self.assertTrue(base["ok"])
        scaled = ri.impact_assessment(net, case={"calc": "loadflow"}, pv_scale=2.0,
                                      charging_scale=2.0, load_scale=1.2)
        self.assertTrue(scaled["ok"])
        self.assertNotEqual(base["metrics"]["最低电压(p.u.)"], scaled["metrics"]["最低电压(p.u.)"])
        self.assertGreater(scaled["metrics"]["新能源出力(MW)"], base["metrics"]["新能源出力(MW)"])
        self.assertGreaterEqual(scaled["metrics"]["越限数"], base["metrics"]["越限数"])


if __name__ == "__main__":
    unittest.main()
