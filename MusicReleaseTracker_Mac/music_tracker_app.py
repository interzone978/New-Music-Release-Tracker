"""
Music Release Tracker (window) - Releases, Collection, Matching, Alert rules, Email.

Run it with:   python3 music_tracker_app.py   (or open the Music Release Tracker app)

It opens musictracker.db (in the same folder as this program; a new one is
created if there is none). The Collection tab scans your MP3 folder and keeps your
"already have" list up to date, the Matching tab lets you search MusicBrainz by hand
for artists that could not be matched automatically, and the Releases tab shows
every release saved. You can filter by date, type, artist and
whether you already own it, and export the result to a spreadsheet file.
Releases with a future date are listed separately, above the released ones.

The "Alert rules" tab sets what the daily checker (check_new_releases.py)
announces and emails. The "Email" tab sets where the weekly update is sent
from. Everything is saved inside musictracker.db.
"""

import calendar
import collections
import csv
import datetime
import json
import os
import queue
import re
import smtplib
import sqlite3
import ssl
import sys
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import tkinter as tk
import tkinter.font as tkfont
from email.message import EmailMessage
from tkinter import filedialog, messagebox, simpledialog, ttk


def make_ssl_context():
    """Secure connections need a list of trusted certificate authorities, and Python on a
    Mac does not always have one. This program carries its own list (from the 'certifi'
    package) and uses it; if that is somehow missing it falls back to the Mac's own."""
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()

try:  # the daily checker lives in its own file (and is bundled into the .app)
    import check_new_releases as checker
except ImportError:
    checker = None


def data_dir():
    """Where musictracker.db lives. In the packaged app: your Library folder,
    ~/Library/Application Support/MusicReleaseTracker. When run from the
    source files: next to this program."""
    if getattr(sys, "frozen", False):
        folder = os.path.join(os.path.expanduser("~"), "Library",
                              "Application Support", "MusicReleaseTracker")
        os.makedirs(folder, exist_ok=True)
        return folder
    return os.path.dirname(os.path.abspath(__file__))


HERE = data_dir()
MAX_ROWS_SHOWN = 3000  # released titles shown in the table; Export saves all matches

PRIMARY_KNOWN = ("Album", "EP", "Single", "Broadcast")
PRIMARY_CHOICES = ("Album", "EP", "Single", "Broadcast", "Other")
SECONDARY_CHOICES = ("Compilation", "Live", "Remix", "DJ-mix",
                     "Mixtape/Street", "Demo", "Soundtrack")
OWNED_LABELS = ("Any", "Not in my collection", "In my collection")
OWNED_VALUES = {"Any": "any", "Not in my collection": "not_owned",
                "In my collection": "owned"}
VIEW_LABELS = ("Released and upcoming", "Released only", "Upcoming only")
VIEW_VALUES = {"Released and upcoming": "both", "Released only": "released",
               "Upcoming only": "upcoming"}

# What the daily checker announces unless you change it on the Alert rules tab
DEFAULT_RULES = {
    "alert_from_year": "2011",
    "alert_recent_days": "365",   # 0 = no limit
    "alert_types": "Album,EP",
    "alert_exclude": "Compilation,Remix,DJ-mix,Mixtape/Street,Demo",
    "alert_upcoming": "1",
    "alert_now_out": "1",
    "alert_email_days": "7",
    "alert_send_empty": "1",
}

# Email providers that still accept an app password for sending
PROVIDERS = {
    "Gmail": {
        "host": "smtp.gmail.com", "port": 465, "security": "ssl",
        "hint": ("Needs 2-Step Verification turned on, then an App Password: create one at "
                 "myaccount.google.com/apppasswords (a 16-character code). "
                 "Your normal Gmail password will not work."),
    },
    "Yahoo Mail": {
        "host": "smtp.mail.yahoo.com", "port": 465, "security": "ssl",
        "hint": ("In your Yahoo account's Security page choose 'Generate app password' "
                 "and use that instead of your normal password."),
    },
    "iCloud Mail": {
        "host": "smtp.mail.me.com", "port": 587, "security": "starttls",
        "hint": ("Needs two-factor authentication, then an app-specific password from "
                 "account.apple.com (Sign-In and Security). Use your full @icloud.com address."),
    },
    "Other (enter manually)": {
        "host": "", "port": 587, "security": "starttls",
        "hint": ("Ask your provider for its SMTP server, port and security type. "
                 "Most need an app password rather than your normal one."),
    },
}
PROVIDER_NAMES = tuple(PROVIDERS)
SECURITY_LABELS = {"ssl": "SSL/TLS (usually port 465)", "starttls": "STARTTLS (usually port 587)"}
SECURITY_FROM_LABEL = {label: key for key, label in SECURITY_LABELS.items()}
OUTLOOK_NOTE = ("Outlook.com and Hotmail accounts can't be used here: Microsoft no longer "
                "accepts passwords for sending from programs like this. Use Gmail, Yahoo, "
                "iCloud or another provider instead.")
MATCH_FILTERS = ("Needs attention", "New (not searched yet)", "Ambiguous", "Not found",
                 "Check match", "Matched", "Ignored", "Everything")
MATCH_FILTER_STATES = {
    "Needs attention": {"New", "Ambiguous", "Not found", "Check match"},
    "New (not searched yet)": {"New"}, "Ambiguous": {"Ambiguous"},
    "Not found": {"Not found"}, "Check match": {"Check match"},
    "Matched": {"Matched"}, "Ignored": {"Ignored"}, "Everything": None,
}
EMAIL_KEYS = ("smtp_provider", "smtp_host", "smtp_port", "smtp_security",
              "smtp_username", "smtp_password", "email_to", "email_from")

Row = collections.namedtuple(
    "Row", "rgid artist title rtype bucket secondary date start end first_seen owned announced")


# ====================================================== data and filtering

def normalise(text):
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.lower().replace("&", " and ")
    text = re.sub(r"[^a-z0-9 ]", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[4:] if text.startswith("the ") else text


def squash(text):
    return normalise(text).replace(" ", "")


def date_span(text):
    """'2014' -> (2014-01-01, 2014-12-31); '2014-05-20' -> (that day, that day)."""
    if not text:
        return None, None
    parts = text.split("-")
    try:
        year = int(parts[0])
        if len(parts) == 1:
            return datetime.date(year, 1, 1), datetime.date(year, 12, 31)
        month = int(parts[1])
        last = calendar.monthrange(year, month)[1]
        if len(parts) == 2:
            return datetime.date(year, month, 1), datetime.date(year, month, last)
        day = datetime.date(year, month, int(parts[2]))
        return day, day
    except (ValueError, IndexError):
        return None, None


def is_upcoming(row, today):
    return row.start is not None and row.start > today


def is_owned(title, owned_titles):
    """Is this release one of the albums in your collection?"""
    if not owned_titles:
        return False
    mine = squash(title)
    if not mine:
        return False
    if mine in owned_titles:
        return True
    if len(mine) >= 6:
        return any(len(o) >= 6 and (o.startswith(mine) or mine.startswith(o))
                   for o in owned_titles)
    return False


def load_owned_albums(albums_path):
    owned = {}
    if os.path.isfile(albums_path):
        with open(albums_path, encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if " - " in line:
                    artist, album = line.split(" - ", 1)
                    owned.setdefault(artist.strip().lower(), []).append(album.strip())
    return owned


def get_setting(db, key):
    row = db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row[0] if row else None


def set_setting(db, key, value):
    db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, str(value)))
    db.commit()


def load_rules(db):
    rules = dict(DEFAULT_RULES)
    try:
        for key in rules:
            value = get_setting(db, key)
            if value is not None:
                rules[key] = value
    except sqlite3.OperationalError:
        pass  # no settings table yet
    return rules


def csv_set(text):
    return {part.strip() for part in (text or "").split(",") if part.strip()}


def load_catalogue(db_path):
    """Read every saved release. Returns (rows, stats)."""
    db = sqlite3.connect(db_path)
    try:
        has_table = db.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='release_groups'"
        ).fetchone()
        if not has_table:
            raise ValueError("This database has no release lists yet. "
                             "Run fetch_releases.py first.")

        owned_by_artist = load_owned(db, os.path.dirname(db_path))
        artist_names, owned_sets = {}, {}
        for name, mbid, mb_name in db.execute(
                "SELECT name, mbid, mb_name FROM artists "
                "WHERE status='matched' AND mbid IS NOT NULL"):
            artist_names.setdefault(mbid, mb_name or name)
            titles = owned_sets.setdefault(mbid, set())
            titles.update(squash(t) for t in owned_by_artist.get(name.lower(), []))
            titles.discard("")

        try:
            announced = {r[0] for r in db.execute("SELECT rgid FROM notifications")}
        except sqlite3.OperationalError:
            announced = set()

        rows = []
        for rgid, mbid, title, rtype, date, first_seen in db.execute(
                "SELECT rgid, mbid, title, rtype, first_release_date, first_seen "
                "FROM release_groups"):
            parts = (rtype or "").split("+")
            primary = parts[0]
            bucket = primary if primary in PRIMARY_KNOWN else "Other"
            start, end = date_span(date)
            rows.append(Row(
                rgid, artist_names.get(mbid, "(unknown artist)"), title or "",
                rtype or "", bucket, tuple(p for p in parts[1:] if p),
                date or "", start, end, first_seen or "",
                is_owned(title, owned_sets.get(mbid)), rgid in announced))

        try:
            last_checked = db.execute("SELECT MAX(last_checked) FROM artists").fetchone()[0]
        except sqlite3.OperationalError:
            last_checked = None
        stats = {"releases": len(rows), "artists": len(artist_names),
                 "last_checked": last_checked}
        return rows, stats
    finally:
        db.close()


def apply_filters(rows, spec, today):
    """Return the rows that pass every filter in spec."""
    text = spec["text"].strip().lower()
    mode = spec["mode"]
    view = spec["view"]
    window_start = today - datetime.timedelta(days=spec["days"]) if mode == "days" else None
    hide = set(spec["hide"])
    result = []
    for r in rows:
        if r.bucket not in spec["types"]:
            continue
        if hide and hide.intersection(r.secondary):
            continue
        upcoming = is_upcoming(r, today)
        if view == "released" and upcoming:
            continue
        if view == "upcoming" and not upcoming:
            continue
        if mode == "year":
            if r.start is None or r.start.year < spec["year"]:
                continue
        elif mode == "days":
            if r.start is None or r.end < window_start:
                continue
        if text and text not in r.artist.lower() and text not in r.title.lower():
            continue
        if spec["owned"] == "owned" and not r.owned:
            continue
        if spec["owned"] == "not_owned" and r.owned:
            continue
        if spec["announced"] and not r.announced:
            continue
        result.append(r)
    return result


def default_spec(rules):
    return {
        "mode": "year", "year": int(rules["alert_from_year"]), "days": 14,
        "view": "both", "types": csv_set(rules["alert_types"]),
        "hide": csv_set(rules["alert_exclude"]), "text": "",
        "owned": "any", "announced": False,
    }


SORT_KEYS = {
    "date": lambda r: (r.start or datetime.date.min, r.artist.lower()),
    "artist": lambda r: (r.artist.lower(), r.start or datetime.date.min),
    "title": lambda r: r.title.lower(),
    "type": lambda r: r.rtype,
    "owned": lambda r: r.owned,
    "found": lambda r: r.first_seen,
}
SORT_KEYS["status"] = SORT_KEYS["date"]


# ============================== folder-name reading (from the scanner)

SEPARATOR = " - "
DISC_PATTERN = re.compile(r"^(cd|disc|disk)\s*\d+\b", re.IGNORECASE)
YEAR_PREFIX = re.compile(
    r"^\s*[\[\(]?(19|20)\d{2}(\s*[-\u2013/]\s*(19|20)?\d{2,4})?[\]\)]?\s*[-.]?\s+")
TRACK_PREFIX = re.compile(r"^\d{1,2}\s*[-.]\s+")
NUMBER_ONLY = re.compile(r"^\d{1,4}(\s*[-\u2013/]\s*\d{1,4})?$")
BRACKET_YEAR_START = re.compile(r"^[\[\(]\s*\d{2,4}(\s*[-\u2013/]\s*\d{2,4})?\s*[\]\)]")
YEAR_SUFFIX = re.compile(r"\s*[\[\(](19|20)\d{2}[\]\)]\s*$")
NOT_ARTISTS = {"various artists", "various", "va", "soundtrack", "soundtracks",
               "compilations", "compilation", "ost", "mixes", "mixtapes"}
