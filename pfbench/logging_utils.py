# -*- coding: utf-8 -*-
"""PFBench 统一日志配置：控制台 + 文本轮转 + JSONL 结构化日志 + 检索。"""
from __future__ import annotations

import contextvars
import functools
import json
import logging
import os
import queue
import re
import ssl
import threading
import time
import urllib.request
import uuid
from contextlib import contextmanager
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path
from urllib.parse import urlparse

from .paths import OUTPUT_DIR

LOGGER_NAME = "pfbench"
_REQUEST_ID: contextvars.ContextVar = contextvars.ContextVar("pfbench_request_id", default=None)
_DEFAULT_LOG = OUTPUT_DIR / "logs" / "pfbench.log"
_DEFAULT_STRUCTURED_LOG = OUTPUT_DIR / "logs" / "pfbench.jsonl"


def _default_log_file() -> str:
    return os.environ.get("PFBENCH_LOG_FILE", str(_DEFAULT_LOG))


def _default_structured_log_file() -> str:
    return os.environ.get("PFBENCH_STRUCTURED_LOG_FILE", str(_DEFAULT_STRUCTURED_LOG))


def get_request_id() -> str | None:
    return _REQUEST_ID.get()


def set_request_id(request_id: str | None) -> str | None:
    _REQUEST_ID.set(request_id)
    return request_id


def new_request_id(prefix: str = "req") -> str:
    rid = f"{prefix}-{uuid.uuid4().hex[:8]}"
    _REQUEST_ID.set(rid)
    return rid


def clear_request_id() -> None:
    _REQUEST_ID.set(None)


@contextmanager
def request_scope(prefix: str = "req"):
    """为一段调用提供请求 ID；已有外层 ID 时复用，结束后恢复上下文。"""
    existing = get_request_id()
    if existing:
        yield existing
        return
    token = _REQUEST_ID.set(f"{prefix}-{uuid.uuid4().hex[:8]}")
    try:
        yield _REQUEST_ID.get()
    finally:
        _REQUEST_ID.reset(token)


def with_request_id(prefix: str = "req"):
    """装饰器：没有请求上下文时为被装饰调用生成一个请求 ID。"""
    def decorator(fn):
        @functools.wraps(fn)
        def wrapper(*args, **kwargs):
            with request_scope(prefix):
                return fn(*args, **kwargs)
        return wrapper
    return decorator


class TextFormatter(logging.Formatter):
    """文本日志：有请求 ID 时在行首附加 [request_id]。"""

    def format(self, record: logging.LogRecord) -> str:
        base = _redact_text(super().format(record))
        rid = get_request_id()
        return f"[{rid}] {base}" if rid else base


_RESERVED_KEYS = {
    "name", "msg", "args", "levelname", "levelno", "pathname", "filename",
    "module", "exc_info", "exc_text", "stack_info", "lineno", "funcName",
    "created", "msecs", "relativeCreated", "thread", "threadName",
    "processName", "process", "message", "asctime", "taskName",
}


_SENSITIVE_KEY_RE = re.compile(
    r"(pass(word|phrase)|secret|token|api[_-]?key|authorization|cookie|private[_-]?key)", re.I)
_SECRET_TEXT_PATTERNS = (
    re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]+"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
)


def _redact_text(value):
    if not isinstance(value, str):
        return value
    out = value
    for pattern in _SECRET_TEXT_PATTERNS:
        out = pattern.sub("***", out)
    return out


def _redact_value(value, key: str = ""):
    if key and _SENSITIVE_KEY_RE.search(str(key)):
        return "***"
    if isinstance(value, dict):
        return {k: _redact_value(v, k) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact_value(v) for v in value]
    if isinstance(value, str):
        return _redact_text(value)
    return value


def _record_payload(record: logging.LogRecord) -> dict:
    data = {
        "time": datetime.fromtimestamp(record.created).isoformat(timespec="milliseconds"),
        "level": record.levelname,
        "logger": record.name,
        "message": _redact_text(record.getMessage()),
    }
    rid = get_request_id()
    if rid:
        data["request_id"] = rid
    for key, val in record.__dict__.items():
        if key not in _RESERVED_KEYS and not key.startswith("_"):
            data[key] = _redact_value(val, key)
    if record.exc_info:
        data["exception"] = logging.Formatter().formatException(record.exc_info)
    return data


