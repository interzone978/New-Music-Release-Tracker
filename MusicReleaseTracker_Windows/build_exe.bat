@echo off
setlocal
title Music Release Tracker - Build the .exe
cd /d "%~dp0"

echo ============================================================
echo   Build MusicReleaseTracker.exe
echo ============================================================
echo.
echo This makes ONE program file that runs on any Windows PC without
echo Python. You only do this on the PC where Python is installed, and
echo again whenever the program files are updated.
echo.

if not exist "music_tracker_app.py" goto missing
if not exist "check_new_releases.py" goto missing

echo Step 1 of 3: Checking Python...
set "PYCMD="
python -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if not errorlevel 1 set "PYCMD=python"
if defined PYCMD goto have_python
py -3 -c "import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if not errorlevel 1 set "PYCMD=py -3"
if defined PYCMD goto have_python
echo   Python 3.8 or newer (with tkinter) was not found.
echo   Run install.bat first; it will help you install Python.
goto fail

:have_python
%PYCMD% --version
echo.
echo Step 2 of 3: Installing the build tools (needs internet; takes a minute)...
%PYCMD% -m pip install --upgrade pyinstaller
if errorlevel 1 goto pip_failed
set "MUTAGEN="
%PYCMD% -m pip install --upgrade mutagen >nul 2>nul
if not errorlevel 1 set "MUTAGEN=--hidden-import mutagen"
if not defined MUTAGEN echo   (mutagen could not be installed; the "Read the MP3 tags" layout will be unavailable)

echo.
echo Step 3 of 3: Building the program (this takes a few minutes)...
%PYCMD% -m PyInstaller --noconfirm --clean --onefile --windowed --name MusicReleaseTracker --hidden-import check_new_releases %MUTAGEN% music_tracker_app.py
if errorlevel 1 goto build_failed
if not exist "dist\MusicReleaseTracker.exe" goto build_failed

echo.
echo ============================================================
echo   Done.  Your program is:  %~dp0dist\MusicReleaseTracker.exe
echo ============================================================
echo.
echo To use it:
echo   - Copy MusicReleaseTracker.exe to any folder you like.
echo   - To keep your EXISTING collection, put the exe in the same folder as
echo     your musictracker.db. Otherwise it keeps its data in
echo     %%LOCALAPPDATA%%\MusicReleaseTracker and starts a new collection.
echo   - Turn on the daily check from the "Alert rules" tab AFTER you have put
echo     the exe where you want to keep it. If you move it later, turn the daily
echo     check off and on again.
echo.
echo Windows may warn that the program is from an "unknown publisher". That is
echo normal for a program you made yourself: choose More info, then Run anyway.
echo.
choice /C YN /M "Open the folder containing the new exe"
if errorlevel 2 goto done
start "" explorer "%~dp0dist"
goto done

:missing
echo Could not find music_tracker_app.py and check_new_releases.py next to
echo this file. Keep all the program files together in one folder.
goto fail

:pip_failed
echo.
echo Installing the build tools failed. Check your internet connection and
echo try again. If it keeps failing, copy the messages above and send them to me.
goto fail

:build_failed
echo.
echo The build failed. Copy the last 20 or so lines above and send them to me.
goto fail

:fail
echo.
pause
exit /b 1

:done
endlocal
