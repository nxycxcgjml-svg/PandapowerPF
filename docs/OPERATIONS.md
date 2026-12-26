# Operations Runbook

## Start the platform

```powershell
cd <PFBench 仓库目录>
.\start.bat
```

The UI binds to `http://127.0.0.1:8501`. The platform process is intentionally
local-only; use a reverse proxy with authentication and TLS if remote access is
required.

To rebuild the virtual environment:

```powershell
.\setup.ps1
```

## Configuration

| Variable | Default | Notes |
|---|---|---|
| `PFBENCH_OUTPUT_DIR` | `<repo>/output` | Exports, reports, logs, TLS material |
| `PFBENCH_WORKSPACE_DIR` | `<repo>/workspace` | Project files |
| `PFBENCH_LOG_FILE` | `<output>/logs/pfbench.log` | Text log |
| `PFBENCH_STRUCTURED_LOG_FILE` | `<output>/logs/pfbench.jsonl` | JSONL log |
| `PFBENCH_REMOTE_LOG_URL` | unset | HTTPS ingest URL |
| `PFBENCH_REMOTE_LOG_TOKEN` | unset | Bearer token |
| `PFBENCH_REMOTE_LOG_CA` | unset | Path to receiver CA certificate |

Secrets are stored in local files/credential stores, never in the repository.

## Remote log receiver

The receiver is started automatically at Windows login via
`tools/start_log_receiver.ps1`. Manual start:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\start_log_receiver.ps1
```

It listens on `0.0.0.0:9500` over HTTPS and writes
`output/remote_logs/ingest.jsonl` (10 MB per file, three backups). The Windows
firewall rule `PFBench Log Receiver 9500` allows inbound TCP 9500 only on
private networks from the local subnet. Certificate and token files are local
secrets with restricted ACLs.

Health check (Python, because the certificate is issued by the PFBench CA):

```powershell
.\.venv\Scripts\python.exe -c "import ssl,urllib.request; ctx=ssl.create_default_context(cafile=r'output\remote_logs\tls\ca.crt'); print(urllib.request.urlopen('https://127.0.0.1:9500/health', context=ctx).read().decode())"
```

The receiver does not automatically restart if it crashes; the login startup
script checks for a listening port and starts it again at the next login. For
production, run it under a supervisor/service manager.

## Token and certificate rotation

1. Generate a new token (32 random bytes, URL-safe) and write it to
   `output/remote_log_token.txt`; keep ACLs restricted.
2. Update the user environment variable `PFBENCH_REMOTE_LOG_TOKEN`.
3. Restart the receiver and platform.
4. If rotating certificates, generate a new CA/server pair under
   `output/remote_logs/tls/`, update `PFBENCH_REMOTE_LOG_CA`, and restart both
   services. Distribute the new `ca.crt` to any remote sender.

## Backup and restore

Back up at least:

- `workspace/` (projects);
- `policy_key.json`, `policy_env.json` (solver keys, if used);
- `output/remote_log_token.txt` and TLS private keys (if configured);
- `solver_policy.json` if applicable.

Each project keeps `net.json.bak` / `project.json.bak`. A corrupted current
project is restored automatically from those backups on the next load; the
corrupt files are retained as `*.corrupt-<timestamp>`. For manual restore:

```powershell
Copy-Item workspace\<工程>\net.json.bak workspace\<工程>\net.json -Force
Copy-Item workspace\<工程>\project.json.bak workspace\<工程>\project.json -Force
```

Project metadata has `schema_version` (currently 2). Older files without the
field are treated as v1 and loaded through the compatibility path; newer
unsupported schemas are rejected explicitly.

## Log retrieval

```powershell
.\.venv\Scripts\python.exe -m pfbench.cli logs --level ERROR --event calc_failed --limit 20
.\.venv\Scripts\python.exe -m pfbench.cli logs --request-id ui-xxxxxxxx
```

The UI also provides a 「日志」 tab. Remote logs are received by the HTTPS
collector; they are not forwarded to a third-party SIEM unless one is
configured downstream.

## Upgrade

1. Stop the platform (close the server process).
2. Back up `workspace/`, policy key files and `output/`.
3. Pull or copy the new release, then run `.\setup.ps1` if requirements changed.
4. Run `ci_tests.py` and `ci_verify.py` on the target machine.
5. Start the platform and check the version in the sidebar.

## Troubleshooting

| Symptom | Check |
|---|---|
| Platform won't start | `.venv\Scripts\python.exe` exists; `setup.ps1`; port 8501 free |
| Remote logs not arriving | receiver health; token env; CA path; firewall rule; receiver stderr log |
| Project won't load | current files; `.bak`; automatic `.corrupt-*` copies; logs in `output/logs` |
| CI fails only on Linux | path case, file permissions, DPAPI expectations, headless UI |
| GitHub Actions can't push workflows | token needs `workflow` scope |

## Service ownership

- The Streamlit UI is started manually by the user (or by an external service
  manager); it is not registered as a Windows service.
- The log receiver is started by the login startup shortcut.
- Docker Desktop is installed for container workflows and starts with the
  user session; the log receiver itself is a native Python process.
