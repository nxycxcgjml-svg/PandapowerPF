# Engineering Delivery Checklist

This checklist records the P0 delivery-hardening items and their evidence.
Update it with each release.

## Release identity

- Version: 5.15.0
- Commit: filled by the release workflow / tag
- Platform target: Windows x64, Python 3.12
- CI: GitHub Actions, Ubuntu + Windows, Python 3.12

## P0 checklist

| Item | Status | Evidence / notes |
|---|---|---|
| Formal LICENSE and third-party notices | Done | `LICENSE` (MIT), `THIRD_PARTY_NOTICES.md` |
| Delivery/architecture/operations/limitations docs | Done | `docs/ARCHITECTURE.md`, `docs/OPERATIONS.md`, `docs/KNOWN_LIMITATIONS.md`, `CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md` |
| Remote log transport | Done | HTTPS receiver, CA validation, rotated token, restricted key/token ACLs |
| Release governance | In progress | Actions pinned to SHAs, least-privilege permissions, security job, tag/release artifacts |
| Standardized install/package | In progress | `pyproject.toml`, configurable paths, no production `D:\` hardcoding |
| Data reliability | Done | Atomic temp+fsync+replace, backup pair, pending marker, checksum, schema v2, rollback and recovery tests |
| Test/CI quality gate | In progress | Full matrix passes; coverage threshold and broader module tests still pending (P1) |
| Security scanning | In progress | `pip-audit` + Bandit job; Dependabot config |
| Branch protection | Blocked by GitHub plan | Private repo on GitHub Free returns 403 for branch protection API; make repo public or upgrade plan, or apply equivalent review controls |
| Platform service supervision | Documented limitation | Manual Windows start script; login auto-start for log receiver only |

## Verification commands

```powershell
.\.venv\Scripts\python.exe ci_tests.py
.\.venv\Scripts\python.exe ci_verify.py
```

Linux verification is also run in Ubuntu 24.04 WSL with the same commands and
in GitHub Actions on `ubuntu-latest`.

## Residual items after P0

- Increase branch coverage from the measured 37% baseline and set a CI gate.
- Add tests for network/report/diagram/geo/import-export/compare/templates and
  all advanced UI sub-pages.
- Add metrics/tracing/alerting and service supervisor for production.
- Formalize multi-user authentication before exposing the UI remotely.
- Complete PowerFactory feature-parity assessment against an explicit
  customer requirements matrix.
