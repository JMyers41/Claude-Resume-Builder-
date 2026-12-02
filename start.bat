@echo off
title Resume Builder
cd /d "%~dp0"

set "PY=python"
where py >nul 2>nul && set "PY=py -3"

if not exist ".venv\Scripts\python.exe" (
  echo First run: setting up a private Python environment...
  %PY% -m venv .venv
  if errorlevel 1 goto nopython
)

rem Install/update packages only when requirements.txt changed
fc /b requirements.txt ".venv\req.installed" >nul 2>nul
if errorlevel 1 (
  echo Installing packages...
  ".venv\Scripts\python.exe" -m pip install --quiet --disable-pip-version-check -r requirements.txt
  if errorlevel 1 goto pipfail
  copy /y requirements.txt ".venv\req.installed" >nul
)

".venv\Scripts\python.exe" app.py
if errorlevel 1 pause
goto :eof

:nopython
echo.
echo Python 3.10 or newer is required. Install it from https://www.python.org/downloads/
echo (tick "Add python.exe to PATH" during setup), then run start.bat again.
pause
goto :eof

:pipfail
echo.
echo Package install failed. Check your internet connection and run start.bat again.
pause
