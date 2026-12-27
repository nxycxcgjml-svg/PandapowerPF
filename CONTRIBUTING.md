# Contributing to PFBench

## Development environment

PFBench targets Windows x64 with Python 3.12. A clean environment can be
created with:

```powershell
.\setup.ps1
.\start.bat
```

CI runs on both `ubuntu-latest` and `windows-latest` with Python 3.12. Tests
must not depend on a developer-specific absolute path. Use the repository
root relative to the test file, or set `PF_BASE` explicitly.

## Tests and quality gates

Run all tests before opening a pull request:

```powershell
.\.venv\Scripts\python.exe ci_tests.py
.\.venv\Scripts\python.exe ci_verify.py
```

Targeted groups:

```powershell
.\.venv\Scripts\python.exe ci_tests.py --group core
.\.venv\Scripts\python.exe ci_tests.py --group ui
.\.venv\Scripts\python.exe ci_tests.py --group policy
.\.venv\Scripts\python.exe ci_tests.py --group engineering
```

Engineering tests cover path handling, error contracts, project persistence,
logging, policy files, the log receiver, secret scanning and health checks.
Add a regression test whenever a bug is fixed.

For local quality checks:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-ci.txt -c constraints-ci.txt
.\.venv\Scripts\python.exe -m coverage run ci_tests.py
.\.venv\Scripts\python.exe -m coverage report
pre-commit run --all-files
```

CI enforces a 75% branch coverage gate, Ruff bug-finding rules, mypy on core
interfaces and the security scans. The current suite is about 169 tests.

## Code conventions

- Keep public function signatures backward compatible unless a breaking change
  is documented in the changelog.
- Use `logging_utils.log_event` for important operational events and include
  an `event` field.
- Never commit credentials, policy keys, private certificates, tokens or local
  output. `output/`, `policy_history/`, `policy_key.json`, `policy_env.json`
  and `solver_policy.json` are intentionally ignored.
- Prefer repository-relative paths and the helpers in `pfbench/paths.py`.
- Keep numerical algorithms covered by deterministic baseline tests.
- For changes to project files or policy schemas, add migration and failure
  recovery tests.

## Pull requests

A pull request should state:

1. the problem and the user-visible effect;
2. the files and data formats changed;
3. the commands used to verify it;
4. security/privacy implications, if any.

CI must pass on both operating systems before merge. Branch protection and
required checks depend on the repository plan; see
[docs/DELIVERY_CHECKLIST.md](docs/DELIVERY_CHECKLIST.md).

## Security

Do not report sensitive details in a public issue. Follow [SECURITY.md](SECURITY.md).
