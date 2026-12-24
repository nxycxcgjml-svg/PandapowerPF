# -*- coding: utf-8 -*-
"""PFBench 统一日志配置：控制台 + 文本轮转 + JSONL 结构化日志 + 检索。"""
from __future__ import annotations

import json
import logging
import os
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "pfbench"
_DEFAULT_LOG = Path(__file__).resolve().parent.parent / "output" / "logs" / "pfbench.log"
_DEFAULT_STRUCTURED_LOG = Path(__file__).resolve().parent.parent / "output" / "logs" / "pfbench.jsonl"


def _default_log_file() -> str:
    return os.environ.get("PFBENCH_LOG_FILE", str(_DEFAULT_LOG))


def _default_structured_log_file() -> str:
    return os.environ.get("PFBENCH_STRUCTURED_LOG_FILE", str(_DEFAULT_STRUCTURED_LOG))


class JsonFormatter(logging.Formatter):
    """每条日志输出一行 JSON，保留 event 等 extra 字段。"""

    _RESERVED = {
        "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
        "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
        "created", "msecs", "relativeCreated", "thread", "threadName",
        "processName", "process", "message", "asctime", "taskName",
    }

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "time": datetime.fromtimestamp(record.created).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, val in record.__dict__.items():
            if key not in self._RESERVED and not key.startswith("_"):
                data[key] = val
        if record.exc_info:
            data["exception"] = self.formatException(record.exc_info)
        return json.dumps(data, ensure_ascii=False, default=str)


def setup_logging(level=logging.INFO, log_file: str | None = None,
                  structured_log_file: str | None = None,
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
    spath = structured_log_file or _default_structured_log_file()
    if spath and spath != path:
        try:
            Path(spath).parent.mkdir(parents=True, exist_ok=True)
            jh = RotatingFileHandler(spath, maxBytes=4_000_000, backupCount=3, encoding="utf-8")
            jh.setFormatter(JsonFormatter())
            jh.setLevel(level)
            logger.addHandler(jh)
            logger._pfbench_structured_file = spath
        except Exception:
            logger._pfbench_structured_file = None
    else:
        logger._pfbench_structured_file = None
    logger._pfbench_configured = True
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger("pfbench." + (name or "app"))


def get_log_file() -> str | None:
    return getattr(logging.getLogger(LOGGER_NAME), "_pfbench_log_file", None)


def get_structured_log_file() -> str | None:
    return getattr(logging.getLogger(LOGGER_NAME), "_pfbench_structured_file", None)


def log_event(name: str, level, event: str, message: str, **fields) -> None:
    """写入带 event 与业务字段的结构化日志。"""
    logger = get_logger(name)
    if isinstance(level, str):
        lvl = logging.getLevelName(level.upper())
        level = lvl if isinstance(lvl, int) else logging.INFO
    extra = {"event": event}
    extra.update(fields)
    logger.log(level, message, extra=extra)


def search_logs(query: str | None = None, level=None, logger: str | None = None,
                event: str | None = None, since: str | None = None,
                until: str | None = None, limit: int | None = 100,
                path: str | None = None) -> list[dict]:
    """集中检索 JSONL 结构化日志，返回按时间倒序的匹配记录。"""
    p = path or get_structured_log_file() or _default_structured_log_file()
    if not p or not os.path.exists(p):
        return []
    level_name = None
    if level is not None:
        level_name = logging.getLevelName(level) if isinstance(level, int) else str(level).upper()
    rows = []
    with open(p, "r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except Exception:
                continue
            if level_name and str(rec.get("level", "")).upper() != level_name:
                continue
            if logger and not str(rec.get("logger", "")).startswith(logger):
                continue
            if event and rec.get("event") != event:
                continue
            t = str(rec.get("time", ""))
            if since and t < str(since):
                continue
            if until and t > str(until):
                continue
            if query and query.lower() not in json.dumps(rec, ensure_ascii=False).lower():
                continue
            rows.append(rec)
    rows.reverse()
    if limit is not None and limit >= 0:
        rows = rows[:int(limit)]
    return rows


__all__ = ["LOGGER_NAME", "JsonFormatter", "setup_logging", "get_logger",
           "get_log_file", "get_structured_log_file", "log_event", "search_logs"]
