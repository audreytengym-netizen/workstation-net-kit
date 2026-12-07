<#
.SYNOPSIS
  Build native Windows system-tray & floating desktop pet widget (WardWidget.exe)
  using built-in .NET Framework 4.x csc.exe (zero SDK install, zero external packages).

.EXAMPLE
  .\widgets\windows\build-windows-widget.ps1 -RegisterStartup -Launch
#>
[CmdletBinding()]
param(
  [string]$OutDir = (Join-Path $env:LOCALAPPDATA "workstation-net-kit"),
  [switch]$RegisterStartup,
  [switch]$Launch
)

$ErrorActionPreference = "Stop"
$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = (Resolve-Path (Join-Path $ScriptDir "..\..")).Path
$Source = Join-Path $ScriptDir "WardWidget.cs"

$FwDir = "C:\Windows\Microsoft.NET\Framework64\v4.0.30319"
$Csc = Join-Path $FwDir "csc.exe"
$WpfDir = Join-Path $FwDir "WPF"
if (!(Test-Path $Csc) -or !(Test-Path (Join-Path $WpfDir "PresentationFramework.dll"))) {
  throw ".NET Framework 4.x csc.exe / WPF assemblies not found under $FwDir"
}

$PyExe = $null
foreach ($cand in @("python.exe", "python3.exe")) {
  $found = Get-Command $cand -All -ErrorAction SilentlyContinue | Where-Object { $_.Source -notmatch "WindowsApps" } | Select-Object -First 1
  if ($found) { $PyExe = $found.Source; break }
}
if (!$PyExe) {
  throw "Real Python 3 interpreter not found (WindowsApps stub skipped)."
}

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutExe = Join-Path $OutDir "WardWidget.exe"

# Stop running WardWidget cleanly before overwriting exe
Get-Process -Name "WardWidget" -ErrorAction SilentlyContinue | Stop-Process -Force -ErrorAction SilentlyContinue
Start-Sleep -Milliseconds 300

Write-Host "[1/3] Compiling WardWidget.cs (WPF + System Tray, single-instance Mutex)..."
& $Csc /nologo /optimize+ /target:winexe /utf8output `
  /out:"$OutExe" `
  /reference:"$WpfDir\PresentationFramework.dll" `
  /reference:"$WpfDir\PresentationCore.dll" `
  /reference:"$WpfDir\WindowsBase.dll" `
  /reference:"$FwDir\System.Xaml.dll" `
  /reference:"$FwDir\System.Windows.Forms.dll" `
  /reference:"$FwDir\System.Drawing.dll" `
  /reference:"$FwDir\System.Web.Extensions.dll" `
  "$Source"
if ($LASTEXITCODE -ne 0) {
  throw "csc.exe compilation failed with exit code $LASTEXITCODE"
}

Write-Host "[2/3] Writing local ward-widget.config.json (UTF-8 without BOM)..."
$CfgJson = ConvertTo-Json @{ repo_dir = $RepoRoot; python_exe = $PyExe } -Depth 2
$Utf8NoBom = New-Object System.Text.UTF8Encoding($false)
[System.IO.File]::WriteAllText((Join-Path $OutDir "ward-widget.config.json"), $CfgJson + "`n", $Utf8NoBom)

if ($RegisterStartup) {
  Write-Host "[3/3] Registering per-user login auto-start (HKCU Run, no UAC needed)..."
  $RunKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
  Set-ItemProperty -Path $RunKey -Name "WorkstationNetKitWardWidget" -Value ('"' + $OutExe + '"')
} else {
  Write-Host "[3/3] Skipping auto-start registration (pass -RegisterStartup to enable at login)."
}

Write-Host ""
Write-Host "Built: $OutExe"
Write-Host "Single-instance protected via Mutex; running twice will never spawn duplicates."

if ($Launch) {
  Start-Process -FilePath $OutExe
  Write-Host "[OK] Launched WardWidget.exe"
}