COMPILATION = "compilation"
BUCKET = re.compile(r"^(#|0-9|[a-z0-9](\s*-\s*[a-z0-9])?)$", re.IGNORECASE)
DECADE = re.compile(r"^(19|20)\d0'?s$", re.IGNORECASE)
LABEL_FOLDER = re.compile(r"^\[(?!\d{4}\])[^\]]+\]$")
ALBUM_TAG = re.compile(
    r"\{[^}]*\}|[\[\(][^\]\)]*\b(CD|LP|EP|vinyl|FLAC|MP3)\b[^\]\)]*[\]\)]",
    re.IGNORECASE)


def clean_album(album):
    """Remove year tags from an album name."""
    cleaned = ALBUM_TAG.sub(" ", album)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = YEAR_PREFIX.sub("", cleaned)
    cleaned = TRACK_PREFIX.sub("", cleaned)
    cleaned = YEAR_SUFFIX.sub("", cleaned).strip()
    return cleaned or album


def strip_artist_prefix(album, artist):
    """'Cult Heroes -Amerikan Story' -> 'Amerikan Story' (for artist 'Cult Heroes')."""
    match = re.match(r"^" + re.escape(artist) + r"\s*[-\u2013]\s*(.+)$",
                     album, re.IGNORECASE)
    if match:
        return match.group(1).strip()
    return album


def is_bucket(name):
    name = name.strip()
    return bool(BUCKET.match(name) or DECADE.match(name))


def looks_like_album_folder(name):
    """True for names like '1999 - Ed Hunter', '1990 {320} Melvins', 'X [2 LP]'."""
    return bool(YEAR_PREFIX.match(name) or ALBUM_TAG.search(name))


def looks_like_number_not_artist(text):
    text = text.strip()
    return bool(NUMBER_ONLY.match(text) or BRACKET_YEAR_START.match(text)
                or DECADE.match(text))


def parse_artist_album(name):
    """Split 'Artist - Album' into (artist, album). Returns None if no match."""
    if SEPARATOR not in name:
        return None
    artist, album = name.split(SEPARATOR, 1)
    artist, album = artist.strip(), album.strip()
    if artist and album:
        return artist, album
    return None


def work_out_artist_album(root, music_root):
    """Return (artist, album), the COMPILATION marker, or None if unclear."""
    relative = os.path.relpath(root, music_root)
    if relative == ".":
        parts = [os.path.basename(music_root)]
    else:
        parts = relative.split(os.sep)

    # Drop disc folders (CD1, Disc 2...) from the end
    while len(parts) > 1 and DISC_PATTERN.match(parts[-1]):
        parts.pop()

    # Anything inside a Compilations / Various Artists / Soundtrack folder,
    # or a library label folder like [Bruton]
    for part in parts:
        if part.strip().lower() in NOT_ARTISTS or LABEL_FOLDER.match(part.strip()):
            return COMPILATION

    # A folder inside an album folder (e.g. "...\\1999 - Ed Hunter\\Bonus"):
    # the album folder above is the real album.
    while len(parts) >= 3 and looks_like_album_folder(parts[-2]) \
            and not is_bucket(parts[-3]):
        parts.pop()

    album_folder = parts[-1]
    parsed = parse_artist_album(album_folder)

    # Layout 1: "Artist - Album", unless the "artist" is really a number or
    # year tag such as "01" or "1965" or "(2013-2014) Name"
    if parsed:
        artist, album = parsed
        if artist.lower() in NOT_ARTISTS or LABEL_FOLDER.match(artist.strip()):
            return COMPILATION
        if not looks_like_number_not_artist(artist):
            return artist, album

    # Layout 2: ...\Artist\Album
    if len(parts) >= 2:
        artist = parts[-2].strip()
        if not is_bucket(artist):
            return artist, album_folder.strip()

    # Last resort: use the "Artist - Album" reading after all
    if parsed and not looks_like_number_not_artist(parsed[0]):
        return parsed

    return None


def clean_artist(artist):
    """'2003 {VBr} Melvins' -> 'Melvins'. Only touched when a {tag} is present."""
    if not ALBUM_TAG.search(artist):
        return artist
    cleaned = ALBUM_TAG.sub(" ", artist)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    cleaned = YEAR_PREFIX.sub("", cleaned).strip()
    return cleaned or artist


def split_artists(artist):
    """'Nirvana ; Melvins' -> ['Nirvana', 'Melvins']"""
    names = [n.strip() for n in artist.split(";") if n.strip()]
    return names or [artist]


def add_album(albums, artist, album):
    key = artist.lower()
    if key not in albums:
        albums[key] = (artist, set())
    albums[key][1].add(album)


# ================================================ scanning your music folder

# (label shown in the list, mode, pattern, example folder name)
FORMATS = [
    ("Automatic (recommended: copes with mixed layouts)", "auto", "", ""),
    ("Folder per album:  Artist - Album", "template", "{artist} - {album}",
     "Boris - Feedbacker"),
    ("Folder per album:  Album - Artist", "template", "{album} - {artist}",
     "Feedbacker - Boris"),
    ("Folder per album:  Artist - Year - Album", "template", "{artist} - {year} - {album}",
     "Boris - 2003 - Feedbacker"),
    ("Artist folder, then album folder:  Artist/Album", "template", "{artist}/{album}",
     "Boris/Feedbacker"),
    ("Artist folder, then Year - Album:  Artist/Year - Album", "template",
     "{artist}/{year} - {album}", "Boris/2003 - Feedbacker"),
    ("Letter or genre folder first:  Letter/Artist/Album", "template",
     "{any}/{artist}/{album}", "B/Boris/Feedbacker"),
    ("Read the MP3 tags (slower)", "tags", "", ""),
    ("Custom pattern...", "custom", "", ""),
]
FORMAT_LABELS = [entry[0] for entry in FORMATS]

AUTO_HELP = ("Works out the artist and album from your folder names. It understands "
             "'Artist - Album' folders, Artist/Album folders (with any letter or genre "
             "folders above them), disc folders such as CD1, year tags like [1999], and "
             "sets compilations and soundtracks aside.")
CUSTOM_HELP = ("Describe your folder names using {artist}, {album}, {year} and {any} "
               "(skips a part you don't need). Use / between folder levels, for example "
               "{artist} - {year} - {album}   or   {any}/{artist}/{album}.   Use each word "
               "once. The pattern is matched against the end of each folder's path, so "
               "extra folders above it are fine.")
TAGS_HELP = ("Reads the artist and album stored inside the MP3 files (one track per folder). "
             "Slower, and works best when your files are well tagged.")

TEMPLATE_TOKENS = {
    "artist": r"(?P<artist>.+?)",
    "album": r"(?P<album>.+)",
    "year": r"(?P<year>(?:19|20)\d{2})",
    "any": r".+?",
}


def compile_template(template):
    """Turn a pattern like '{artist}/{year} - {album}' into one regex per folder
    level. Raises ValueError with a plain-English message if it can't be used."""
    template = (template or "").strip()
    if not template:
        raise ValueError("Please type a pattern.")
    used = [name.lower() for name in re.findall(r"\{(\w+)\}", template)]
    for name in used:
        if name not in TEMPLATE_TOKENS:
            raise ValueError(f"Unknown part {{{name}}}. Use {{artist}}, {{album}}, "
                             "{year} or {any}.")
    if "artist" not in used or "album" not in used:
        raise ValueError("The pattern needs both {artist} and {album}.")
    if any(used.count(name) > 1 for name in ("artist", "album", "year")):
        raise ValueError("Use each of {artist}, {album} and {year} only once.")

    regexes = []
    for part in [p for p in re.split(r"[\\/]", template) if p.strip()]:
        out, position = "", 0
        for match in re.finditer(r"\{(\w+)\}", part):
            out += re.escape(part[position:match.start()])
            out += TEMPLATE_TOKENS[match.group(1).lower()]
            position = match.end()
        out += re.escape(part[position:])
        try:
            regexes.append(re.compile("^" + out + "$", re.IGNORECASE))
        except re.error:
            raise ValueError("That pattern could not be understood.")
    return regexes


def plural(count, word):
    return f"{count:,} {word}{'' if count == 1 else 's'}"


def folder_parts(root, music_root):
    """The folder's path below the music folder, as a list, minus any trailing
    disc folders (CD1, Disc 2...)."""
    relative = os.path.relpath(root, music_root)
    parts = [os.path.basename(music_root)] if relative == "." else relative.split(os.sep)
    while len(parts) > 1 and DISC_PATTERN.match(parts[-1]):
        parts.pop()
    return parts


def classify_template(root, music_root, regexes):
    parts = folder_parts(root, music_root)
    if any(p.strip().lower() in NOT_ARTISTS or LABEL_FOLDER.match(p.strip()) for p in parts):
        return COMPILATION
    if len(parts) < len(regexes):
        return None
    found = {}
    for regex, part in zip(regexes, parts[-len(regexes):]):
        match = regex.match(part.strip())
        if not match:
            return None
        found.update({k: v for k, v in match.groupdict().items() if v})
    artist = (found.get("artist") or "").strip()
    album = (found.get("album") or "").strip()
    if not artist or not album:
        return None
    if artist.lower() in NOT_ARTISTS or LABEL_FOLDER.match(artist):
        return COMPILATION  # "Various Artists - Title", "[Label] - Title"
    return artist, album


def read_mp3_tags(path):
    """(artist, album) from an MP3 file's tags, or (None, None)."""
    from mutagen import File  # the optional add-on
    try:
        tags = File(path, easy=True)
    except Exception:
        return None, None
    if not tags:
        return None, None

    def first(*keys):
        for key in keys:
            values = tags.get(key)
            if values and str(values[0]).strip():
                return str(values[0]).strip()
        return None

    return first("albumartist", "artist"), first("album")


def classify_tags(root, mp3_names, read_tags):
    for name in sorted(mp3_names)[:5]:  # try a few files in case the first is unreadable
        artist, album = read_tags(os.path.join(root, name))
        if artist:
            if artist.lower() in NOT_ARTISTS:
                return COMPILATION
            return artist, album or os.path.basename(root)
    return None


def classify_folder(root, music_root, fmt, mp3_names):
    if fmt["mode"] == "auto":
        return work_out_artist_album(root, music_root)
    if fmt["mode"] == "template":
        return classify_template(root, music_root, fmt["regexes"])
    return classify_tags(root, mp3_names, fmt["read_tags"])


def scan_folder(folder, fmt, progress=None, cancelled=None):
    """Walk the music folder and work out artist + album for every folder that
    holds MP3 files. Only folder names are read (or one track per folder in
    tag mode). Returns a dict with albums, compilations, unmatched, folders."""
    albums, compilations, unmatched, splits = {}, [], [], []
    folders = 0
    was_cancelled = False
    for root, _dirs, files in os.walk(folder):
        _dirs[:] = [d for d in _dirs if not d.startswith(".")]  # hidden folders
        if cancelled is not None and cancelled():
            was_cancelled = True
            break
        if "__macosx" in root.lower():
            continue  # junk left behind by zip files made on a Mac
        mp3_names = [f for f in files
                     if f.lower().endswith(".mp3") and not f.startswith(".")]
        if not mp3_names:
            continue
        folders += 1

        result = classify_folder(root, folder, fmt, mp3_names)
        if result is None:
            unmatched.append(root)
        elif result is COMPILATION:
            compilations.append(root)
        else:
            artist, album = result
            # Macs can store accented letters in two ways; use the usual one
            artist = unicodedata.normalize("NFC", artist)
            album = unicodedata.normalize("NFC", album)
            artist = clean_artist(artist)
            album = strip_artist_prefix(clean_album(album), artist)
            names = split_artists(artist)
            if len(names) == 1:
                add_album(albums, names[0], album)
            else:
                splits.append((names, album))

        if progress and folders % 50 == 0:
            progress(f"Scanning... {folders:,} music folders checked, "
                     f"{len(albums):,} artists so far")

    # Split releases: credit the artists you own elsewhere; if none, the first
    known = set(albums)
    for names, album in splits:
        for name in [n for n in names if n.lower() in known] or [names[0]]:
            add_album(albums, name, album)
    return {"albums": albums, "compilations": compilations, "unmatched": unmatched,
            "folders": folders, "cancelled": was_cancelled}


# ======================================================== database (shared)

def connect(db_path):
    return sqlite3.connect(db_path, timeout=30)


