@echo off
cd /d "%~dp0"
echo === Clipstar build ===
python -m pip install --upgrade pyinstaller PySide6 numpy keyboard psutil
if errorlevel 1 goto err
python -m pip install --upgrade pyaudiowpatch
if errorlevel 1 echo WARNING: pyaudiowpatch failed to install - Clipstar will build but clips will have no sound.

if not exist launcher.py (echo launcher.py is missing - put it next to build.bat & goto err)
if not exist clipstar.py (echo clipstar.py is missing - put it next to build.bat & goto err)

if exist ffmpeg.exe goto havefmpeg
echo Downloading ffmpeg (about 100 MB, one time)...
powershell -NoProfile -Command "Invoke-WebRequest 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile ff.zip; Expand-Archive ff.zip -DestinationPath ff -Force; Copy-Item (Get-ChildItem ff -Recurse -Filter ffmpeg.exe | Select-Object -First 1).FullName ffmpeg.exe; Remove-Item ff.zip; Remove-Item ff -Recurse -Force"
if not exist ffmpeg.exe goto err
:havefmpeg

set ICONARG=
if exist clipstar.ico set ICONARG=--icon clipstar.ico
python -m PyInstaller --noconfirm --onedir --noconsole --name Clipstar %ICONARG% --add-data "clipstar.py;." launcher.py
if errorlevel 1 goto err
copy /y ffmpeg.exe dist\Clipstar\ffmpeg.exe >nul

echo.
echo Done! Your app is in:  %~dp0dist\Clipstar\Clipstar.exe
echo Copy the whole dist\Clipstar folder wherever you like.
echo After this you can update from inside Clipstar (Settings ^> Updates) - no rebuild needed.
pause
goto :eof

:err
echo.
echo Build failed - scroll up for the error.
pause
