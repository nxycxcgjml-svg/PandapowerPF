# -*- coding: utf-8 -*-
"""本地 CI 矩阵验证：解析 GitHub Actions 工作流，并按分组运行当前平台的测试。

说明：本脚本验证当前操作系统的矩阵分组；Linux 分组需在 Linux runner/WSL/Docker
中运行，GitHub Actions 远端运行需先将仓库推送到 GitHub。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import yaml


def main() -> int:
    base = Path(os.environ.get("PF_BASE", str(Path(__file__).resolve().parent)))
    wf_path = base / ".github" / "workflows" / "regression.yml"
    with open(wf_path, "r", encoding="utf-8") as fh:
        workflow = yaml.safe_load(fh)
    job = next(iter(workflow["jobs"].values()))
    matrix = job["strategy"]["matrix"]
    groups = list(matrix["group"])
    results = []
    for group in groups:
        t0 = time.perf_counter()
        proc = subprocess.run(
            [sys.executable, str(base / "ci_tests.py"), "--group", group],
            cwd=str(base), capture_output=True, text=True, encoding="utf-8",
            errors="replace")
        dur = round(time.perf_counter() - t0, 2)
        results.append({"group": group, "exit_code": proc.returncode,
                        "seconds": dur,
                        "stderr_tail": "\n".join(proc.stderr.splitlines()[-3:])})
        print(f"[{group}] exit={proc.returncode} {dur}s")
    report = {
        "generated": datetime.now().isoformat(timespec="seconds"),
        "platform": sys.platform,
        "workflow": str(wf_path),
        "matrix": matrix,
        "local_groups": results,
        "note": "本地矩阵验证；Linux/GitHub Actions 远端需在对应 runner 执行。",
        "ok": all(r["exit_code"] == 0 for r in results),
    }
    out = base / "output" / "ci_verification_report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    print("report:", out)
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
