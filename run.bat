@echo off
REM ============================================================
REM  Superior LMS Suite - desktop launcher
REM ============================================================
setlocal
cd /d "%~dp0"

echo Starting Superior LMS Suite...

REM Prefer a local virtual environment if one exists
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" app.py
) else (
    python app.py
)

if errorlevel 1 (
    echo.
    echo The app exited with an error. If dependencies are missing, run:
    echo     pip install -r requirements.txt
    echo.
    pause
)
endlocal
