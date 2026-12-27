@echo off
setlocal
cd /d "%~dp0" || exit /b 1

set "PY="
py -3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
  python -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>&1
  if not errorlevel 1 set "PY=python"
)
if not defined PY (
  echo Flagstop requires Python 3.9 or newer. Install it from https://www.python.org/downloads/
  pause
  exit /b 1
)

if "%~1"=="" (
  %PY% -c "import sys, urllib.request; sys.exit(0 if '<title>Flagstop</title>' in urllib.request.urlopen('http://127.0.0.1:8765/', timeout=2).read().decode('utf-8', 'ignore') else 1)" >nul 2>&1
  if not errorlevel 1 (
    start "" http://127.0.0.1:8765/
    exit /b 0
  )
)

%PY% -m flagstop --open %*
if errorlevel 1 pause