class JsonFormatter(logging.Formatter):
    """每条日志输出一行 JSON，保留 event 等 extra 字段。"""

    def format(self, record: logging.LogRecord) -> str:
        return json.dumps(_record_payload(record), ensure_ascii=False, default=str)


class RemoteLogHandler(logging.Handler):
    """异步 HTTP 日志采集：将 JSON 日志 POST 到集中日志服务。"""

    def __init__(self, url: str, token: str | None = None,
                 timeout: float = 1.5, max_queue: int = 1000,
                 ca_file: str | None = None):
        super().__init__()
        self.url = str(url)
        if urlparse(self.url).scheme.lower() not in ("http", "https"):
            raise ValueError("remote log URL must use http or https")
        self.token = token
        self.timeout = float(timeout)
        self.ssl_context = ssl.create_default_context(cafile=ca_file) if ca_file else None
        self._queue: queue.Queue = queue.Queue(maxsize=int(max_queue))
        self._stop = object()
        self._closed = False
        self._thread = threading.Thread(target=self._worker, name="pfbench-remote-log",
                                        daemon=True)
        self._thread.start()

    def emit(self, record: logging.LogRecord) -> None:
        if self._closed:
            return
        try:
            payload = json.dumps(_record_payload(record), ensure_ascii=False, default=str)
            self._queue.put_nowait(payload)
        except queue.Full:
            pass
        except Exception:
            try:
                self.handleError(record)
            except Exception:
                pass

    def _worker(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is self._stop:
                    break
                headers = {"Content-Type": "application/json"}
                if self.token:
                    headers["Authorization"] = f"Bearer {self.token}"
                req = urllib.request.Request(self.url, data=item.encode("utf-8"),
                                             headers=headers, method="POST")
                # 方案已在 __init__ 中校验为 http/https。
                if self.ssl_context is not None:
                    with urllib.request.urlopen(  # nosec B310
                            req, timeout=self.timeout, context=self.ssl_context) as resp:
                        resp.read()
                else:
                    with urllib.request.urlopen(  # nosec B310
                            req, timeout=self.timeout) as resp:
                        resp.read()
            except Exception:
                pass
            finally:
                self._queue.task_done()

    def flush(self) -> None:
        if not self._closed:
            try:
                self._queue.join()
            except Exception:
                pass

    def close(self) -> None:
        if not self._closed:
            self._closed = True
            try:
                self._queue.put(self._stop, timeout=1.0)
            except Exception:
                pass
            try:
                self._thread.join(timeout=2.0)
            except Exception:
                pass
        super().close()


def setup_logging(level=logging.INFO, log_file: str | None = None,
                  structured_log_file: str | None = None,
                  remote_log_url: str | None = None,
                  remote_log_token: str | None = None,
                  remote_log_ca: str | None = None,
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
    fmt = TextFormatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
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
        setattr(logger, "_pfbench_log_file", path)
    except Exception:
        setattr(logger, "_pfbench_log_file", None)
    spath = structured_log_file or _default_structured_log_file()
    if spath and spath != path:
        try:
            Path(spath).parent.mkdir(parents=True, exist_ok=True)
            jh = RotatingFileHandler(spath, maxBytes=4_000_000, backupCount=3, encoding="utf-8")
            jh.setFormatter(JsonFormatter())
            jh.setLevel(level)
            logger.addHandler(jh)
            setattr(logger, "_pfbench_structured_file", spath)
        except Exception:
            setattr(logger, "_pfbench_structured_file", None)
    else:
        setattr(logger, "_pfbench_structured_file", None)
    remote_url = remote_log_url or os.environ.get("PFBENCH_REMOTE_LOG_URL")
    remote_token = remote_log_token or os.environ.get("PFBENCH_REMOTE_LOG_TOKEN")
    remote_ca = remote_log_ca or os.environ.get("PFBENCH_REMOTE_LOG_CA")
    if remote_url:
        try:
            rh = RemoteLogHandler(remote_url, remote_token, ca_file=remote_ca)
            rh.setLevel(level)
            logger.addHandler(rh)
            setattr(logger, "_pfbench_remote_url", remote_url)
            setattr(logger, "_pfbench_remote_ca", remote_ca)
        except Exception:
            setattr(logger, "_pfbench_remote_url", None)
            setattr(logger, "_pfbench_remote_ca", None)
    else:
        setattr(logger, "_pfbench_remote_url", None)
        setattr(logger, "_pfbench_remote_ca", None)
    setattr(logger, "_pfbench_configured", True)
    return logger


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger("pfbench." + (name or "app"))


def get_log_file() -> str | None:
    return getattr(logging.getLogger(LOGGER_NAME), "_pfbench_log_file", None)


def get_structured_log_file() -> str | None:
    return getattr(logging.getLogger(LOGGER_NAME), "_pfbench_structured_file", None)


def get_remote_log_url() -> str | None:
    return getattr(logging.getLogger(LOGGER_NAME), "_pfbench_remote_url", None)


def get_remote_log_ca() -> str | None:
    return getattr(logging.getLogger(LOGGER_NAME), "_pfbench_remote_ca", None)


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
                event: str | None = None, request_id: str | None = None,
                since: str | None = None, until: str | None = None,
                limit: int | None = 100, path: str | None = None,
                include_rotated: bool = True) -> list[dict]:
    """集中检索 JSONL 结构化日志，返回按时间倒序的匹配记录。"""
    p = path or get_structured_log_file() or _default_structured_log_file()
    if not p or not os.path.exists(p):
        return []
    paths = [p]
    if include_rotated:
        for i in range(1, 4):
            rp = f"{p}.{i}"
            if os.path.exists(rp):
                paths.append(rp)
    level_name = None
    if level is not None:
        level_name = logging.getLevelName(level) if isinstance(level, int) else str(level).upper()
    rows = []
    for fp in paths:
        try:
            with open(fp, "r", encoding="utf-8", errors="replace") as fh:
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
                    if request_id and rec.get("request_id") != request_id:
                        continue
                    t = str(rec.get("time", ""))
                    if since and t < str(since):
                        continue
                    if until and t > str(until):
                        continue
                    if query and query.lower() not in json.dumps(rec, ensure_ascii=False).lower():
                        continue
                    rows.append(rec)
        except Exception:
            continue
    rows.sort(key=lambda r: str(r.get("time", "")), reverse=True)
    if limit is not None and limit >= 0:
        rows = rows[:int(limit)]
    return rows


def prune_old_logs(max_age_days: float | None = None,
                   log_dir: str | Path | None = None) -> list[str]:
    """删除超出保留期的本地轮转日志备份，返回已删除路径列表。"""
    if max_age_days is None:
        try:
            max_age_days = float(os.environ.get("PFBENCH_LOG_RETENTION_DAYS", "30"))
        except (TypeError, ValueError):
            max_age_days = 30.0
    if max_age_days <= 0:
        return []
    directory = Path(log_dir) if log_dir else OUTPUT_DIR / "logs"
    if not directory.exists():
        return []
    cutoff = time.time() - float(max_age_days) * 86400.0
    removed = []
    patterns = ("pfbench.log.*", "pfbench.jsonl.*", "ops_health.jsonl.*",
                "ops_alerts.jsonl.*", "watchdog.log.*")
    for pattern in patterns:
        for path in directory.glob(pattern):
            try:
                if path.is_file() and path.stat().st_mtime < cutoff:
                    path.unlink()
                    removed.append(str(path))
            except OSError:
                pass
    return sorted(removed)


__all__ = ["LOGGER_NAME", "JsonFormatter", "TextFormatter", "RemoteLogHandler",
           "setup_logging", "get_logger", "get_log_file", "get_structured_log_file",
           "get_remote_log_url", "get_remote_log_ca", "prune_old_logs", "log_event", "search_logs", "get_request_id",
           "set_request_id", "new_request_id", "clear_request_id",
           "request_scope", "with_request_id"]
