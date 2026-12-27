# Security Policy

## Supported versions

Security fixes are prepared for the current release line. The current release
is recorded in `pfbench/__init__.py` and the latest Git tag.

## Reporting a vulnerability

Please report security issues privately through GitHub Security Advisories
for this repository, or contact the repository owner directly if advisories
are unavailable. Do not open a public issue containing exploit details,
tokens, private keys or customer data.

Include:

- affected version and operating system;
- minimal reproduction or affected endpoint;
- expected and actual behavior;
- any potential impact and whether credentials were exposed.

## Secret handling

PFBench stores local operational secrets outside version control:

- solver policy keys: `policy_key.json`, `policy_env.json` (ignored);
- remote log token: `output/remote_log_token.txt`;
- TLS private keys: `output/remote_logs/tls/*.key`;
- GitHub credentials: GitHub CLI keyring.

These files must not be committed, copied into release artifacts or sent in
support tickets. Restrict file permissions to the current user and system
accounts. The remote log token can be rotated by updating the token file and
the `PFBENCH_REMOTE_LOG_TOKEN` environment variable and restarting the receiver
and platform.

## Remote log endpoint

The supported configuration uses HTTPS with a private CA:

- `PFBENCH_REMOTE_LOG_URL=https://<host>:9500/ingest`
- `PFBENCH_REMOTE_LOG_CA=<path to ca.crt>`
- `PFBENCH_REMOTE_LOG_TOKEN=<bearer token>`

The receiver validates the bearer token and normalizes each event to compact
JSONL. It should be exposed only on trusted networks behind a firewall. If the
receiver is exposed beyond a trusted LAN, place it behind a TLS reverse proxy
with authentication, rate limiting and network ACLs.

## Platform exposure

The Streamlit UI binds to `127.0.0.1` by default. It supports optional
multi-user local authentication (`PFBENCH_AUTH_REQUIRED=1`), with PBKDF2-
HMAC-SHA256 password hashes in `output/users.json` and roles `admin`,
`operator`, `viewer`; `viewer` is read-only. A single shared token via
`PFBENCH_UI_ACCESS_TOKEN` remains available for simple controlled exposure.
Do not expose the UI directly to the public internet; use a TLS reverse proxy
and network ACLs for remote access. The user file contains no plaintext
passwords and should be backed up and ACL-restricted like other private files.
Login sessions are revalidated on each rerun; deleting a user or changing its
role/password invalidates existing sessions. Self-service password change is
available in the sidebar. Initial passwords are not written to a plaintext
credentials file in this deployment.

## Local file permissions and policy secrets

- `tools/harden_acls.ps1` removes inherited broad write access and grants only
  the repository owner, `SYSTEM` and Administrators. The SYSTEM watchdog
  executes code from this admin-owned tree; run the hardening script (the task
  installer invokes it) before relying on the service boundary.
- `output/users.json`, auth config, remote-log token and TLS private key are
  owner/SYSTEM/Administrators only; cache/log output is not writable by other
  local users.
- Solver policy signing no longer has published default HMAC/passphrase
  values. Key material is stored in an encrypted key store and a
  machine-scope DPAPI-protected env file when available; missing material
  fails closed instead of silently using a public default. Signed policy
  imports are verified for checksum/signature; unsigned legacy imports are
  accepted only with a warning for migration.
- User-store updates use a lock file plus atomic replace; corrupt user stores
  are preserved and never overwritten by a new account operation.

## Dependency and CI security

- GitHub Actions are pinned to commit SHAs and run with read-only default
  permissions.
- CI runs `pip-audit` for dependency advisories, Bandit for static analysis and
  a repository secret scan (`tools/secret_scan.py`).
- Security findings should be triaged before release; do not suppress a finding
  without a documented reason.
- Pillow 13.0.0, CVE-2026-137940: upstream fix PR #10641 is merged but no fixed
  release is published yet. PFBench disables the unused ImageMath eval paths
  at package import (`pfbench/runtime_guard.py`) and the Dependabot alert is
  marked not reachable. CI retains the documented `pip-audit` exception until a
  fixed Pillow release is available; remove the guard and exception together
  when upgrading.
