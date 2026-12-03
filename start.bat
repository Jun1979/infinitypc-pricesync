@echo off
setlocal
cd /d "%~dp0"
title Infinity PC PriceSync

rem ---- 1. find Python (py launcher first, then python) ----
set "PY="
where py >nul 2>nul && set "PY=py -3"
if not defined PY (where python >nul 2>nul && set "PY=python")
if not defined PY (
  echo Python 3 is not installed. Install it from python.org ^(tick "Add python.exe to PATH"^), then run this again.
  pause
  exit /b 1
)

rem ---- 2. private virtual environment, so other apps (streamlit etc.) are never touched ----
if not exist ".venv\Scripts\python.exe" (
  echo Creating private environment ^(first run only^)...
  %PY% -m venv .venv
  if errorlevel 1 ( echo Could not create the environment. & pause & exit /b 1 )
)

rem ---- 3. install packages only when requirements.txt is new or changed ----
fc /b requirements.txt ".venv\requirements.installed" >nul 2>nul
if errorlevel 1 (
  echo Installing required packages...
  ".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -q -r requirements.txt
  if errorlevel 1 ( echo Package install failed. Check the internet connection and run again. & pause & exit /b 1 )
  copy /y requirements.txt ".venv\requirements.installed" >nul
)

rem ---- 4. run (opens the browser by itself) ----
echo Starting PriceSync at http://127.0.0.1:5057  ^(close this window to stop^)
".venv\Scripts\python.exe" run.py
if errorlevel 1 pause
endlocal
