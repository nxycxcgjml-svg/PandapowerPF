# -*- coding: utf-8 -*-
"""PFBench 统一日志配置：控制台 + output/logs 轮转文件。"""
from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "pfbench"
_DEFAULT_LOG = Path(__file__).resolve().parent.parent / "output" / "logs" / "pfbench.log"


def _default_log_file() -> str:
    return os.environ.get("PFBENCH_LOG_FILE", str(_DEFAULT_LOG))


def setup_logging(level=logging.INFO, log_file: str | None = None,
                  force: bool = False) -> logging.Logger:
    """初始化 pfbench 日志；重复调用幂等，force=True 时重建处理器。"""
    logger = logging.getLogger(LOGGER_NAME)
    if getattr(logger, "_pfbench_configured", False) and not force:
        return logger
    if force:
        for h in list(logger.handlers):
            logger.removeHandler(h)
            try:
                h.close()
            except Exception:
                pass
    logger.setLevel(level)
    logger.propagate = False
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    ch = logging.StreamHandler()
    ch.setFormatter(fmt)
    ch.setLevel(level)
    logger.addHandler(ch)
    path = log_file or _default_log_file()
    try:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        fh.setFormatter(fmt)
        fh.setLevel(level)
        logger.addHandler(fh)
        logger._pfbench_log_file = path
    except Exception:
        logger._pfbench_log_file = None
    logger._pfbench_configured = True
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger("pfbench." + (name or "app"))


def get_log_file() -> str | None:
    return getattr(logging.getLogger(LOGGER_NAME), "_pfbench_log_file", None)
