"""
Stage 4: Check for new releases and notify you.

Usage (in Command Prompt, in this folder):
  python check_new_releases.py            check the ~500 artists checked longest ago
  python check_new_releases.py 20         check only 20 artists (good for a test)
  python check_new_releases.py all        check every artist (takes about an hour)
  python check_new_releases.py email-setup  set up Gmail for the weekly update (or use the app's Email tab)
  python check_new_releases.py email-now    send the update email right now
  python check_new_releases.py test       send a test pop-up notification
  python check_new_releases.py schedule   run automatically every day
  python check_new_releases.py unschedule stop running automatically

How it works: for each artist it downloads the current release list from
MusicBrainz and compares it with the list saved in musictracker.db. Anything
not already saved is "new". New releases that pass your settings below are
written to new_releases.txt and collected into a weekly email to yourself
(Windows pop-ups are available too, but are switched off by default).

Works on its own: needs musictracker.db in the same folder.
"""

import calendar
import datetime
import getpass
import json
import os
import re
import smtplib
import sqlite3
import ssl
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage

# ============================================================ YOUR SETTINGS

# These are the starting values. Once you save "Alert rules" in the window
# (music_tracker_app.py), the saved rules are used instead.
FROM_YEAR = 2011              # only releases from this year or later count
RECENT_DAYS = 365             # ...and dated within this many days ago, or in the future (0 = no limit)
INCLUDE_TYPES = ("Album", "EP")     # add "Single" here if you want singles too
EXCLUDE_SECONDARY = ("Compilation", "Remix", "DJ-mix", "Mixtape/Street", "Demo")
MAX_PER_RUN = 500             # artists checked per normal run
SCHEDULE_TIME = "12:00"       # time of day for the automatic daily run
EMAIL_EVERY_DAYS = 7          # how often the update email is sent
SEND_EMPTY_UPDATES = True     # also email "nothing new this week", so you know it is working
SHOW_POPUP = False            # Windows pop-up notifications (off: you use email)
ALERT_UPCOMING = True         # also announce future-dated (upcoming) releases
ALERT_NOW_OUT = True          # tell me when a release announced as upcoming comes out

# ==========================================================================

def data_dir():
    """Where musictracker.db and the other data files live. Normally next to this
    program. When packaged as an .exe: next to the .exe if your database is
    already there, otherwise in your own app-data folder."""
    if getattr(sys, "frozen", False):
        exe_dir = os.path.dirname(sys.executable)
        if os.path.isfile(os.path.join(exe_dir, "musictracker.db")):
            return exe_dir
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        folder = os.path.join(base, "MusicReleaseTracker")
        os.makedirs(folder, exist_ok=True)
        return folder
    return os.path.dirname(os.path.abspath(__file__))


HERE = data_dir()
DB_PATH = os.path.join(HERE, "musictracker.db")
NEW_FILE = os.path.join(HERE, "new_releases.txt")
LOG_FILE = os.path.join(HERE, "check_log.txt")

PAUSE_SECONDS = 1.1           # MusicBrainz allows about 1 request per second
MAX_PAGES = 5
RG_URL = "https://musicbrainz.org/ws/2/release-group/"
TASK_NAME = "MusicReleaseChecker"


# ------------------------------------------------------------------ helpers

def log(message):
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
    try:
        print(message)
    except Exception:
        pass  # no console when run automatically
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(f"[{stamp}] {message}\n")


