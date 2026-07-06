@echo off
REM ============================================================
REM  Build Superior LMS Suite into a shareable desktop app.
REM  Output: dist\SuperiorLMSSuite\  (zip this folder to share)
REM ============================================================
setlocal
cd /d "%~dp0"

echo Installing build tool (PyInstaller)...
python -m pip install --upgrade pyinstaller

echo.
echo Building the app (this can take a few minutes)...
python -m PyInstaller --noconfirm --clean ^
  --name "SuperiorLMSSuite" ^
  --windowed ^
  --add-data "web;web" ^
  --collect-all selenium ^
  --collect-all webdriver_manager ^
  --collect-all trio ^
  app.py

if errorlevel 1 (
    echo.
    echo Build failed. See the messages above.
    pause
    exit /b 1
)

echo.
echo ============================================================
echo  Done!  Your app is in:  dist\SuperiorLMSSuite\
echo  Run it with:            dist\SuperiorLMSSuite\SuperiorLMSSuite.exe
echo  To share: right-click the SuperiorLMSSuite folder -^> Send to -^> Compressed (zipped) folder
echo ============================================================
pause
endlocal
