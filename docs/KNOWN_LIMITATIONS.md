# Known Limitations

The following limits are known at release 5.15.0. They should be included in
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
- The Streamlit UI is local-only by default. An optional single shared access
  token (`PFBENCH_UI_ACCESS_TOKEN`) is available, but it is not a multi-user
  identity/role system or a substitute for a TLS reverse proxy and proper
  authentication.

## Data and exchange formats

- Projects are stored as two JSON files with SHA-256 validation and a one-level
  backup; there is no multi-version project history, merge tool or database
  transaction across multiple projects.
- The backup recovery path preserves corrupt files locally; operators should
  still keep independent backups of `workspace/`.
- CGMES/CIM import depends on pandapower's CIM support and the supplied CIM XML
  files; coverage of every CIM profile/version is not guaranteed.

## Solver and optimization

- Optimization results depend on the selected solver, tolerances, scenario
  set, PWL approximation and model assumptions. Certificates and KKT checks
  are verification aids, not a guarantee for every nonconvex case.
- Performance and final accuracy for very large networks or 8760-hour studies
  have no formal capacity/SLA guarantee in this release.

## Logging and operations

- The remote log endpoint is a lightweight file-backed JSONL collector, not a
  full SIEM/ELK/Loki deployment. It has no built-in alerting, retention policy
  beyond local file rotation or distributed queue.
- The receiver and UI are supervised by a user-session watchdog, not a
  Windows service. Before login, or if the watchdog itself exits, automatic
  supervision is unavailable; use a service manager for 24/7 operation.
- The Streamlit platform is not registered as a Windows service.
- Self-signed internal TLS certificates require installing the PFBench CA on
  any remote client; certificate lifecycle management is manual.

## Security governance

- Branch protection/required status checks are unavailable on the current
  private GitHub Free plan; see `docs/DELIVERY_CHECKLIST.md`.
- This release adds CI dependency/static-analysis scanning but does not
  provide a dedicated penetration test or formal security certification.
- Pillow 13.0.0 has a known advisory CVE-2026-137940 with no fixed release at
  the time of the 5.15.0 scan; the CI audit records it as a documented
  exception. This should be revisited when an updated Pillow is available.

## Documentation

- The README describes user workflows and a concept mapping to PowerFactory;
  a full per-function API reference and formal requirements traceability
  matrix are not included.
- The project license is MIT; third-party license obligations remain with the
  respective packages.
- Overall branch coverage is now ~79% with a 75% CI gate; large UI branches
  (`ui/advanced_panel.py`) and some solver branches remain less covered.
