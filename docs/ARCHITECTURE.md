# PFBench Architecture

## Overview

PFBench is a local, scriptable power-system analysis workbench built on
`pandapower` and a Streamlit web UI. It keeps calculations deterministic and
reproducible while providing a desktop-like workflow (project → network →
case → calculation → results → report).

```
Streamlit UI (ui/)
      │
      ├─ parsers / session / panels (advanced + maintenance)
      ├─ theme / dashboard (soft daylight workbench + onboarding)
      ├─ renewable_panel / renewable_integration
      │
pfbench Python API
      ├─ core.py          project + network persistence
      ├─ engine.py        loadflow / short circuit / OPF facade
      ├─ timeseries.py    sequential simulation
      ├─ n1.py            N-1 contingency screening
      ├─ protection.py    IEC 60255 coordination checks
      ├─ optimize.py      storage dispatch and MPC/risk optimization
      ├─ optimize_scenarios.py  scenario generation, reduction and pricing
      ├─ avc.py           multi-plant voltage coordination
      ├─ socp.py / socp_distflow.py / socp_sdp.py / socp_misocp.py
      ├─ peaks.py / certificates.py
      │                   SOCP/SDP/MISOCP, peaks and certificates
      ├─ maintenance*.py  scheduling and work orders
      ├─ solver_adapter.py solver policy, key store, migration
      ├─ io_formats.py / report.py / diagram.py / geo.py
      ├─ logging_utils.py structured logs + request IDs + remote shipping
      ├─ auth.py          PBKDF2 local users and roles
      ├─ runtime_guard.py Pillow ImageMath runtime mitigation
      └─ cli.py           offline CLI entry point
```

`pandapower` owns the electrical network model. PFBench adds:

1. project-level metadata and cases;
2. acceptance limits and validation;
3. optimization/scheduling layers;
4. report and exchange formats;
5. logging, error contracts and policy migration.

## Runtime paths

`pfbench/paths.py` is the single source of truth for filesystem locations:

| Variable | Default | Purpose |
|---|---|---|
| `PFBENCH_OUTPUT_DIR` | `<repo>/output` | exports, reports, logs, certificates |
| `PFBENCH_WORKSPACE_DIR` | `<repo>/workspace` | saved projects |

Tests and CI derive the repository root from their own file location unless
`PF_BASE` is explicitly set. Production code must not hardcode a drive letter.

## Project persistence

A project directory contains:

- `project.json`: name, timestamps, cases, active case, `schema_version`,
  `net_sha256`, `generation`;
- `net.json`: pandapower network JSON;
- `net.json.bak` / `project.json.bak`: previous successful state.

`Project.save()`:

1. serializes both files into same-directory temp files and fsyncs them;
2. copies the previous successful files to `.bak`;
3. writes `.save.pending` with the new generation;
4. atomically replaces `net.json`, then `project.json`;
5. removes the pending marker.

On failure it restores the previous files. `Project.load()` handles an
interrupted save marker (generation match = committed, mismatch = roll back
from backup), validates the network checksum, migrates older metadata and
falls back to the backup files when current files are corrupt. Corrupt files
are preserved with `.corrupt-<timestamp>` suffixes.

## Logging

- text logs: `output/logs/pfbench.log` (rotating)
- structured JSONL: `output/logs/pfbench.jsonl` (rotating, searchable)
- `contextvars` request IDs are assigned by UI, CLI, engine and maintenance
  entry points and included in every structured record;
- optional remote shipping uses an asynchronous bounded queue and HTTPS with
  CA validation (`PFBENCH_REMOTE_LOG_URL`, `PFBENCH_REMOTE_LOG_TOKEN`,
  `PFBENCH_REMOTE_LOG_CA`);
- receiver: `tools/log_receiver.py` (Bearer auth, JSONL, 10 MB x 3 rotation,
  `/health`, optional TLS).

## Policy and key management

`policy_key.json` and `policy_env.json` are local-only secrets (ignored by
Git). The solver policy adapter supports schema migration, checksums, HMAC
signatures and a DPAPI-protected passphrase environment on Windows, with a
PBKDF2/AES streaming fallback when DPAPI is unavailable. CI tests cover
synthetic migration and key-store behavior; DPAPI-specific tests skip on
Linux.

## CI and release flow

- `ci_tests.py --group {core,ui,policy,engineering}` is the test entry point.
- `.github/workflows/regression.yml` runs the 2 OS × 4 group matrix with
  Python 3.12.
- A security job runs dependency audit, Bandit and secret scanning.
- A quality job runs ruff and progressive mypy checks; coverage job enforces a
  75% branch coverage gate.
- A health monitor and login watchdog write metrics/alerts and restart the UI
  or receiver when their ports disappear.
- Actions are pinned to commit SHAs and use read-only repository permissions.
- Releases are tagged `vX.Y.Z`; release notes are generated from
  `CHANGELOG.md` and the build artifacts are attached to the GitHub Release.
