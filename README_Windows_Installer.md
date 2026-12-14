# How to build the Windows installer

This turns the program files into one file, **MusicReleaseTrackerSetup.exe**, that you can install yourself or give to other people. They do not need Python.

You do this on a Windows PC that has Python. Repeat it whenever the program files change.

## What you need (one time)

- **Windows 10 or 11** and an internet connection.
- **Python 3.8 or newer**, from https://www.python.org/downloads/. On the first installer screen, tick **Add python.exe to PATH**. If Python is missing, `install.bat` offers to install it for you.
- **Inno Setup** (free), from https://jrsoftware.org/isdl.php. Install it with the default options.

## Step 1 – Put the files together

Unzip **MusicReleaseTracker_Windows.zip** into one folder, for example `C:\Users\Interzone\Desktop\Music Scan Releases`. Keep these files together, in the same folder:

- `music_tracker_app.py`
- `check_new_releases.py`
- `build_exe.bat`
- `build_installer.bat`
- `installer.iss`

If you are replacing an older copy, let the new files overwrite the old ones.

## Step 2 – Build the program (the .exe)

1. Double-click **build_exe.bat**.
2. Wait a few minutes while it downloads the build tools and builds the program. Lots of text scrolls past; that is normal.
3. When it says **Done**, the program is at `dist\MusicReleaseTracker.exe`. Answer **N** if it asks whether to open the folder.

## Step 3 – Build the installer

1. Double-click **build_installer.bat**.
2. It looks for Inno Setup by itself. If it cannot find it, type or paste the full path to `ISCC.exe` (for example `C:\Program Files (x86)\Inno Setup 6\ISCC.exe`) and press Enter.
3. When it says **Done**, your installer is at `installer\MusicReleaseTrackerSetup.exe`.

## Step 4 – Install it

1. Double-click **MusicReleaseTrackerSetup.exe** and follow the screens. It installs for your user only, so there is no administrator prompt. Tick the desktop shortcut if you want one.
2. It installs to `%LOCALAPPDATA%\Programs\MusicReleaseTracker` and adds a Start menu entry.
3. Installing over an older version keeps your collection. Your `musictracker.db` is never deleted, not even by uninstalling.

## Keeping your collection

- **Updating an installed copy:** just run the new installer. Your data stays.
- **Moving to a new PC:** copy `musictracker.db` into the same folder as the installer before you run it. The installer copies it beside the program, as long as there is not already one there.

## After installing

- Open **Alert rules** and click **Turn off**, then **Turn on**, so the daily check points at the new copy.
- In the **Email** tab, try several addresses separated by commas and click **Send test email**.

## Giving it to someone else

Send them only `MusicReleaseTrackerSetup.exe`. Windows may say the program is from an "unknown publisher" because it is not digitally signed. Choose **More info**, then **Run anyway**.

## Problems

- **"Python was not found"** – Install Python (see above), then run `build_exe.bat` again. Open a new window first so the new PATH is picked up.
- **Build tools fail to download** – Check your internet connection and run `build_exe.bat` again.
- **"Could not find dist\MusicReleaseTracker.exe"** – Run `build_exe.bat` first.
- **Inno Setup not found** – Install it, run `build_installer.bat` again and paste the path to `ISCC.exe` when asked. Or open `installer.iss` in Inno Setup and press **Compile**.
- **Anything else** – Copy the last 20 lines from the window and send them along.
