# -*- coding: utf-8 -*-
"""额外覆盖：模板、结果对比、导入导出、报告、单线图/地理图与命令行。"""
from __future__ import annotations

import copy
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

os.environ.setdefault("MPLBACKEND", "Agg")

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import pandas as pd
import pandapower as pp
from openpyxl import load_workbook

from pfbench import (APP_NAME, __version__, cli, compare, core, diagram, engine,
                     geo, io_formats, report, templates, timeseries)
from pfbench.core import Project

WORKSPACE_DIR = BASE / "workspace"
IEEE9_DIR = WORKSPACE_DIR / "示例工程 - IEEE 9 节点"
AVC_DIR = WORKSPACE_DIR / "示例工程 - AVC协调"
IEEE14_DIR = WORKSPACE_DIR / "脚本示例 - IEEE14"


class IoReportExtraTest(unittest.TestCase):
    """使用工作区示例工程作为真实测试数据，全部输出写入临时目录。"""

    @classmethod
    def setUpClass(cls):
        cls.ieee9 = Project.load(IEEE9_DIR)
        cls.avc = Project.load(AVC_DIR)
        cls.ieee14 = Project.load(IEEE14_DIR)

    def setUp(self):
        self._tmpdir = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmpdir.name)

    def tearDown(self):
        self._tmpdir.cleanup()

    @staticmethod
    def _clone(project: Project) -> Project:
        return Project(name=project.name, net=copy.deepcopy(project.net),
                       cases=copy.deepcopy(project.cases),
                       active_case=project.active_case,
                       description=project.description)

    def _invoke_cli(self, argv):
        """调用 cli.main，屏蔽日志文件副作用并捕获输出。"""
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "setup_logging", return_value=None):
            with redirect_stdout(out), redirect_stderr(err):
                code = cli.main(argv)
        return code, out.getvalue(), err.getvalue()

    # ------------------------------------------------------------------ templates
    def test_blank_and_rename_empty_network(self):
        net = templates.blank()
        self.assertEqual(len(net.bus), 0)
        self.assertEqual(net.name, "新建电网")
        self.assertAlmostEqual(float(net.f_hz), 50.0)
        returned = templates._rename(net, "空电网")
        self.assertIs(returned, net)
        self.assertEqual(net.name, "空电网")
        self.assertIn("name", net.bus.columns)

    def test_rename_creates_missing_name_columns(self):
        net = pp.create_empty_network()
        b0 = pp.create_bus(net, vn_kv=110.0)
        b1 = pp.create_bus(net, vn_kv=110.0)
        pp.create_line_from_parameters(
            net, from_bus=b0, to_bus=b1, length_km=1.0, r_ohm_per_km=0.1,
            x_ohm_per_km=0.4, c_nf_per_km=0.0, max_i_ka=1.0, name="原线路")
        pp.create_load(net, bus=b1, p_mw=1.0, q_mvar=0.2, name="原负荷")
        for key in ("bus", "line", "load"):
            net[key] = net[key].drop(columns=["name"], errors="ignore")
        self.assertNotIn("name", net.bus.columns)
        self.assertNotIn("name", net.line.columns)
        self.assertNotIn("name", net.load.columns)

        templates._rename(net, "缺少名称的电网")
        self.assertEqual(net.name, "缺少名称的电网")
        self.assertEqual(net.bus.at[b0, "name"], "母线 1")
        self.assertEqual(net.bus.at[b1, "name"], "母线 2")
        self.assertEqual(net.line.at[net.line.index[0], "name"], "线路 1")
        self.assertEqual(net.load.at[net.load.index[0], "name"], "负荷 1")

    def test_builders_are_usable_and_renamed(self):
        expected_names = {"空白电网": "新建电网",
                          "IEEE 39 节点（新英格兰）": "IEEE 39 节点"}
        prefixes = [("line", "线路"), ("trafo", "变压器"), ("load", "负荷"),
                    ("gen", "发电机"), ("sgen", "新能源"), ("ext_grid", "外部电网"),
                    ("shunt", "并联补偿"), ("switch", "开关")]
        for key, builder in templates.BUILDERS.items():
            with self.subTest(template=key):
                net = builder()
                self.assertIsInstance(net, pp.pandapowerNet)
                self.assertEqual(net.name, expected_names.get(key, key))
                if len(net.bus):
                    self.assertTrue(net.bus["name"].astype(str).str.startswith("母线 ").all())
                for el_key, prefix in prefixes:
                    if len(net[el_key]):
                        names = net[el_key]["name"].astype(str)
                        self.assertTrue(names.str.startswith(prefix).all(),
                                        f"{key}.{el_key}: {names.tolist()[:3]}")

    # -------------------------------------------------------------------- compare
    def test_compare_two_results(self):
        net_a = copy.deepcopy(self.ieee9.net)
        net_b = copy.deepcopy(self.ieee9.net)
        first_load = net_b.load.index[0]
        net_b.load.at[first_load, "p_mw"] = float(net_b.load.at[first_load, "p_mw"]) * 1.1
        case = copy.deepcopy(self.ieee9.case)

        out = compare.compare(net_a, case, net_b, case, name_a="基准", name_b="调整")
        self.assertTrue(out["ok"], out.get("message"))
        self.assertEqual(len(out["bus"]), len(net_a.bus))
        self.assertIn("电压-基准(p.u.)", out["bus"].columns)
        self.assertIn("电压-调整(p.u.)", out["bus"].columns)
        self.assertIn("Δ电压(p.u.)", out["bus"].columns)
        self.assertIn("相角差(°)", out["bus"].columns)
        self.assertEqual(len(out["line"]), len(net_a.line))
        self.assertTrue(out["trafo"].empty)
        self.assertEqual(
            list(out["summary"]["指标"]),
            ["网损(MW)", "网损率(%)", "最低电压(p.u.)", "最高电压(p.u.)",
             "最大负载率(%)", "平衡节点出力(MW)"])
        self.assertEqual(list(out["summary"].columns), ["指标", "基准", "调整", "差值(B-A)"])
        self.assertIn("基准", out["message"])
        self.assertIn("调整", out["message"])

    def test_compare_defaults_and_identical_results(self):
        case = copy.deepcopy(self.ieee9.case)
        out = compare.compare(self.ieee9.net, case)
        self.assertTrue(out["ok"], out.get("message"))
        self.assertEqual(len(out["bus"]), len(self.ieee9.net.bus))
        self.assertIn("电压-算例A(p.u.)", out["bus"].columns)
        self.assertIn("电压-算例B(p.u.)", out["bus"].columns)
        self.assertLess(out["bus"]["Δ电压(p.u.)"].abs().max(), 1e-9)
        self.assertEqual(len(out["line"]), len(self.ieee9.net.line))

    def test_compare_failure_paths(self):
        case = copy.deepcopy(self.ieee9.case)
        blank = templates.blank()
        out_a = compare.compare(blank, case, blank, case, name_a="A", name_b="B")
        self.assertFalse(out_a["ok"])
        self.assertIn("A 计算失败", out_a["message"])
        out_b = compare.compare(self.ieee9.net, case, blank, case, name_a="A", name_b="B")
        self.assertFalse(out_b["ok"])
        self.assertIn("B 计算失败", out_b["message"])

    def test_compare_ieee14_includes_trafo(self):
        out = compare.compare(self.ieee14.net, self.ieee14.case,
                              self.ieee14.net, self.ieee14.case, name_a="A", name_b="B")
        self.assertTrue(out["ok"], out.get("message"))
        self.assertEqual(len(out["trafo"]), len(self.ieee14.net.trafo))
        self.assertEqual(len(out["line"]), len(self.ieee14.net.line))
        self.assertIn("Δ负载率(%)", out["trafo"].columns)

    # ------------------------------------------------------------------ io_formats
    def test_export_import_csv_zip_roundtrip(self):
        project = self._clone(self.avc)
        target = self.tmp / "nested" / "avc.zip"
        produced = io_formats.export_csv_zip(project, target)
        self.assertEqual(produced, target)
        self.assertGreater(target.stat().st_size, 1000)
        with zipfile.ZipFile(target) as zf:
            names = set(zf.namelist())
            self.assertEqual(names, set(f"{k}.csv" for k in io_formats.TABLES) | {"meta.json"})
            meta_raw = json.loads(zf.read("meta.json").decode("utf-8"))

        self.assertEqual(meta_raw["format"], "pfbench-csv-v1")
        self.assertEqual(meta_raw["name"], project.name)
        self.assertEqual(meta_raw["description"], project.description)
        self.assertEqual(meta_raw["cases"], project.cases)
        self.assertEqual(meta_raw["active_case"], project.active_case)

        net, meta = io_formats.import_csv_zip(target)
        self.assertEqual(meta["name"], project.name)
        self.assertEqual(meta["description"], project.description)
        self.assertEqual(net.name, project.name)
        for key in ("bus", "line", "load", "gen", "sgen", "ext_grid", "shunt", "switch", "storage"):
            self.assertEqual(len(net[key]), len(project.net[key]), key)
        self.assertEqual(len(net.storage), 1)
        self.assertEqual(len(net.sgen), 2)
        self.assertEqual(set(net.bus["name"].astype(str)),
                         set(project.net.bus["name"].astype(str)))

    def test_import_csv_zip_invalid_archive_raises(self):
        bad = self.tmp / "bad.zip"
        with zipfile.ZipFile(bad, "w") as zf:
            zf.writestr("meta.json", json.dumps({"name": "坏工程"}, ensure_ascii=False))
        with self.assertRaises(ValueError) as ctx:
            io_formats.import_csv_zip(bad)
        self.assertIn("没有任何母线", str(ctx.exception))

    def test_export_import_json_roundtrip(self):
        project = self._clone(self.ieee14)
        path = io_formats.export_json(project.net, self.tmp / "json" / "ieee14.json")
        self.assertTrue(path.exists())
        self.assertGreater(path.stat().st_size, 5000)
        self.assertTrue(path.read_text(encoding="utf-8").lstrip().startswith("{"))
        net = io_formats.import_json(path)
        self.assertEqual(len(net.bus), len(project.net.bus))
        self.assertEqual(len(net.line), len(project.net.line))
        self.assertEqual(len(net.trafo), len(project.net.trafo))
        self.assertEqual(str(net.bus.at[0, "name"]), str(project.net.bus.at[0, "name"]))

    def test_cim_export_reports_unsupported(self):
        supported, message = io_formats.cim_export_supported()
        self.assertIsInstance(supported, bool)
        self.assertFalse(supported)
        self.assertIn("from_cim", message)
        self.assertIn("CSV/JSON", message)

    # --------------------------------------------------------------------- report
    def test_report_exports_with_result_violations_and_image(self):
        project = self._clone(self.avc)
        project.net.bus["min_vm_pu"] = 1.5
        project.case["max_loading_percent"] = 0.01
        result = engine.run_calculation(project.net, project.case)
        self.assertTrue(result["ok"], result.get("message"))
        self.assertTrue(result["calc_label"])

        png = diagram.render(project.net, self.tmp / "reports" / "diagram.png", project.name)
        self.assertGreater(png.stat().st_size, 5000)

        excel = report.export_excel(project, self.tmp / "reports" / "report.xlsx", result)
        self.assertGreater(excel.stat().st_size, 5000)
        wb = load_workbook(excel)
        try:
            self.assertIn("工程信息", wb.sheetnames)
            self.assertIn("越限汇总", wb.sheetnames)
            self.assertIn("母线结果", wb.sheetnames)
            self.assertIn("新能源结果", wb.sheetnames)
            self.assertIn("新能源统计", wb.sheetnames)
            self.assertIn("储能结果", wb.sheetnames)
            self.assertGreater(wb["越限汇总"].max_row, 1)
            self.assertNotEqual(wb["越限汇总"]["A1"].value, "未发现越限")
        finally:
            wb.close()

        html = report.export_html(project, self.tmp / "reports" / "report.html",
                                  result, image=png)
        text = html.read_text(encoding="utf-8")
        self.assertIn(project.name, text)
        self.assertIn("求解状态", text)
        self.assertIn("新能源统计", text)
        self.assertIn("越限汇总", text)
        self.assertIn("线路过载", text)
        self.assertIn("data:image/png;base64,", text)
        self.assertGreater(html.stat().st_size, 5000)

    def test_report_exports_without_results(self):
        project = self._clone(self.avc)
        self.assertFalse(engine.has_results(project.net))
        excel = report.export_excel(project, self.tmp / "noresult.xlsx")
        wb = load_workbook(excel)
        try:
            self.assertIn("工程信息", wb.sheetnames)
            self.assertIn("新能源统计", wb.sheetnames)
            self.assertNotIn("母线结果", wb.sheetnames)
            self.assertEqual(wb["越限汇总"]["A1"].value, "尚未执行计算")
        finally:
            wb.close()

        html = report.export_html(project, self.tmp / "noresult.html")
        text = html.read_text(encoding="utf-8")
        self.assertIn("尚未执行计算", text)
        self.assertNotIn("求解状态", text)
        self.assertIn("新能源统计", text)

    def test_report_exports_timeseries_storage(self):
        project = self._clone(self.avc)
        result = engine.run_calculation(project.net, project.case)
        self.assertTrue(result["ok"], result.get("message"))
        profiles = timeseries.synthetic_profiles(3)
        ts_result = timeseries.run_timeseries(project.net, profiles, project.case, step_hours=1)
        self.assertIn("储能数量", ts_result["storage_stats"])
        self.assertFalse(ts_result["storage_p"].empty)

        excel = report.export_excel(project, self.tmp / "timeseries.xlsx",
                                    result, ts_result=ts_result)
        wb = load_workbook(excel)
        try:
            self.assertIn("新能源时序统计", wb.sheetnames)
            self.assertIn("储能统计", wb.sheetnames)
            self.assertEqual(wb["储能统计"]["A1"].value, "储能统计")
        finally:
            wb.close()

        html = report.export_html(project, self.tmp / "timeseries.html",
                                  result, ts_result=ts_result)
        text = html.read_text(encoding="utf-8")
        self.assertIn("时序电量统计", text)
        self.assertIn("储能统计", text)
        self.assertIn("新能源统计", text)

    # -------------------------------------------------------------------- diagram
    def test_diagram_render_with_geodata(self):
        project = self._clone(self.avc)
        result = engine.run_calculation(project.net, project.case)
        self.assertTrue(result["ok"], result.get("message"))
        self.assertFalse(geo.has_geodata(project.net))
        self.assertTrue(geo.ensure_geodata(project.net))
        self.assertTrue(geo.has_geodata(project.net))

        png = diagram.render(project.net, self.tmp / "diagram_geo.png", project.name)
        self.assertTrue(png.exists())
        self.assertGreater(png.stat().st_size, 10000)

    def test_diagram_render_synthetic_layout_with_trafo(self):
        project = self._clone(self.ieee14)
        result = engine.run_calculation(project.net, project.case)
        self.assertTrue(result["ok"], result.get("message"))
        self.assertFalse(geo.has_geodata(project.net))

        png = diagram.render(project.net, self.tmp / "diagram_ieee14.png", "IEEE14")
        self.assertTrue(png.exists())
        self.assertGreater(png.stat().st_size, 10000)

    def test_diagram_render_without_results(self):
        net = copy.deepcopy(self.ieee9.net)
        self.assertFalse(engine.has_results(net))
        png = diagram.render(net, self.tmp / "diagram_plain.png")
        self.assertTrue(png.exists())
        self.assertGreater(png.stat().st_size, 5000)

    # ------------------------------------------------------------------------ geo
    def test_geodata_helpers(self):
        net = copy.deepcopy(self.ieee9.net)
        self.assertFalse(geo.has_geodata(net))
        self.assertTrue(geo.ensure_geodata(net))
        self.assertTrue(geo.has_geodata(net))
        self.assertFalse(geo.ensure_geodata(net))

        df = pd.DataFrame({
            "母线编号": [0, 1, 99, "bad"],
            "纬度": [31.2, 31.3, 0.0, 0.0],
            "经度": [121.4, 121.5, 0.0, 0.0],
        })
        ok, skipped = geo.set_geodata_from_frame(net, df)
        self.assertEqual((ok, skipped), (2, 2))
        self.assertAlmostEqual(float(net.bus_geodata.at[0, "x"]), 121.4)
        self.assertAlmostEqual(float(net.bus_geodata.at[0, "y"]), 31.2)

        net_no_gd = copy.deepcopy(self.ieee14.net)
        ok2, skipped2 = geo.set_geodata_from_frame(
            net_no_gd, pd.DataFrame({"bus": [0, 1], "lat": [30.0, "bad"],
                                     "lon": [120.0, 121.0]}))
        self.assertEqual((ok2, skipped2), (1, 1))
        self.assertAlmostEqual(float(net_no_gd.bus_geodata.at[0, "x"]), 120.0)

        with self.assertRaises(ValueError):
            geo.set_geodata_from_frame(net, pd.DataFrame({"bus": [0]}))

    def test_geo_render_and_geojson(self):
        project = self._clone(self.avc)
        result = engine.run_calculation(project.net, project.case)
        self.assertTrue(result["ok"], result.get("message"))
        self.assertFalse(geo.has_geodata(project.net))

        first = geo.render(project.net, self.tmp / "geo_synthetic.png")
        self.assertTrue(first.exists())
        self.assertGreater(first.stat().st_size, 10000)
        self.assertTrue(geo.has_geodata(project.net))
        second = geo.render(project.net, self.tmp / "geo_real.png")
        self.assertGreater(second.stat().st_size, 10000)

        geojson = geo.export_geojson(project.net, self.tmp / "geo.geojson")
        data = json.loads(geojson.read_text(encoding="utf-8"))
        self.assertEqual(data["type"], "FeatureCollection")
        self.assertEqual(len(data["features"]),
                         len(project.net.bus) + len(project.net.line))
        types = {f["geometry"]["type"] for f in data["features"]}
        self.assertEqual(types, {"Point", "LineString"})
        first_feature = data["features"][0]
        self.assertEqual(first_feature["geometry"]["type"], "Point")
        self.assertEqual(first_feature["properties"]["id"], int(project.net.bus.index[0]))
        line_feature = next(f for f in data["features"]
                            if f["geometry"]["type"] == "LineString")
        self.assertEqual(len(line_feature["geometry"]["coordinates"]), 2)

    def test_geo_render_includes_trafo(self):
        project = self._clone(self.ieee14)
        result = engine.run_calculation(project.net, project.case)
        self.assertTrue(result["ok"], result.get("message"))
        png = geo.render(project.net, self.tmp / "geo_ieee14.png")
        self.assertTrue(png.exists())
        self.assertGreater(png.stat().st_size, 10000)

    # ------------------------------------------------------------------------ cli
    def test_cli_info_and_help(self):
        code, out, _ = self._invoke_cli(["info"])
        self.assertEqual(code, 0)
        self.assertIn(APP_NAME, out)
        self.assertIn(__version__, out)
        self.assertIn("pandapower:", out)
        self.assertIn("工作区:", out)
        self.assertIn("模板:", out)
        self.assertIn("IEEE 9 节点", out)

        code2, out2, _ = self._invoke_cli([])
        self.assertEqual(code2, 0)
        self.assertIn("usage", out2.lower())
        self.assertIn("demo", out2)

    def test_cli_list_empty_and_nonempty(self):
        workspace = self.tmp / "workspace"
        workspace.mkdir()
        with mock.patch.object(core, "WORKSPACE", workspace):
            code, out, _ = self._invoke_cli(["list"])
            self.assertEqual(code, 0)
            self.assertIn("工作区暂无工程", out)

            project = Project.create("命令行工程", templates.blank())
            project.save(workspace / project.name)
            code2, out2, _ = self._invoke_cli(["list"])
            self.assertEqual(code2, 0)
            self.assertIn("命令行工程", out2)
        self.assertTrue((workspace / "命令行工程" / "project.json").exists())

    def test_cli_logs_filters_and_formatting(self):
        rows = [{"time": "2026-01-01T00:00:00", "level": "INFO",
                 "logger": "pfbench.test", "message": "hello"}]
        with mock.patch.object(cli, "search_logs", return_value=[]) as search:
            code, out, _ = self._invoke_cli(
                ["logs", "--query", "hello", "--limit", "5"])
            self.assertEqual(code, 0)
            self.assertIn("没有匹配的结构化日志", out)
            search.assert_called_once_with(query="hello", level=None, logger=None,
                                           event=None, request_id=None, since=None,
                                           until=None, limit=5)

        with mock.patch.object(cli, "search_logs", return_value=rows) as search:
            code2, out2, _ = self._invoke_cli(["logs"])
            self.assertEqual(code2, 0)
            printed = [json.loads(line) for line in out2.strip().splitlines()]
            self.assertEqual(printed, rows)
            search.assert_called_once_with(query=None, level=None, logger=None,
                                           event=None, request_id=None, since=None,
                                           until=None, limit=100)

    def test_cli_run_existing_and_missing_project(self):
        workspace = self.tmp / "workspace"
        workspace.mkdir()
        outdir = self.tmp / "out"
        project = Project.create("CLI运行工程", copy.deepcopy(self.ieee9.net))
        project.save(workspace / project.name)

        with mock.patch.object(cli, "WORKSPACE", workspace), \
                mock.patch.object(cli, "OUTPUT", outdir):
            code, out, err = self._invoke_cli(["run", project.name])
            self.assertEqual(code, 0, out + err)
            self.assertIn(f"工程：{project.name}", out)
            self.assertIn("报告已输出到", out)
            for suffix in (".png", ".xlsx", ".html"):
                target = outdir / f"{project.name}{suffix}"
                self.assertTrue(target.exists(), str(target))
                self.assertGreater(target.stat().st_size, 0)

            code2, _, err2 = self._invoke_cli(["run", "不存在的工程"])
            self.assertEqual(code2, 2)
            self.assertIn("工程不存在", err2)

    def test_cli_demo_generates_project_and_reports(self):
        workspace = self.tmp / "workspace"
        workspace.mkdir()
        outdir = self.tmp / "out"
        template = "测试模板"
        net = copy.deepcopy(self.avc.net)
        with mock.patch.object(cli, "WORKSPACE", workspace), \
                mock.patch.object(cli, "OUTPUT", outdir), \
                mock.patch.dict(cli.templates.BUILDERS,
                                {template: lambda: copy.deepcopy(net)}, clear=True):
            code, out, err = self._invoke_cli(["demo", "--template", template])
        self.assertEqual(code, 0, out + err)
        name = f"示例工程 - {template}"
        self.assertIn("工程目录：", out)
        self.assertIn("单线图：", out)
        self.assertIn("Excel：", out)
        self.assertIn("HTML：", out)
        self.assertTrue((workspace / name / "project.json").exists())
        self.assertTrue((workspace / name / "net.json").exists())
        for suffix in (".png", ".xlsx", ".html"):
            target = outdir / f"{name}{suffix}"
            self.assertTrue(target.exists(), str(target))
            self.assertGreater(target.stat().st_size, 0)
        reloaded = Project.load(workspace / name)
        self.assertEqual(reloaded.name, name)

    def test_cli_demo_failure_paths(self):
        workspace = self.tmp / "workspace"
        workspace.mkdir()
        outdir = self.tmp / "out"

        def _boom():
            raise RuntimeError("模板构造失败")

        with mock.patch.object(cli, "WORKSPACE", workspace), \
                mock.patch.object(cli, "OUTPUT", outdir), \
                mock.patch.dict(cli.templates.BUILDERS,
                                {"空白": templates.blank}, clear=True):
            code, out, _ = self._invoke_cli(["demo", "--template", "空白"])
            self.assertEqual(code, 2)
            self.assertIn("状态：", out)
            self.assertTrue((workspace / "示例工程 - 空白" / "project.json").exists())
            self.assertFalse((outdir / "示例工程 - 空白.png").exists())

        with mock.patch.object(cli, "WORKSPACE", workspace), \
                mock.patch.object(cli, "OUTPUT", outdir), \
                mock.patch.dict(cli.templates.BUILDERS,
                                {"坏模板": _boom}, clear=True):
            code2, out2, _ = self._invoke_cli(["demo", "--template", "坏模板"])
            self.assertEqual(code2, 1)
            self.assertIn("模板构造失败", out2)


if __name__ == "__main__":
    unittest.main()
