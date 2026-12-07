<#
.SYNOPSIS
  Independent Windows 10/11 workstation setup for workstation-net-kit.

.DESCRIPTION
  Safe by default:
    - Detects and rejects the WindowsApps fake python3.exe Store stub.
    - Initializes %USERPROFILE%\.config\workstation-net-kit\machine.json as UTF-8 WITHOUT BOM.
    - Renders mihomo-config.yaml, safe-failclosed.pbprofile, and proxy-env.ps1.
    - Checks ProxyBridge (distinguishing ProxyBridgeSvc standby vs ProxyBridge_CLI active).
    - Optionally registers the SYSTEM ONSTART Scheduled Task `ProxyBridge-FailClosed`
      ONLY when -RegisterProxyBridgeTask is explicitly passed (requires Administrator).

.EXAMPLE
  .\bootstrap\setup-windows.ps1 -Name win-desktop -RemoteDesktop sunlogin
  .\bootstrap\setup-windows.ps1 -Name win-desktop -RegisterProxyBridgeTask
#>
[CmdletBinding()]
param(
    [string]$Name = ($env:COMPUTERNAME.ToLower()),
    [ValidateSet("sunlogin", "todesk", "rustdesk", "none")]
    [string]$RemoteDesktop = "sunlogin",
    [int]$Port = 7897,
    [switch]$RegisterProxyBridgeTask
)

$ErrorActionPreference = "Stop"
$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path

Write-Host "== workstation-net-kit :: Windows standalone setup =="

# 1. Locate a real Python interpreter (reject WindowsApps Store stub!)
function Find-RealPython {
    foreach ($cmd in @("python", "python3", "py")) {
        $found = Get-Command $cmd -ErrorAction SilentlyContinue
        if ($found -and $found.Source -notmatch "WindowsApps") {
            return $found.Source
        }
    }
    throw "No real Python 3 found (WindowsApps stub rejected). Install Python 3 from python.org."
}

$PyExe = Find-RealPython
Write-Host "[OK] Python: $PyExe"

# 2. Configure privacy pre-commit hook if inside git repo
if (Test-Path (Join-Path $RepoRoot ".git")) {
    git -C $RepoRoot config core.hooksPath githooks
    if ($LASTEXITCODE -ne 0) {
        throw "git config core.hooksPath failed (exit $LASTEXITCODE)"
    }
    Write-Host "[OK] Installed git privacy pre-commit hook (githooks/pre-commit)"
}

# 3. Initialize machine.json (UTF-8 without BOM for PowerShell 5.1 + Python compatibility)
$CfgDir = Join-Path $env:USERPROFILE ".config\workstation-net-kit"
$CfgFile = Join-Path $CfgDir "machine.json"
$OutDir = Join-Path $CfgDir "rendered"
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

if (-not (Test-Path $CfgFile)) {
    $tmpl = Get-Content (Join-Path $RepoRoot "templates\machine.example.json") -Raw -Encoding UTF8 | ConvertFrom-Json
    $tmpl.machine.name = $Name
    $tmpl.machine.os = "windows"
    $tmpl.proxy.mixed_port = $Port
    $tmpl.proxy.socks_port = if ($Port -ne 1080) { 1080 } else { 1081 }
    $tmpl.proxy.config_path = "C:\ProgramData\mihomo-split\config.yaml"
    $tmpl.proxy.per_app_router = "proxybridge"
    $bytes = New-Object byte[] 16
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $tmpl.proxy.controller_secret = ([System.BitConverter]::ToString($bytes) -replace "-", "").ToLower()

    $presets = @{
        "sunlogin" = @{ domains = @(".oray.com", ".oray.net", ".awesun.com", ".sunlogin.net"); processes = @("sunlogin", "awesun", "oray") }
        "todesk"   = @{ domains = @(".todesk.com", ".todesk.net"); processes = @("todesk", "todeskd") }
        "rustdesk" = @{ domains = @(".rustdesk.com"); processes = @("rustdesk") }
        "none"     = @{ domains = @(); processes = @() }
    }
    $tmpl.remote_desktop_bypass.enabled = ($RemoteDesktop -ne "none")
    $tmpl.remote_desktop_bypass.preset = $RemoteDesktop
    $tmpl.remote_desktop_bypass.domains = $presets[$RemoteDesktop].domains
    $tmpl.remote_desktop_bypass.processes = $presets[$RemoteDesktop].processes

    $jsonText = ($tmpl | ConvertTo-Json -Depth 10) + "`n"
    $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
    [System.IO.File]::WriteAllText($CfgFile, $jsonText, $utf8NoBom)
    Write-Host "[OK] Initialized $CfgFile"
} else {
    Write-Host "[SKIP] Config already exists: $CfgFile"
}

