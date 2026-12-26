# -*- coding: utf-8 -*-
"""运行时路径配置：仓库根目录、输出目录和工作区目录。"""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUTPUT_DIR = Path(os.environ.get("PFBENCH_OUTPUT_DIR", str(ROOT / "output")))
WORKSPACE_DIR = Path(os.environ.get("PFBENCH_WORKSPACE_DIR", str(ROOT / "workspace")))


def output_path(*parts: str) -> Path:
    return OUTPUT_DIR.joinpath(*parts)
