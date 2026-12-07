@echo off
setlocal
REM wnk.cmd — Native Windows CMD / PowerShell launcher for workstation-net-kit.
set "BIN_DIR=%~dp0"
set "PY="
for %%C in (python.exe python3.exe) do (
  if not defined PY (
    for /f "delims=" %%P in ('where %%C 2^>nul') do (
      echo "%%P" | findstr /I "WindowsApps" >nul || (
        if not defined PY set "PY=%%P"
      )
    )
  )
)
if not defined PY (
  echo [ERROR] Real Python 3 not found ^(WindowsApps stub skipped^). Install Python 3 from python.org. 1>&2
  exit /b 2
)

set "CMD=%~1"
if "%CMD%"=="" goto :usage
shift

if /I "%CMD%"=="render"            "%PY%" "%BIN_DIR%wnk-render.py" %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="import-mihomo"     "%PY%" "%BIN_DIR%wnk-import.py" %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="plan"              "%PY%" "%BIN_DIR%wnk-safe-apply.py" plan %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="apply"             "%PY%" "%BIN_DIR%wnk-safe-apply.py" apply %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="confirm"           "%PY%" "%BIN_DIR%wnk-safe-apply.py" confirm %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="rollback"          "%PY%" "%BIN_DIR%wnk-safe-apply.py" rollback %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="recover-if-expired" "%PY%" "%BIN_DIR%wnk-safe-apply.py" recover-if-expired %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="chrome-policy"     "%PY%" "%BIN_DIR%wnk-safe-apply.py" chrome-policy %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="verify"            "%PY%" "%BIN_DIR%wnk-verify.py" %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="fleet"             "%PY%" "%BIN_DIR%wnk-fleet-probe.py" %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="widget"            "%PY%" "%BIN_DIR%wnk-ui.py" %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="ui"                "%PY%" "%BIN_DIR%wnk-ui.py" %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="app-guard"         "%PY%" "%BIN_DIR%wnk-app-guard.py" %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="mesh"              "%PY%" "%BIN_DIR%wnk-mesh.py" %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="lint"              "%PY%" "%BIN_DIR%wnk-privacy-lint.py" %* & exit /b %ERRORLEVEL%
if /I "%CMD%"=="lock-config"       attrib +R "%~1" & exit /b %ERRORLEVEL%
if /I "%CMD%"=="unlock-config"     attrib -R "%~1" & exit /b %ERRORLEVEL%

:usage
echo Usage: wnk.cmd ^<render^|import-mihomo^|plan^|apply^|confirm^|rollback^|recover-if-expired^|chrome-policy^|verify^|fleet^|widget^|ui^|app-guard^|mesh^|lint^|lock-config^|unlock-config^> [args...]
echo Note: On Windows, initialize machine.json via .\bootstrap\setup-windows.ps1
exit /b 0
