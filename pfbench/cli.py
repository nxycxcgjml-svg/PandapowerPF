# -*- coding: utf-8 -*-
"""命令行入口：生成示例工程、计算、导出报告。"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

from . import APP_NAME, __version__
from . import diagram, engine, report, templates
from .core import WORKSPACE, Project, ProjectLoadError, list_projects, safe_name
from .logging_utils import get_logger, new_request_id, search_logs, setup_logging

OUTPUT = Path(__file__).resolve().parents[1] / "output"


def _print_summary(p: Project, res: dict):
    print(f"工程：{p.name}")
    print(f"算例：{p.case.get('name')}（{res.get('calc_label')}）")
    print(f"状态：{res['message']}  用时 {res['seconds']:.3f} s")
    if engine.has_results(p.net):
        for k, v in engine.summary(p.net).items():
            print(f"  {k}: {v}")
        vio = engine.violations(p.net, p.case)
        print(f"  越限条数: {len(vio)}")


def cmd_demo(args):
    net = templates.BUILDERS[args.template]()
    p = Project.create(f"示例工程 - {args.template}", net)
    p.case["calc"] = args.calc
    p.path = WORKSPACE / safe_name(p.name)
    p.save()
    res = engine.run_calculation(p.net, p.case)
    _print_summary(p, res)
    if not res["ok"]:
        print(res["detail"], file=sys.stderr)
        return 2
    OUTPUT.mkdir(parents=True, exist_ok=True)
    png = diagram.render(p.net, OUTPUT / f"{p.name}.png", p.name)
    excel = report.export_excel(p, OUTPUT / f"{p.name}.xlsx", res)
    html = report.export_html(p, OUTPUT / f"{p.name}.html", res, png)
    print(f"工程目录：{p.path}")
    print(f"单线图：{png}")
    print(f"Excel：{excel}")
    print(f"HTML：{html}")
    return 0


def cmd_list(args):
    ps = list_projects()
    if not ps:
        print("工作区暂无工程。")
        return 0
    for p in ps:
        print(p.name)
    return 0


def cmd_run(args):
    path = WORKSPACE / args.project
    if not path.exists():
        print(f"工程不存在：{path}", file=sys.stderr)
        return 2
    p = Project.load(path)
    res = engine.run_calculation(p.net, p.case)
    _print_summary(p, res)
    if res["ok"]:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        png = diagram.render(p.net, OUTPUT / f"{p.name}.png", p.name)
        report.export_excel(p, OUTPUT / f"{p.name}.xlsx", res)
        report.export_html(p, OUTPUT / f"{p.name}.html", res, png)
        print(f"报告已输出到：{OUTPUT}")
    return 0 if res["ok"] else 2


def cmd_info(args):
    print(f"{APP_NAME} v{__version__}")
    print(f"Python: {sys.version.split()[0]}")
    import pandapower
    print(f"pandapower: {pandapower.__version__}")
    print(f"工作区: {WORKSPACE}")
    print(f"模板: {', '.join(templates.BUILDERS)}")
    return 0


def cmd_logs(args):
    import json
    rows = search_logs(query=args.query, level=args.level, logger=args.logger,
                       event=args.event, request_id=args.request_id,
                       since=args.since, until=args.until, limit=args.limit)
    if not rows:
        print("没有匹配的结构化日志。")
        return 0
    for row in rows:
        print(json.dumps(row, ensure_ascii=False))
    return 0


def main(argv=None):
    setup_logging()
    new_request_id("cli")
    _log = get_logger("cli")
    ap = argparse.ArgumentParser(prog="pfbench", description=f"{APP_NAME} 命令行")
    sub = ap.add_subparsers(dest="cmd")

    d = sub.add_parser("demo", help="生成示例工程并计算、导出报告")
    d.add_argument("--template", default="IEEE 9 节点", choices=list(templates.BUILDERS))
    d.add_argument("--calc", default="loadflow", choices=["loadflow", "shortcircuit", "opf"])
    d.set_defaults(func=cmd_demo)

    l = sub.add_parser("list", help="列出工作区工程")
    l.set_defaults(func=cmd_list)

    r = sub.add_parser("run", help="运行已有工程")
    r.add_argument("project")
    r.set_defaults(func=cmd_run)

    i = sub.add_parser("info", help="显示环境信息")
    i.set_defaults(func=cmd_info)

    g = sub.add_parser("logs", help="检索 JSONL 结构化日志")
    g.add_argument("--query", default=None, help="全文关键字")
    g.add_argument("--level", default=None, help="日志级别，如 ERROR/WARNING")
    g.add_argument("--logger", default=None, help="logger 前缀，如 pfbench.solver_adapter")
    g.add_argument("--event", default=None, help="事件名")
    g.add_argument("--request-id", default=None, help="请求 ID")
    g.add_argument("--since", default=None, help="起始时间(ISO 前缀)")
    g.add_argument("--until", default=None, help="结束时间(ISO 前缀)")
    g.add_argument("--limit", type=int, default=100, help="最大返回条数")
    g.set_defaults(func=cmd_logs)

    args = ap.parse_args(argv)
    if not getattr(args, "func", None):
        ap.print_help()
        return 0
    try:
        return args.func(args)
    except ProjectLoadError as exc:
        _log.warning("命令行打开工程失败：%s", exc)
        print(f"错误：{exc}")
        return 1
    except Exception as exc:  # noqa: BLE001
        _log.exception("命令行执行失败")
        print(f"错误：{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
