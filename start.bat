@echo off
setlocal
cd /d "%~dp0"
title Infinity PC PriceSync

rem ---- 1. find a Python that really works (a stale py launcher or PATH entry is skipped) ----
set "PY="
for %%C in ("py -3.12" "py -3.13" "py -3.11" "py -3" "python" "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" "%LOCALAPPDATA%\Programs\Python\Python311\python.exe") do (
  if not defined PY (
    %%~C -c "import venv,sys;sys.exit(0 if sys.version_info>=(3,10) else 1)" >nul 2>nul && set "PY=%%~C"
  )
)
if not defined PY (
  echo No working Python 3.10+ was found.
  echo Install Python from python.org ^(tick "Add python.exe to PATH"^), then run this again.
  pause
  exit /b 1
)
echo Using Python: %PY%

rem ---- 2. private virtual environment, so other apps (streamlit etc.) are never touched ----
if not exist ".venv\Scripts\python.exe" (
  echo Creating private environment ^(first run only^)...
  if exist ".venv" rmdir /s /q ".venv"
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