def ensure_schema(db_path):
    """Create anything missing, so a brand-new database works and an older one
    is upgraded. Your existing albums.txt is imported once as the starting
    'already have' list."""
    db = connect(db_path)
    try:
        db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT)")
        db.execute("""CREATE TABLE IF NOT EXISTS artists (
            name TEXT PRIMARY KEY, albums_owned INTEGER, status TEXT,
            mbid TEXT, mb_name TEXT, candidates TEXT)""")
        columns = {row[1] for row in db.execute("PRAGMA table_info(artists)")}
        for column, kind in (("rg_state", "TEXT"), ("owned_overlap", "INTEGER"),
                             ("last_checked", "TEXT")):
            if column not in columns:
                db.execute(f"ALTER TABLE artists ADD COLUMN {column} {kind}")
        db.execute("""CREATE TABLE IF NOT EXISTS release_groups (
            rgid TEXT PRIMARY KEY, mbid TEXT, title TEXT, rtype TEXT,
            first_release_date TEXT, first_seen TEXT)""")
        db.execute("CREATE INDEX IF NOT EXISTS rg_artist ON release_groups (mbid)")
        db.execute("""CREATE TABLE IF NOT EXISTS notifications (
            rgid TEXT PRIMARY KEY, mbid TEXT, artist TEXT, title TEXT,
            date TEXT, rtype TEXT, found_on TEXT, emailed INTEGER DEFAULT 0)""")
        note_columns = {row[1] for row in db.execute("PRAGMA table_info(notifications)")}
        if "emailed" not in note_columns:
            db.execute("ALTER TABLE notifications ADD COLUMN emailed INTEGER DEFAULT 0")

        fresh = db.execute("SELECT name FROM sqlite_master WHERE type='table' "
                           "AND name='owned_albums'").fetchone() is None
        db.execute("""CREATE TABLE IF NOT EXISTS owned_albums (
            artist TEXT COLLATE NOCASE, album TEXT COLLATE NOCASE,
            first_seen TEXT, last_seen TEXT, PRIMARY KEY (artist, album))""")
        if fresh:
            for artist, album in load_owned_pairs(
                    os.path.join(os.path.dirname(db_path), "albums.txt")):
                db.execute("INSERT OR IGNORE INTO owned_albums VALUES (?, ?, '', '')",
                           (artist, album))
        db.commit()
    finally:
        db.close()


def load_owned_pairs(albums_path):
    pairs = []
    if os.path.isfile(albums_path):
        with open(albums_path, encoding="utf-8") as f:
            for line in f:
                line = line.rstrip("\n")
                if " - " in line:
                    artist, album = line.split(" - ", 1)
                    pairs.append((artist.strip(), album.strip()))
    return pairs


def load_owned(db, folder):
    """{artist name in lowercase: [album titles]} from the saved collection."""
    owned = {}
    try:
        for artist, album in db.execute("SELECT artist, album FROM owned_albums"):
            owned.setdefault(artist.lower(), []).append(album)
    except sqlite3.OperationalError:
        pass
    if owned:
        return owned
    return load_owned_albums(os.path.join(folder, "albums.txt"))


def write_text_files(db, folder):
    """Keep artists.txt and albums.txt up to date for the command-line tools."""
    by_artist = {}
    for artist, album in db.execute(
            "SELECT artist, album FROM owned_albums "
            "ORDER BY artist COLLATE NOCASE, album COLLATE NOCASE"):
        by_artist.setdefault(artist, []).append(album)
    try:
        with open(os.path.join(folder, "artists.txt"), "w", encoding="utf-8") as f:
            for artist, titles in by_artist.items():
                f.write(f"{artist}  ({len(titles)} albums)\n")
        with open(os.path.join(folder, "albums.txt"), "w", encoding="utf-8") as f:
            for artist, titles in by_artist.items():
                for title in titles:
                    f.write(f"{artist}{SEPARATOR}{title}\n")
    except OSError:
        pass  # a read-only folder is not worth stopping for


def save_scan(db_path, result, remove_missing):
    """Add the scan to the saved collection. Returns what changed."""
    db = connect(db_path)
    try:
        stamp = datetime.datetime.now().isoformat()  # microseconds: scans never tie
        existing = {(a.lower(), b.lower())
                    for a, b in db.execute("SELECT artist, album FROM owned_albums")}
        tracked = {n.lower() for (n,) in db.execute("SELECT name FROM artists")}

        new_albums, new_artist_keys = [], set()
        for key, (display, titles) in result["albums"].items():
            for album in sorted(titles, key=str.lower):
                if (key, album.lower()) not in existing:
                    new_albums.append((display, album))
                    if key not in tracked:
                        new_artist_keys.add(key)
                db.execute("INSERT OR IGNORE INTO owned_albums VALUES (?, ?, ?, ?)",
                           (display, album, stamp, stamp))
                db.execute("UPDATE owned_albums SET last_seen=? WHERE artist=? AND album=?",
                           (stamp, display, album))

        removed = 0
        if remove_missing and not result["cancelled"]:
            removed = db.execute("DELETE FROM owned_albums WHERE last_seen < ?",
                                 (stamp,)).rowcount

        for artist, count in db.execute(
                "SELECT artist, COUNT(*) FROM owned_albums GROUP BY artist").fetchall():
            db.execute("UPDATE artists SET albums_owned=? WHERE lower(name)=lower(?)",
                       (count, artist))

        set_setting(db, "last_scan", stamp)
        write_text_files(db, os.path.dirname(db_path))
        totals = db.execute("SELECT COUNT(*), COUNT(DISTINCT artist) FROM owned_albums").fetchone()
        db.commit()
        return {"new_albums": new_albums, "new_artists": len(new_artist_keys),
                "removed": removed, "total_albums": totals[0], "total_artists": totals[1]}
    finally:
        db.close()


def untracked_artists(db):
    """Artists in your collection that have never been looked up: [(name, albums)]."""
    tracked = {n.lower() for (n,) in db.execute("SELECT name FROM artists")}
    rows = db.execute("SELECT artist, COUNT(*) FROM owned_albums GROUP BY artist").fetchall()
    return sorted(((a, c) for a, c in rows if a.lower() not in tracked),
                  key=lambda row: row[0].lower())


def artist_states(db):
    """Every artist with a plain-English state, for the Matching tab."""
    owned_rows = db.execute("SELECT artist, COUNT(*) FROM owned_albums GROUP BY artist").fetchall()
    owned_counts = {a.lower(): c for a, c in owned_rows}
    rows, seen = [], set()
    for name, owned, status, mb_name, rg_state, overlap in db.execute(
            "SELECT name, albums_owned, status, mb_name, rg_state, owned_overlap FROM artists"):
        seen.add(name.lower())
        count = owned_counts.get(name.lower(), owned or 0)
        if status == "ignored":
            state = "Ignored"
        elif status == "none":
            state = "Not found"
        elif status == "review":
            state = "Ambiguous"
        elif status == "matched":
            state = "Check match" if (rg_state == "done" and overlap == 0 and count >= 2) else "Matched"
        else:
            state = "New"
        rows.append({"name": name, "owned": count, "state": state, "mb_name": mb_name or ""})
    for artist, count in owned_rows:
        if artist.lower() not in seen:
            rows.append({"name": artist, "owned": count, "state": "New", "mb_name": ""})
    rows.sort(key=lambda r: r["name"].lower())
    return rows


def save_artist_row(db, name, owned_count, status, mbid=None, mb_name=None,
                    candidates=None, rg_state=None, overlap=None):
    """Write (or replace) one artist's matching result."""
    old = db.execute("SELECT mbid FROM artists WHERE name=?", (name,)).fetchone()
    db.execute(
        "INSERT OR REPLACE INTO artists "
        "(name, albums_owned, status, mbid, mb_name, candidates, rg_state, owned_overlap) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (name, owned_count, status, mbid, mb_name, json.dumps(candidates or []),
         rg_state, overlap))
    if old and old[0] and old[0] != mbid:  # tidy up the release list of a replaced match
        db.execute("DELETE FROM release_groups WHERE mbid=? AND "
                   "NOT EXISTS (SELECT 1 FROM artists WHERE mbid=?)", (old[0], old[0]))
    db.commit()


# ============================================================== MusicBrainz

SEARCH_URL = "https://musicbrainz.org/ws/2/artist/"
RG_URL = "https://musicbrainz.org/ws/2/release-group/"
PAUSE_SECONDS = 1.1   # MusicBrainz allows about one request per second
MAX_PAGES = 5         # 100 releases per page


def mb_get(url, user_agent):
    request = urllib.request.Request(
        url, headers={"User-Agent": user_agent, "Accept": "application/json"})
    last_error = None
    for attempt in range(4):
        try:
            with urllib.request.urlopen(request, timeout=30,
                                        context=make_ssl_context()) as response:
                return json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as error:
            last_error = error
            if error.code in (429, 503):  # "slow down"
                time.sleep(5 * (attempt + 1))
                continue
            raise
        except urllib.error.URLError as error:
            last_error = error
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"gave up after several tries: {last_error}")


def lucene_quote(text):
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def name_variants(name):
    """'Cope, Julian' -> also 'Julian Cope';  'Beatles, The' -> 'The Beatles'."""
    variants = [name]
    parts = name.split(", ")
    if len(parts) == 2 and parts[0] and parts[1]:
        if parts[1].strip().lower() == "the":
            variants.append("The " + parts[0].strip())
        else:
            variants.append(parts[1].strip() + " " + parts[0].strip())
    return variants


def build_query(name):
    variants = name_variants(name)
    if not name.lower().startswith("the "):
        variants.append("The " + name)
    return "artist:(" + " OR ".join(lucene_quote(v) for v in variants) + ")"


def build_loose_query(text):
    """Every word must appear, in any order, ignoring punctuation."""
    words = re.findall(r"\w+", text or "")
    if not words:
        return None
    return "artist:(" + " AND ".join(lucene_quote(w) for w in words) + ")"


def search_artists(query, user_agent, limit=10):
    params = urllib.parse.urlencode({"query": query, "fmt": "json", "limit": str(limit)})
    data = mb_get(SEARCH_URL + "?" + params, user_agent)
    time.sleep(PAUSE_SECONDS)
    return data.get("artists", [])


def fetch_release_groups(mbid, user_agent):
    groups, offset = [], 0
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


def store_release_groups(db, mbid, groups):
    today = datetime.date.today().isoformat()
    for g in groups:
        rtype = g.get("primary-type") or ""
        secondary = g.get("secondary-types") or []
        if secondary:
            rtype += "+" + "+".join(secondary)
        db.execute("INSERT OR IGNORE INTO release_groups VALUES (?, ?, ?, ?, ?, ?)",
                   (g.get("id"), mbid, g.get("title", ""), rtype,
                    g.get("first-release-date", ""), today))
    db.commit()


def count_overlap(owned_titles, groups):
    """How many of your albums appear in this list of MusicBrainz releases?"""
    theirs = {squash(g.get("title", "")) for g in groups}
    theirs.discard("")
    found = 0
    for title in owned_titles:
        mine = squash(title)
        if not mine:
            continue
        if mine in theirs:
            found += 1
        elif len(mine) >= 6 and any(len(t) >= 6 and (t.startswith(mine) or mine.startswith(t))
                                    for t in theirs):
            found += 1
    return found


def exact_matches(name, results):
    """Results whose name equals the artist's name, ignoring 'The', accents,
    punctuation, spaces and 'Last, First' order."""
    wanted = {squash(v) for v in name_variants(name)}
    wanted.discard("")
    return [r for r in results if squash(r.get("name", "")) in wanted]


def summarise(result):
    return {"id": result.get("id"), "name": result.get("name"),
            "country": result.get("country", ""),
            "disambiguation": result.get("disambiguation", ""),
            "score": result.get("score", 0)}


def decide(name, results):
    """(status, mbid, mb_name, candidates): matched / review / none."""
    candidates = [summarise(r) for r in results]
    if not results:
        return "none", None, None, candidates
    exact = exact_matches(name, results)
    if len(exact) == 1:
        return "matched", exact[0]["id"], exact[0]["name"], []
    return "review", None, None, candidates


