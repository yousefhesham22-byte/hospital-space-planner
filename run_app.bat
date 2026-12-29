@echo off
title Hospital Space Planner
cd /d "%~dp0"
if exist ".venv\.ready" goto run
echo First run: installing the required packages. This needs internet and can take a few minutes.
set "PY=python"
where py >nul 2>nul && set "PY=py -3"
%PY% -c "import sys; sys.exit(sys.version_info < (3,11))"
if errorlevel 1 (
  echo Python 3.11 or newer was not found. Install it from python.org, tick "Add to PATH", then try again.
  pause
  exit /b 1
)
%PY% -m venv .venv
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail
echo ok> ".venv\.ready"
:run
echo Starting... the app opens at http://localhost:8501
echo Keep this window open while you use the app.
".venv\Scripts\python.exe" -m streamlit run app.py --server.port 8501
pause
exit /b
:fail
echo Setup failed. Check the internet connection, or follow the Install section in README.md
pause
exit /b 1
