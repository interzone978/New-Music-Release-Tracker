#!/bin/bash
# Builds "Music Release Tracker.app" and a disk image (Music Release Tracker.dmg)
# on this Mac. Run it with:   bash build.command

APP_NAME="Music Release Tracker"
BUNDLE_ID="com.musicreleasetracker.app"

cd "$(dirname "$0")" || exit 1
HERE="$(pwd)"
WORK="$HERE/.build_work"
VENV="$HERE/.build_env"
STAGE="$HERE/.dmg_stage"
DIST="$HERE/dist"
APP="$DIST/$APP_NAME.app"
DMG="$HERE/$APP_NAME.dmg"

fail() {
  echo
  echo "STOPPED: $1"
  echo
  echo "If you need help, copy all the text in this window and send it to whoever gave you the program."
  exit 1
}

echo "=== Building $APP_NAME ==="
echo

# ---------------------------------------------------------------- the Mac
[ "$(uname)" = "Darwin" ] || fail "This build only works on a Mac."
MAC_MAJOR="$(sw_vers -productVersion | cut -d. -f1)"
if [ "$MAC_MAJOR" -lt 12 ] 2>/dev/null; then
  fail "This needs macOS 12 (Monterey) or newer. This Mac has $(sw_vers -productVersion)."
fi

for file in music_tracker_app.py check_new_releases.py; do
  [ -f "$file" ] || fail "$file is missing from this folder. Run this from the inner folder that holds build.command."
done

# ----------------------------------------------------------------- Python
# Needs the Python from python.org: it includes the window toolkit (Tk 8.6).
good_python() {
  "$1" -c 'import sys, tkinter; sys.exit(0 if sys.version_info >= (3, 9) and tkinter.TkVersion >= 8.6 else 1)' >/dev/null 2>&1
}

PY=""
for candidate in /Library/Frameworks/Python.framework/Versions/Current/bin/python3 \
                 /Library/Frameworks/Python.framework/Versions/3.*/bin/python3; do
  if [ -x "$candidate" ] && good_python "$candidate"; then PY="$candidate"; break; fi
done
if [ -z "$PY" ]; then
  other="$(command -v python3 2>/dev/null)"
  # /usr/bin/python3 is Apple's own stub (it can pop up an installer), so it is skipped
  if [ -n "$other" ] && [ "$other" != "/usr/bin/python3" ] && good_python "$other"; then PY="$other"; fi
fi
if [ -z "$PY" ]; then
  echo "Python from python.org was not found on this Mac."
  echo
  echo "  1. Go to https://www.python.org/downloads/ and download the latest Python."
  echo "  2. Open the downloaded .pkg file and click through the installer."
  echo "  3. Run this build again."
  fail "Python is needed."
fi
echo "Using Python: $PY ($("$PY" --version 2>&1))"

# ------------------------------------------------------------- build tools
echo
echo "Getting the build tools (this needs the internet; about a minute)..."
rm -rf "$VENV" "$WORK" "$STAGE" "$DIST" "$DMG"
"$PY" -m venv "$VENV" || fail "Could not set up a private build folder."
# shellcheck disable=SC1091
. "$VENV/bin/activate" || fail "Could not start the private build folder."
python -m pip install --quiet --upgrade pip
python -m pip install --quiet pyinstaller mutagen certifi || fail "Could not download the build tools. Check your internet connection and try again."

# --------------------------------------------------------------- the .app
echo
echo "Building the app (5-10 minutes; lots of text will scroll past, that is normal)..."
python -m PyInstaller --noconfirm --clean --windowed \
  --name "$APP_NAME" \
  --osx-bundle-identifier "$BUNDLE_ID" \
  --hidden-import check_new_releases \
  --collect-submodules mutagen \
  --collect-data certifi \
  --paths "$HERE" \
  --distpath "$DIST" --workpath "$WORK" --specpath "$WORK" \
  "$HERE/music_tracker_app.py" || fail "The build failed (see the messages above)."

[ -d "$APP" ] || fail "The build finished but the app was not created."

# ------------------------------------------------- extra info for macOS
echo
echo "Finishing the app..."
PLIST="$APP/Contents/Info.plist"
set_text() {  # set_text KEY VALUE (adds the key if it is not there yet)
  /usr/libexec/PlistBuddy -c "Set :$1 \"$2\"" "$PLIST" >/dev/null 2>&1 ||
    /usr/libexec/PlistBuddy -c "Add :$1 string \"$2\"" "$PLIST" >/dev/null 2>&1
}
WHY="Music Release Tracker reads the folder names in your music folder to see which albums you already have."
set_text NSDesktopFolderUsageDescription "$WHY"
set_text NSDocumentsFolderUsageDescription "$WHY"
set_text NSDownloadsFolderUsageDescription "$WHY"
set_text NSRemovableVolumesUsageDescription "$WHY"
set_text NSNetworkVolumesUsageDescription "$WHY"
set_text LSMinimumSystemVersion "12.0"
set_text CFBundleShortVersionString "1.0"
/usr/libexec/PlistBuddy -c "Add :NSHighResolutionCapable bool true" "$PLIST" >/dev/null 2>&1

# Changing the info file breaks the app's seal; macOS on newer Macs will not
# start an app with a broken seal, so seal it again (for use on this Mac).
xattr -cr "$APP" >/dev/null 2>&1
codesign --force --deep --sign - "$APP" >/dev/null 2>&1 || fail "Could not finish the app (the codesign step failed)."

# ------------------------------------------------------------ quick check
echo
echo "Checking that the app starts..."
CHECK_OUTPUT="$("$APP/Contents/MacOS/$APP_NAME" --selftest 2>&1)"
echo "$CHECK_OUTPUT"
echo "$CHECK_OUTPUT" | grep -q "checker found: True" || fail "The built app did not pass its start-up check (see above)."
echo "$CHECK_OUTPUT" | grep -q "certificates found: True" || fail "The built app is missing its security certificates (see above)."

# ------------------------------------------------------------- disk image
echo
echo "Making the disk image..."
[ -d "/Volumes/$APP_NAME" ] && hdiutil detach "/Volumes/$APP_NAME" >/dev/null 2>&1
mkdir -p "$STAGE" || fail "Could not create a temporary folder."
ditto "$APP" "$STAGE/$APP_NAME.app" || fail "Could not copy the app."
ln -s /Applications "$STAGE/Applications"
hdiutil create -quiet -volname "$APP_NAME" -srcfolder "$STAGE" -ov -format UDZO "$DMG" || fail "Could not create the disk image."

# ---------------------------------------------------------------- tidy up
deactivate 2>/dev/null
rm -rf "$WORK" "$VENV" "$STAGE"

echo
echo "Done!"
echo "Open '$APP_NAME.dmg' and drag $APP_NAME onto the Applications folder."
open -R "$DMG"
