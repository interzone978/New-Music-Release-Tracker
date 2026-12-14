# Music Release Tracker for Mac

Music Release Tracker looks at the MP3 folders on your Mac, works out which bands you own, and checks the internet every day for new and upcoming releases by those bands. Once a week it can email you a list.

You build the app once on your own Mac, which takes about 10 minutes. After that it behaves like any other app.

## What you need

- A Mac running macOS 12 (Monterey) or newer.
- An internet connection.
- An email account if you want the weekly update (Gmail, Yahoo or iCloud work well; each needs an "app password", and the app explains how).

---

## Step 1 – Unzip the program

Double-click the zip file, which is probably in your Downloads folder. A folder called **MusicReleaseTracker** appears. Inside it there may be another **MusicReleaseTracker** folder. The folder you need is the one that contains `build.command` and this file.

## Step 2 – Install Python (one time)

The program is built with a free tool called Python. You need the version from python.org, because it includes the window toolkit the program uses. (The Python that comes with the Mac or from Homebrew will not work.)

1. Go to **https://www.python.org/downloads/** and click the yellow **Download Python 3.x** button.
2. Open the downloaded `.pkg` file and click through the installer (Continue → Agree → Install). Enter your Mac password when asked.
3. When it finishes, a Finder window opens. You can close it. (The program carries its own security certificates, so the "Install Certificates" step that Python mentions is not needed.)

## Step 3 – Build the app

1. Open **Terminal**: press **⌘ Space**, type **Terminal**, and press Return.
2. Type `cd` followed by a **space**. Don't press Return yet.
3. **Drag the folder that contains `build.command`** from Finder into the Terminal window. Its location appears after `cd`. Now press **Return**.
4. Type this and press **Return**:

   ```
   bash build.command
   ```

5. Wait 5–10 minutes while it downloads what it needs and builds the app. Lots of text scrolls past; that's normal.
6. When it says **Done!**, a Finder window opens with **Music Release Tracker.dmg** selected.

If it stops with an error instead, copy all the text from the Terminal window and send it to whoever gave you the program.

## Step 4 – Install it

1. Double-click **Music Release Tracker.dmg**.
2. In the window that opens, **drag Music Release Tracker onto the Applications folder**.
3. Eject the disk on the left of Finder's sidebar. You can then delete the folder and the zip if you like.

Because you built the app on your own Mac, macOS normally opens it straight away without any "unidentified developer" warning.

---

## First time you open it

1. Open **Music Release Tracker** from your Applications folder.
2. A box says there is no collection yet. Click **Yes** to start a new one.
3. Go to the **Collection** tab. Click **Browse...** and choose the folder where your MP3s live. macOS may ask whether the app can access that folder (for example Documents, Downloads, Desktop or an external drive). Click **Allow**; the app only reads folder names.
4. Pick the layout that matches how your folders are named (for example *Artist - Album*, or *Artist/Album*). **Automatic** copes with most mixed collections. Then click **Scan now**.
5. When the scan finishes, click **Match new artists** (the button may show how many are waiting, such as "Match 2,100 new artists"). The first time, the app asks for your email address. This goes only to MusicBrainz (the free music database the program uses), which asks programs to identify themselves. It is not shared with anyone else.
6. Wait while it looks up each artist and downloads their releases. A big collection takes a while (roughly six seconds per artist, so a few hours for thousands of artists). You can keep using the app meanwhile, and press Cancel and carry on later. Anything it could not match shows up in the **Matching** tab, where you can search for the artist by hand.
7. Open the **Releases** tab to see everything, with filters for year, last N days, type, and whether you already own it. Releases dated in the future are listed separately at the top.

## Automatic daily check

1. Go to the **Alert rules** tab and choose what counts as news (from which year, which types of release, and so on). Click **Save alert rules**.
2. Under **Automatic daily check**, click **Turn on**.

Your Mac then checks about 500 artists a day at 12:00, or when it next wakes up if it was asleep then. Every artist is covered about once a week. It does not run while the Mac is switched off.

macOS may show a message saying Music Release Tracker added an item that can run in the background. That is the daily check; leave it allowed (System Settings → General → Login Items). If you ever move the app to a different folder, click **Turn on** again.

## Weekly email (optional)

1. Go to the **Email** tab.
2. Choose your provider and follow the hint under it. Gmail, Yahoo and iCloud need an app password, not your normal password.
3. Type the address to send to. Several addresses work, separated by commas.
4. Click **Save settings**, then **Send test email** to check it works.

## Your data

Your collection is saved in your Library folder, at
`~/Library/Application Support/MusicReleaseTracker`
(in Finder: **Go → Go to Folder…** and paste that line). The file `musictracker.db` is the whole collection. Copy it somewhere safe now and then if you like. `check_log.txt` in the same folder shows what the daily check did.

## Updating

If you get a new version, unzip it and repeat Steps 3 and 4. Your collection stays as it is. If you replace the app in Applications, press **Turn on** once more under Alert rules.

## Removing it

1. In the app, go to **Alert rules** and click **Turn off**.
2. Drag **Music Release Tracker** from Applications to the Trash.
3. To delete your collection too, delete the `MusicReleaseTracker` folder inside `~/Library/Application Support`.

## Problems

- **Step 3 says Python from python.org was not found.** Do Step 2, then run the build again.
- **A search says "certificate verify failed".** Build the app again with the latest `build.command`; the app then carries its own certificates. If it still happens, send the full message along.
- **The build fails while downloading.** Check your internet connection and run it again.
- **"Could not switch on the daily check."** Click **Turn on** again. If it still fails, send the message to whoever gave you the program.
- **No email arrives.** Check your spam folder, then use **Send test email**; the message shown next to the button says what went wrong. Most problems are a normal password used in place of an app password.
- **Only MP3 files are scanned.** Music in other formats (such as M4A from Apple Music) is not counted as owned.
