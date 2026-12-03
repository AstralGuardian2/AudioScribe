@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PROJECT_DIR=%~dp0"
set "VENV_DIR=%PROJECT_DIR%.venv"
set "PYTHON=%VENV_DIR%\Scripts\python.exe"

echo [AudioScribe] Project: %PROJECT_DIR%

if not exist "%PYTHON%" (
    echo [AudioScribe] Creating virtual environment ...
    where py >nul 2>nul
    if not errorlevel 1 (
        py -3 -m venv "%VENV_DIR%"
    ) else (
        python -m venv "%VENV_DIR%"
    )
    if errorlevel 1 goto :error_venv
    if not exist "%PYTHON%" goto :error_venv
)

echo [AudioScribe] Checking dependencies ...
"%PYTHON%" -m pip install --disable-pip-version-check -q -r "%PROJECT_DIR%requirements.txt"
if errorlevel 1 goto :error_deps

echo [AudioScribe] Starting ...
"%PYTHON%" "%PROJECT_DIR%run.py" %*
if errorlevel 1 goto :error_run

exit /b 0

:error_venv
echo.
echo [ERROR] Failed to create the virtual environment.
echo         Install Python 3.11+ and make sure it is on PATH, then try again.
goto :hold

:error_deps
echo.
echo [ERROR] Failed to install dependencies. Check the network or requirements.txt.
goto :hold

:error_run
echo.
echo [ERROR] AudioScribe exited with an error. See logs\app.log for details.
goto :hold

:hold
echo.
pause
endlocal
exit /b 1
