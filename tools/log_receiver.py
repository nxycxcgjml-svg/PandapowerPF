# -*- coding: utf-8 -*-
"""PFBench 集中日志接收端：接收带 Bearer token 的 JSON 日志并写入 JSONL。

仅使用 Python 标准库，便于在 Docker / 任一 Linux 主机中运行。
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import ssl
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse

MAX_BODY_BYTES = 1_048_576
DEFAULT_MAX_BYTES = 10_485_760


class LogStore:
    """线程安全的追加写入器，支持按大小轮转。"""

    def __init__(self, path: str | Path, max_bytes: int = DEFAULT_MAX_BYTES,
                 backups: int = 3):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.max_bytes = int(max_bytes)
        self.backups = max(0, int(backups))
        self._lock = threading.Lock()
        self.received = 0

    def append(self, raw: bytes) -> None:
        line = raw.rstrip(b"\r\n") + b"\n"
        with self._lock:
            self._rotate_if_needed()
            with open(self.path, "ab") as fh:
                fh.write(line)
            self.received += 1

    def _rotate_if_needed(self) -> None:
        if self.backups <= 0 or not self.path.exists():
            return
        if self.path.stat().st_size < self.max_bytes:
            return
        for index in range(self.backups - 1, 0, -1):
            src = self.path.with_name(f"{self.path.name}.{index}")
            dst = self.path.with_name(f"{self.path.name}.{index + 1}")
            if src.exists():
                src.replace(dst)
        if self.path.exists():
            self.path.replace(self.path.with_name(f"{self.path.name}.1"))


class Handler(BaseHTTPRequestHandler):
    server_version = "PFBenchLogReceiver/1.0"

    def _send_json(self, status: int, payload: dict) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path != "/health":
            self._send_json(404, {"error": "not found"})
            return
        self._send_json(200, {"status": "ok", "received": self.server.store.received})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path.rstrip("/") or "/"
        if path != "/ingest":
            self._send_json(404, {"error": "not found"})
            return
        expected = f"Bearer {self.server.token}"
        if not hmac.compare_digest(self.headers.get("Authorization", ""), expected):
            self._send_json(401, {"error": "unauthorized"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            self._send_json(400, {"error": "invalid content length"})
            return
        if length <= 0:
            self._send_json(400, {"error": "empty body"})
            return
        if length > MAX_BODY_BYTES:
            self._send_json(413, {"error": "payload too large"})
            return
        raw = self.rfile.read(length)
        try:
            payload = json.loads(raw)
        except Exception:
            self._send_json(400, {"error": "invalid json"})
            return
        compact = json.dumps(payload, ensure_ascii=False,
                             separators=(",", ":")).encode("utf-8")
        self.server.store.append(compact)
        self._send_json(202, {"accepted": True})

    def log_message(self, fmt: str, *args) -> None:  # noqa: A003
        # Docker 日志由进程启动/异常输出承载，避免每条请求都打印。
        return


def make_server(host: str, port: int, token: str, log_file: str | Path,
                max_bytes: int = DEFAULT_MAX_BYTES, backups: int = 3):
    server = ThreadingHTTPServer((host, int(port)), Handler)
    server.token = token
    server.store = LogStore(log_file, max_bytes=max_bytes, backups=backups)
    return server


def wrap_tls(server, certfile: str | Path, keyfile: str | Path | None = None):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(certfile=str(certfile),
                            keyfile=str(keyfile) if keyfile else str(certfile))
    server.socket = context.wrap_socket(server.socket, server_side=True)
    return server


def main() -> int:
    parser = argparse.ArgumentParser(description="PFBench centralized JSON log receiver")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=9500)
    parser.add_argument("--log-file", default="/data/ingest.jsonl")
    parser.add_argument("--max-bytes", type=int, default=DEFAULT_MAX_BYTES)
    parser.add_argument("--backups", type=int, default=3)
    parser.add_argument("--token", default=None,
                        help="Bearer token; defaults to PFBENCH_LOG_TOKEN")
    parser.add_argument("--token-file", default=None,
                        help="Read token from this file when --token/PFBENCH_LOG_TOKEN is absent")
    parser.add_argument("--certfile", default=None, help="PEM server certificate for HTTPS")
    parser.add_argument("--keyfile", default=None, help="PEM private key for HTTPS")
    args = parser.parse_args()
    token = args.token or os.environ.get("PFBENCH_LOG_TOKEN")
    if not token and args.token_file:
        token = Path(args.token_file).read_text(encoding="utf-8").strip()
    if not token:
        raise SystemExit("missing token: pass --token or set PFBENCH_LOG_TOKEN")
    server = make_server(args.host, args.port, token, args.log_file,
                         max_bytes=args.max_bytes, backups=args.backups)
    scheme = "http"
    if args.certfile:
        wrap_tls(server, args.certfile, args.keyfile)
        scheme = "https"
    print(f"PFBench log receiver listening on {scheme}://{args.host}:{args.port} -> {args.log_file}",
          flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
