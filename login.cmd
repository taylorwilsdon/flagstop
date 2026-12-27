@echo off
setlocal
set "ROOT=%~dp0"
if "%ROOT:~-1%"=="\" set "ROOT=%ROOT:~0,-1%"
set "REGKEY=HKCU\Software\Microsoft\Windows\CurrentVersion\Run"

if /i "%~1"=="install" goto :install
if /i "%~1"=="remove" goto :remove
echo Usage: login.cmd install ^| remove >&2
exit /b 1

:install
set "PY="
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
  python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
  if not errorlevel 1 set "PY=python"
)
if not defined PY (
  echo Flagstop requires Python 3.9 or newer. >&2
  exit /b 1
)

for /f "usebackq delims=" %%P in (`%PY% -c "import os, sys; p = os.path.join(os.path.dirname(sys.executable), 'pythonw.exe'); print(p if os.path.isfile(p) else sys.executable)"`) do set "PYW=%%P"
if not defined PYW (
  echo Could not locate pythonw.exe. >&2
  exit /b 1
)

reg add "%REGKEY%" /v Flagstop /t REG_SZ /d "\"%PYW%\" \"%ROOT%\flagstop\"" /f >nul || exit /b 1

%PY% -c "import sys, urllib.request; sys.exit(0 if '<title>Flagstop</title>' in urllib.request.urlopen('http://127.0.0.1:8765/', timeout=1).read().decode('utf-8', 'ignore') else 1)" >nul 2>&1
if errorlevel 1 (
  start "" /D "%ROOT%" "%PYW%" -m flagstop
)

for /l %%I in (1,1,30) do (
  %PY% -c "import sys, urllib.request; sys.exit(0 if '<title>Flagstop</title>' in urllib.request.urlopen('http://127.0.0.1:8765/', timeout=1).read().decode('utf-8', 'ignore') else 1)" >nul 2>&1
  if not errorlevel 1 (
    start "" http://127.0.0.1:8765/
    exit /b 0
  )
  %PY% -c "import time; time.sleep(0.2)" >nul 2>&1
)
echo Flagstop did not start. Check port 8765 and Python 3.9+. >&2
exit /b 1

:remove
reg delete "%REGKEY%" /v Flagstop /f >nul 2>&1
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.Name -match '^pythonw?\.exe$' -and $_.CommandLine -match 'flagstop' } | ForEach-Object { Stop-Process -Id $_.ProcessId -ErrorAction SilentlyContinue }" >nul 2>&1
exit /b 0