def open_db():
    if not os.path.isfile(DB_PATH):
        raise SystemExit("Can't find musictracker.db. This program must be in "
                         "the same folder as your musictracker.db file.")
    db = sqlite3.connect(DB_PATH)
    columns = {row[1] for row in db.execute("PRAGMA table_info(artists)")}
    if "last_checked" not in columns:
        db.execute("ALTER TABLE artists ADD COLUMN last_checked TEXT")
    db.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            rgid     TEXT PRIMARY KEY,
            mbid     TEXT,
            artist   TEXT,
            title    TEXT,
            date     TEXT,
            rtype    TEXT,
            found_on TEXT
        )
    """)
    note_columns = {row[1] for row in db.execute("PRAGMA table_info(notifications)")}
    if "emailed" not in note_columns:
        db.execute("ALTER TABLE notifications ADD COLUMN emailed INTEGER DEFAULT 0")
    if "now_out" not in note_columns:
        db.execute("ALTER TABLE notifications ADD COLUMN now_out INTEGER DEFAULT 0")
    if "was_upcoming" not in note_columns:
        db.execute("ALTER TABLE notifications ADD COLUMN was_upcoming INTEGER DEFAULT 0")
        today = datetime.date.today()  # releases already announced and still in the future
        for rgid, date in db.execute("SELECT rgid, date FROM notifications").fetchall():
            if is_future(date, today):
                db.execute("UPDATE notifications SET was_upcoming=1 WHERE rgid=?", (rgid,))
    db.commit()
    return db


def get_setting(db, key):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_setting(db, key, value):
    db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, value))
    db.commit()


def load_rules(db):
    """Use the rules saved from the window (Alert rules tab), if any."""
    global FROM_YEAR, RECENT_DAYS, INCLUDE_TYPES, EXCLUDE_SECONDARY
    global EMAIL_EVERY_DAYS, SEND_EMPTY_UPDATES, ALERT_UPCOMING, ALERT_NOW_OUT

    def split(text):
        return tuple(part.strip() for part in text.split(",") if part.strip())

    try:
        if get_setting(db, "alert_from_year"):
            FROM_YEAR = int(get_setting(db, "alert_from_year"))
        if get_setting(db, "alert_recent_days") is not None:
            RECENT_DAYS = int(get_setting(db, "alert_recent_days"))
        if get_setting(db, "alert_types") is not None:
            INCLUDE_TYPES = split(get_setting(db, "alert_types"))
        if get_setting(db, "alert_exclude") is not None:
            EXCLUDE_SECONDARY = split(get_setting(db, "alert_exclude"))
        if get_setting(db, "alert_upcoming") is not None:
            ALERT_UPCOMING = get_setting(db, "alert_upcoming") == "1"
        if get_setting(db, "alert_now_out") is not None:
            ALERT_NOW_OUT = get_setting(db, "alert_now_out") == "1"
        if get_setting(db, "alert_email_days"):
            EMAIL_EVERY_DAYS = int(get_setting(db, "alert_email_days"))
        if get_setting(db, "alert_send_empty") is not None:
            SEND_EMPTY_UPDATES = get_setting(db, "alert_send_empty") == "1"
    except (ValueError, sqlite3.Error):
        pass  # a bad saved value: keep the built-in defaults


def get_user_agent(db):
    row = db.execute("SELECT value FROM settings WHERE key='contact'").fetchone()
    contact = row[0] if row else "unknown"
    return f"MusicReleaseTracker/0.1 ( {contact} )"


def latest_date(text):
    """'2026' -> 2026-12-31, '2026-05' -> 2026-05-31, '2026-05-20' -> that day."""
    if not text:
        return None
    parts = text.split("-")
    try:
        year = int(parts[0])
        if len(parts) == 1:
            return datetime.date(year, 12, 31)
        month = int(parts[1])
        if len(parts) == 2:
            return datetime.date(year, month, calendar.monthrange(year, month)[1])
        return datetime.date(year, month, int(parts[2]))
    except (ValueError, IndexError):
        return None


def is_future(date_text, today):
    """True if the release has not come out yet (its earliest possible day is
    after today). '2027' and '2026-12' count when they are entirely in the future."""
    if not date_text:
        return False
    parts = date_text.split("-")
    try:
        year = int(parts[0])
        month = int(parts[1]) if len(parts) > 1 else 1
        day = int(parts[2]) if len(parts) > 2 else 1
        return datetime.date(year, month, day) > today
    except (ValueError, IndexError):
        return False


def qualifies(group, today):
    """Should this release be announced, according to your settings?"""
    primary = group.get("primary-type") or ""
    if primary not in ("Album", "EP", "Single", "Broadcast"):
        primary = "Other"
    if primary not in INCLUDE_TYPES:
        return False
    if any(s in EXCLUDE_SECONDARY for s in (group.get("secondary-types") or [])):
        return False
    when = latest_date(group.get("first-release-date", ""))
    if when is None or when.year < FROM_YEAR:
        return False
    if is_future(group.get("first-release-date", ""), today):
        return ALERT_UPCOMING
    if RECENT_DAYS <= 0:
        return True
    return when >= today - datetime.timedelta(days=RECENT_DAYS)


def type_label(group):
    label = group.get("primary-type") or ""
    secondary = group.get("secondary-types") or []
    return label + ("+" + "+".join(secondary) if secondary else "")


# -------------------------------------------------------------- MusicBrainz

def mb_get(url, user_agent):
    request = urllib.request.Request(
        url, headers={"User-Agent": user_agent, "Accept": "application/json"})
    last_error = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            last_error = error
            if error.code in (429, 503):
                time.sleep(5 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError as error:
            last_error = error
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"gave up after several tries: {last_error}")


def fetch_release_groups(mbid, user_agent):
    groups = []
    offset = 0
    for _ in range(MAX_PAGES):
        params = urllib.parse.urlencode(
            {"artist": mbid, "limit": "100", "offset": str(offset), "fmt": "json"})
        data = mb_get(RG_URL + "?" + params, user_agent)
        time.sleep(PAUSE_SECONDS)
        batch = data.get("release-groups", [])
        groups.extend(batch)
        offset += 100
        if not batch or offset >= data.get("release-group-count", 0):
            break
    return groups


# ----------------------------------------------------------- notifications

TOAST_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime] | Out-Null
$xml = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$text = $xml.GetElementsByTagName('text')
$text.Item(0).AppendChild($xml.CreateTextNode($env:TOAST_TITLE)) | Out-Null
$text.Item(1).AppendChild($xml.CreateTextNode($env:TOAST_BODY)) | Out-Null
$toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
$appId = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($appId).Show($toast)
"""


