# -*- coding: utf-8 -*-
"""报告导出：Excel 与 HTML。"""
from __future__ import annotations

import base64
import html
import time
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from . import engine, renewable
from .labels import CALC_LABELS

HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=10)
TITLE_FONT = Font(bold=True, size=14, color="1F4E78")
THIN = Side(style="thin", color="BFBFBF")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)


def _autosize(ws):
    for col in ws.columns:
        width = 10
        letter = get_column_letter(col[0].column)
        for cell in col:
            v = "" if cell.value is None else str(cell.value)
            width = max(width, min(46, len(v) * 1.7 + 3))
        ws.column_dimensions[letter].width = width


def _write_df(ws, df: pd.DataFrame, start_row: int = 1):
    for j, col in enumerate(df.columns, start=1):
        c = ws.cell(row=start_row, column=j, value=str(col))
        c.fill = HEADER_FILL; c.font = HEADER_FONT; c.border = BORDER
        c.alignment = Alignment(horizontal="center", vertical="center")
    for i, (_, row) in enumerate(df.iterrows(), start=start_row + 1):
        for j, col in enumerate(df.columns, start=1):
            v = row[col]
            if isinstance(v, float):
                v = round(v, 6)
            c = ws.cell(row=i, column=j, value=v)
            c.border = BORDER
            c.alignment = Alignment(horizontal="center" if j > 1 else "left")
    _autosize(ws)


