# Changelog

All notable changes to PFBench are documented here. The project follows
[Semantic Versioning](https://semver.org/) and dates use ISO 8601.

## [5.19.0] - 2026-12-27

### Added

- Comfortable soft-daylight workbench theme replacing the dark default:
  low-saturation backgrounds, clear hierarchy, high-contrast text, white cards,
  calmer inputs/buttons and a light branded login page.
- Renewable and charging-station modeling:
  - PV/wind filtered sgen editor and quick-add form;
  - storage editor and quick-add form with power/energy/SOC fields;
  - new charging-station model (single-charger kW, charger count, simultaneity
    factor, power factor), persisted as a custom pandapower net table and
    represented by generated load elements.
- New `pfbench.renewable_integration` module: asset summary/table, single-bus
  binary-search hosting capacity, full-bus hosting scan, and PV/wind/charging/
  load scenario impact assessment with voltage, thermal, loss, reverse-power
  and violation metrics.
- New UI tab 「新能源接入」 with asset modeling, hosting-capacity and impact
  sub-tabs, result tables/charts, plus 5 backend tests and a UI availability test.
- Light-theme screenshots, renewable-panel documentation and a new sample
  project `示例工程 - 新能源接入` containing PV, wind, storage and charging assets.

### Changed

- Top-level navigation now includes 「新能源接入」 between advanced analysis and
  import/export; the modeling tab also lists charging stations.
- CSV import/export includes the charging-station table; project save/load
  preserves the custom charging table; load result views exclude charging
  loads from the regular load table.
- README, user guide, architecture, operations/limitations and delivery
  checklist updated for 5.19.0 (176 tests, 78% coverage).

### Notes

- Charging stations are a static aggregate load model, not a stochastic EV
  session simulator; hosting capacity uses static load-flow constraints.
- Storage dispatch remains in the existing optimization/AVC modules; modeling
  and asset summaries include storage.

## [5.18.0] - 2026-12-27

### Added

- Dark electric-grid frontend: custom theme, branded login, welcome/onboarding
  page, one-click IEEE 9 demo, project dashboard with workflow progress,
  system metrics, run console, engineering snapshot and feature map.
- Voltage/loading charts in the results tab and first-use [USER_GUIDE.md](docs/USER_GUIDE.md)
  with screenshots.
- Self-service password change, project delete confirmation, admin-only solver
  policy/key controls, and safe policy import/export (filename-only export,
  uploaded-file import).
- ACL hardening helper (`tools/harden_acls.ps1`), auth-store lock/corruption
  preservation, session revocation, and fail-closed auth-config validation.

### Fixed

- Project names can no longer escape the workspace (`..`), collide silently or
  overwrite imported projects; CSV imports restore cases/active case and use
  isolated temporary directories.
- Stale results and artifacts are cleared on project/case/context changes and
  logout; save/load failures no longer show success or rerun away errors;
  calculation settings are preserved and applied consistently; save failures
  roll back in-memory changes.
- Viewer role cannot write solver policy/keys, import/export arbitrary policy
  paths, edit the model grid, upload coordinates or persist project changes.
- Auth config parse failures fail closed; role/password changes revoke active
  sessions; auth file corruption is preserved and never overwritten.
- Solver policy public defaults removed; DPAPI moved to machine scope for the
  SYSTEM service; policy key-store encryption fails closed; signed policy
  imports are verified; hardcoded policy history/report paths removed.
- Watchdog now checks platform/receiver health, restarts after repeated health
  failures, logs start exit codes, and the installer stops old user listeners.
- Pillow ImageMath guard reports the actually patched entry points and covers
  `unsafe_eval`; sidebar identity HTML is escaped.

### Tests

- 169 tests (including theme escaping, one-click demo, viewer/admin policy
  visibility, delete confirmation, auth session versions/corruption, safe
  names, CSV metadata, signed policy import rejection and the Pillow guard).

## [5.17.1] - 2026-12-27

### Changed

- Extracted the advanced-panel maintenance controls (including individual,
  multi-skill, handover and slot scheduling) into
  `ui/maintenance_panel.py`; `ui/advanced_panel.py` is reduced from 961 to 736
  lines while the advanced-panel public behavior is unchanged.
- Windows 24/7 supervision deployed: the `PFBench Services` SYSTEM startup
  scheduled task is installed and verified; both the Streamlit platform and the
  HTTPS log receiver now run in session 0, independent of the user session.
- Delivery, admin-task and known-limitations docs record the installed task and
  the final tests/coverage evidence.

## [5.17.0] - 2026-12-27

### Added

- Local multi-user authentication and roles (`admin`, `operator`, `viewer`)
  with PBKDF2-HMAC-SHA256 password storage, `output/users.json`, UI login/logout,
  admin user creation and `tools/manage_users.py`.
- Viewer read-only enforcement for project create/save/delete/import and major
  write controls.
- Pillow ImageMath runtime guard for CVE-2026-137940 (`pfbench/runtime_guard.py`),
  installed at package import.
- Windows SYSTEM startup scheduled-task installer
  (`tools/install_service_task.ps1`) with restart settings.
- One additional role/login UI test and auth/guard unit tests (161 tests total).

### Changed

- Repository is public and `main` now has enforced branch protection with the
  eight matrix jobs plus coverage, quality and security required checks.
- Platform start scripts read `output/auth_config.json` to enable multi-user
  authentication.
- SECURITY, KNOWN_LIMITATIONS, OPERATIONS, architecture and checklist docs now
  record the new authentication, runtime guard and supervision options.

## [5.16.0] - 2026-12-27

### Added

- Expanded regression suite from 46 to 157 tests, covering maintenance happy
  paths, network/optimization flows, I/O/report/diagram/geo/CLI, UI parsers,
  SOCP scenario reduction and policy/key-store branches.
- CI coverage gate (75% minimum; measured ~79%) and separate coverage job.
- Ruff, mypy and pre-commit configuration plus a CI quality job.
- Repository secret scan (`tools/secret_scan.py`) in the security job.
- Health metrics/alerting (`tools/health_monitor.py`), service watchdog and
  platform background-start scripts, with Windows login autostart.
- Optional UI access-token gate (`PFBENCH_UI_ACCESS_TOKEN`).
- Log sensitive-field redaction and monthly/retention pruning
  (`PFBENCH_LOG_RETENTION_DAYS`).
- Extracted scenario generation/reduction helpers into
  `pfbench/optimize_scenarios.py` and DistFlow/SDP solvers into
  `pfbench/socp_distflow.py` / `pfbench/socp_sdp.py`.

### Fixed

- `plan_maintenance_ops_multi` successful path no longer references undefined
  handover/staff variables.
- `optimize_risk` and `optimize_two_stage` no longer raise `NameError` when
  valid scenarios are supplied.
- `optimize_mpc` now reports the requested scenario count instead of the
  worst-case evaluation count.
- Advanced-analysis maintenance controls again import all parser helpers.
- Rejected policy loads now truly reset global/project/case policy to fresh
  defaults; migration diagnostics report final and original schema correctly.
- Policy/key file defaults no longer hardcode `D:\PandapowerPF`.
- `_decrypt_store` accepts the legacy fallback passphrase correctly.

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
