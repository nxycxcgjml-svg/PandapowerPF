# Known Limitations

The following limits are known at release 5.19.0. They should be included in
delivery acceptance decisions and not silently assumed as delivered features.

## Scope relative to DIgSILENT PowerFactory

PFBench is an independent workbench using `pandapower`, not a drop-in
PowerFactory replacement. It implements common study workflows and a subset of
advanced analyses; it does not claim numerical or feature equivalence for
every PowerFactory model, controller, protection device or study object.

## Platform

- The supported delivery target is Windows x64 with the bundled Python 3.12.
- Linux is validated for the automated test suite in CI/WSL; the documented
  start/setup scripts are Windows PowerShell-oriented.
- The Streamlit UI is local-only by default. Optional multi-user login and
  roles are available (`PFBENCH_AUTH_REQUIRED=1`), and a single shared token is
  still supported; this is not a substitute for transport security, network
  ACLs or a TLS reverse proxy when exposed remotely.

## Data and exchange formats

- Projects are stored as two JSON files with SHA-256 validation and a one-level
  backup; there is no multi-version project history, merge tool or database
  transaction across multiple projects.
- The backup recovery path preserves corrupt files locally; operators should
  still keep independent backups of `workspace/`.
- CGMES/CIM import depends on pandapower's CIM support and the supplied CIM XML
  files; coverage of every CIM profile/version is not guaranteed.
- Calculation results are intentionally not persisted with a project; reopening
  a project requires re-running the desired study. The UI shows the current
  session's results only and warns/clears stale results when context changes.
- Project names are normalized/sanitized and existing directories are never
  overwritten; imports choose a unique name instead of replacing a project.

## Renewable and charging models

- Charging stations use a static aggregate load model (`single charger kW ×
  count × simultaneity factor`), not a stochastic EV arrival/session model.
  Voltage/thermal hosting capacity is a static load-flow binary search, not a
  dynamic stability or protection study.
- Storage is modeled as a pandapower storage element with power/energy/SOC
  fields; hosting capacity evaluates voltage/thermal/reverse-power constraints
  for incremental PV/wind/charging capacity, while storage dispatch remains in
  the existing optimization/A-VC/advanced modules.
- Result artifacts and assessment results are session-scoped and are intentionally
  not persisted into project files.

## Solver and optimization

- Optimization results depend on the selected solver, tolerances, scenario
  set, PWL approximation and model assumptions. Certificates and KKT checks
  are verification aids, not a guarantee for every nonconvex case.
- Performance and final accuracy for very large networks or 8760-hour studies
  have no formal capacity/SLA guarantee in this release.

## Logging and operations

- The remote log endpoint is a lightweight file-backed JSONL collector, not a
  full SIEM/ELK/Loki deployment. Local rotation, retention pruning, health
  metrics and optional webhook alerts are built in, but there is no distributed
  queue or third-party SIEM integration.
- The project provides `tools/install_service_task.ps1` for a SYSTEM startup
  scheduled task with restart settings; this deployment has the task installed
  and verified, with the UI and receiver running in session 0 independent of
  the user session. Reinstallation on another machine requires an
  administrator. The platform is still a scheduled task, not a registered
  Windows service.
- Self-signed internal TLS certificates require installing the PFBench CA on
  any remote client; certificate lifecycle management is manual.

## Security governance

- The repository is public and `main` has enforced branch protection and
  required CI/coverage/quality/security checks; all changes go through PRs.
- CI runs dependency/static-analysis/secret scanning, but no dedicated
  penetration test or formal security certification is included.
- Pillow 13.0.0 CVE-2026-137940 is mitigated by the ImageMath runtime guard
  because no fixed release exists yet. The dependency remains pinned and the
  CI audit exception stays until upstream releases a fix; remove both when
  upgrading.

## Documentation

- The README and [USER_GUIDE.md](USER_GUIDE.md) describe user workflows and a
  concept mapping to PowerFactory; a full per-function API reference and formal
  requirements traceability matrix are not included.
- The project license is MIT; third-party license obligations remain with the
  respective packages.
- Overall branch coverage is now ~78% with a 75% CI gate; large UI branches
  in `ui/advanced_panel.py` / `ui/maintenance_panel.py`, stateful
  `solver_adapter.py` policy management and some solver branches remain less
  covered. Module splitting is an ongoing maintainability task, not a
  functional or security limitation.
