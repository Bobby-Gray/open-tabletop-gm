:; exec /bin/sh ./scripts/agy-hook "$@" # Accept a CRLF checkout under sh.
@echo off
setlocal
rem The first line is a CMD label and a POSIX shell entry point for the same release.
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYLAUNCHER_ALWAYS_INSTALL="
rem Preserve the event on stdin when testing available Windows launchers.
py -3 -c "import sys" <nul >nul 2>nul
if not errorlevel 1 goto use_py
python -c "import sys;sys.exit(sys.version_info[0] != 3)" <nul >nul 2>nul
if not errorlevel 1 goto use_python
python3 -c "import sys;sys.exit(sys.version_info[0] != 3)" <nul >nul 2>nul
if not errorlevel 1 goto use_python3
for /f "delims=" %%P in ('uv python find --no-project --managed-python --offline --no-python-downloads --no-cache ">=3.10,<4" 2^>nul') do (
    "%%P" -B "%~dp0gm.py" scripts/autosave_checkpoint.py %*
    exit /b
)
if "%~1"=="--session-start" (echo {}) else (echo {"decision":"stop"})
exit /b 0
:use_py
py -3 -B "%~dp0gm.py" scripts/autosave_checkpoint.py %*
exit /b %errorlevel%
:use_python
python -B "%~dp0gm.py" scripts/autosave_checkpoint.py %*
exit /b %errorlevel%
:use_python3
python3 -B "%~dp0gm.py" scripts/autosave_checkpoint.py %*
exit /b %errorlevel%
