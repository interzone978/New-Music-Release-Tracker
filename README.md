[README.md](https://github.com/user-attachments/files/36346625/README.md)
# Music Release Tracker

A desktop app for Windows and macOS that scans your MP3 collection, works out which bands you own, and checks [MusicBrainz](https://musicbrainz.org) every day for new and upcoming releases by those bands. Once a week it can email you a summary.

It is written in plain Python, using only the standard library (tkinter and sqlite3), so there is nothing to install to run it from source.

## Features

- **Scans your music folder** and reads the folder names to see which albums you already own. Choose the layout that matches your collection:
  - Automatic
  - `Artist - Album`
  - `Artist/Album`
  - `Artist/Year - Album`
  - `Letter/Artist/Album`
  - MP3 tags (optional, needs [mutagen](https://mutagen.readthedocs.io))
  - a custom pattern such as `{artist}/{year} - {album}`
- **Matches your artists to MusicBrainz** automatically, with a review screen for the ones it is unsure about. Search MusicBrainz by hand, compare candidates against the albums you own, and pick the right one.
- **Bulk tools for matching:** select many artists with Ctrl-click or Shift-click and ignore or un-ignore them in one step.
- **Lists releases with filters:** year, the last N days, release type, and owned or not. Releases with a future date are shown separately, so you can see what is announced.
- **Checks daily in the background** (about 500 artists a day, so every artist is covered about once a week).
- **Weekly email update** with three sections: *New releases*, *Now out* (previously announced, now released) and *Upcoming*. It works with Gmail, Yahoo, iCloud or any SMTP server, and can send to several addresses.
- **Alert rules** to decide what counts as news: from which year, which release types, and what to exclude.
- **Rescan any time** to keep your "already have" list up to date as your collection grows.

## How it works

1. **Scan.** The app reads your folder structure and builds a list of artists and albums you own.
2. **Match.** Each artist is looked up on MusicBrainz. Clear matches are accepted, using the albums you own to break ties. Unclear ones wait for you in the Matching tab.
3. **Download.** The release catalogue for every matched artist is saved in a local SQLite database.
4. **Check.** A scheduled job refreshes the artists that were checked longest ago, spots new and newly dated releases, and sends the weekly email when it is due.

Everything stays on your computer. The only things sent out are requests to MusicBrainz and the email you choose to send.

## Install

### Windows

Download the installer, `MusicReleaseTrackerSetup.exe`, and run it. It installs for your user only, so no administrator rights are needed.

To build the installer yourself, see [`windows/README_Windows_Installer.md`](windows/README_Windows_Installer.md). In short: install Python 3.8+ and [Inno Setup](https://jrsoftware.org/isinfo.php), then run `build_exe.bat` followed by `build_installer.bat`.

The installer is not code-signed, so Windows may say "unknown publisher". Choose **More info**, then **Run anyway**.

### macOS

macOS builds are made on your own Mac. Because you build the app yourself, macOS normally opens it without a security warning.

1. Install Python from [python.org](https://www.python.org/downloads/). The version from Homebrew or Apple will not work, because it lacks a suitable Tk.
2. In Terminal, in the `mac/` folder, run:

   ```
   bash build.command
   ```

3. Open the `.dmg` it creates and drag **Music Release Tracker** onto Applications.

Needs macOS 12 (Monterey) or newer. See [`mac/README.md`](mac/README.md) for the full step-by-step guide.

### Run from source

```
python3 music_tracker_app.py
```

Needs Python 3.8+ with tkinter (the Python from python.org includes it). Optionally run `python3 -m pip install mutagen` to enable reading MP3 tags.

## First run

1. Open the app and start a new collection.
2. On the **Collection** tab, choose your music folder and layout, then click **Scan now**.
3. Click **Match new artists**. The first time, the app asks for your email address. MusicBrainz asks every program to identify itself, so the address is sent only to MusicBrainz in the request header.
4. Fix any artists that need help on the **Matching** tab.
5. On the **Alert rules** tab, set what counts as news and turn on the automatic daily check.
6. On the **Email** tab, choose your provider and send a test email.

Matching takes roughly six seconds per artist, so a large collection can take a few hours. You can keep using the app meanwhile.

## Email

The app sends over SMTP, using SSL on port 465 or STARTTLS on port 587. Gmail, Yahoo and iCloud are built in and need an **app password** rather than your normal password; the Email tab explains how to create one. Outlook and Hotmail are not supported, because Microsoft no longer accepts password logins from programs like this.

To send to several people, separate the addresses with commas.

## Where your data lives

| System | Location |
| --- | --- |
| Windows | next to the program if a `musictracker.db` is there, otherwise `%LOCALAPPDATA%\MusicReleaseTracker` |
| macOS | `~/Library/Application Support/MusicReleaseTracker` |

The whole collection is one SQLite file, `musictracker.db`. Copy it to back it up or move to a new computer. The daily check writes a log to `check_log.txt` in the same folder.

## Command line

The daily checker can also be run by hand:

```
python3 check_new_releases.py            # check the artists checked longest ago
python3 check_new_releases.py 20         # check only 20 artists
python3 check_new_releases.py all        # check every artist
python3 check_new_releases.py email-now  # send the update email now
python3 check_new_releases.py test       # send a test notification
python3 check_new_releases.py schedule   # run automatically every day
python3 check_new_releases.py unschedule # stop running automatically
```

On Windows the daily job is registered with Task Scheduler; on macOS it is a launchd agent.

## Project layout

```
windows/
  music_tracker_app.py      the window app
  check_new_releases.py     the daily checker
  build_exe.bat             builds the .exe with PyInstaller
  build_installer.bat       builds the installer with Inno Setup
  installer.iss             Inno Setup script
  install.bat               installs from source
mac/
  music_tracker_app.py
  check_new_releases.py
  build.command             builds the .app and .dmg with PyInstaller
```

## Notes and limits

- **MusicBrainz limits:** The app keeps to MusicBrainz's rate limit of about one request per second, which is why checks are spread over a week.
- **Only MP3 files are scanned.** Other formats, such as M4A, are not counted as owned.
- **Matching is a best guess.** Always glance through the *Check match* and *Ambiguous* lists.
- **The Mac version** has been built and used, but it has had less testing than the Windows one.

## Data and credits

Release information comes from [MusicBrainz](https://musicbrainz.org). Please respect its [terms and rate limits](https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting). This project is not affiliated with or endorsed by MusicBrainz.

## Licence

Add a licence file before publishing, for example [MIT](https://choosealicense.com/licenses/mit/), and name it here.