def match_one(db, user_agent, name, owned_titles):
    """Find one artist on MusicBrainz, download their releases and save the
    result. Returns 'matched', 'resolved', 'review' or 'none'."""
    count = len(owned_titles)
    results = search_artists(build_query(name), user_agent, 6)
    if not exact_matches(name, results):  # nothing by name? try a looser search
        loose = build_loose_query(name)
        extra = search_artists(loose, user_agent, 10) if loose else []
        seen = {r.get("id") for r in results}
        results = results + [r for r in extra if r.get("id") not in seen]

    status, mbid, mb_name, candidates = decide(name, results)
    if status == "matched":
        groups = fetch_release_groups(mbid, user_agent)
        store_release_groups(db, mbid, groups)
        save_artist_row(db, name, count, "matched", mbid, mb_name, None,
                        "done", count_overlap(owned_titles, groups))
        return "matched"

    if status == "review":  # several bands share the name: use the albums you own
        exact = exact_matches(name, candidates)
        strict = bool(exact)
        to_check = exact[:6] if strict else candidates[:3]
        scored = []
        for candidate in to_check:
            groups = fetch_release_groups(candidate["id"], user_agent)
            scored.append((count_overlap(owned_titles, groups), candidate, groups))
        scored.sort(key=lambda item: item[0], reverse=True)
        best = scored[0][0] if scored else 0
        runner_up = scored[1][0] if len(scored) > 1 else -1
        needed = 1 if strict else min(2, max(1, count))
        if scored and best >= needed and best > runner_up:
            _score, chosen, groups = scored[0]
            store_release_groups(db, chosen["id"], groups)
            save_artist_row(db, name, count, "matched", chosen["id"], chosen["name"],
                            None, "done", best)
            return "resolved"
        save_artist_row(db, name, count, "review", None, None, candidates, "unresolved", best)
        return "review"

    save_artist_row(db, name, count, "none", None, None, candidates)
    return "none"


def assign_match(db_path, name, owned_titles, mbid, mb_name, user_agent):
    """You chose a match by hand: save it and download its releases now.
    Returns (number of releases, how many of your albums were found)."""
    db = connect(db_path)
    try:
        groups = fetch_release_groups(mbid, user_agent)
        store_release_groups(db, mbid, groups)
        score = count_overlap(owned_titles, groups)
        save_artist_row(db, name, len(owned_titles), "matched", mbid, mb_name,
                        None, "done", score)
        return len(groups), score
    finally:
        db.close()


def ignore_artist(db_path, name, owned_count):
    db = connect(db_path)
    try:
        save_artist_row(db, name, owned_count, "ignored")
    finally:
        db.close()



# ============================================================ email helpers

def load_email_settings(db):
    """Saved email settings as a dict of form values (older Gmail setups included)."""
    values = {key: get_setting(db, key) for key in EMAIL_KEYS}
    if not values["smtp_host"]:
        old_address = get_setting(db, "gmail_address")
        if old_address:  # set up earlier with the command-line version
            values.update(smtp_provider="Gmail", smtp_host="smtp.gmail.com",
                          smtp_port="465", smtp_security="ssl", smtp_username=old_address,
                          smtp_password=get_setting(db, "gmail_app_password") or "")
    return values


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


def smtp_send(config, subject, body):
    """Send one email. config needs: host, port, security, username, password,
    to, sender. Returns (ok, problem)."""
    message = EmailMessage()
    message["From"] = config["sender"] or config["username"]
    recipients, _unusable = parse_recipients(config["to"])
    if not recipients:
        recipients = [config["username"]]  # blank or unusable: send to yourself
    message["To"] = ", ".join(recipients)
    message["Subject"] = subject
    message.set_content(body)
    try:
        context = make_ssl_context()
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


# ================================================================== window

