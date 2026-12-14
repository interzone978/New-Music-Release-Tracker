@echo off
setlocal
title Music Release Tracker - Build the installer
cd /d "%~dp0"

echo ============================================================
echo   Build MusicReleaseTrackerSetup.exe  (the installer)
echo ============================================================
echo.

if not exist "dist\MusicReleaseTracker.exe" goto no_exe
if not exist "installer.iss" goto no_script

set "ISCC="
for /d %%D in ("%LOCALAPPDATA%\Programs\Inno*") do if exist "%%~D\ISCC.exe" set "ISCC=%%~D\ISCC.exe"
for /d %%D in ("%ProgramFiles%\Inno*") do if exist "%%~D\ISCC.exe" set "ISCC=%%~D\ISCC.exe"
for /d %%D in ("%ProgramFiles(x86)%\Inno*") do if exist "%%~D\ISCC.exe" set "ISCC=%%~D\ISCC.exe"
if defined ISCC goto compile
where iscc >nul 2>nul
if not errorlevel 1 set "ISCC=iscc"
if defined ISCC goto compile
goto no_inno

:compile
echo Building the installer...
"%ISCC%" installer.iss
if errorlevel 1 goto failed
if not exist "installer\MusicReleaseTrackerSetup.exe" goto failed
echo.
echo ============================================================
echo   Done.  Your installer is:
echo   %~dp0installer\MusicReleaseTrackerSetup.exe
echo ============================================================
echo.
echo Give that one file to anyone. It installs the program, adds a Start menu
echo entry (and an optional desktop shortcut) and can be removed from
echo Windows Settings, Apps.
echo.
echo To bring your existing collection along, put musictracker.db in the same
echo folder as the installer when you run it.
echo.
choice /C YN /M "Open the installer folder"
if errorlevel 2 goto done
start "" explorer "%~dp0installer"
goto done

:no_exe
echo Could not find dist\MusicReleaseTracker.exe.
echo Run build_exe.bat first, then run this again.
goto fail

:no_script
echo Could not find installer.iss next to this file.
goto fail

:no_inno
echo Could not find Inno Setup automatically.
echo.
echo If you have installed it, type or paste the full path to ISCC.exe
echo (for example: C:\Program Files (x86)\Inno Setup 6\ISCC.exe)
echo or just press Enter to open the download page instead.
echo.
set "ISCC="
set /p "ISCC=Path to ISCC.exe: "
if not defined ISCC goto open_download
set "ISCC=%ISCC:"=%"
if exist "%ISCC%" goto compile
echo That file does not exist.
goto open_download

:open_download
echo.
echo Opening the Inno Setup download page. Install it with the default options,
echo then run this file again.
echo (Alternative: open installer.iss in Inno Setup and press Compile.)
start "" "https://jrsoftware.org/isdl.php"
goto fail

:failed
echo.
echo The build failed. Copy the last 20 or so lines above and send them to me.

:fail
echo.
pause
exit /b 1

:done
endlocal