& $PyExe (Join-Path $RepoRoot "bin\wnk-render.py") --config $CfgFile --target all --os windows --out $OutDir
if ($LASTEXITCODE -ne 0) {
    throw "wnk-render.py failed (exit $LASTEXITCODE)"
}

# 4. ProxyBridge status & headless task registration
$PbCli = "C:\Program Files\ProxyBridge\ProxyBridge_CLI.exe"
$PbProfileDest = "C:\ProgramData\ProxyBridge\safe-failclosed.pbprofile"
Write-Host ""
Write-Host "== Prerequisite checks =="
if (Test-Path $PbCli) {
    Write-Host "  [OK] ProxyBridge_CLI found: $PbCli"
    Write-Host "  [NOTE] ProxyBridgeSvc.exe stays idle without GUI! Headless fail-closed mode requires ProxyBridge_CLI.exe via SYSTEM Scheduled Task."
} else {
    Write-Host "  [TODO] Install ProxyBridge (https://github.com/InterceptSuite/ProxyBridge/releases)"
    Write-Host "         Tip: If curl.exe hits CRYPT_E_REVOCATION_OFFLINE through local proxy, add --ssl-no-revoke."
}

if ($RegisterProxyBridgeTask) {
    if (-not (Test-Path $PbCli)) {
        throw "Cannot register task: $PbCli not found."
    }
    $principal = New-Object Security.Principal.WindowsPrincipal([Security.Principal.WindowsIdentity]::GetCurrent())
    if (-not $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
        throw "-RegisterProxyBridgeTask requires an elevated Administrator PowerShell session."
    }
    New-Item -ItemType Directory -Force -Path (Split-Path $PbProfileDest) | Out-Null
    Copy-Item -Force (Join-Path $OutDir "safe-failclosed.pbprofile") $PbProfileDest
    $action = New-ScheduledTaskAction -Execute $PbCli -Argument "--profile `"$PbProfileDest`""
    $trigger = New-ScheduledTaskTrigger -AtStartup
    $taskPrincipal = New-ScheduledTaskPrincipal -UserId "SYSTEM" -LogonType ServiceAccount -RunLevel Highest
    Register-ScheduledTask -TaskName "ProxyBridge-FailClosed" -Action $action -Trigger $trigger -Principal $taskPrincipal -Force | Out-Null
    Write-Host "[OK] Registered ONSTART SYSTEM task 'ProxyBridge-FailClosed' using $PbProfileDest"
}

Write-Host ""
Write-Host "== Next steps =="
Write-Host "  Tip: You can run commands via .\bin\wnk.cmd <subcommand> ... in CMD or PowerShell."
Write-Host "  1. Put your real VPS nodes in $CfgDir\vps-nodes.yaml and re-render:"
Write-Host "       .\bin\wnk.cmd render --config `"$CfgFile`" --nodes-file `"$CfgDir\vps-nodes.yaml`" --target mihomo --out `"$OutDir`""
Write-Host "  2. Validate with mihomo -t, deploy to C:\ProgramData\mihomo-split\config.yaml, and set read-only lock:"
Write-Host "       attrib +R C:\ProgramData\mihomo-split\config.yaml"
Write-Host "  3. Apply system proxy & browser hygiene safely with 60s rollback fuse:"
Write-Host "       .\bin\wnk.cmd plan --config `"$CfgFile`""
Write-Host "       .\bin\wnk.cmd apply --config `"$CfgFile`" --fuse 60"
Write-Host "       # Open a NEW PowerShell window and run the printed confirm command!"
Write-Host "  4. For headless ProxyBridge fail-closed boot task (Administrator PowerShell):"
Write-Host "       .\bootstrap\setup-windows.ps1 -RegisterProxyBridgeTask"
Write-Host "  5. Verify with deterministic gate:"
Write-Host "       .\bin\wnk.cmd verify --config `"$CfgFile`" --gate --pretty"
Write-Host "  6. (Optional Layer 2 SSH) If user is in Administrators, OpenSSH reads C:\ProgramData\ssh\administrators_authorized_keys"
Write-Host "     and requires ACL restricted strictly to BUILTIN\Administrators (*S-1-5-32-544) & SYSTEM (*S-1-5-18)."
