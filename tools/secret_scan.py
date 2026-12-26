# -*- coding: utf-8 -*-
"""轻量级仓库密钥扫描：检查被 Git 跟踪的文本中的常见凭据形态。

CI 中与 pip-audit / Bandit 一起运行。该工具不替代 GitHub Secret Scanning
或专业 DLP，但能阻止明显的 token、私钥和敏感文件名被提交。
"""
from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {".git", ".venv", "Python", "output", "policy_history", "__pycache__",
             "node_modules", "build", "dist"}
SENSITIVE_NAMES = {"policy_key.json", "policy_env.json", "remote_log_token.txt"}
SENSITIVE_SUFFIXES = (".pem", ".key")
PATTERNS = [
    ("github-token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("github-fine-grained", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("aws-access-key", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("private-key", re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA |)PRIVATE KEY-----")),
    ("bearer-token", re.compile(r"Bearer\s+[A-Za-z0-9._~+/=-]{20,}")),
    ("env-token-assignment",
     re.compile(r"PFBENCH_REMOTE_LOG_TOKEN\s*=\s*['\"]?[A-Za-z0-9_-]{20,}")),
]


def tracked_files(root: Path) -> list[Path]:
    try:
        proc = subprocess.run(["git", "-C", str(root), "ls-files", "-z"],
                              capture_output=True, timeout=30)
        if proc.returncode == 0:
            names = proc.stdout.decode("utf-8", errors="replace").split("\0")
            return [root / n for n in names if n]
    except Exception:
        pass
    files = []
    for path in root.rglob("*"):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_file():
            files.append(path)
    return files


def scan_file(path: Path, root: Path) -> list[str]:
    findings = []
    rel = path.relative_to(root)
    if path.name in SENSITIVE_NAMES or path.suffix.lower() in SENSITIVE_SUFFIXES:
        findings.append(f"{rel}: sensitive filename must not be tracked")
        return findings
    try:
        if path.stat().st_size > 2_000_000:
            return findings
        text = path.read_text(encoding="utf-8", errors="ignore")
    except OSError:
        return findings
    for label, pattern in PATTERNS:
        for match in pattern.finditer(text):
            line = text.count("\n", 0, match.start()) + 1
            findings.append(f"{rel}:{line}: {label}")
    return findings


def scan(root: Path) -> list[str]:
    findings = []
    for path in tracked_files(root):
        if not path.exists():
            continue
        findings.extend(scan_file(path, root))
    return findings


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Scan tracked files for obvious credentials")
    parser.add_argument("--root", default=str(ROOT))
    args = parser.parse_args(argv)
    root = Path(args.root).resolve()
    findings = scan(root)
    if findings:
        print("Secret-scan findings:")
        print("\n".join(findings))
        return 1
    print("Secret scan passed: no obvious credentials detected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
