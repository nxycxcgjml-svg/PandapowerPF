# -*- coding: utf-8 -*-
"""PFBench 平台/日志接收端健康检查与轻量告警。

可作为一次性检查运行，也可循环运行；watchdog 会在服务恢复时调用它记录状态。
默认指标写入 output/logs/ops_health.jsonl，失败告警写入 ops_alerts.jsonl；
设置 PFBENCH_ALERT_WEBHOOK 时，失败还会以 JSON POST 通知该地址。
"""
from __future__ import annotations

import argparse
import json
import os
import ssl
import sys
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pfbench.paths import OUTPUT_DIR  # noqa: E402
from tools.log_receiver import LogStore  # noqa: E402

DEFAULT_CA = OUTPUT_DIR / "remote_logs" / "tls" / "ca.crt"
DEFAULT_HEALTH = OUTPUT_DIR / "logs" / "ops_health.jsonl"
DEFAULT_ALERTS = OUTPUT_DIR / "logs" / "ops_alerts.jsonl"


def check_url(url: str, timeout: float = 4.0, ca_file: str | Path | None = None) -> dict:
    started = time.perf_counter()
    ctx = None
    if url.lower().startswith("https") and ca_file:
        ctx = ssl.create_default_context(cafile=str(ca_file))
    try:
        kwargs = {"timeout": timeout}
        if ctx is not None:
            kwargs["context"] = ctx
        with urllib.request.urlopen(url, **kwargs) as resp:  # nosec B310
            resp.read()
            status = int(resp.status)
        return {"ok": 200 <= status < 400, "status": status,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 1)}
    except Exception as exc:  # noqa: BLE001
        return {"ok": False, "status": None,
                "latency_ms": round((time.perf_counter() - started) * 1000.0, 1),
                "error": str(exc)[:200]}


def _post_webhook(url: str, payload: dict, timeout: float = 5.0) -> None:
    try:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST",
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # nosec B310
            resp.read()
    except Exception:
        pass


def run_once(args) -> int:
    platform = check_url(args.platform_url, timeout=args.timeout)
    receiver = check_url(args.receiver_url, timeout=args.timeout, ca_file=args.ca)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    record = {"time": now, "platform": platform, "receiver": receiver,
              "ok": bool(platform["ok"] and receiver["ok"])}
    LogStore(args.out).append(json.dumps(record, ensure_ascii=False).encode("utf-8"))
    if not record["ok"]:
        alert = {"time": now, "severity": "ERROR", "event": "service_health_failed",
                 "platform": platform, "receiver": receiver}
        LogStore(args.alerts_out).append(
            json.dumps(alert, ensure_ascii=False).encode("utf-8"))
        webhook = os.environ.get("PFBENCH_ALERT_WEBHOOK")
        if webhook:
            _post_webhook(webhook, alert)
        print(f"[{now}] ALERT platform_ok={platform['ok']} receiver_ok={receiver['ok']}",
              file=sys.stderr)
        return 1
    print(f"[{now}] ok platform={platform['latency_ms']}ms receiver={receiver['latency_ms']}ms")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="PFBench service health monitor")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--interval", type=float, default=60.0)
    parser.add_argument("--platform-url", default="http://127.0.0.1:8501/_stcore/health")
    parser.add_argument("--receiver-url", default="https://127.0.0.1:9500/health")
    parser.add_argument("--ca", default=os.environ.get("PFBENCH_REMOTE_LOG_CA", str(DEFAULT_CA)))
    parser.add_argument("--out", default=str(DEFAULT_HEALTH))
    parser.add_argument("--alerts-out", default=str(DEFAULT_ALERTS))
    parser.add_argument("--timeout", type=float, default=4.0)
    args = parser.parse_args(argv)
    if args.once:
        return run_once(args)
    try:
        while True:
            run_once(args)
            time.sleep(max(5.0, args.interval))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
