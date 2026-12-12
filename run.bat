@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  echo Creating virtual environment...
  py -3.12 -m venv .venv 2>nul || python -m venv .venv
  if errorlevel 1 ( echo Python 3.12 was not found. Install it from python.org and try again. & exit /b 1 )
)
if not exist .venv\.installed (
  echo Installing requirements...
  .venv\Scripts\python.exe -m pip install --quiet --upgrade pip
  .venv\Scripts\python.exe -m pip install --quiet -r requirements.txt
  if errorlevel 1 ( echo Install failed. & exit /b 1 )
  echo done> .venv\.installed
)
.venv\Scripts\python.exe -m crosspost %*
