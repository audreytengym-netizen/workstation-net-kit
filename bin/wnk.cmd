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
"%PY%" -B "%BIN_DIR%wnk-cli.py" %*
exit /b %ERRORLEVEL%