class App:
    def __init__(self, root, db_path):
        ensure_schema(db_path)
        self.root = root
        self.db_path = db_path
        self.scanning = False
        self.matching = False
        self.cancel_event = threading.Event()
        self.rows = []
        self.filtered = []
        self.sort_col = "date"
        self.sort_reverse = True
        self.email_queue = queue.Queue()

        root.title("Music Release Tracker")
        root.geometry("1240x800")
        root.minsize(1000, 660)
        self.bold_font = tkfont.nametofont("TkDefaultFont").copy()
        self.bold_font.configure(weight="bold")

        self.summary = ttk.Label(root, text="", padding=(10, 6))
        self.summary.pack(fill="x")

        self.notebook = ttk.Notebook(root)
        self.notebook.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.releases_tab = ttk.Frame(self.notebook, padding=8)
        self.collection_tab = ttk.Frame(self.notebook, padding=12)
        self.matching_tab = ttk.Frame(self.notebook, padding=10)
        self.alerts_tab = ttk.Frame(self.notebook, padding=14)
        self.email_tab = ttk.Frame(self.notebook, padding=14)
        self.notebook.add(self.releases_tab, text="  Releases  ")
        self.notebook.add(self.collection_tab, text="  Collection  ")
        self.notebook.add(self.matching_tab, text="  Matching  ")
        self.notebook.add(self.alerts_tab, text="  Alert rules  ")
        self.notebook.add(self.email_tab, text="  Email  ")

        self.build_releases_tab()
        self.build_collection_tab()
        self.build_matching_tab()
        self.build_alerts_tab()
        self.build_email_tab()
        self.reload()
        self.refresh_matching()
        self.update_match_buttons()

        db = connect(self.db_path)
        try:
            auto_folder = (get_setting(db, "scan_on_start") == "1"
                           and get_setting(db, "collection_folder"))
        finally:
            db.close()
        if auto_folder and os.path.isdir(auto_folder):
            root.after(800, self.start_scan)

    # --------------------------------------------------------- releases tab

    def build_releases_tab(self):
        tab = self.releases_tab
        spec = default_spec(self.current_rules())

        self.mode_var = tk.StringVar(value=spec["mode"])
        self.year_var = tk.StringVar(value=str(spec["year"]))
        self.days_var = tk.StringVar(value=str(spec["days"]))
        self.view_var = tk.StringVar(value=VIEW_LABELS[0])
        self.type_vars = {t: tk.BooleanVar(value=t in spec["types"]) for t in PRIMARY_CHOICES}
        self.hide_vars = {t: tk.BooleanVar(value=t in spec["hide"]) for t in SECONDARY_CHOICES}
        self.text_var = tk.StringVar(value="")
        self.owned_var = tk.StringVar(value=OWNED_LABELS[0])
        self.announced_var = tk.BooleanVar(value=False)

        box = ttk.LabelFrame(tab, text="Filters", padding=8)
        box.pack(fill="x")

        # Row 1: date window and upcoming / released
        row1 = ttk.Frame(box)
        row1.pack(fill="x", pady=2)
        ttk.Label(row1, text="Released:", width=9).pack(side="left")
        ttk.Radiobutton(row1, text="From year", variable=self.mode_var, value="year",
                        command=self.apply).pack(side="left")
        year_entry = ttk.Entry(row1, textvariable=self.year_var, width=6)
        year_entry.pack(side="left", padx=(2, 14))
        ttk.Radiobutton(row1, text="In the last", variable=self.mode_var, value="days",
                        command=self.apply).pack(side="left")
        days_entry = ttk.Entry(row1, textvariable=self.days_var, width=5)
        days_entry.pack(side="left", padx=2)
        ttk.Label(row1, text="days").pack(side="left", padx=(0, 14))
        ttk.Radiobutton(row1, text="Any date", variable=self.mode_var, value="any",
                        command=self.apply).pack(side="left", padx=(0, 20))
        ttk.Label(row1, text="View:").pack(side="left")
        view_box = ttk.Combobox(row1, textvariable=self.view_var, values=VIEW_LABELS,
                                state="readonly", width=21)
        view_box.pack(side="left", padx=4)
        view_box.bind("<<ComboboxSelected>>", lambda event: self.apply())
        for entry in (year_entry, days_entry):
            entry.bind("<Return>", lambda event: self.apply())

        # Row 2: quick presets
        row2 = ttk.Frame(box)
        row2.pack(fill="x", pady=2)
        ttk.Label(row2, text="Quick:", width=9).pack(side="left")
        for label, mode, value in (("Last 14 days", "days", 14), ("Last 30 days", "days", 30),
                                   ("Last 12 months", "days", 365), ("Since 2010", "year", 2010),
                                   ("Everything", "any", 0)):
            ttk.Button(row2, text=label,
                       command=lambda m=mode, v=value: self.preset(m, v)).pack(side="left", padx=2)
        ttk.Button(row2, text="Upcoming only", command=self.preset_upcoming).pack(side="left", padx=(14, 2))

        # Row 3: types
        row3 = ttk.Frame(box)
        row3.pack(fill="x", pady=2)
        ttk.Label(row3, text="Types:", width=9).pack(side="left")
        for name in PRIMARY_CHOICES:
            ttk.Checkbutton(row3, text=name, variable=self.type_vars[name],
                            command=self.apply).pack(side="left", padx=(0, 8))

        # Row 4: hidden kinds
        row4 = ttk.Frame(box)
        row4.pack(fill="x", pady=2)
        ttk.Label(row4, text="Hide:", width=9).pack(side="left")
        for name in SECONDARY_CHOICES:
            ttk.Checkbutton(row4, text=name, variable=self.hide_vars[name],
                            command=self.apply).pack(side="left", padx=(0, 8))

        # Row 5: search, owned, announced
        row5 = ttk.Frame(box)
        row5.pack(fill="x", pady=2)
        ttk.Label(row5, text="Search:", width=9).pack(side="left")
        search = ttk.Entry(row5, textvariable=self.text_var, width=26)
        search.pack(side="left", padx=(0, 14))
        search.bind("<Return>", lambda event: self.apply())
        ttk.Label(row5, text="Owned:").pack(side="left")
        owned_box = ttk.Combobox(row5, textvariable=self.owned_var, values=OWNED_LABELS,
                                 state="readonly", width=20)
        owned_box.pack(side="left", padx=(4, 14))
        owned_box.bind("<<ComboboxSelected>>", lambda event: self.apply())
        ttk.Checkbutton(row5, text="Only ones the checker announced",
                        variable=self.announced_var, command=self.apply).pack(side="left")

        # Buttons
        row6 = ttk.Frame(box)
        row6.pack(fill="x", pady=(6, 0))
        ttk.Button(row6, text="Apply filters", command=self.apply).pack(side="left")
        ttk.Button(row6, text="Reset", command=self.reset).pack(side="left", padx=6)
        ttk.Button(row6, text="Refresh data", command=self.reload).pack(side="left")
        ttk.Button(row6, text="Export to CSV...", command=self.export_csv).pack(side="right")
        ttk.Button(row6, text="Open on MusicBrainz", command=self.open_selected).pack(side="right", padx=6)

        # Table
        table = ttk.Frame(tab)
        table.pack(fill="both", expand=True, pady=(8, 0))
        columns = ("date", "status", "artist", "title", "type", "owned", "found")
        headings = {"date": "Released", "status": "Status", "artist": "Artist", "title": "Title",
                    "type": "Type", "owned": "Own it?", "found": "Found on"}
        widths = {"date": 90, "status": 80, "artist": 220, "title": 360,
                  "type": 110, "owned": 70, "found": 90}
        self.tree = ttk.Treeview(table, columns=columns, show="headings", selectmode="browse")
        for col in columns:
            self.tree.heading(col, text=headings[col], command=lambda c=col: self.sort_by(c))
            self.tree.column(col, width=widths[col], anchor="w")
        scroll = ttk.Scrollbar(table, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.tree.tag_configure("upcoming", foreground="#0b6b3a", background="#eef8f1")
        self.tree.tag_configure("header", background="#dce6f5", font=self.bold_font)
        self.tree.bind("<Double-1>", lambda event: self.open_selected())

        self.status = ttk.Label(tab, text="", padding=(0, 6))
        self.status.pack(fill="x")

    def current_rules(self):
        db = sqlite3.connect(self.db_path)
        try:
            return load_rules(db)
        finally:
            db.close()

    def read_spec(self):
        try:
            year = int(self.year_var.get().strip() or "0")
            days = int(self.days_var.get().strip() or "0")
        except ValueError:
            self.status.configure(text="The year and the number of days must be whole numbers.")
            return None
        return {
            "mode": self.mode_var.get(), "year": year, "days": days,
            "view": VIEW_VALUES.get(self.view_var.get(), "both"),
            "types": {t for t, v in self.type_vars.items() if v.get()},
            "hide": {t for t, v in self.hide_vars.items() if v.get()},
            "text": self.text_var.get(),
            "owned": OWNED_VALUES.get(self.owned_var.get(), "any"),
            "announced": self.announced_var.get(),
        }

    def set_spec(self, spec):
        self.mode_var.set(spec["mode"])
        self.year_var.set(str(spec["year"]))
        self.days_var.set(str(spec["days"]))
        labels = {value: label for label, value in VIEW_VALUES.items()}
        self.view_var.set(labels.get(spec["view"], VIEW_LABELS[0]))
        for name, var in self.type_vars.items():
            var.set(name in spec["types"])
        for name, var in self.hide_vars.items():
            var.set(name in spec["hide"])
        self.text_var.set(spec["text"])
        self.owned_var.set(OWNED_LABELS[0])
        self.announced_var.set(spec["announced"])

    def preset(self, mode, value):
        self.mode_var.set(mode)
        if mode == "days":
            self.days_var.set(str(value))
        elif mode == "year":
            self.year_var.set(str(value))
        self.apply()

    def preset_upcoming(self):
        self.mode_var.set("any")
        self.view_var.set(VIEW_LABELS[2])
        self.apply()

    def reset(self):
        self.set_spec(default_spec(self.current_rules()))
        self.apply()

    def sort_by(self, column):
        if column == self.sort_col:
            self.sort_reverse = not self.sort_reverse
        else:
            self.sort_col = column
            self.sort_reverse = column in ("date", "status", "found")
        self.apply()

    def apply(self):
        spec = self.read_spec()
        if spec is None:
            return
        today = datetime.date.today()
        matches = apply_filters(self.rows, spec, today)
        upcoming = [r for r in matches if is_upcoming(r, today)]
        released = [r for r in matches if not is_upcoming(r, today)]

        key = SORT_KEYS[self.sort_col]
        released.sort(key=key, reverse=self.sort_reverse)
        # For dates, show the soonest upcoming release first
        upcoming_reverse = (not self.sort_reverse) if self.sort_col in ("date", "status") \
            else self.sort_reverse
        upcoming.sort(key=key, reverse=upcoming_reverse)
        self.filtered = upcoming + released

        self.tree.delete(*self.tree.get_children())
        sections = spec["view"] == "both" and bool(upcoming)
        if sections:
            self.tree.insert("", "end", iid="hdr_up", tags=("header",), values=(
                "", "", "", f"UPCOMING - not yet released ({len(upcoming):,})", "", "", ""))
        for r in upcoming:
            self.insert_row(r, "Upcoming", ("upcoming",))
        if sections and released:
            self.tree.insert("", "end", iid="hdr_rel", tags=("header",), values=(
                "", "", "", f"RELEASED ({len(released):,})", "", "", ""))
        for r in released[:MAX_ROWS_SHOWN]:
            self.insert_row(r, "Released" if r.start else "", ())

        message = f"{len(upcoming):,} upcoming, {len(released):,} released"
        if len(released) > MAX_ROWS_SHOWN:
            message += f" (showing the first {MAX_ROWS_SHOWN:,} released; narrow the filters or use Export)"
        message += f"  -  {len(self.rows):,} saved in total.  Double-click a row to open it on MusicBrainz."
        self.status.configure(text=message)

    def insert_row(self, r, status, tags):
        self.tree.insert("", "end", iid=r.rgid, tags=tags, values=(
            r.date or "?", status, r.artist, r.title, r.rtype or "-",
            "Yes" if r.owned else "", r.first_seen))

    def reload(self):
        try:
            self.rows, stats = load_catalogue(self.db_path)
        except (ValueError, sqlite3.Error) as error:
            messagebox.showerror("Can't read the database", str(error))
            self.rows, stats = [], {"releases": 0, "artists": 0, "last_checked": None}
        self.summary.configure(text=(
            f"{stats['releases']:,} releases from {stats['artists']:,} tracked artists    |    "
            f"last check: {stats['last_checked'] or 'not yet'}    |    {self.db_path}"))
        self.apply()

    def open_selected(self):
        selected = self.tree.focus()
        if selected and not selected.startswith("hdr_"):
            webbrowser.open(f"https://musicbrainz.org/release-group/{selected}")

    def export_csv(self):
        if not self.filtered:
            messagebox.showinfo("Nothing to export", "No releases match the current filters.")
            return
        path = filedialog.asksaveasfilename(
            title="Save as", defaultextension=".csv", initialfile="releases.csv",
            filetypes=[("CSV (opens in Excel)", "*.csv")])
        if not path:
            return
        today = datetime.date.today()
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(["Released", "Status", "Artist", "Title", "Type",
                                 "In my collection", "Found on", "MusicBrainz link"])
                for r in self.filtered:
                    status = "Upcoming" if is_upcoming(r, today) else ("Released" if r.start else "")
                    writer.writerow([r.date, status, r.artist, r.title, r.rtype,
                                     "Yes" if r.owned else "No", r.first_seen,
                                     f"https://musicbrainz.org/release-group/{r.rgid}"])
        except OSError as error:
            messagebox.showerror("Could not save", str(error))
            return
        messagebox.showinfo("Saved", f"{len(self.filtered):,} releases saved to:\n{path}")

    # ------------------------------------------------------ alert rules tab

    def build_alerts_tab(self):
        tab = self.alerts_tab
        rules = self.current_rules()

        ttk.Label(tab, wraplength=900, justify="left", text=(
            "These rules decide which new releases the daily checker announces and puts in "
            "your weekly email. They are separate from the filters on the Releases tab, "
            "which only change what you see here. The checker reads these rules each time it runs."
        )).grid(row=0, column=0, columnspan=4, sticky="w", pady=(0, 14))

        self.a_year = tk.StringVar(value=rules["alert_from_year"])
        self.a_days = tk.StringVar(value=rules["alert_recent_days"])
        self.a_email_days = tk.StringVar(value=rules["alert_email_days"])
        self.a_send_empty = tk.BooleanVar(value=rules["alert_send_empty"] == "1")
        self.a_upcoming = tk.BooleanVar(value=rules["alert_upcoming"] == "1")
        self.a_now_out = tk.BooleanVar(value=rules["alert_now_out"] == "1")
        types = csv_set(rules["alert_types"])
        hidden = csv_set(rules["alert_exclude"])
        self.a_types = {t: tk.BooleanVar(value=t in types) for t in PRIMARY_CHOICES}
        self.a_hide = {t: tk.BooleanVar(value=t in hidden) for t in SECONDARY_CHOICES}

        ttk.Label(tab, text="Only releases from year:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.a_year, width=7).grid(row=1, column=1, sticky="w")
        ttk.Label(tab, text="(this year or later)").grid(row=1, column=2, sticky="w", padx=8)

        ttk.Label(tab, text="Only if released within:").grid(row=2, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.a_days, width=7).grid(row=2, column=1, sticky="w")
        ttk.Label(tab, text="days of today (0 = no limit). Stops old albums that were only "
                            "just added to MusicBrainz from looking new."
                  ).grid(row=2, column=2, columnspan=2, sticky="w", padx=8)

        ttk.Label(tab, text="Announce these types:").grid(row=3, column=0, sticky="nw", pady=8)
        type_box = ttk.Frame(tab)
        type_box.grid(row=3, column=1, columnspan=3, sticky="w", pady=4)
        for name in PRIMARY_CHOICES:
            ttk.Checkbutton(type_box, text=name, variable=self.a_types[name]).pack(side="left", padx=(0, 10))

        ttk.Label(tab, text="Never announce:").grid(row=4, column=0, sticky="nw", pady=8)
        hide_box = ttk.Frame(tab)
        hide_box.grid(row=4, column=1, columnspan=3, sticky="w", pady=4)
        for name in SECONDARY_CHOICES:
            ttk.Checkbutton(hide_box, text=name, variable=self.a_hide[name]).pack(side="left", padx=(0, 10))

        ttk.Checkbutton(tab, text="Also announce upcoming releases (future-dated); they get their "
                                  "own section in the email",
                        variable=self.a_upcoming).grid(row=5, column=0, columnspan=4, sticky="w", pady=4)

        ttk.Checkbutton(tab, text="Tell me when a release I was told was upcoming has come out "
                                  "(a 'NOW OUT' section in the email)",
                        variable=self.a_now_out).grid(row=6, column=0, columnspan=4, sticky="w", pady=4)

        ttk.Label(tab, text="Send the email every:").grid(row=7, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.a_email_days, width=7).grid(row=7, column=1, sticky="w")
        ttk.Label(tab, text="days").grid(row=7, column=2, sticky="w", padx=8)

        ttk.Checkbutton(tab, text="Also send an email when there is nothing new",
                        variable=self.a_send_empty).grid(row=8, column=0, columnspan=3, sticky="w", pady=4)

        ttk.Button(tab, text="Save alert rules", command=self.save_rules).grid(
            row=9, column=0, sticky="w", pady=(16, 0))
        self.alert_status = ttk.Label(tab, text="")
        self.alert_status.grid(row=9, column=1, columnspan=3, sticky="w", padx=8, pady=(16, 0))

        ttk.Separator(tab, orient="horizontal").grid(row=10, column=0, columnspan=4,
                                                      sticky="ew", pady=(22, 10))
        ttk.Label(tab, text="Automatic daily check:").grid(row=11, column=0, sticky="w")
        auto = ttk.Frame(tab)
        auto.grid(row=11, column=1, columnspan=3, sticky="w")
        ttk.Button(auto, text="Turn on", command=lambda: self.set_schedule(True)).pack(side="left")
        ttk.Button(auto, text="Turn off", command=lambda: self.set_schedule(False)).pack(side="left", padx=6)
        self.schedule_status = ttk.Label(tab, wraplength=900, justify="left", text=(
            "Checks about 500 artists a day in the background (so every artist is covered "
            "about once a week) and sends the update email when it is due. Your Mac runs it "
            "at 12:00, or when it next wakes up if it was asleep then. If you move the app "
            "to another folder, press Turn on again."))
        self.schedule_status.grid(row=12, column=0, columnspan=4, sticky="w", pady=(6, 0))

    def set_schedule(self, turn_on):
        if checker is None:
            self.schedule_status.configure(text="The checker program (check_new_releases.py) "
                                                "was not found next to this program.")
            return
        self.schedule_status.configure(text="Working...")
        action = checker.schedule_task if turn_on else checker.unschedule_task

        def done(result, error):
            if error is not None:
                self.schedule_status.configure(text=f"That did not work: {error}")
            else:
                self.schedule_status.configure(text=result[1])

        self.run_bg(lambda report: action(), done)

    def save_rules(self):
        try:
            year = int(self.a_year.get().strip())
            days = int(self.a_days.get().strip() or "0")
            email_days = int(self.a_email_days.get().strip())
            if year < 1900 or days < 0 or email_days < 1:
                raise ValueError
        except ValueError:
            messagebox.showerror("Check the numbers",
                                 "Year must be like 2011, days must be 0 or more, "
                                 "and the email interval must be at least 1.")
            return
        db = sqlite3.connect(self.db_path)
        try:
            set_setting(db, "alert_from_year", year)
            set_setting(db, "alert_recent_days", days)
            set_setting(db, "alert_types", ",".join(t for t, v in self.a_types.items() if v.get()))
            set_setting(db, "alert_exclude", ",".join(t for t, v in self.a_hide.items() if v.get()))
            set_setting(db, "alert_upcoming", "1" if self.a_upcoming.get() else "0")
            set_setting(db, "alert_now_out", "1" if self.a_now_out.get() else "0")
            set_setting(db, "alert_email_days", email_days)
            set_setting(db, "alert_send_empty", "1" if self.a_send_empty.get() else "0")
        finally:
            db.close()
        self.alert_status.configure(text="Saved. The next check will use these rules.")

    # ------------------------------------------------------ background work

    def run_bg(self, work, done, progress=None):
        """Run work(report) in a thread so the window stays responsive.
        done(result, error) is called in the window when it finishes."""
        messages = queue.Queue()

        def target():
            try:
                messages.put(("done", work(lambda text: messages.put(("progress", text)))))
            except Exception as error:
                messages.put(("error", error))

        def poll():
            while True:
                try:
                    kind, payload = messages.get_nowait()
                except queue.Empty:
                    self.root.after(150, poll)
                    return
                if kind == "progress":
                    if progress:
                        progress(payload)
                elif kind == "done":
                    done(payload, None)
                    return
                else:
                    done(None, payload)
                    return

        threading.Thread(target=target, daemon=True).start()
        self.root.after(150, poll)

    def ensure_user_agent(self):
        """MusicBrainz asks programs to identify themselves; ask once."""
        db = connect(self.db_path)
        try:
            contact = get_setting(db, "contact")
            if not contact or "@" not in contact:
                contact = None
                prompt = ("MusicBrainz asks programs to identify themselves with a contact "
                          "address, so they can get in touch if something goes wrong.\n"
                          "Type your email address (it is only sent to MusicBrainz and saved "
                          "on this computer):")
                for _attempt in range(3):
                    answer = simpledialog.askstring("MusicBrainz contact", prompt, parent=self.root)
                    if not answer or not answer.strip():
                        return None  # cancelled
                    if "@" in answer and "." in answer.split("@")[-1]:
                        contact = answer.strip()
                        break
                    prompt = "That doesn't look like an email address. Please try again:"
                if not contact:
                    return None
                set_setting(db, "contact", contact)
        finally:
            db.close()
        return f"MusicReleaseTracker/0.1 ( {contact} )"

    def refresh_everything(self):
        self.reload()
        self.refresh_matching()
        self.update_match_buttons()

    # -------------------------------------------------------- collection tab

    def make_list(self, notebook, title, headings, widths):
        frame = ttk.Frame(notebook)
        columns = tuple(f"c{i}" for i in range(len(headings)))
        tree = ttk.Treeview(frame, columns=columns, show="headings")
        for column, heading, width in zip(columns, headings, widths):
            tree.heading(column, text=heading)
            tree.column(column, width=width, anchor="w")
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        notebook.add(frame, text=title)
        return tree

    def fill_list(self, tree, rows, cap=5000):
        tree.delete(*tree.get_children())
        for row in rows[:cap]:
            tree.insert("", "end", values=row)

    def build_collection_tab(self):
        tab = self.collection_tab
        db = connect(self.db_path)
        try:
            folder = get_setting(db, "collection_folder") or ""
            layout = get_setting(db, "collection_format") or FORMAT_LABELS[0]
            pattern = get_setting(db, "collection_pattern") or "{artist} - {album}"
            remove = get_setting(db, "scan_remove_missing") == "1"
            on_start = get_setting(db, "scan_on_start") == "1"
            last_scan = get_setting(db, "last_scan")
        finally:
            db.close()
        if layout not in FORMAT_LABELS:
            layout = FORMAT_LABELS[0]

        self.folder_var = tk.StringVar(value=folder)
        self.format_var = tk.StringVar(value=layout)
        self.pattern_var = tk.StringVar(value=pattern)
        self.remove_var = tk.BooleanVar(value=remove)
        self.on_start_var = tk.BooleanVar(value=on_start)

        tab.columnconfigure(1, weight=1)
        tab.rowconfigure(9, weight=1)

        ttk.Label(tab, wraplength=1050, justify="left", text=(
            "Choose the folder that holds your MP3 collection and tell the program how your "
            "folders are named. Each scan updates your 'already have' list, so you can "
            "come back and rescan whenever you add music.")
                  ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 10))

        ttk.Label(tab, text="Music folder:").grid(row=1, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.folder_var).grid(row=1, column=1, sticky="ew", padx=6)
        ttk.Button(tab, text="Browse...", command=self.browse_folder).grid(row=1, column=2, sticky="w")

        ttk.Label(tab, text="Folder layout:").grid(row=2, column=0, sticky="w", pady=4)
        layout_box = ttk.Combobox(tab, textvariable=self.format_var, values=FORMAT_LABELS,
                                  state="readonly")
        layout_box.grid(row=2, column=1, sticky="ew", padx=6)
        layout_box.bind("<<ComboboxSelected>>", lambda event: self.format_changed())

        ttk.Label(tab, text="Custom pattern:").grid(row=3, column=0, sticky="w", pady=4)
        self.pattern_entry = ttk.Entry(tab, textvariable=self.pattern_var)
        self.pattern_entry.grid(row=3, column=1, sticky="ew", padx=6)

        self.format_help = ttk.Label(tab, wraplength=1050, justify="left", text="")
        self.format_help.grid(row=4, column=1, columnspan=2, sticky="w", padx=6, pady=(0, 6))

        options = ttk.Frame(tab)
        options.grid(row=5, column=1, columnspan=2, sticky="w", padx=6)
        ttk.Checkbutton(options, text="Also remove albums that are no longer in the folder",
                        variable=self.remove_var).pack(side="left", padx=(0, 18))
        ttk.Checkbutton(options, text="Rescan automatically when the app opens",
                        variable=self.on_start_var).pack(side="left")

        buttons = ttk.Frame(tab)
        buttons.grid(row=6, column=0, columnspan=3, sticky="w", pady=(10, 2))
        self.scan_button = ttk.Button(buttons, text="Scan now", command=self.start_scan)
        self.scan_button.pack(side="left")
        self.cancel_button = ttk.Button(buttons, text="Cancel", command=self.cancel_scan,
                                        state="disabled")
        self.cancel_button.pack(side="left", padx=6)
        self.progress = ttk.Progressbar(buttons, mode="indeterminate", length=220)
        self.progress.pack(side="left", padx=10)

        shown_scan = last_scan.replace("T", " ")[:16] if last_scan else "never"
        self.scan_status = ttk.Label(tab, text=f"Last scan: {shown_scan}")
        self.scan_status.grid(row=7, column=0, columnspan=3, sticky="w", pady=2)
        self.scan_summary = ttk.Label(tab, text="", wraplength=1050, justify="left")
        self.scan_summary.grid(row=8, column=0, columnspan=3, sticky="w", pady=2)

        self.scan_results = ttk.Notebook(tab)
        self.scan_results.grid(row=9, column=0, columnspan=3, sticky="nsew", pady=6)
        self.new_tree = self.make_list(self.scan_results, "New albums since the last scan",
                                       ("Artist", "Album"), (300, 520))
        self.unrec_tree = self.make_list(self.scan_results, "Folders not recognised",
                                         ("Folder",), (900,))
        self.aside_tree = self.make_list(self.scan_results, "Set aside (compilations)",
                                         ("Folder",), (900,))

        bottom = ttk.Frame(tab)
        bottom.grid(row=10, column=0, columnspan=3, sticky="w", pady=(4, 0))
        self.collection_match_button = ttk.Button(
            bottom, text="Match new artists", command=self.match_new_artists)
        self.collection_match_button.pack(side="left")
        self.match_note = ttk.Label(
            bottom, text="  Looks up artists you have never searched for, and downloads their releases.")
        self.match_note.pack(side="left")
        self.format_changed()

    def browse_folder(self):
        start = self.folder_var.get().strip()
        chosen = filedialog.askdirectory(
            title="Choose your music folder", mustexist=True,
            initialdir=start if start and os.path.isdir(start) else None)
        if chosen:
            self.folder_var.set(os.path.normpath(chosen))

    def current_format_entry(self):
        for entry in FORMATS:
            if entry[0] == self.format_var.get():
                return entry
        return FORMATS[0]

    def format_changed(self):
        label, mode, pattern, example = self.current_format_entry()
        self.pattern_entry.configure(state="normal" if mode == "custom" else "disabled")
        if mode == "auto":
            text = AUTO_HELP
        elif mode == "template":
            text = (f"Pattern: {pattern}   Example: a folder called  {example}  "
                    "is read as artist Boris, album Feedbacker.")
        elif mode == "tags":
            text = TAGS_HELP
        else:
            text = CUSTOM_HELP
        self.format_help.configure(text=text)

    def build_format(self):
        """The chosen layout, ready for scanning (or None, after saying why not)."""
        _label, mode, pattern, _example = self.current_format_entry()
        if mode == "auto":
            return {"mode": "auto"}
        if mode == "tags":
            try:
                import mutagen  # noqa: F401
            except ImportError:
                messagebox.showinfo(
                    "Not available",
                    "Reading MP3 tags needs a small add-on called mutagen, and it is "
                    "missing from this copy of the program.\n\n"
                    "Choose another layout instead.")
                return None
            return {"mode": "tags", "read_tags": read_mp3_tags}
        if mode == "custom":
            pattern = self.pattern_var.get()
        try:
            return {"mode": "template", "regexes": compile_template(pattern)}
        except ValueError as error:
            messagebox.showerror("Check the pattern", str(error))
            return None

    def start_scan(self):
        if self.scanning or self.matching:
            return
        folder = self.folder_var.get().strip().strip('"')
        if not folder or not os.path.isdir(folder):
            messagebox.showerror("Choose a folder",
                                 "Please choose your music folder first (use Browse).")
            return
        folder = os.path.normpath(folder)
        fmt = self.build_format()
        if fmt is None:
            return

        db = connect(self.db_path)
        try:
            set_setting(db, "collection_folder", folder)
            set_setting(db, "collection_format", self.format_var.get())
            set_setting(db, "collection_pattern", self.pattern_var.get())
            set_setting(db, "scan_remove_missing", "1" if self.remove_var.get() else "0")
            set_setting(db, "scan_on_start", "1" if self.on_start_var.get() else "0")
        finally:
            db.close()

        self.scanning = True
        self.cancel_event = threading.Event()
        cancel = self.cancel_event
        self.scan_button.configure(state="disabled")
        self.cancel_button.configure(state="normal")
        self.progress.start(12)
        self.scan_status.configure(text="Scanning...")
        self.run_bg(lambda report: scan_folder(folder, fmt, report, cancel.is_set),
                    self.finish_scan,
                    lambda text: self.scan_status.configure(text=text))

    def cancel_scan(self):
        self.cancel_event.set()
        self.scan_status.configure(text="Cancelling...")

    def finish_scan(self, result, error):
        self.scanning = False
        self.progress.stop()
        self.scan_button.configure(state="normal")
        self.cancel_button.configure(state="disabled")
        if error is not None:
            self.scan_status.configure(text="The scan stopped because of a problem.")
            messagebox.showerror("Scan problem", str(error))
            return
        if result["cancelled"]:
            self.scan_status.configure(text="Scan cancelled. Nothing was changed.")
            return
        if result["folders"] == 0:
            self.scan_status.configure(text="No MP3 files were found in that folder.")
            return
        try:
            changes = save_scan(self.db_path, result, self.remove_var.get())
        except sqlite3.Error as problem:
            messagebox.showerror("Could not save the scan", str(problem))
            return

        self.fill_list(self.new_tree, changes["new_albums"])
        self.fill_list(self.unrec_tree, [(p,) for p in result["unmatched"]])
        self.fill_list(self.aside_tree, [(p,) for p in result["compilations"]])
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
        self.scan_status.configure(text=f"Last scan: {stamp}")
        summary = (f"Scanned {plural(result['folders'], 'music folder')}. Your collection now has "
                   f"{plural(changes['total_albums'], 'album')} by {plural(changes['total_artists'], 'artist')}. "
                   f"New since the last scan: {plural(len(changes['new_albums']), 'album')}"
                   f" ({changes['new_artists']:,} by artists you haven't looked up yet).")
        if changes["removed"]:
            summary += f" Removed {plural(changes['removed'], 'album')} that are no longer in the folder."
        summary += (f" Folders not recognised: {len(result['unmatched']):,}."
                    f" Set aside as compilations: {len(result['compilations']):,}.")
        if result["unmatched"] and len(result["unmatched"]) > result["folders"] // 4:
            summary += (" That is a lot of unrecognised folders, so try a different "
                        "Folder layout.")
        self.scan_summary.configure(text=summary)
        self.refresh_everything()

    # ------------------------------------------------- matching new artists

    def update_match_buttons(self):
        db = connect(self.db_path)
        try:
            waiting = len(untracked_artists(db))
        finally:
            db.close()
        text = f"Match {waiting:,} new artists" if waiting else "Match new artists"
        state = "normal" if waiting else "disabled"
        for button in (self.collection_match_button, self.matching_match_button):
            button.configure(text=text, state=state)

    def match_new_artists(self):
        if self.matching or self.scanning:
            return
        user_agent = self.ensure_user_agent()
        if not user_agent:
            return
        db = connect(self.db_path)
        try:
            todo = untracked_artists(db)
            owned = load_owned(db, os.path.dirname(self.db_path))
        finally:
            db.close()
        if not todo:
            messagebox.showinfo("Nothing to match", "Every artist has already been looked up.")
            return
        minutes = max(1, int(len(todo) * 6 / 60))
        if not messagebox.askyesno(
                "Match new artists",
                f"Look up {len(todo):,} artists on MusicBrainz?\n\n"
                f"This takes roughly {minutes} minute{'s' if minutes != 1 else ''}. "
                "You can keep using the app, and stop at any time with Cancel."):
            return

        self.matching = True
        self.cancel_event = threading.Event()
        cancel = self.cancel_event
        self.cancel_button.configure(state="normal")
        self.progress.start(12)

        def work(report):
            tally = collections.Counter()
            streak = 0
            conn = connect(self.db_path)
            try:
                for number, (name, _count) in enumerate(todo, start=1):
                    if cancel.is_set():
                        break
                    report(f"Matching {number:,} of {len(todo):,}: {name}")
                    try:
                        tally[match_one(conn, user_agent, name, owned.get(name.lower(), []))] += 1
                        streak = 0
                    except Exception:
                        tally["errors"] += 1
                        streak += 1
                        if streak >= 5:
                            tally["stopped"] = 1
                            break
            finally:
                conn.close()
            return tally

        self.run_bg(work, self.finish_matching,
                    lambda text: self.scan_status.configure(text=text))

    def finish_matching(self, tally, error):
        self.matching = False
        self.progress.stop()
        self.cancel_button.configure(state="disabled")
        if error is not None:
            messagebox.showerror("Matching problem", str(error))
            return
        done = tally["matched"] + tally["resolved"]
        text = (f"Matching finished: {done:,} artists matched, {tally['review']:,} need a "
                f"decision from you, {tally['none']:,} were not found.")
        if tally["errors"]:
            text += f" {tally['errors']:,} had connection errors and can be retried."
        if tally["stopped"]:
            text += " It stopped early because the connection kept failing."
        self.scan_status.configure(text=text)
        self.refresh_everything()

    # --------------------------------------------------------- matching tab

    def build_matching_tab(self):
        tab = self.matching_tab
        self.match_rows = []
        self.match_iids = {}
        self.current_artist = None
        self.result_names = {}

        ttk.Label(tab, wraplength=1100, justify="left", text=(
            "Artists that need your help. Pick one on the left, search MusicBrainz on the "
            "right, and choose the right band. 'Compare with my albums' checks which result "
            "has the albums you own. Your choice takes effect straight away.")
                  ).pack(fill="x", pady=(0, 6))

        panes = ttk.PanedWindow(tab, orient="horizontal")
        panes.pack(fill="both", expand=True)
        left = ttk.Frame(panes)
        right = ttk.Frame(panes)
        panes.add(left, weight=2)
        panes.add(right, weight=3)

        # ---- left: the artist list
        self.match_filter_var = tk.StringVar(value=MATCH_FILTERS[0])
        self.match_text_var = tk.StringVar(value="")
        top = ttk.Frame(left)
        top.pack(fill="x")
        filter_box = ttk.Combobox(top, textvariable=self.match_filter_var,
                                  values=list(MATCH_FILTERS), state="readonly", width=22)
        filter_box.pack(side="left")
        filter_box.bind("<<ComboboxSelected>>", lambda event: self.apply_match_filter())
        search = ttk.Entry(top, textvariable=self.match_text_var, width=16)
        search.pack(side="left", padx=6)
        search.bind("<KeyRelease>", lambda event: self.apply_match_filter())
        self.matching_match_button = ttk.Button(top, text="Match new artists",
                                                command=self.match_new_artists)
        self.matching_match_button.pack(side="right")

        list_frame = ttk.Frame(left)
        list_frame.pack(fill="both", expand=True, pady=4)
        self.match_tree = ttk.Treeview(list_frame, columns=("artist", "owned", "state"),
                                       show="headings", selectmode="browse")
        for column, heading, width in (("artist", "Artist", 210), ("owned", "Albums", 55),
                                       ("state", "State", 130)):
            self.match_tree.heading(column, text=heading)
            self.match_tree.column(column, width=width, anchor="w")
        scroll = ttk.Scrollbar(list_frame, orient="vertical", command=self.match_tree.yview)
        self.match_tree.configure(yscrollcommand=scroll.set)
        self.match_tree.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        self.match_tree.bind("<<TreeviewSelect>>", lambda event: self.on_artist_selected())
        self.match_count = ttk.Label(left, text="")
        self.match_count.pack(fill="x")

        # ---- right: search and choose
        self.selected_label = ttk.Label(right, text="Select an artist on the left.",
                                        font=self.bold_font)
        self.selected_label.pack(fill="x")
        self.owned_label = ttk.Label(right, text="", wraplength=620, justify="left")
        self.owned_label.pack(fill="x", pady=(0, 6))

        self.search_var = tk.StringVar(value="")
        search_row = ttk.Frame(right)
        search_row.pack(fill="x")
        ttk.Label(search_row, text="Search MusicBrainz:").pack(side="left")
        search_entry = ttk.Entry(search_row, textvariable=self.search_var, width=34)
        search_entry.pack(side="left", padx=6)
        search_entry.bind("<Return>", lambda event: self.search_musicbrainz())
        ttk.Button(search_row, text="Search", command=self.search_musicbrainz).pack(side="left")
        ttk.Button(search_row, text="Open search on the website",
                   command=self.open_website_search).pack(side="left", padx=6)

        results_frame = ttk.Frame(right)
        results_frame.pack(fill="both", expand=True, pady=6)
        columns = ("name", "type", "country", "years", "info", "found")
        self.result_tree = ttk.Treeview(results_frame, columns=columns, show="headings",
                                        selectmode="browse")
        for column, heading, width in (("name", "Name", 170), ("type", "Type", 60),
                                       ("country", "Country", 60), ("years", "Years", 90),
                                       ("info", "Description", 210), ("found", "Your albums found", 110)):
            self.result_tree.heading(column, text=heading)
            self.result_tree.column(column, width=width, anchor="w")
        result_scroll = ttk.Scrollbar(results_frame, orient="vertical", command=self.result_tree.yview)
        self.result_tree.configure(yscrollcommand=result_scroll.set)
        self.result_tree.pack(side="left", fill="both", expand=True)
        result_scroll.pack(side="right", fill="y")
        self.result_tree.bind("<Double-1>", lambda event: self.open_candidate())

        actions = ttk.Frame(right)
        actions.pack(fill="x")
        ttk.Button(actions, text="Compare with my albums", command=self.compare_albums).pack(side="left")
        ttk.Button(actions, text="Use selected match", command=self.use_selected).pack(side="left", padx=6)
        ttk.Button(actions, text="Open on MusicBrainz", command=self.open_candidate).pack(side="left")
        ttk.Button(actions, text="Ignore this artist", command=self.ignore_selected).pack(side="right")
        self.matching_status = ttk.Label(right, text="", wraplength=620, justify="left")
        self.matching_status.pack(fill="x", pady=4)

    def refresh_matching(self):
        db = connect(self.db_path)
        try:
            self.match_rows = artist_states(db)
        finally:
            db.close()
        self.apply_match_filter()

    def apply_match_filter(self):
        wanted = MATCH_FILTER_STATES.get(self.match_filter_var.get())
        text = self.match_text_var.get().strip().lower()
        shown = [r for r in self.match_rows
                 if (wanted is None or r["state"] in wanted) and (not text or text in r["name"].lower())]
        self.match_tree.delete(*self.match_tree.get_children())
        self.match_iids = {}
        for index, row in enumerate(shown[:4000]):
            iid = f"a{index}"
            self.match_iids[iid] = row
            state = row["state"] + (f"  ->  {row['mb_name']}" if row["state"] == "Matched" and row["mb_name"] else "")
            self.match_tree.insert("", "end", iid=iid, values=(row["name"], row["owned"], state))
        suffix = " (first 4,000 shown)" if len(shown) > 4000 else ""
        self.match_count.configure(text=f"{len(shown):,} artists{suffix}")

    def owned_titles_for(self, name):
        db = connect(self.db_path)
        try:
            return [a for (a,) in db.execute(
                "SELECT album FROM owned_albums WHERE artist=? ORDER BY album COLLATE NOCASE", (name,))]
        finally:
            db.close()

    def on_artist_selected(self):
        selection = self.match_tree.selection()
        if not selection:
            return
        row = self.match_iids.get(selection[0])
        if row is None:
            return
        self.current_artist = row
        titles = self.owned_titles_for(row["name"])
        self.selected_label.configure(text=f"{row['name']}  ({row['state']})")
        preview = "; ".join(titles[:8]) + (" ..." if len(titles) > 8 else "")
        self.owned_label.configure(text=f"Albums you have: {preview}" if titles else "No albums saved for this artist.")
        self.search_var.set(row["name"])
        self.matching_status.configure(text="")

        stored = []
        db = connect(self.db_path)
        try:
            found = db.execute("SELECT candidates FROM artists WHERE name=?", (row["name"],)).fetchone()
            if found and found[0]:
                stored = json.loads(found[0])
        finally:
            db.close()
        self.show_candidates([{"id": c.get("id"), "name": c.get("name"), "type": "",
                               "country": c.get("country", ""), "years": "",
                               "info": c.get("disambiguation", "")} for c in stored])
        if stored:
            self.matching_status.configure(text="Showing the candidates found earlier. Search to see others.")

    def show_candidates(self, items):
        self.result_tree.delete(*self.result_tree.get_children())
        self.result_names = {}
        for item in items:
            if not item.get("id"):
                continue
            self.result_names[item["id"]] = item["name"]
            self.result_tree.insert("", "end", iid=item["id"], values=(
                item["name"], item.get("type", ""), item.get("country", ""),
                item.get("years", ""), item.get("info", ""), item.get("found", "")))

    @staticmethod
    def result_to_item(result):
        life = result.get("life-span") or {}
        begin = (life.get("begin") or "")[:4]
        end = (life.get("end") or "")[:4]
        years = f"{begin}-{end}" if begin and end else (f"{begin}-" if begin else "")
        return {"id": result.get("id"), "name": result.get("name", ""),
                "type": result.get("type", ""), "country": result.get("country", ""),
                "years": years, "info": result.get("disambiguation", "")}

    def busy_matching(self):
        if self.matching:
            messagebox.showinfo("Please wait", "Automatic matching is still running. "
                                "Try again when it has finished.")
            return True
        return False

    def search_musicbrainz(self):
        if self.busy_matching():
            return
        text = self.search_var.get().strip()
        query = build_loose_query(text)
        if not query:
            self.matching_status.configure(text="Type a band name to search for.")
            return
        user_agent = self.ensure_user_agent()
        if not user_agent:
            return
        self.matching_status.configure(text="Searching MusicBrainz...")

        def done(results, error):
            if error is not None:
                self.matching_status.configure(text=f"The search did not work: {error}")
                return
            self.show_candidates([self.result_to_item(r) for r in results])
            self.matching_status.configure(
                text=f"{len(results)} results." if results else "Nothing found. Try fewer words or a different spelling.")

        self.run_bg(lambda report: search_artists(query, user_agent, 10), done)

    def compare_albums(self):
        if self.busy_matching() or self.current_artist is None:
            return
        ids = list(self.result_names)[:10]
        if not ids:
            self.matching_status.configure(text="Search first, then compare.")
            return
        user_agent = self.ensure_user_agent()
        if not user_agent:
            return
        titles = self.owned_titles_for(self.current_artist["name"])
        if not titles:
            self.matching_status.configure(text="There are no saved albums for this artist to compare with.")
            return

        def work(report):
            scores = {}
            for number, mbid in enumerate(ids, start=1):
                report(f"Comparing {number} of {len(ids)}...")
                scores[mbid] = count_overlap(titles, fetch_release_groups(mbid, user_agent))
            return scores

        def done(scores, error):
            if error is not None:
                self.matching_status.configure(text=f"The comparison did not work: {error}")
                return
            for mbid, score in scores.items():
                values = list(self.result_tree.item(mbid, "values"))
                values[5] = f"{score} of {len(titles)}"
                self.result_tree.item(mbid, values=values)
            best = max(scores.values()) if scores else 0
            winners = [m for m, s in scores.items() if s == best]
            if best > 0 and len(winners) == 1:
                self.result_tree.selection_set(winners[0])
                self.matching_status.configure(text="The highlighted result has the most of your albums.")
            else:
                self.matching_status.configure(text="No single result stands out. Choose by hand.")

        self.matching_status.configure(text="Comparing... (about one second per result)")
        self.run_bg(work, done, lambda text: self.matching_status.configure(text=text))

    def use_selected(self):
        if self.busy_matching() or self.current_artist is None:
            return
        selection = self.result_tree.selection()
        if not selection:
            self.matching_status.configure(text="Choose one of the results first.")
            return
        mbid = selection[0]
        mb_name = self.result_names.get(mbid, "")
        name = self.current_artist["name"]
        if self.current_artist["state"] == "Matched" and not messagebox.askyesno(
                "Replace match", f"{name} is already matched. Replace it with {mb_name}?"):
            return
        user_agent = self.ensure_user_agent()
        if not user_agent:
            return
        titles = self.owned_titles_for(name)
        self.matching_status.configure(text="Saving, and downloading the release list...")

        def done(result, error):
            if error is not None:
                self.matching_status.configure(text=f"That did not work: {error}")
                return
            releases, found = result
            self.matching_status.configure(
                text=f"Matched {name} to {mb_name}: {releases:,} releases saved, "
                     f"{found} of your {len(titles)} albums found.")
            self.refresh_everything()

        self.run_bg(lambda report: assign_match(self.db_path, name, titles, mbid, mb_name, user_agent), done)

    def ignore_selected(self):
        if self.current_artist is None:
            return
        name = self.current_artist["name"]
        if not messagebox.askyesno("Ignore artist",
                                   f"Stop tracking {name}? You can bring them back from the 'Ignored' list."):
            return
        ignore_artist(self.db_path, name, self.current_artist["owned"])
        self.matching_status.configure(text=f"{name} will be ignored.")
        self.refresh_everything()

    def open_candidate(self):
        selection = self.result_tree.selection()
        if selection:
            webbrowser.open(f"https://musicbrainz.org/artist/{selection[0]}")

    def open_website_search(self):
        text = self.search_var.get().strip()
        if text:
            webbrowser.open("https://musicbrainz.org/search?type=artist&query="
                            + urllib.parse.quote(text))

    # ----------------------------------------------------------- email tab

    def build_email_tab(self):
        tab = self.email_tab
        db = sqlite3.connect(self.db_path)
        try:
            saved = load_email_settings(db)
            contact = get_setting(db, "contact") or ""
        finally:
            db.close()

        provider = saved["smtp_provider"] if saved["smtp_provider"] in PROVIDERS else (
            "Gmail" if saved["smtp_host"] == "smtp.gmail.com" else
            PROVIDER_NAMES[-1] if saved["smtp_host"] else PROVIDER_NAMES[0])
        security = saved["smtp_security"] if saved["smtp_security"] in SECURITY_LABELS else "ssl"

        self.e_provider = tk.StringVar(value=provider)
        self.e_username = tk.StringVar(value=saved["smtp_username"] or "")
        self.e_password = tk.StringVar(value=saved["smtp_password"] or "")
        self.e_host = tk.StringVar(value=saved["smtp_host"] or PROVIDERS[provider]["host"])
        self.e_port = tk.StringVar(value=saved["smtp_port"] or str(PROVIDERS[provider]["port"]))
        self.e_security = tk.StringVar(value=SECURITY_LABELS[security])
        self.e_to = tk.StringVar(value=saved["email_to"] or "")
        self.e_from = tk.StringVar(value=saved["email_from"] or "")
        self.e_contact = tk.StringVar(value=contact)

        ttk.Label(tab, wraplength=900, justify="left", text=(
            "The weekly update is sent as an email from this account (to yourself, unless you "
            "choose another address). Pick your provider and the server details are filled in "
            "for you. You can change provider at any time and press Save.")
                  ).grid(row=0, column=0, columnspan=3, sticky="w", pady=(0, 12))

        ttk.Label(tab, text="Provider:").grid(row=1, column=0, sticky="w", pady=4)
        provider_box = ttk.Combobox(tab, textvariable=self.e_provider, values=PROVIDER_NAMES,
                                    state="readonly", width=24)
        provider_box.grid(row=1, column=1, sticky="w")
        provider_box.bind("<<ComboboxSelected>>", lambda event: self.provider_changed())

        self.e_hint = ttk.Label(tab, wraplength=640, justify="left",
                                text=PROVIDERS[provider]["hint"])
        self.e_hint.grid(row=2, column=1, columnspan=2, sticky="w", pady=(0, 8))

        ttk.Label(tab, text="Your email address:").grid(row=3, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.e_username, width=38).grid(row=3, column=1, sticky="w")

        ttk.Label(tab, text="App password:").grid(row=4, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.e_password, width=38, show="*").grid(row=4, column=1, sticky="w")

        ttk.Label(tab, text="Server:").grid(row=5, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.e_host, width=38).grid(row=5, column=1, sticky="w")

        ttk.Label(tab, text="Port:").grid(row=6, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.e_port, width=8).grid(row=6, column=1, sticky="w")

        ttk.Label(tab, text="Security:").grid(row=7, column=0, sticky="w", pady=4)
        ttk.Combobox(tab, textvariable=self.e_security, values=list(SECURITY_LABELS.values()),
                     state="readonly", width=30).grid(row=7, column=1, sticky="w")

        ttk.Label(tab, text="Send updates to:").grid(row=8, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.e_to, width=38).grid(row=8, column=1, sticky="w")
        ttk.Label(tab, text="(several addresses: separate them with commas. Blank = send to yourself)"
                  ).grid(row=8, column=2, sticky="w", padx=8)

        ttk.Label(tab, text="From address:").grid(row=9, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.e_from, width=38).grid(row=9, column=1, sticky="w")
        ttk.Label(tab, text="(leave blank to use your email address)").grid(row=9, column=2, sticky="w", padx=8)

        buttons = ttk.Frame(tab)
        buttons.grid(row=10, column=0, columnspan=3, sticky="w", pady=(14, 4))
        ttk.Button(buttons, text="Send test email", command=self.test_email).pack(side="left")
        ttk.Button(buttons, text="Save settings", command=self.save_email).pack(side="left", padx=8)
        ttk.Button(buttons, text="Clear saved email settings", command=self.clear_email).pack(side="left")

        self.email_status = ttk.Label(tab, text="", wraplength=900, justify="left")
        self.email_status.grid(row=11, column=0, columnspan=3, sticky="w", pady=4)

        ttk.Label(tab, wraplength=900, justify="left", foreground="#7a4a00", text=(
            "Note: Outlook.com / Hotmail can't be used. " + OUTLOOK_NOTE.split(": ", 1)[1] +
            "\nYour app password is saved inside musictracker.db on this computer, unencrypted, "
            "so keep that file private. You can revoke an app password at any time on your "
            "provider's account page.")).grid(row=12, column=0, columnspan=3, sticky="w", pady=(10, 0))

        ttk.Separator(tab, orient="horizontal").grid(row=13, column=0, columnspan=3,
                                                      sticky="ew", pady=(18, 8))
        ttk.Label(tab, text="MusicBrainz contact email:").grid(row=14, column=0, sticky="w", pady=4)
        ttk.Entry(tab, textvariable=self.e_contact, width=38).grid(row=14, column=1, sticky="w")
        ttk.Button(tab, text="Save", command=self.save_contact).grid(row=14, column=2, sticky="w", padx=8)
        self.contact_status = ttk.Label(tab, wraplength=900, justify="left", text=(
            "MusicBrainz, the free music database this program uses, asks every program to identify "
            "itself with a contact address. It is sent only to MusicBrainz, never shared with "
            "anyone else."))
        self.contact_status.grid(row=15, column=0, columnspan=3, sticky="w")

    def save_contact(self):
        contact = self.e_contact.get().strip()
        if "@" not in contact or "." not in contact.split("@")[-1]:
            messagebox.showerror("Email address", "Please type a valid email address.")
            return
        db = connect(self.db_path)
        try:
            set_setting(db, "contact", contact)
        finally:
            db.close()
        self.contact_status.configure(text="Saved. MusicBrainz lookups will use this address.")

    def provider_changed(self):
        name = self.e_provider.get()
        preset = PROVIDERS.get(name)
        if not preset:
            return
        self.e_hint.configure(text=preset["hint"])
        if preset["host"]:  # "Other" leaves the fields for you to fill in
            self.e_host.set(preset["host"])
            self.e_port.set(str(preset["port"]))
            self.e_security.set(SECURITY_LABELS[preset["security"]])
        self.email_status.configure(text="")

    def read_email_form(self):
        """Check the form and return a settings dict, or None (after telling you why)."""
        username = self.e_username.get().strip()
        password = self.e_password.get().replace(" ", "").strip()
        host = self.e_host.get().strip()
        try:
            port = int(self.e_port.get().strip())
            if not 1 <= port <= 65535:
                raise ValueError
        except ValueError:
            messagebox.showerror("Check the port", "The port must be a number, such as 465 or 587.")
            return None
        if not username or not password or not host:
            messagebox.showerror("Missing details",
                                 "Please fill in your email address, the app password and the server.")
            return None
        to_text = self.e_to.get().strip()
        recipients, unusable = parse_recipients(to_text)
        if unusable:
            messagebox.showerror(
                "Check the addresses",
                "These don't look like email addresses:\n    " + "\n    ".join(unusable) +
                "\n\nType plain addresses separated by commas, for example:\n"
                "    me@example.com, friend@example.com")
            return None
        if username.lower().endswith(("@outlook.com", "@hotmail.com", "@live.com", "@msn.com")):
            messagebox.showwarning("Outlook / Hotmail", OUTLOOK_NOTE)
        return {
            "provider": self.e_provider.get(), "host": host, "port": port,
            "security": SECURITY_FROM_LABEL.get(self.e_security.get(), "ssl"),
            "username": username, "password": password,
            "to": ", ".join(recipients), "sender": self.e_from.get().strip(),
        }

    def test_email(self):
        config = self.read_email_form()
        if config is None:
            return
        self.email_status.configure(text="Sending a test email... this can take up to 30 seconds.")
        self.email_queue = queue.Queue()

        def work():
            self.email_queue.put(smtp_send(
                config, "Music Release Tracker: test email",
                "This is a test message. Your weekly update emails will arrive like this."))

        threading.Thread(target=work, daemon=True).start()
        self.root.after(300, self.poll_email)

    def poll_email(self):
        try:
            ok, problem = self.email_queue.get_nowait()
        except queue.Empty:
            self.root.after(300, self.poll_email)
            return
        if ok:
            note = f" However, {problem}." if problem else ""
            self.email_status.configure(
                text="Test email sent. Check your inbox (and spam). Press Save settings to keep "
                     "these details." + note)
        else:
            self.email_status.configure(text=f"That did not work: {problem}")

    def save_email(self):
        config = self.read_email_form()
        if config is None:
            return
        db = sqlite3.connect(self.db_path)
        try:
            set_setting(db, "smtp_provider", config["provider"])
            set_setting(db, "smtp_host", config["host"])
            set_setting(db, "smtp_port", config["port"])
            set_setting(db, "smtp_security", config["security"])
            set_setting(db, "smtp_username", config["username"])
            set_setting(db, "smtp_password", config["password"])
            set_setting(db, "email_to", config["to"])
            set_setting(db, "email_from", config["sender"])
        finally:
            db.close()
        self.email_status.configure(text="Saved. The next update email will use these settings.")

    def clear_email(self):
        if not messagebox.askyesno("Clear email settings",
                                   "Delete the saved email address and password?\n"
                                   "The weekly email will stop until you set it up again."):
            return
        db = sqlite3.connect(self.db_path)
        try:
            marks = ",".join("?" for _ in EMAIL_KEYS)
            db.execute(f"DELETE FROM settings WHERE key IN ({marks}, 'gmail_address', 'gmail_app_password')",
                       EMAIL_KEYS)
            db.commit()
        finally:
            db.close()
        self.e_username.set("")
        self.e_password.set("")
        self.e_to.set("")
        self.e_from.set("")
        self.email_status.configure(text="Email settings cleared.")


# ====================================================================== main

def main():
    if "--check" in sys.argv[1:]:  # started by the daily scheduled task
        if checker is None:
            return
        checker.main()
        return
    if "--selftest" in sys.argv[1:]:  # used by build.command to check the app starts
        print("selftest: Tk", tk.TkVersion, "| checker found:", checker is not None)
        try:
            import mutagen  # noqa: F401
            print("selftest: mutagen found")
        except ImportError:
            print("selftest: mutagen missing")
        try:
            import certifi
            print("selftest: certificates found:", os.path.isfile(certifi.where()) and
                  make_ssl_context().cert_store_stats()["x509_ca"] > 0)
        except Exception as error:
            print("selftest: certificates found: False", error)
        print("selftest: data folder", HERE)
        return

    root = tk.Tk()
    db_path = os.path.join(HERE, "musictracker.db")
    if not os.path.isfile(db_path):
        root.withdraw()
        start_new = messagebox.askyesno(
            "No collection yet",
            f"There is no musictracker.db in:\n{HERE}\n\n"
            "Yes = start a new, empty collection here.\n"
            "No = use an existing musictracker.db file (a copy of it is placed here).")
        if not start_new:
            chosen = filedialog.askopenfilename(title="Find musictracker.db",
                                                filetypes=[("Database", "*.db")])
            if not chosen:
                return
            if os.path.abspath(chosen) != os.path.abspath(db_path):
                import shutil
                shutil.copyfile(chosen, db_path)
        root.deiconify()
    App(root, db_path)
    root.mainloop()


if __name__ == "__main__":
    main()