def send_toast(title, body):
    """Show a Windows pop-up. Returns True if Windows accepted it."""
    if os.name != "nt":
        return False
    env = dict(os.environ, TOAST_TITLE=title, TOAST_BODY=body)
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass",
             "-Command", TOAST_SCRIPT],
            env=env, capture_output=True, text=True, timeout=60,
            creationflags=0x08000000)  # no console window
        return result.returncode == 0
    except Exception:
        return False


def announce(new_items):
    """Write new releases to new_releases.txt and show a pop-up."""
    today = datetime.date.today().isoformat()
    lines = []
    for item in new_items:
        extra = " [upcoming]" if item["upcoming"] else ""
        lines.append(f"{item['artist']} - {item['title']} ({item['date']}, {item['rtype']}){extra}")

    with open(NEW_FILE, "a", encoding="utf-8") as f:
        f.write(f"=== {today} ===\n")
        for line in lines:
            f.write(line + "\n")
        f.write("\n")

    if not SHOW_POPUP:
        return
    count = len(lines)
    title = f"{count} new release{'s' if count != 1 else ''} from your bands"
    body = "; ".join(lines[:3])
    if count > 3:
        body += f"; and {count - 3} more (see new_releases.txt)"
    if not send_toast(title, body[:240]):
        log("Could not show a pop-up notification; see new_releases.txt instead.")


# ------------------------------------------------------------------- email

def build_digest(db):
    """Collect what to tell you. Returns (subject, body, ids, out_ids).
    ids: every release included; out_ids: those that are out now (so they
    need no further 'now out' alert)."""
    rows = db.execute(
        "SELECT rgid, artist, title, date, rtype FROM notifications "
        "WHERE emailed=0 ORDER BY artist COLLATE NOCASE, date").fetchall()
    now_out = []
    if ALERT_NOW_OUT:  # announced earlier as upcoming, and the date has now arrived
        now_out = db.execute(
            "SELECT rgid, artist, title, date, rtype FROM notifications "
            "WHERE emailed=1 AND was_upcoming=1 AND now_out=0 "
            "ORDER BY artist COLLATE NOCASE, date").fetchall()
    tracked = db.execute(
        "SELECT COUNT(DISTINCT mbid) FROM artists "
        "WHERE status='matched' AND rg_state='done'").fetchone()[0]
    today = datetime.date.today()

    now_out = [r for r in now_out if not is_future(r[3], today)]
    upcoming = [r for r in rows if is_future(r[3], today)]
    released = [r for r in rows if not is_future(r[3], today)]

    def add_section(lines, heading, section_rows):
        if not section_rows:
            return
        lines.append(heading)
        lines.append("")
        for rgid, artist, title, date, rtype in section_rows:
            lines.append(f"{artist} - {title}")
            lines.append(f"    {date}, {rtype}")
            lines.append(f"    https://musicbrainz.org/release-group/{rgid}")
            lines.append("")

    lines = []
    if rows or now_out:
        parts = []
        if released:
            parts.append(f"{len(released)} new release{'s' if len(released) != 1 else ''}")
        if now_out:
            parts.append(f"{len(now_out)} now out")
        if upcoming:
            parts.append(f"{len(upcoming)} upcoming")
        subject = " and ".join(parts) + " from your bands"
        add_section(lines, "NOW OUT (you were told these were upcoming)", now_out)
        add_section(lines, "NEW RELEASES (out now)", released)
        add_section(lines, "UPCOMING (not yet released)", upcoming)
    else:
        subject = "No new releases from your bands this week"
        lines.append("Nothing new this week.\n")
    lines.append(f"Watching {tracked} artists from your collection.")
    ids = [r[0] for r in rows] + [r[0] for r in now_out]
    out_ids = [r[0] for r in released] + [r[0] for r in now_out]
    return subject, "\n".join(lines), ids, out_ids


