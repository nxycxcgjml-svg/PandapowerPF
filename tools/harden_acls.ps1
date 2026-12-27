# Restrict PFBench files/configuration to the deployment owner, SYSTEM and
# Administrators. This prevents other local users from modifying code that the
# SYSTEM watchdog executes or reading/writing private key and credential files.
$ErrorActionPreference = 'Stop'
$base = Split-Path -Parent $PSScriptRoot
$log = Join-Path $base 'output\logs\harden_acls.log'
New-Item -ItemType Directory -Force -Path (Split-Path -Parent $log) | Out-Null

function Set-PfAcl([string]$path, [string]$owner) {
    if (-not (Test-Path -LiteralPath $path)) { return }
    $acl = Get-Acl -LiteralPath $path
    $acl.SetAccessRuleProtection($true, $false)
    foreach ($rule in @($acl.Access)) {
        [void]$acl.RemoveAccessRule($rule)
    }
    $isContainer = (Get-Item -LiteralPath $path).PSIsContainer
    $inheritFlags = 'None'
    $propagationFlags = 'None'
    if ($isContainer) {
        $inheritFlags = 'ContainerInherit,ObjectInherit'
    }
    foreach ($identity in @('NT AUTHORITY\SYSTEM', 'BUILTIN\Administrators', $owner)) {
        $account = New-Object System.Security.Principal.NTAccount($identity)
        $access = New-Object System.Security.AccessControl.FileSystemAccessRule(
            $account, 'FullControl', $inheritFlags, $propagationFlags, 'Allow')
        $acl.AddAccessRule($access)
    }
    Set-Acl -LiteralPath $path -AclObject $acl
}

function Test-PfAclHardened([string]$path, [string]$owner) {
    if (-not (Test-Path -LiteralPath $path)) { return $true }
    $allowed = @('NT AUTHORITY\SYSTEM', 'BUILTIN\Administrators', $owner)
    $unexpected = @((Get-Acl -LiteralPath $path).Access | Where-Object {
        $_.IdentityReference.Value -notin $allowed
    })
    return ($unexpected.Count -eq 0)
}

$result = @()
try {
    $owner = (Get-Acl -LiteralPath $base).Owner
    if (-not $owner) { throw 'cannot determine repository owner' }
    if (Test-PfAclHardened $base $owner) {
        $result += "repo ACL already restricted"
    } else {
        Set-PfAcl $base $owner
        $result += "harden repo owner=$owner"
    }
    foreach ($rel in @('output', 'workspace', 'policy_history')) {
        $target = Join-Path $base $rel
        if (Test-Path -LiteralPath $target) {
            if (Test-PfAclHardened $target $owner) {
                $result += "$rel ACL already restricted"
            } else {
                try {
                    Set-PfAcl $target $owner
                    $result += "harden $rel"
                } catch {
                    $result += ("WARN $rel : " + $_.Exception.Message)
                }
            }
        }
    }
    foreach ($rel in @('policy_key.json', 'policy_env.json', 'solver_policy.json',
                       'output\users.json', 'output\auth_config.json',
                       'output\remote_log_token.txt',
                       'output\remote_logs\tls\server.key')) {
        $target = Join-Path $base $rel
        if (Test-Path -LiteralPath $target) {
            if (Test-PfAclHardened $target $owner) {
                $result += "$rel ACL already restricted"
            } else {
                try {
                    Set-PfAcl $target $owner
                    $result += "harden $rel"
                } catch {
                    $result += ("WARN $rel : " + $_.Exception.Message)
                }
            }
        }
    }
    $result += 'OK'
    $exitCode = 0
} catch {
    $result += ('ERROR: ' + $_.Exception.Message)
    $exitCode = 1
}
$result | Set-Content -LiteralPath $log -Encoding UTF8
exit $exitCode
