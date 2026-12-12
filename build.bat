@echo off
setlocal
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe (
  py -3.12 -m venv .venv 2>nul || python -m venv .venv
)
.venv\Scripts\python.exe -m pip install --quiet -r requirements.txt pyinstaller
if errorlevel 1 exit /b 1
.venv\Scripts\python.exe -m PyInstaller --noconfirm --clean --onedir --noconsole --name CrossPost ^
  --icon assets\crosspost.ico ^
  --add-data "crosspost\static;crosspost\static" ^
  --collect-submodules keyring.backends ^
  --hidden-import uvicorn.logging --hidden-import uvicorn.loops.auto --hidden-import uvicorn.protocols.http.auto ^
  --hidden-import uvicorn.protocols.websockets.auto --hidden-import uvicorn.lifespan.on ^
  launch.py
echo.
echo Built: dist\CrossPost\CrossPost.exe
