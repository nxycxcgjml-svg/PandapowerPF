# Changelog

All notable changes to PFBench are documented here. The project follows
[Semantic Versioning](https://semver.org/) and dates use ISO 8601.

## [5.15.0] - 2026-12-26

### Added

- Formal MIT `LICENSE` and `THIRD_PARTY_NOTICES.md` documentation.
- Contribution, security, architecture, operations, known-limitations and
  delivery-checklist documents.
- `pyproject.toml` packaging metadata and console entry point.
- Configurable runtime paths via `PFBENCH_OUTPUT_DIR` and
  `PFBENCH_WORKSPACE_DIR`.
- TLS support for the centralized log receiver and CA verification on the
  client (`PFBENCH_REMOTE_LOG_CA`).
- Project schema version, network checksum, generation marker and
  `net.json.bak` / `project.json.bak` backup files.
- Project save transaction marker, rollback on replace failure and automatic
  recovery from backup or an interrupted save.
- CI dependency and static-analysis security jobs; Dependabot configuration.
- Release tags and GitHub Release artifacts.

### Changed

- Project saves now use temp files, fsync and atomic replacement instead of
  overwriting live files directly.
- Project loading falls back to the last good backup when the current files
  are corrupt, preserving the corrupt copies with a timestamp suffix.
- Test and CI entry points derive the repository root relative to the script
  and no longer hardcode `D:\PandapowerPF`.
- Log receiver token and TLS private keys have restricted filesystem ACLs;
  the token is rotated and the endpoint uses HTTPS.

### Security

- Remote log collection moved from plaintext HTTP to HTTPS with CA validation.
- Remote log bearer token rotated; token and private keys restricted to the
  current user and SYSTEM/Administrators.
- GitHub Actions pinned to immutable commit SHAs (checkout v6, setup-python v7)
  and granted read-only repository permissions by default.
- Dependency vulnerability scanning and Bandit static analysis added to CI.

### Fixed

- CSV/CGMES/JSON import error events were previously attributed to the wrong
  format; each format now logs its own event kind.
- Formatted JSON submitted to the log receiver is normalized to compact JSONL
  so one event is always one line.

## [5.14.0] - 2026-12-26

- Added centralized log receiver, Windows auto-start script and end-to-end
  receiver test.
- Documented remote log environment variables.

## [5.13.0] - 2026-12-26

- Added UI test dependencies (`matplotlib`, `networkx`, `openpyxl`) to the CI
  manifests after validating all groups in Ubuntu 24.04 WSL.

## [5.12.0] - 2026-12-25

- Added asynchronous HTTP remote log handler with request IDs and retention
  of local log/search features.

## [5.11.0] - 2026-12-25

- Extracted peak/certificate modules and personal maintenance scheduling.
- Added UI log and import/export panels.

## [5.10.0] - 2026-12-25

- Added request-ID logging, cut-pool/maintenance/UI module splits and local CI
  matrix verifier.

## [5.9.0] - 2026-12-25

- Added export error handling, advanced maintenance validation and structured
  JSONL logging.

Earlier development history is available in the Git history.
