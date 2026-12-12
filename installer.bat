@echo off
setlocal
cd /d "%~dp0"
call build.bat || exit /b 1
where iscc >nul 2>nul
if errorlevel 1 (
  if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" ( set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" ) else if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" ( set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" ) else (
    echo Inno Setup 6 not found. Install it with: winget install JRSoftware.InnoSetup
    exit /b 1
  )
) else ( set "ISCC=iscc" )
"%ISCC%" installer\CrossPost.iss
echo.
echo Installer: installer\Output\CrossPost-Setup-1.0.0.exe
