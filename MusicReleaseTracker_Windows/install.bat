@echo off
setlocal
title Music Release Tracker - Setup
cd /d "%~dp0"

echo ============================================================
echo   Music Release Tracker - Setup
echo ============================================================
echo.

set "APPDIR=%~dp0"
set "SCRIPT=%APPDIR%music_tracker_app.py"

if exist "%SCRIPT%" goto check_python
echo Could not find music_tracker_app.py next to this setup file.
echo Please keep all the program files together in one folder.
echo.
pause
exit /b 1

:check_python
echo Step 1 of 3: Checking for Python...
set "PYCMD="
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if not errorlevel 1 set "PYCMD=python"
if defined PYCMD goto python_found
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)" >nul 2>nul
if not errorlevel 1 set "PYCMD=py -3"
if defined PYCMD goto python_found
goto python_missing

:python_found
%PYCMD% --version > "%TEMP%\mrt_pyver.txt" 2>&1
set /p PYVER=<"%TEMP%\mrt_pyver.txt"
del "%TEMP%\mrt_pyver.txt" >nul 2>nul
echo   Found %PYVER%
%PYCMD% -c "import tkinter" >nul 2>nul
if errorlevel 1 goto tk_missing
echo   The window toolkit (tkinter) is available.
goto make_shortcut

:tk_missing
echo.
echo   Python is installed, but it was installed without tkinter, the part
echo   that draws windows. To fix this:
echo     1. Open Windows Settings, then Apps, find Python, and choose Modify.
echo     2. Choose Modify again and make sure "tcl/tk and IDLE" is ticked.
echo     3. Finish, then double-click this setup file again.
echo.
pause
exit /b 1

:python_missing
echo.
echo   Python 3.8 or newer was not found on this computer.
echo   Music Release Tracker needs Python to run.
echo.
choice /C YN /M "Download and install Python now"
if errorlevel 2 goto python_declined
where winget >nul 2>nul
if errorlevel 1 goto python_website
echo.
echo Installing Python with the Windows Package Manager. This can take a few minutes...
winget install -e --id Python.Python.3.13 --accept-source-agreements --accept-package-agreements
if errorlevel 1 goto python_website
echo.
echo Python is installed. Please CLOSE this window, then double-click this
echo setup file again so that Windows can find the new Python.
echo.
pause
exit /b 0

:python_website
echo.
echo Opening the Python download page in your browser...
start "" "https://www.python.org/downloads/"
echo.
echo   1. Click the yellow Download Python button and run the installer.
echo   2. On the FIRST screen, tick "Add python.exe to PATH" before clicking Install.
echo   3. When it finishes, double-click this setup file again.
echo.
pause
exit /b 0

:python_declined
echo.
echo Setup stopped, because Python is required.
echo You can install it any time from https://www.python.org/downloads/
echo and then run this setup file again.
echo.
pause
exit /b 1

:make_shortcut
echo.
echo Step 2 of 3: Creating a desktop shortcut...
%PYCMD% -c "import os, sys; d = os.path.dirname(sys.executable); w = os.path.join(d, 'pythonw.exe'); print(w if os.path.isfile(w) else sys.executable)" > "%TEMP%\mrt_pyw.txt"
set /p PYW=<"%TEMP%\mrt_pyw.txt"
del "%TEMP%\mrt_pyw.txt" >nul 2>nul
powershell -NoProfile -ExecutionPolicy Bypass -Command "$q=[char]34; $d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut($d+'\Music Release Tracker.lnk'); $s.TargetPath=$env:PYW; $s.Arguments=$q+$env:SCRIPT+$q; $s.WorkingDirectory=$env:APPDIR; $s.Description='Music Release Tracker'; $s.Save()"
if errorlevel 1 goto shortcut_failed
echo   Done: "Music Release Tracker" is now on your desktop.
goto offer_schedule

:shortcut_failed
echo   Could not create the shortcut. You can still start the program by
echo   opening Command Prompt in this folder and typing:  python music_tracker_app.py

:offer_schedule
echo.
echo Step 3 of 3: Automatic daily checks
if exist "%APPDIR%musictracker.db" goto ask_schedule
echo   No musictracker.db was found in this folder yet, so automatic checks
echo   are skipped. You can switch them on later by running:
echo   python check_new_releases.py schedule
goto finished

:ask_schedule
echo   The checker looks for new releases once a day, quietly in the background.
choice /C YN /M "Check for new releases automatically every day"
if errorlevel 2 goto finished
%PYCMD% "%APPDIR%check_new_releases.py" schedule

:finished
echo.
echo Setup is complete.
echo (To stop the automatic checks later: python check_new_releases.py unschedule)
echo.
choice /C YN /M "Open Music Release Tracker now"
if errorlevel 2 goto done
start "" "%PYW%" "%SCRIPT%"

:done
endlocal
