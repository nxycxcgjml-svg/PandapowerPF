# -*- coding: utf-8 -*-
"""脚本化使用示例（类似 PowerFactory 的 Python 接口）。

运行：.venv\Scripts\python.exe examples\脚本示例.py
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import pandapower as pp

from pfbench.core import Project, WORKSPACE, build_net
from pfbench import engine, report, diagram

# 1) 新建工程（IEEE 14 节点模板）
from pfbench.templates import BUILDERS

net = BUILDERS["IEEE 14 节点"]()
project = Project.create("脚本示例 - IEEE14", net)
project.path = WORKSPACE / "脚本示例 - IEEE14"
project.save()

# 2) 修改负荷：把 1 号负荷增加 20%
tables = project.tables()
tables["load"].loc[tables["load"].index[0], "p_mw"] *= 1.2
project.net = build_net(tables, project.name)

# 3) 潮流计算
project.case["calc"] = "loadflow"
res = engine.run_calculation(project.net, project.case)
print("潮流:", res["message"], f"{res['seconds']:.3f} s")
for k, v in engine.summary(project.net).items():
    print(f"  {k}: {v}")

# 4) 越限检查
viol = engine.violations(project.net, project.case)
print("越限条数:", len(viol))
print(viol.head())

# 5) 导出单线图与报告
out = ROOT / "output"
png = diagram.render(project.net, out / "脚本示例.png", "脚本示例 - IEEE14")
excel = report.export_excel(project, out / "脚本示例.xlsx", res)
html = report.export_html(project, out / "脚本示例.html", res, png)
print("已输出:", png.name, excel.name, html.name)
