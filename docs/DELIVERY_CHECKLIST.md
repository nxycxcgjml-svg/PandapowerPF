# Engineering Delivery Checklist

This checklist records the P0 delivery-hardening items and their evidence.
Update it with each release.

## Release identity

- Version: 5.16.0
- Commit: v5.16.0 release tag (workflow attaches wheel and sdist)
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
| Test/CI quality gate | Done | Full matrix (157 tests) passes; CI coverage gate at 75% (measured ~79%); ruff/mypy/pre-commit quality job |
| Security scanning | Done | CI security job passed; `pip-audit` (Pillow CVE exception documented) + Bandit + secret scan; Dependabot alerts/security fixes enabled |
| Branch protection | Blocked by GitHub plan | Private repo on GitHub Free returns 403 for branch protection and ruleset APIs; make repo public or upgrade plan, or apply equivalent review controls |
| Platform service supervision | Done (user session) | `service_watchdog.ps1` login autostart supervises UI + receiver; health metrics/alerts every 30 s; not an OS service |

## P1 checklist

| Item | Status | Evidence / notes |
|---|---|---|
| Automated coverage | Done | 157 tests; measured ~79% branch coverage; CI coverage job with 75% gate |
| Test breadth | Done (residual UI) | Added maintenance, network/optimization, I/O/report/diagram/geo/CLI, UI parser, SOCP and policy/key-store tests; `ui/advanced_panel.py` still has lower branch coverage |
| Lint / type / hooks | Done | Ruff bug-finding rules, mypy on core interfaces, `.pre-commit-config.yaml`, CI quality job |
| Hotspot splitting | Partial | Extracted `optimize_scenarios.py`, `socp_distflow.py`, `socp_sdp.py`; `advanced_panel.py` and `solver_adapter.py` remain relatively large |
| Observability / supervision | Done (user session) | Health metrics JSONL, alert JSONL, optional webhook, watchdog auto-restart and login autostart, UI access token |
| Log retention / redaction | Done | Sensitive key/message redaction, 30-day rotation pruning, watchdog log rotation |
| Secret scanning | Done | `tools/secret_scan.py` in CI security job |

## Last recorded verification

- Local Windows: 157 tests passed in ~105 s.
- Ubuntu 24.04 WSL coverage run: 157 tests passed (1 skipped), ~79% branch coverage in ~184 s.
- CI status to be recorded after the 5.16.0 push; all prior 5.15.0 workflows passed.
- Packaging: `python -m build` produced wheel and sdist.
- Branch protection remains plan-blocked (see above).

## Verification commands

```powershell
.\.venv\Scripts\python.exe ci_tests.py
.\.venv\Scripts\python.exe ci_verify.py
```

Linux verification is also run in Ubuntu 24.04 WSL with the same commands and
in GitHub Actions on `ubuntu-latest`.

## Residual items after P1

- Enable branch protection/required checks after making the repository public
  or upgrading the GitHub plan.
- Raise `ui/advanced_panel.py` branch coverage and add end-to-end tests for
  every advanced analysis control.
- Consider splitting `advanced_panel.py`, `solver_adapter.py` and `socp.py`
  further as the next maintainability step.
- Formalize multi-user identity/roles if the UI will be exposed beyond a
  trusted single-user/team network.
- Complete PowerFactory feature-parity assessment against an explicit
  customer requirements matrix.
- Windows-service packaging for 24/7 operation independent of a user session.
