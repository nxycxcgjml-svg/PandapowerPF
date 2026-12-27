# Engineering Delivery Checklist

This checklist records delivery hardening, limitation removal, the P3 audit
remediation and frontend delivery evidence. Update it with each release.

## Release identity

- Version: 5.19.0
- Commit: v5.19.0 release tag (workflow attaches wheel and sdist)
- Platform target: Windows x64, Python 3.12
- CI: GitHub Actions, Ubuntu + Windows, Python 3.12

## P0 checklist

| Item | Status | Evidence / notes |
|---|---|---|
| Formal LICENSE and third-party notices | Done | `LICENSE` (MIT), `THIRD_PARTY_NOTICES.md` |
| Delivery/architecture/operations/limitations docs | Done | `docs/ARCHITECTURE.md`, `docs/OPERATIONS.md`, `docs/USER_GUIDE.md`, `docs/KNOWN_LIMITATIONS.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md` |
| Remote log transport | Done | HTTPS receiver, CA validation, rotated token, restricted key/token ACLs |
| Release governance | Done | Actions pinned to SHAs (checkout v6/setup-python v7), least-privilege permissions, security job, release workflow, tag/release artifacts |
| Standardized install/package | Done | `pyproject.toml`, `MANIFEST.in`, wheel/sdist build verified, configurable paths, no production `D:\` hardcoding |
| Data reliability | Done | Atomic temp+fsync+replace, backup pair, pending marker, checksum, schema v2, rollback and recovery tests; save failures now roll back UI changes |
| Test/CI quality gate | Done | Full matrix (176 tests) passes; CI coverage gate at 75% (measured ~78%); ruff/mypy/pre-commit quality job |
| Security scanning | Done | CI security job passed; `pip-audit` (documented Pillow exception) + Bandit + secret scan; Dependabot alerts/security fixes enabled |
| Branch protection | Done | Repository public; `main` protection with 11 required checks, PR flow, admin enforcement, no force-push/deletion |
| Platform service supervision | Done | `PFBench Services` SYSTEM startup task; UI and receiver run in session 0; health-checked restart in the updated watchdog |

## P1 checklist

| Item | Status | Evidence / notes |
|---|---|---|
| Automated coverage | Done | 176 tests; measured ~78% branch coverage; CI coverage job with 75% gate |
| Test breadth | Done (residual UI) | Maintenance, network/optimization, I/O/report/diagram/geo/CLI, UI parser, SOCP, policy/key-store, auth and new frontend tests |
| Lint / type / hooks | Done | Ruff bug-finding rules, mypy on 8 core interfaces, `.pre-commit-config.yaml`, CI quality job |
| Hotspot splitting | Partial | `optimize_scenarios.py`, `socp_distflow.py`, `socp_sdp.py`, `ui/maintenance_panel.py` split out; advanced panel and stateful solver adapter remain larger |
| Observability / supervision | Done | Health metrics JSONL, alert JSONL, webhook, watchdog health checks and restart, SYSTEM autostart |
| Log retention / redaction | Done | Sensitive key/message redaction, 30-day pruning, watchdog log rotation |
| Secret scanning | Done | `tools/secret_scan.py` in CI security job |

## P2 limitation-removal checklist

| Item | Status | Evidence / notes |
|---|---|---|
| Public repository and branch protection | Done | Visibility public; `main` required checks: 8 matrix jobs + coverage + quality + security; enforce admins; PR required |
| Multi-user identity and roles | Done | PBKDF2 user store, admin/operator/viewer, login/logout, session revalidation/revocation, admin creation, self-service password change; viewer read-only across UI, model editor, imports, geo upload and policy/key administration |
| Pillow CVE mitigation | Mitigated | ImageMath `lambda_eval`/`unsafe_eval` disabled at import; guard reports patched entry points; upstream fix merged but unreleased; Dependabot alert dismissed and pip-audit exception tracked |
| Windows 24/7 supervision | Done | SYSTEM startup task installed; old user-session listeners stopped by installer; services run in session 0 |
| Advanced UI coverage | Partial | 176 tests include login/role gates and dashboard/welcome flows; advanced panel branch coverage remains below overall |
| PowerFactory parity assessment | Residual | See `docs/POWERFACTORY_PARITY.md` for implemented/partial/out-of-scope matrix |

## P4 renewable-integration checklist

| Item | Status | Evidence / notes |
|---|---|---|
| PV/wind modeling | Done | Dedicated filtered sgen editor plus quick-add form; type PV/WP retained in pandapower sgen with q control fields |
| Storage modeling | Done | Dedicated storage editor and quick-add form; power/energy/SOC/efficiency persisted |
| Charging-station modeling | Done | New `charging` schema, custom `net["charging_station"]` table, pandapower load generation, validation, CSV/project persistence |
| Integration analysis | Done | Asset summary/table, single-bus hosting capacity, full-bus scan, PV/wind/charging/load scenario impact, charts/metrics |
| Light comfortable theme | Done | Soft daylight palette, high-contrast text, restrained cards and inputs; replaces the dark default |
| Renewable tests | Done | New backend integration tests (5) and UI panel test; total 176 tests |

## P3 audit and frontend checklist

| Item | Status | Evidence / notes |
|---|---|---|
| Service/code ACL hardening | Done | `tools/harden_acls.ps1` applies owner/SYSTEM/Administrators-only ACLs to repo, workspace, output, keys and tokens; installer invokes it |
| Viewer/admin policy separation | Done | Policy/key/replay controls only render for admin; export is filename-only under output; imports use uploaded files; mutations guarded inside the UI block |
| Policy secret hardening | Done | Published default HMAC/passphrase removed; encrypted key store with machine-scope DPAPI where available; encryption fails closed; signed imports verified; unsigned legacy imports warn |
| Project/import safety | Done | Workspace escape (`..`), reserved names, collision overwrite, shared temp upload races and CGMES filename path issues fixed; CSV import restores cases and description |
| UI state and save correctness | Done | Project/case/context resets clear all result/artifact state; logout clears workspace; load/save failures preserve errors and roll back in-memory changes; calculation settings are preserved/applied consistently |
| Auth store robustness | Done | Locked read-modify-write, corrupt-store preservation, last-admin protection, revocable session versions, fail-closed malformed auth config |
| Frontend redesign | Done | Soft daylight theme, branded login, welcome page, one-click demo, workbench dashboard, workflow steps, feature map, result charts, screenshots and user guide |
| Runtime guard robustness | Done | Guard tracks actual patched entry points, covers `unsafe_eval`, reports failures |

## Last recorded verification

- Local Windows: 176 tests passed in ~140 s.
- Ubuntu 24.04 WSL coverage: 176 tests passed (2 skipped), ~78% branch coverage in ~263 s.
- GitHub Actions: PR #14 checks and main run 52091150758 passed (11 jobs).
- Branch protection verified end to end on PR #14 (11 required checks).
- Packaging: 5.19.0 wheel/sdist built locally.

## Verification commands

```powershell
.\.venv\Scripts\python.exe ci_tests.py
.\.venv\Scripts\python.exe ci_verify.py
.\.venv\Scripts\python.exe -m coverage run ci_tests.py
.\.venv\Scripts\python.exe -m coverage report
.\.venv\Scripts\python.exe -m build
```

Linux verification is also run in Ubuntu 24.04 WSL and GitHub Actions on
`ubuntu-latest`.

## Residual items after P3

- Raise advanced-panel branch coverage and continue splitting the stateful
  `solver_adapter.py`/large `advanced_panel.py` when safe.
- Complete the PowerFactory feature-parity matrix with priority and acceptance
  decisions for any customer-specific workflows.
- Remove the Pillow runtime guard and `pip-audit` exception when an upstream
  fixed release is available.
- Configure a durable policy signing key/passphrase for every production
  installation; the per-process ephemeral fallback is intentionally logged.
