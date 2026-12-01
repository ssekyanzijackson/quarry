@echo off
rem Build a single-file Quarry.exe into dist\.
rem
rem Needs Python 3.9+ on PATH. The build environment needs MetaTrader5 installed, because
rem PyInstaller bundles the compiled extension: it is the only reason the target machine does
rem not need Python or pip.

setlocal
cd /d "%~dp0"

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
