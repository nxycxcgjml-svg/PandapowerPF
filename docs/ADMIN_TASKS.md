# Administrator Tasks

## Windows 24/7 supervision

The watchdog is installed as a SYSTEM startup scheduled task in this
deployment. Re-registering it on this or another machine requires an
administrator. Steps:

1. Open **PowerShell as Administrator** (right-click -> Run as administrator;
   enter an administrator credential if UAC asks).
2. Go to the PFBench repository root and run:

   ```powershell
   cd <PFBench 仓库目录>
   powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\tools\install_service_task.ps1
   ```

3. Check `output\logs\install_task.log` for the final `OK` line.
4. Verify:

   ```powershell
   Get-ScheduledTask -TaskName "PFBench Services" | Format-List TaskName,State
   Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match "service_watchdog\.ps1" }
   ```

The task starts at boot as SYSTEM, restarts the watchdog, checks HTTP/service
health and restarts the UI or receiver after port loss or two failed health
checks. The installer stops old user-session listeners, removes the old
per-user shortcut and runs `tools/harden_acls.ps1` so only the owner, SYSTEM
and Administrators can modify the code or private key files.

## Multi-user administration

Use the local CLI from the project virtual environment:

```powershell
.\.venv\Scripts\python.exe .\tools\manage_users.py list
.\.venv\Scripts\python.exe .\tools\manage_users.py add newuser --role operator
.\.venv\Scripts\python.exe .\tools\manage_users.py passwd newuser
.\.venv\Scripts\python.exe .\tools\manage_users.py role newuser viewer
.\.venv\Scripts\python.exe .\tools\manage_users.py delete newuser
```

The UI requires authentication when `output/auth_config.json` has
`"enabled": true` and the platform was started by `start.ps1` or
`start_platform.ps1`. Never commit `output/users.json` or credential files.