def export_excel(project, path: str | Path, result: dict | None = None,
                 ts_result: dict | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    net = project.net
    wb = Workbook()

    ws = wb.active
    ws.title = "工程信息"
    ws["A1"] = project.name
    ws["A1"].font = TITLE_FONT
    ws["A2"] = "生成时间"
    ws["B2"] = time.strftime("%Y-%m-%d %H:%M:%S")
    ws["A3"] = "计算类型"
    ws["B3"] = CALC_LABELS.get(project.case.get("calc", "loadflow"), "")
    ws["A4"] = "算例名称"
    ws["B4"] = project.case.get("name", "")
    row = 6
    for k, v in engine.summary(net).items():
        ws.cell(row=row, column=1, value=k).font = Font(bold=True)
        ws.cell(row=row, column=2, value=v)
        row += 1
    if result:
        ws.cell(row=row + 1, column=1, value="求解信息").font = Font(bold=True)
        ws.cell(row=row + 1, column=2, value=f"{result.get('message','')}  ({result.get('seconds',0):.3f} s)")
    ws.column_dimensions["A"].width = 22
    ws.column_dimensions["B"].width = 46

    tables = engine.result_tables(net) if engine.has_results(net) else {}
    names = {"bus": "母线结果", "line": "线路结果", "trafo": "变压器结果",
             "load": "负荷结果", "gen": "发电机结果", "sgen": "新能源结果",
             "ext_grid": "外部电网结果", "storage": "储能结果"}
    for key, title in names.items():
        if key in tables and len(tables[key]):
            _write_df(wb.create_sheet(title), tables[key])

    vio = engine.violations(net, project.case) if engine.has_results(net) else pd.DataFrame()
    ws2 = wb.create_sheet("越限汇总")
    if len(vio):
        _write_df(ws2, vio)
    else:
        ws2["A1"] = "未发现越限" if engine.has_results(net) else "尚未执行计算"
        ws2["A1"].font = Font(bold=True, color="2E7D32")

    if len(net.sgen):
        df_re, tot_re = renewable.snapshot(net)
        wsr = wb.create_sheet("新能源统计")
        wsr["A1"] = "新能源统计"
        wsr["A1"].font = TITLE_FONT
        r0 = 3
        for k, v in tot_re.items():
            wsr.cell(row=r0, column=1, value=k).font = Font(bold=True)
            wsr.cell(row=r0, column=2, value=v)
            r0 += 1
        if len(df_re):
            _write_df(wsr, df_re, start_row=r0 + 2)

        if ts_result:
            df_ts, tot_ts = renewable.from_timeseries(net, ts_result,
                                                      step_hours=ts_result.get("step_hours", 1))
            wst = wb.create_sheet("新能源时序统计")
            wst["A1"] = "新能源时序统计"
            wst["A1"].font = TITLE_FONT
            r0 = 3
            for k, v in tot_ts.items():
                wst.cell(row=r0, column=1, value=k).font = Font(bold=True)
                wst.cell(row=r0, column=2, value=v)
                r0 += 1
            if len(df_ts):
                _write_df(wst, df_ts, start_row=r0 + 2)

    if ts_result and ts_result.get("storage_stats"):
        wsp = wb.create_sheet("储能统计")
        wsp["A1"] = "储能统计"
        wsp["A1"].font = TITLE_FONT
        r0 = 3
        for k, v in ts_result["storage_stats"].items():
            wsp.cell(row=r0, column=1, value=k).font = Font(bold=True)
            wsp.cell(row=r0, column=2, value=v)
            r0 += 1
        sp = ts_result.get("storage_p")
        if sp is not None and len(sp):
            hours = ts_result.get("step_hours", 1)
            rows = []
            for i in sp.columns:
                name = str(net.storage.at[int(i), "name"]) if int(i) in net.storage.index else str(i)
                ch = float(sp[i].clip(lower=0).sum()) * hours
                dis = float((-sp[i].clip(upper=0)).sum()) * hours
                rows.append({"编号": i, "名称": name, "充电量(MWh)": round(ch, 1),
                             "放电量(MWh)": round(dis, 1),
                             "末SOC(%)": round(float(ts_result["storage_soc"][i].iloc[-1]), 1)})
            _write_df(wsp, pd.DataFrame(rows), start_row=r0 + 2)

    wb.save(path)
    return path


def export_html(project, path: str | Path, result: dict | None = None,
                image: str | Path | None = None, ts_result: dict | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    net = project.net
    css = """
    body{font-family:'Microsoft YaHei',Segoe UI,sans-serif;margin:28px;color:#222;background:#fafafa}
    h1{color:#1F4E78;border-bottom:3px solid #1F4E78;padding-bottom:8px}
    h2{color:#1F4E78;margin-top:28px}
    table{border-collapse:collapse;width:100%;margin:10px 0;background:#fff;font-size:13px}
    th{background:#1F4E78;color:#fff;padding:7px 9px;text-align:center}
    td{border:1px solid #ddd;padding:6px 9px;text-align:center}
    tr:nth-child(even) td{background:#f4f7fb}
    .meta{color:#555;font-size:13px}
    .ok{color:#2E7D32;font-weight:bold}
    .bad{color:#C62828;font-weight:bold}
    img{max-width:100%;border:1px solid #ddd;background:#fff}
    """
    parts = [f"<html><head><meta charset='utf-8'><title>{html.escape(project.name)} 计算报告</title>",
             f"<style>{css}</style></head><body>",
             f"<h1>{html.escape(project.name)} · 计算报告</h1>",
             f"<p class='meta'>生成时间：{time.strftime('%Y-%m-%d %H:%M:%S')}　|　"
             f"算例：{html.escape(project.case.get('name',''))}　|　"
             f"计算：{CALC_LABELS.get(project.case.get('calc','loadflow'),'')}</p>"]
    if result:
        cls = "ok" if result.get("ok") else "bad"
        parts.append(f"<p class='{cls}'>求解状态：{html.escape(result.get('message',''))}"
                     f"（{result.get('seconds',0):.3f} s）</p>")

    parts.append("<h2>系统概览</h2><table><tr><th>指标</th><th>数值</th></tr>")
    for k, v in engine.summary(net).items():
        parts.append(f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v))}</td></tr>")
    parts.append("</table>")

    if ts_result and ts_result.get("storage_stats"):
        parts.append("<h2>储能统计</h2>")
        parts.append("<table><tr><th>指标</th><th>数值</th></tr>")
        for k, v in ts_result["storage_stats"].items():
            parts.append(f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v))}</td></tr>")
        parts.append("</table>")

    if len(net.sgen):
        df_re, tot_re = renewable.snapshot(net)
        parts.append("<h2>新能源统计</h2>")
        parts.append("<table><tr><th>指标</th><th>数值</th></tr>")
        for k, v in tot_re.items():
            parts.append(f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v))}</td></tr>")
        parts.append("</table>")
        if len(df_re):
            parts.append(df_re.to_html(index=False, border=0, classes="tbl"))
        if ts_result:
            df_ts, tot_ts = renewable.from_timeseries(net, ts_result,
                                                      step_hours=ts_result.get("step_hours", 1))
            parts.append("<h3>时序电量统计</h3>")
            parts.append("<table><tr><th>指标</th><th>数值</th></tr>")
            for k, v in tot_ts.items():
                parts.append(f"<tr><td>{html.escape(str(k))}</td><td>{html.escape(str(v))}</td></tr>")
            parts.append("</table>")
            if len(df_ts):
                parts.append(df_ts.to_html(index=False, border=0, classes="tbl"))

    if engine.has_results(net):
        parts.append("<h2>越限汇总</h2>")
        vio = engine.violations(net, project.case)
        if len(vio):
            parts.append(vio.to_html(index=False, border=0, classes="tbl"))
        else:
            parts.append("<p class='ok'>未发现电压或负载率越限。</p>")
        for key, title in [("bus", "母线结果"), ("line", "线路结果"), ("trafo", "变压器结果")]:
            tables = engine.result_tables(net)
            if key in tables and len(tables[key]):
                parts.append(f"<h2>{title}</h2>")
                parts.append(tables[key].to_html(index=False, border=0, classes="tbl"))
    else:
        parts.append("<p class='meta'>尚未执行计算。</p>")

    if image and Path(image).exists():
        b64 = base64.b64encode(Path(image).read_bytes()).decode()
        parts.append("<h2>单线图</h2>")
        parts.append(f"<img src='data:image/png;base64,{b64}' alt='单线图'/>")
    parts.append("</body></html>")
    path.write_text("".join(parts), encoding="utf-8")
    return path