def get_email_config(db):
    """The saved email settings (from the window's Email tab), or None.
    Older Gmail-only setups made with email-setup are still understood."""
    host = get_setting(db, "smtp_host")
    if host:
        username = get_setting(db, "smtp_username") or ""
        try:
            port = int(get_setting(db, "smtp_port") or 465)
        except ValueError:
            port = 465
        return {
            "host": host, "port": port,
            "security": get_setting(db, "smtp_security") or "ssl",
            "username": username, "password": get_setting(db, "smtp_password") or "",
            "to": get_setting(db, "email_to") or username,
            "sender": get_setting(db, "email_from") or username,
        }
    address = get_setting(db, "gmail_address")
    if address:
        return {"host": "smtp.gmail.com", "port": 465, "security": "ssl",
                "username": address, "password": get_setting(db, "gmail_app_password") or "",
                "to": address, "sender": address}
    return None


def parse_recipients(text):
    """Split 'a@x.com, b@y.com; c@z.com' (commas, semicolons, spaces or new lines)
    into (good addresses, unusable pieces). Duplicates are dropped."""
    good, bad, seen = [], [], set()
    for piece in re.split(r"[,;\s]+", text or ""):
        piece = piece.strip().strip("<>")
        if not piece:
            continue
        if re.fullmatch(r"[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+", piece):
            if piece.lower() not in seen:
                seen.add(piece.lower())
                good.append(piece)
        else:
            bad.append(piece)
    return good, bad


def send_email(db, subject, body):
    """Send an email using the saved settings. Returns (ok, problem)."""
    config = get_email_config(db)
    if not config or not config["username"] or not config["password"]:
        return False, "Email is not set up yet (use the Email tab in the app)"
    message = EmailMessage()
    message["From"] = config["sender"] or config["username"]
    recipients, _unusable = parse_recipients(config["to"])
    if not recipients:
        recipients = [config["username"]]  # blank or unusable: send to yourself
    message["To"] = ", ".join(recipients)
    message["Subject"] = subject
    message.set_content(body)
    try:
        context = ssl.create_default_context()
        if config["security"] == "ssl":
            server = smtplib.SMTP_SSL(config["host"], config["port"], timeout=30, context=context)
        else:
            server = smtplib.SMTP(config["host"], config["port"], timeout=30)
        with server:
            if config["security"] != "ssl":
                server.ehlo()
                server.starttls(context=context)
                server.ehlo()
            server.login(config["username"], config["password"])
            refused = server.send_message(message, to_addrs=recipients)
        if refused:  # the server turned down some addresses but sent to the rest
            return True, "the server refused: " + ", ".join(refused)
        return True, ""
    except smtplib.SMTPRecipientsRefused:
        return False, "The server refused every recipient address. Check the addresses."
    except smtplib.SMTPAuthenticationError:
        return False, ("The server rejected the login. Most providers need an app password "
                       "rather than your normal password.")
    except Exception as error:
        return False, str(error)


def maybe_send_email(db, force=False):
    """Send the weekly update if it is due (or if force is True)."""
    if not get_email_config(db):
        return
    today = datetime.date.today()
    last = get_setting(db, "last_email")
    if last and not force:
        try:
            days_since = (today - datetime.date.fromisoformat(last)).days
        except ValueError:
            days_since = 999
        if days_since < EMAIL_EVERY_DAYS:
            return

    subject, body, ids, out_ids = build_digest(db)
    if not ids and not SEND_EMPTY_UPDATES and not force:
        return

    ok, problem = send_email(db, subject, body)
    if ok and problem:
        log(f"Update email sent, but {problem}")
    if ok:
        db.executemany("UPDATE notifications SET emailed=1 WHERE rgid=?", [(i,) for i in ids])
        db.executemany("UPDATE notifications SET now_out=1 WHERE rgid=?", [(i,) for i in out_ids])
        db.commit()
        set_setting(db, "last_email", today.isoformat())
        log(f"Update email sent ({len(ids)} new releases).")
    else:
        log(f"Could not send the update email: {problem}")


