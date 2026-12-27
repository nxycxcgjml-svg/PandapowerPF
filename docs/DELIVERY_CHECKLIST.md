# Engineering Delivery Checklist

This checklist records the P0/P1 delivery-hardening and P2 limitation-removal
items and their evidence. Update it with each release.

## Release identity

- Version: 5.17.0
- Commit: v5.17.0 release tag (workflow attaches wheel and sdist)
- Platform target: Windows x64, Python 3.12
- CI: GitHub Actions, Ubuntu + Windows, Python 3.12

## P0 checklist

| Item | Status | Evidence / notes |
|---|---|---|
| Formal LICENSE and third-party notices | Done | `LICENSE` (MIT), `THIRD_PARTY_NOTICES.md` |
| Delivery/architecture/operations/limitations docs | Done | `docs/ARCHITECTURE.md`, `docs/OPERATIONS.md`, `docs/KNOWN_LIMITATIONS.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md` |
| Remote log transport | Done | HTTPS receiver, CA validation, rotated token, restricted key/token ACLs |
| Release governance | Done | Actions pinned to SHAs (checkout v6/setup-python v7), least-privilege permissions, security job, release workflow, tag/release artifacts |
| Standardized install/package | Done | `pyproject.toml`, `MANIFEST.in`, wheel/sdist build verified, configurable paths, no production `D:\` hardcoding |
| Data reliability | Done | Atomic temp+fsync+replace, backup pair, pending marker, checksum, schema v2, rollback and recovery tests |
| Test/CI quality gate | Done | Full matrix (161 tests) passes; CI coverage gate at 75% (measured ~79%); ruff/mypy/pre-commit quality job |
| Security scanning | Done | CI security job passed; `pip-audit` (documented Pillow exception) + Bandit + secret scan; Dependabot alerts/security fixes enabled |
| Branch protection | Done | Repository made public; `main` protection enabled with 11 required checks, PR flow, admin enforcement, no force-push/deletion |
| Platform service supervision | Installer ready | User-session watchdog active; SYSTEM startup task installer in `tools/install_service_task.ps1`; installation requires an administrator |

## P1 checklist

| Item | Status | Evidence / notes |
|---|---|---|
| Automated coverage | Done | 161 tests; measured ~79% branch coverage; CI coverage job with 75% gate |
| Test breadth | Done (residual UI) | Added maintenance, network/optimization, I/O/report/diagram/geo/CLI, UI parser, SOCP and policy/key-store tests; `ui/advanced_panel.py` still has lower branch coverage |
| Lint / type / hooks | Done | Ruff bug-finding rules, mypy on 8 core interfaces, `.pre-commit-config.yaml`, CI quality job |
| Hotspot splitting | Partial | Extracted `optimize_scenarios.py`, `socp_distflow.py`, `socp_sdp.py`; `advanced_panel.py` and `solver_adapter.py` remain relatively large |
| Observability / supervision | Done (user session) | Health metrics JSONL, alert JSONL, optional webhook, watchdog auto-restart and login autostart, UI access token |
| Log retention / redaction | Done | Sensitive key/message redaction, 30-day rotation pruning, watchdog log rotation |
| Secret scanning | Done | `tools/secret_scan.py` in CI security job |

## P2 limitation-removal checklist

| Item | Status | Evidence / notes |
|---|---|---|
| Public repository and branch protection | Done | Visibility public; `main` required checks: 8 matrix jobs + coverage + quality + security; enforce admins; PR required |
| Multi-user identity and roles | Done | `pfbench/auth.py`, PBKDF2 password hashes, `output/users.json`, admin/operator/viewer, login/logout, admin user creation, viewer read-only UI guards, manager CLI; live platform configured with accounts |
| Pillow CVE mitigation | Mitigated | ImageMath eval paths disabled in `runtime_guard.py`; no project/dependency ImageMath use; upstream fix merged but unreleased; Dependabot alert dismissal and pip-audit exception tracking remain |
| Windows 24/7 supervision | Installer ready, deployment pending admin | `tools/install_service_task.ps1`: SYSTEM at-startup task with restart settings; current account is a standard user and UAC elevation was cancelled, so installation needs an administrator |
| Advanced UI coverage | Partial | 161 tests include login/role gates; `advanced_panel.py` branch coverage remains below overall |
| PowerFactory parity assessment | Residual | See `docs/POWERFACTORY_PARITY.md` for implemented/partial/out-of-scope matrix |

## Last recorded verification

- Local Windows: 161 tests passed in ~104 s.
- Ubuntu 24.04 WSL coverage: 161 tests passed (1 skipped), ~79% branch coverage in ~192 s.
- GitHub Actions: pending the 5.17.0 PR/release; prior 5.16.0 run 51977033590 passed (11 jobs).
- Branch protection enabled and verified via API; first protected PR will verify required checks end to end.
- Packaging: 5.17.0 wheel and sdist built locally.

## Verification commands

```powershell
.\.venv\Scripts\python.exe ci_tests.py
.\.venv\Scripts\python.exe ci_verify.py
.\.venv\Scripts\python.exe -m coverage run ci_tests.py
.\.venv\Scripts\python.exe -m coverage report
```

Linux verification is also run in Ubuntu 24.04 WSL with the same commands and
in GitHub Actions on `ubuntu-latest`.

## Residual items after P2

- An administrator must run `tools/install_service_task.ps1` elevated to replace
  the user-session watchdog with the SYSTEM startup task.
- Continue splitting `advanced_panel.py` and `solver_adapter.py`; raise
  advanced-panel branch coverage.
- Complete the PowerFactory parity matrix with priority/acceptance decisions.
- Remove the Pillow runtime guard and `pip-audit` exception when an upstream
  fixed release is available.
