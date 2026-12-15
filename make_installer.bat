@echo off
cd /d "%~dp0"
echo === Clipstar installer ===
if not exist "dist\Clipstar\Clipstar.exe" (
  echo Run build.bat first - dist\Clipstar\Clipstar.exe was not found.
  goto err
)
if not exist installer.iss ( echo installer.iss is missing - put it next to this file. & goto err )

set "ISCC="
for %%p in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do if exist %%p set "ISCC=%%~p"
if defined ISCC goto haveiscc
echo Installing Inno Setup (free, one time)...
winget install -e --id JRSoftware.InnoSetup --silent --accept-package-agreements --accept-source-agreements
for %%p in ("%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" "%ProgramFiles%\Inno Setup 6\ISCC.exe") do if exist %%p set "ISCC=%%~p"
if not defined ISCC (
  echo Couldn't find Inno Setup. Install it from https://jrsoftware.org/isdl.php then run this again.
  goto err
)
:haveiscc

set "VER=1.0.0"
if exist getver.py for /f %%v in ('python getver.py') do set "VER=%%v"
echo Building installer for version %VER% - this takes a minute or two...
"%ISCC%" /Qp /DAppVersion=%VER% installer.iss
if errorlevel 1 goto err

echo.
echo Done! Your installer is:  %~dp0installer\Clipstar-Setup.exe
pause
goto :eof

:err
echo.
echo Installer build failed - scroll up for the error.
pause
