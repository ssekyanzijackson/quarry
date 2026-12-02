@echo off
rem Build a single-file Quarry.exe into dist\.
rem
rem Needs Python 3.9+ on PATH. The build environment needs MetaTrader5 installed, because
rem PyInstaller bundles the compiled extension: it is the only reason the target machine does
rem not need Python or pip.

setlocal
cd /d "%~dp0"

rem Windows will not let PyInstaller overwrite a running executable, and the error it gives
rem ("Access is denied" deep inside PyInstaller) says nothing useful about why.
tasklist /fi "imagename eq Quarry.exe" 2>nul | find /i "Quarry.exe" >nul
if not errorlevel 1 (
  echo.
  echo Quarry.exe is running. Close the window, then run this again.
  echo.
  pause
  exit /b 1
)

where python >nul 2>nul || (
  echo Python was not found on PATH. Install Python 3.9+ and try again.
  pause
  exit /b 1
)

if not exist ".venv-build" (
  echo Creating a build environment...
  python -m venv .venv-build || goto :fail
)
call .venv-build\Scripts\activate.bat || goto :fail

echo Installing dependencies...
python -m pip install --upgrade pip >nul
pip install -e . "pyinstaller>=6" || goto :fail

echo Building...
pyinstaller --noconfirm --clean --log-level WARN packaging\quarry.spec || goto :fail

if not exist "dist\Quarry.exe" (
  echo Build finished but no exe was produced.
  goto :fail
)

echo.
echo Built dist\Quarry.exe
for %%F in ("dist\Quarry.exe") do echo Size: %%~zF bytes
echo.
echo Put your .env beside the exe, or fill the form in the window and press Save .env.
pause
exit /b 0

:fail
echo.
echo BUILD FAILED
pause
exit /b 1