def email_setup():
    print("Weekly Gmail update: one-time setup (for other providers use the Email tab in the app)")
    print()
    print("Gmail needs a special 16-character 'App Password' for programs like this")
    print("(your normal Gmail password will not work). To get one:")
    print("  1. Turn on 2-Step Verification in your Google account (Security page).")
    print("  2. Go to https://myaccount.google.com/apppasswords and create a password")
    print("     (name it anything, for example 'Music checker').")
    print("  3. Copy the 16-character code Google shows you.")
    print()
    print("The code is saved in musictracker.db on this computer, unencrypted, so")
    print("keep that file private. You can delete the code at any time at the")
    print("same Google page.")
    print()
    address = input("Your Gmail address: ").strip()
    password = getpass.getpass("App password (what you type is hidden): ")
    password = password.replace(" ", "").strip()
    if not address or not password:
        print("Cancelled: nothing was saved.")
        return

    db = open_db()
    previous = {k: get_setting(db, k) for k in (
        "smtp_provider", "smtp_host", "smtp_port", "smtp_security", "smtp_username", "smtp_password")}
    for key, value in (("smtp_provider", "Gmail"), ("smtp_host", "smtp.gmail.com"),
                       ("smtp_port", "465"), ("smtp_security", "ssl"),
                       ("smtp_username", address), ("smtp_password", password)):
        set_setting(db, key, value)
    ok, problem = send_email(
        db, "Music release checker is set up",
        "This is a test message. Your weekly update emails will arrive here.")
    if ok:
        print(f"\nSuccess. A test email was sent to {address}. Check your inbox (and spam).")
        print("To use a different provider later, use the Email tab in the app.")
    else:
        for key, value in previous.items():  # put back what was there before
            if value is None:
                db.execute("DELETE FROM settings WHERE key=?", (key,))
            else:
                set_setting(db, key, value)
        db.commit()
        print(f"\nThat did not work, and nothing was saved: {problem}")
    db.close()


def email_now():
    db = open_db()
    if not get_email_config(db):
        print("Email is not set up yet. Use the Email tab in the app, or run: "
              "python check_new_releases.py email-setup")
    else:
        load_rules(db)
        maybe_send_email(db, force=True)
    db.close()


# ------------------------------------------------------------- the check

def run_check(limit):
    db = open_db()
    load_rules(db)
    contact = get_setting(db, "contact")
    if not contact or "@" not in contact:
        log("No MusicBrainz contact email is saved yet. Open the app and enter one on the "
            "Email tab, then the daily check will run.")
        db.close()
        return
    user_agent = get_user_agent(db)
    today = datetime.date.today()

    query = ("SELECT mbid, MIN(mb_name) FROM artists "
             "WHERE status='matched' AND rg_state='done' AND mbid IS NOT NULL "
             "GROUP BY mbid ORDER BY MIN(COALESCE(last_checked, '')), mbid")
    params = ()
    if limit:
        query += " LIMIT ?"
        params = (limit,)
    artists = db.execute(query, params).fetchall()

    log(f"Checking {len(artists)} artists for new releases...")
    new_items = []
    checked = errors = errors_in_a_row = 0

    try:
        for number, (mbid, name) in enumerate(artists, start=1):
            try:
                groups = fetch_release_groups(mbid, user_agent)
            except Exception as error:
                errors += 1
                errors_in_a_row += 1
                log(f"  {name}: error ({error})")
                if errors_in_a_row >= 5:
                    log("Too many errors in a row (internet down?). Stopping.")
                    break
                continue
            errors_in_a_row = 0

            known = {row[0]: row[1] or "" for row in db.execute(
                "SELECT rgid, first_release_date FROM release_groups WHERE mbid=?", (mbid,))}
            for g in groups:
                if g.get("id") in known:
                    # MusicBrainz often moves release dates; keep ours current
                    new_date = g.get("first-release-date", "")
                    if new_date and new_date != known[g.get("id")]:
                        db.execute("UPDATE release_groups SET first_release_date=? WHERE rgid=?",
                                   (new_date, g.get("id")))
                        db.execute("UPDATE notifications SET date=? WHERE rgid=?",
                                   (new_date, g.get("id")))
                    continue
                db.execute(
                    "INSERT OR IGNORE INTO release_groups VALUES (?, ?, ?, ?, ?, ?)",
                    (g.get("id"), mbid, g.get("title", ""), type_label(g),
                     g.get("first-release-date", ""), today.isoformat()))
                if qualifies(g, today):
                    date_text = g.get("first-release-date", "")
                    when = latest_date(date_text)
                    item = {
                        "rgid": g.get("id"), "mbid": mbid, "artist": name,
                        "title": g.get("title", ""), "date": date_text,
                        "rtype": type_label(g),
                        "upcoming": is_future(date_text, today),
                    }
                    new_items.append(item)
                    db.execute(
                        "INSERT OR IGNORE INTO notifications "
                        "(rgid, mbid, artist, title, date, rtype, found_on, was_upcoming) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        (item["rgid"], mbid, name, item["title"], date_text,
                         item["rtype"], today.isoformat(), 1 if item["upcoming"] else 0))

            db.execute("UPDATE artists SET last_checked=? WHERE mbid=?",
                       (today.isoformat(), mbid))
            db.commit()
            checked += 1
            if number % 50 == 0:
                print(f"  {number}/{len(artists)} checked, {len(new_items)} new so far")
    except KeyboardInterrupt:
        log("Stopped early. Progress is saved.")

    if new_items:
        announce(new_items)
    log(f"Done: {checked} artists checked, {len(new_items)} new releases, {errors} errors.")
    maybe_send_email(db)
    db.close()


# ------------------------------------------------------ scheduling commands

def run_powershell(script, extra_env):
    env = dict(os.environ, **extra_env)
    flags = 0x08000000 if os.name == "nt" else 0  # no console window
    result = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
        env=env, capture_output=True, text=True, timeout=120, creationflags=flags)
    return result.returncode == 0, (result.stderr or result.stdout).strip()


def schedule_task():
    """Switch on the automatic daily check. Returns (ok, message)."""
    if os.name != "nt":
        return False, "Scheduling only works on Windows."
    exe = sys.executable
    if getattr(sys, "frozen", False):
        arguments = "--check"  # the packaged program checks, then exits
    else:
        windowless = os.path.join(os.path.dirname(exe), "pythonw.exe")
        if os.path.basename(exe).lower() == "python.exe" and os.path.isfile(windowless):
            exe = windowless  # runs without a console window popping up
        arguments = '"' + os.path.abspath(__file__) + '"'
    script = r"""
$action = New-ScheduledTaskAction -Execute $env:TASK_EXE -Argument $env:TASK_ARGS -WorkingDirectory $env:TASK_DIR
$trigger = New-ScheduledTaskTrigger -Daily -At $env:TASK_TIME
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries
Register-ScheduledTask -TaskName $env:TASK_NAME -Action $action -Trigger $trigger -Settings $settings -Description 'Checks for new releases by bands in your music collection' -Force | Out-Null
"""
    ok, message = run_powershell(script, {
        "TASK_EXE": exe, "TASK_ARGS": arguments, "TASK_DIR": HERE,
        "TASK_TIME": SCHEDULE_TIME, "TASK_NAME": TASK_NAME})
    if ok:
        return True, (f"On. The check runs every day at {SCHEDULE_TIME} (or when your PC is "
                      "next on and you are logged in, if it was off then).")
    return False, "Could not create the scheduled task: " + message


def unschedule_task():
    """Switch off the automatic daily check. Returns (ok, message)."""
    if os.name != "nt":
        return False, "Scheduling only works on Windows."
    ok, message = run_powershell(
        "Unregister-ScheduledTask -TaskName $env:TASK_NAME -Confirm:$false",
        {"TASK_NAME": TASK_NAME})
    return (True, "Off. Automatic checking is switched off.") if ok else \
        (False, "Could not remove the task: " + message)


# --------------------------------------------------------------------- main

def main():
    args = [a.lower().lstrip("-") for a in sys.argv[1:]]
    command = args[0] if args else ""

    if command == "test":
        ok = send_toast("Music release checker", "Notifications are working.")
        print("Notification sent. Look at the bottom-right of your screen." if ok
              else "Windows did not accept the notification. Check that "
                   "Focus assist / Do Not Disturb is off and try again.")
    elif command == "email-setup":
        email_setup()
    elif command == "email-now":
        email_now()
    elif command == "schedule":
        print(schedule_task()[1])
    elif command == "unschedule":
        print(unschedule_task()[1])
    elif command == "all":
        run_check(None)
    elif command.isdigit() and int(command) > 0:
        run_check(int(command))
    elif command in ("", "check"):
        run_check(MAX_PER_RUN)
    else:
        print(__doc__)


if __name__ == "__main__":
    main()
