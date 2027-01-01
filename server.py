"""
Desk Dock - laptop side.

Runs a small web server on your Windows laptop. Your phone opens the page it
serves and becomes a desk station with three tabs:

  Home   - clocks, weather, open apps, to-do list, exam countdowns, laptop stats
  Deck   - buttons that open apps / websites or press shortcuts on the laptop
           (a green ring shows which ones are open right now)
  Music  - whatever Spotify / YouTube / any player is playing: record player,
           cassette, album cover or live lyrics. Only shown while music plays.

Start it with start.bat (or: python server.py). Use --demo to try it with fake
music data on any computer.
"""

import argparse
import asyncio
import concurrent.futures
import ctypes
import difflib
import hashlib
import ipaddress
import json
import logging
import math
import ntpath
import os
import re
import secrets
import shutil
import socket
import struct
import zlib
import subprocess
import sys
import threading
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE = Path(__file__).resolve().parent
VERSION = "1.0.0"                                # bump for every release (tools/make_release.py reads it)
CONFIG_PATH = BASE / "config.json"
EXAMPLE_CONFIG = BASE / "config.example.json"   # shipped with every version; your config.json is never replaced
DATA_PATH = BASE / "data.json"
STATIC = BASE / "static"
LOG_PATH = BASE / "station.log"
PID_PATH = BASE / "station.pid"
IS_WIN = sys.platform == "win32"

# pythonw.exe (start-hidden.bat) has no console: give print/uvicorn somewhere to write.
HAS_CONSOLE = sys.stdout is not None and sys.stderr is not None
if sys.stdout is None or sys.stderr is None:
    _sink = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
    sys.stdout = sys.stdout or _sink
    sys.stderr = sys.stderr or _sink

import httpx  # noqa: E402
import psutil  # noqa: E402
import uvicorn  # noqa: E402
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse, Response  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    datefmt="%H:%M:%S",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("station")


# --------------------------------------------------------------------------- config

DEFAULT_CONFIG = {
    "port": 8765,           # http:// - only shows the phone how to install the certificate (and serves this laptop)
    "https_port": 8766,     # https:// - the station itself, encrypted
    "secure": True,         # false = old plain-http station (not recommended)
    "only_hotspot": False,  # true = only answer devices on this laptop's Mobile hotspot (192.168.137.x)
    "key": "",
    "name": "",
    "clock_24h": False,
    "location": {"name": "New Delhi", "lat": 28.6139, "lon": 77.2090},
    "pomodoro": {"focus": 25, "short_break": 5, "long_break": 15, "long_every": 4},
    "theme": "retro",
    "wallpaper_minutes": 10,
    "auto_music_tab": True,
    "auto_hotspot": False,
    "browser": "",          # websites open in: "chrome", "edge", "firefox", "brave" ... ("" = Windows default)
    "lyrics": True,         # look up lyrics on lrclib.net for the Lyrics style
    "update_check": True,   # look for new Desk Dock versions on GitHub once a day and offer them on the phone
    "music_from": ["spotify", "youtube"],   # the Music tab only opens for these apps / websites
    "shortcuts": [],
}


def load_config():
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if not CONFIG_PATH.exists() and EXAMPLE_CONFIG.exists():
        try:   # first start: your own settings file, made from the example
            shutil.copyfile(EXAMPLE_CONFIG, CONFIG_PATH)
        except Exception:
            pass
    if CONFIG_PATH.exists():
        try:
            user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            cfg.update(user)
        except Exception as e:  # broken JSON: say where, keep running on defaults
            log.error("config.json has a mistake (%s). Using defaults until you fix it.", e)
    had_key = bool(cfg.get("key"))
    if not cfg.get("key"):
        # an update replaced config.json: keep the key the phone already knows (saved in phone-link.txt / station.key)
        for f, pat in ((BASE / "station.key", r"^\s*([a-z0-9\-]{6,30})\s*$"), (BASE / "phone-link.txt", r"^Your key:\s*([a-z0-9\-]{6,30})\s*$")):
            try:
                m = re.search(pat, f.read_text(encoding="utf-8"), re.M | re.I)
                if m:
                    cfg["key"] = norm_key(m.group(1))
                    break
            except Exception:
                pass
    cfg["key"] = norm_key(cfg.get("key"))
    if len(cfg["key"]) < 12:          # empty or too short to be safe: make a strong one
        had_key = False
        cfg["key"] = new_key()
    save_key(cfg["key"], to_config=not had_key)
    return cfg


KEY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"     # no 0/o, 1/l/i: easy to type on a phone


def norm_key(k):
    """'AbCd-efgh jkmn' -> 'abcdefghjkmn' (dashes and spaces are only there to make it easy to read)."""
    return re.sub(r"[\s\-]", "", str(k or "")).lower()


def show_key(k):
    k = norm_key(k)
    return "-".join(k[i:i + 4] for i in range(0, len(k), 4)) if len(k) >= 12 else k


def new_key(n=12):
    return "".join(secrets.choice(KEY_ALPHABET) for _ in range(n))


def save_key(key, to_config=True):
    """Remember the key in station.key (kept across updates) and, if asked, in config.json."""
    try:
        (BASE / "station.key").write_text(key + "\n", encoding="utf-8")
    except Exception:
        pass
    if not to_config:
        return
    try:  # keep the file's layout
        text = CONFIG_PATH.read_text(encoding="utf-8") if CONFIG_PATH.exists() else ""
        if re.search(r'"key"\s*:\s*"[^"]*"', text):
            text = re.sub(r'"key"\s*:\s*"[^"]*"', f'"key": "{key}"', text, count=1)
        else:
            raw = json.loads(text) if text.strip() else {}
            raw["key"] = key
            text = json.dumps(raw, indent=2, ensure_ascii=False)
        CONFIG_PATH.write_text(text, encoding="utf-8")
    except Exception:
        pass


CONFIG = load_config()


def load_data():
    if DATA_PATH.exists():
        try:
            d = json.loads(DATA_PATH.read_text(encoding="utf-8"))
            out = {"todos": list(d.get("todos", [])), "countdowns": list(d.get("countdowns", []))}
            if isinstance(d.get("deck"), dict):
                out["deck"] = d["deck"]
            elif isinstance(d.get("deck_hidden"), list):        # saved by the previous version
                out["deck"] = {"hidden": ["s:" + str(x) for x in d["deck_hidden"]]}
            return out
        except Exception:
            pass
    return {"todos": [], "countdowns": []}


def save_data(d):
    tmp = DATA_PATH.with_suffix(".tmp")
    tmp.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, DATA_PATH)


# --------------------------------------------------------------------------- helpers

def secs(v):
    """WinRT TimeSpan -> seconds (works for pywinrt timedelta and older tick objects)."""
    if v is None:
        return 0.0
    if hasattr(v, "total_seconds"):
        return v.total_seconds()
    if hasattr(v, "duration"):
        return v.duration / 10_000_000
    try:
        return float(v)
    except Exception:
        return 0.0


def to_utc(v):
    """WinRT DateTime -> aware UTC datetime, or None."""
    if v is None:
        return None
    if isinstance(v, datetime):
        return v if v.tzinfo else v.replace(tzinfo=timezone.utc)
    ticks = getattr(v, "universal_time", None)  # 100ns since 1601-01-01
    if ticks:
        return datetime.fromtimestamp((ticks - 116444736000000000) / 10_000_000, tz=timezone.utc)
    return None


def sniff_image(b):
    if b[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if b[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    if b[:3] == b"GIF":
        return "image/gif"
    if b[:2] == b"BM":
        return "image/bmp"
    return "application/octet-stream"     # never SVG/HTML: only real pictures are shown


def app_name(aumid):
    a = (aumid or "").lower()
    for key, name in (("spotify", "Spotify"), ("chrome", "Chrome"), ("msedge", "Edge"),
                      ("firefox", "Firefox"), ("308046b0af4a39cb", "Firefox"), ("6f193ccc56814779", "Firefox"),
                      ("brave", "Brave"), ("opera", "Opera"), ("vivaldi", "Vivaldi"),
                      ("vlc", "VLC"), ("zune", "Media Player"), ("music", "Media Player")):
        if key in a:
            return name
    return (aumid or "Player").split("!")[0].replace(".exe", "")



# --------------------------------------------------------------------------- tidy song titles from video sites

BROWSERS = {"Chrome", "Edge", "Firefox", "Brave", "Opera", "Vivaldi"}
BROWSER_EXES = {"chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe"}
_JUNK = re.compile(r"\s*[\(\[][^\(\)\[\]]{0,80}?\b(official|video|audio|lyrics?|lyrical|visuali[sz]er|full\s+song|full\s+video|hd|4k|hq|mv|m/v)\b[^\(\)\[\]]{0,80}[\)\]]", re.I)
MAX_TEXT = 300      # song titles etc. are cut to this before anything else looks at them
_PREFIX = re.compile(r"^\s*(full\s+video|full\s+song|lyrical(\s+video)?|official\s+video|video|audio)\s*[:\-–]\s*", re.I)
_SUFFIX = re.compile(r"\s+(official\s+(music\s+)?video|official\s+audio|lyric(al)?\s+video|full\s+(video|song)|with\s+lyrics|lyrics?)\s*$", re.I)


def tidy_title(title, artist, album, app):
    """'KHAAB | AKHIL | PARMISH VERMA | PUNJABI SONG 2025 | CROWN RECORDS' -> ('KHAAB', 'AKHIL', 'Crown Records')."""
    title, artist, album = (str(x or "")[:MAX_TEXT] for x in (title, artist, album))
    if app not in BROWSERS or not title:
        return title, artist, album
    channel = re.sub(r"\s*-\s*topic$|vevo$", "", artist or "", flags=re.I).strip()
    t = _PREFIX.sub("", _JUNK.sub("", title))
    parts = [x.strip(" -–—:") for x in re.split(r"\s*[|｜]\s*", t) if x.strip(" -–—:")]
    if not parts:
        return title, artist, album
    main, rest = _SUFFIX.sub("", parts[0]).strip(" -–—:"), parts[1:]
    who = ""
    if " - " in main:                        # "Artist - Song"
        who, main = [x.strip() for x in main.split(" - ", 1)]
    elif rest and len(rest[0]) <= 40:        # "Song | Singer | Movie"
        who = rest[0]
    same = re.sub(r"\W", "", (who or "").lower()) == re.sub(r"\W", "", channel.lower())
    return (main or title), (who or channel or artist), (album or (channel if who and not same else ""))


# --------------------------------------------------------------------------- which players count as music
# "music_from": ["spotify", "youtube"] in config.json. An entry matches an app (Spotify, VLC, ...)
# or, for sound from a browser, a website. Windows doesn't say which tab is playing, so the station
# looks for the playing title in the browser windows' titles ("Song - YouTube - Google Chrome" = YouTube,
# "Lecture 3 | Coursera - Google Chrome" = not music) and remembers what it found for that title.

MUSIC = {"verdict": {}, "last": None, "wins": None, "wins_at": 0.0}


def music_words():
    w = CONFIG.get("music_from")
    if not isinstance(w, list) or not w:
        w = ["spotify", "youtube"]
    return [str(x).strip().lower() for x in w if str(x).strip()]


def _tnorm(s):
    s = str(s or "")[:MAX_TEXT]
    s = re.sub(r"^\(\d+\)\s*", "", str(s or "").strip())     # "(3) Song - YouTube": unread count in front
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", s.lower())).strip()


def browser_titles():
    """Titles of the browser windows (each shows its open tab), plus the one in front (or None)."""
    now = time.time()
    if MUSIC["wins"] is None or now - MUSIC["wins_at"] > 1.5:
        try:
            wins, fg = enum_windows()
            mine = [(w["hwnd"], _tnorm(w["title"])) for w in wins if w["base"] in BROWSER_EXES]
            MUSIC["wins"] = ([t for _, t in mine], next((t for h, t in mine if h == fg), None))
        except Exception:
            MUSIC["wins"] = ([], None)
        MUSIC["wins_at"] = now
    return MUSIC["wins"]


def app_is_music(aumid, app):
    a = (aumid or "").lower()
    return any(w in a or w == app.lower() for w in music_words())


def site_is_music(title, artist=""):
    t = _tnorm(title)
    if len(t) < 2:
        return False
    words = music_words()
    titles, front = browser_titles()
    v = None
    for n in titles:                       # 1. the tab that plays is open in a window: we know the site
        if t in n:
            v = any(w in n for w in words)
            break
    if v is not None:
        MUSIC["verdict"][t] = v
    else:
        v = MUSIC["verdict"].get(t)        # 2. seen before
    if v is None:
        last = MUSIC["last"]
        if last and last[0] != t:          # 3. next video in the same background tab (autoplay, playlist)
            v = last[1]
        elif front is not None:            # 4. started from the browser tab in front
            v = any(w in front for w in words)
        else:
            v = bool(artist)
        MUSIC["verdict"][t] = v
    if len(MUSIC["verdict"]) > 400:
        MUSIC["verdict"].clear()
    MUSIC["last"] = (t, v)
    return v


# --------------------------------------------------------------------------- media (Windows SMTC)

async def read_thumbnail(ref):
    """Album cover bytes from Windows' media info (tries the ways different winrt versions allow)."""
    from winrt.windows.storage.streams import Buffer, DataReader, InputStreamOptions

    stream = await ref.open_read_async()
    size = int(stream.size)
    if size <= 0 or size > 15_000_000:
        return None
    buf = Buffer(size)
    res = await stream.read_async(buf, size, InputStreamOptions.READ_AHEAD)
    length = int(getattr(res, "length", size) or size)
    for get in (lambda: bytes(memoryview(res))[:length], lambda: bytes(res)[:length],
                lambda: bytes(memoryview(buf))[:length], lambda: bytes(buf)[:length]):
        try:
            data = get()
            if data and any(data[:64]):
                return data
        except Exception:
            pass
    reader = DataReader.from_buffer(res)
    try:
        arr = bytearray(length)
        reader.read_bytes(arr)
        return bytes(arr)
    except TypeError:                       # older winrt: read_bytes returns the bytes
        return bytes(reader.read_bytes(length))


class Media:
    PLAYING = 4

    def __init__(self, demo=False):
        self.demo = demo
        self.available = False
        self.manager = None
        self.session = None
        self.session_id = None
        self.state = {"active": False}
        self.track_id = None
        self.art = {}            # art_id -> (bytes, content_type)
        self.art_checks = 0
        self.art_tries = 0
        self.art_err = None
        self._demo = {"i": 0, "playing": True, "started": time.time(), "paused_at": 0.0}

    async def init(self):
        if self.demo:
            self.available = True
            return
        if not IS_WIN:
            log.info("Not on Windows: music info is off (try --demo to preview).")
            return
        try:
            from winrt.windows.media.control import (
                GlobalSystemMediaTransportControlsSessionManager as Manager,
            )
            self.manager = await Manager.request_async()
            self.available = True
        except Exception as e:
            log.warning("Music info unavailable (%s). Run setup.bat again to install the winrt packages.", e)

    # ---- choose which player to show
    def _status(self, s):
        try:
            return int(s.get_playback_info().playback_status)
        except Exception:
            return 0

    async def _pick_session(self):
        """The music player to show: only apps/sites in "music_from", playing ones first."""
        try:
            sessions = list(self.manager.get_sessions())
        except Exception:
            sessions = []
        cands = []
        for s in sessions:
            try:
                aumid = s.source_app_user_model_id
                app = app_name(aumid)
                props = None
                if app in BROWSERS:
                    props = await s.try_get_media_properties_async()
                    ok = site_is_music((props.title or "")[:MAX_TEXT], (props.artist or "")[:MAX_TEXT])
                else:
                    ok = app_is_music(aumid, app)
                if ok:
                    cands.append((s, props))
            except Exception:
                pass
        if not cands:
            return None, None
        pool = [c for c in cands if self._status(c[0]) == self.PLAYING] or cands
        try:
            cur = self.manager.get_current_session()
            cur = cur.source_app_user_model_id if cur else None
        except Exception:
            cur = None
        for want in (cur, self.session_id):
            for c in pool:
                if want and c[0].source_app_user_model_id == want:
                    return c
        return pool[0]

    async def poll(self):
        if self.demo:
            return self._demo_poll()
        if not self.manager:
            return
        try:
            s, props = await self._pick_session()
            if s is None:
                self.session = None
                self.state = {"active": False}
                return
            self.session = s
            self.session_id = s.source_app_user_model_id
            if props is None:
                props = await s.try_get_media_properties_async()
            title = (props.title or "").strip()[:MAX_TEXT]
            if not title:
                self.state = {"active": False}
                return
            artist = (props.artist or props.album_artist or "").strip()[:MAX_TEXT]
            album = (props.album_title or "").strip()[:MAX_TEXT]
            app = app_name(self.session_id)
            playing = self._status(s) == self.PLAYING

            tl = s.get_timeline_properties()
            start, end = secs(tl.start_time), secs(tl.end_time)
            duration = max(0.0, end - start)
            position = None
            if duration > 0:
                position = max(0.0, secs(tl.position) - start)
                upd = to_utc(tl.last_updated_time)
                if playing and upd:
                    gap = (datetime.now(timezone.utc) - upd).total_seconds()
                    if 0 < gap < 24 * 3600:
                        position += gap
                position = min(position, duration)

            tid = hashlib.md5(f"{app}|{title}|{artist}|{album}".encode()).hexdigest()[:12]
            if tid != self.track_id:
                self.track_id = tid
                self.art_checks = 0
                self.art_tries = 0
                self.art_err = None
                self.state["art"] = None
                log.info("Now playing: %s - %s (%s)", artist, title, app)

            # Players often send the cover a few seconds after the song starts (or send the old one first),
            # so look at it again: every poll for the first ~5 s, then every ~4 s until there is one,
            # and once in a while after that in case it changes.
            art_id = self.state.get("art") if self.state.get("id") == tid else None
            self.art_checks += 1
            n = self.art_checks
            due = n <= 8 or (art_id is None and n % 6 == 0) or n % 40 == 0
            if due:
                if props.thumbnail is None:
                    if art_id is None and n == 8:
                        log.info("No album cover from %s for this song (the player didn't send one)", app)
                else:
                    try:
                        data = await read_thumbnail(props.thumbnail)
                        if data:
                            new_id = hashlib.md5(data).hexdigest()[:12]
                            if new_id not in self.art:
                                if len(self.art) > 40:
                                    self.art.clear()
                                self.art[new_id] = (data, sniff_image(data))
                            art_id = new_id
                    except Exception as e:
                        if str(e) != self.art_err:
                            self.art_err = str(e)
                            log.info("Couldn't read the album cover (%s: %s)", e.__class__.__name__, e)

            title, artist, album = tidy_title(title, artist, album, app)
            self.state = {
                "active": True, "id": tid, "title": title, "artist": artist, "album": album,
                "app": app, "playing": playing, "position": position, "duration": duration or None,
                "art": art_id,
            }
        except Exception as e:
            log.debug("poll error: %s", e)

    async def control(self, action):
        if self.demo:
            return self._demo_control(action)
        s = self.session
        try:
            if s is not None:
                if action == "playpause":
                    return bool(await s.try_toggle_play_pause_async())
                if action == "next":
                    return bool(await s.try_skip_next_async())
                if action == "prev":
                    return bool(await s.try_skip_previous_async())
        except Exception as e:
            log.info("Media control via player failed (%s); using media keys.", e)
        keys = {"playpause": "play_pause", "next": "next_track", "prev": "prev_track"}
        if action in keys:
            press_keys(keys[action])
            return True
        return False

    async def seek(self, seconds):
        if self.demo:
            d = self._demo
            d["started"] = time.time() - seconds
            d["paused_at"] = seconds
            return True
        s = self.session
        if s is None:
            return False
        try:
            start = secs(s.get_timeline_properties().start_time)
            return bool(await s.try_change_playback_position_async(int((start + seconds) * 10_000_000)))
        except Exception:
            return False

    # ---- demo data (made-up tracks so you can preview the page anywhere)
    DEMO_TRACKS = [
        {"title": "Neon Monsoon", "artist": "The Placeholder Band", "album": "Sample Sessions",
         "app": "Spotify", "duration": 214.0, "colors": ("#ff7a59", "#5b2a86")},
        {"title": "QUIET HOURS | DEMO ARTIST | LATE NIGHT TESTS | OFFICIAL VIDEO 2026", "artist": "Placeholder Records", "album": "",
         "app": "Chrome", "duration": 187.0, "colors": ("#2dd4bf", "#1e3a8a")},
        {"title": "Window Seat Weather", "artist": "Sample Choir", "album": "Test Pressing",
         "app": "Spotify", "duration": 160.0, "colors": ("#f5b544", "#7a2e12")},
    ]
    # made-up words for the demo songs (written for this project), so the lyrics view can be previewed offline
    DEMO_WORDS = [
        "Streetlights blinking in the rain", "Counting stations on the train", "",
        "Hum it low and hum it slow", "Every window starts to glow", "Neon rivers, paper sky",
        "Monsoon letters drifting by", "", "Hold the chorus, hold it near", "Turn it up so I can hear",
        "Neon monsoon, wash me through", "Every puddle shows the moon", "", "Second verse and still awake",
        "Coffee cups and lines we make", "Static on the radio", "Sing the part we didn't know", "",
        "Neon monsoon, wash me through", "Every puddle shows the moon", "One more time before the light",
        "Neon monsoon, say goodnight",
    ]

    def demo_lyrics(self):
        i = self._demo["i"] % len(self.DEMO_TRACKS)
        pick = self._demo.get("lypick", {}).get(i, 0)
        if i == 0:   # two versions, to try the "Wrong lyrics" button
            if pick == 2:
                return {"status": "hidden", "versions": 2, "pick": 2}
            words = self.DEMO_WORDS if pick == 0 else [w.upper() for w in self.DEMO_WORDS]
            return {"status": "synced", "src": "demo", "lines": [[8.0 + 5.2 * n, w] for n, w in enumerate(words)],
                    "match": "Neon Monsoon - The Placeholder Band" + (" (version 2)" if pick else ""),
                    "versions": 2, "pick": pick}
        if i == 2:
            return {"status": "plain", "src": "demo", "plain": self.DEMO_WORDS[:14], "versions": 1, "pick": 0,
                    "match": "Window Seat Weather - Sample Choir"}
        return {"status": "none", "versions": 0, "pick": 0}

    def demo_lyrics_next(self):
        i = self._demo["i"] % len(self.DEMO_TRACKS)
        n = {0: 2, 2: 1}.get(i, 0)
        picks = self._demo.setdefault("lypick", {})
        picks[i] = (picks.get(i, 0) + 1) % (n + 1) if n else 0
        return self.demo_lyrics()

    def _demo_track(self):
        return self.DEMO_TRACKS[self._demo["i"] % len(self.DEMO_TRACKS)]

    def _demo_poll(self):
        d, t = self._demo, self._demo_track()
        pos = (time.time() - d["started"]) if d["playing"] else d["paused_at"]
        if pos >= t["duration"]:
            d["started"] = time.time()
            pos = 0.0
        tid = hashlib.md5(t["title"].encode()).hexdigest()[:12]
        if tid not in self.art:
            a, b = t["colors"]
            svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300">'
                   f'<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{a}"/>'
                   f'<stop offset="1" stop-color="{b}"/></linearGradient></defs><rect width="300" height="300" fill="url(#g)"/>'
                   f'<circle cx="150" cy="170" r="78" fill="#fff4d6" fill-opacity=".85"/>'
                   + "".join(f'<rect x="0" y="{176 + i * 15}" width="300" height="{3 + i * 2}" fill="{b}"/>' for i in range(8))
                   + '</svg>').encode()
            self.art[tid] = (svg, "image/svg+xml")
        self.track_id = tid
        title, artist, album = tidy_title(t["title"], t["artist"], t["album"], t["app"])
        self.state = {"active": True, "id": tid, "title": title, "artist": artist, "album": album,
                      "app": t["app"], "playing": d["playing"], "position": pos, "duration": t["duration"],
                      "art": tid}

    def _demo_control(self, action):
        d = self._demo
        if action == "playpause":
            if d["playing"]:
                d["paused_at"] = time.time() - d["started"]
            else:
                d["started"] = time.time() - d["paused_at"]
            d["playing"] = not d["playing"]
        elif action in ("next", "prev"):
            d["i"] += 1 if action == "next" else -1
            d["started"], d["playing"] = time.time(), True
        return True


# --------------------------------------------------------------------------- shortcuts (keyboard + launching)

VK = {"ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "windows": 0x5B,
      "esc": 0x1B, "escape": 0x1B, "tab": 0x09, "enter": 0x0D, "space": 0x20, "backspace": 0x08,
      "delete": 0x2E, "del": 0x2E, "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21,
      "pagedown": 0x22, "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
      "printscreen": 0x2C, "prtsc": 0x2C, "volume_up": 0xAF, "volume_down": 0xAE,
      "volume_mute": 0xAD, "play_pause": 0xB3, "next_track": 0xB0, "prev_track": 0xB1,
      "stop": 0xB2, ",": 0xBC, ".": 0xBE, "/": 0xBF, ";": 0xBA, "-": 0xBD, "=": 0xBB, "`": 0xC0}
VK.update({chr(c): c for c in range(ord("A"), ord("Z") + 1)})
VK.update({chr(c).lower(): c for c in range(ord("A"), ord("Z") + 1)})
VK.update({str(n): 0x30 + n for n in range(10)})
VK.update({f"f{n}": 0x6F + n for n in range(1, 25)})
EXTENDED = {0x5B, 0x2E, 0x2D, 0x24, 0x23, 0x21, 0x22, 0x25, 0x26, 0x27, 0x28, 0x2C,
            0xAF, 0xAE, 0xAD, 0xB3, 0xB0, 0xB1, 0xB2}


def press_keys(combo, repeat=1):
    keys = []
    for part in combo.replace(" ", "").split("+"):
        if part.lower() not in VK and part not in VK:
            raise ValueError(f'unknown key "{part}"')
        keys.append(VK.get(part, VK.get(part.lower())))
    if not IS_WIN:
        log.info("[preview] would press %s x%d", combo, repeat)
        return
    user32 = ctypes.windll.user32
    for _ in range(max(1, int(repeat))):
        for k in keys:
            user32.keybd_event(k, 0, 0x1 if k in EXTENDED else 0, 0)
        for k in reversed(keys):
            user32.keybd_event(k, 0, (0x1 if k in EXTENDED else 0) | 0x2, 0)
        time.sleep(0.03)


def run_shortcut(sc):
    kind, target = sc.get("type", "open"), os.path.expandvars(sc.get("target", ""))
    if not IS_WIN:
        log.info("[preview] would %s %r", kind, target)
        if kind == "keys":
            press_keys(target, sc.get("repeat", 1))
        return
    if kind == "open":
        os.startfile(target)
    elif kind == "run":
        subprocess.Popen(target, shell=True, cwd=str(Path.home()),
                         env=dict(os.environ, NoDefaultCurrentDirectoryInExePath="1"),
                         creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    elif kind == "keys":
        press_keys(target, sc.get("repeat", 1))
    elif kind == "lock":
        ctypes.windll.user32.LockWorkStation()
    else:
        raise ValueError(f'unknown shortcut type "{kind}"')


# --------------------------------------------------------------------------- which browser a website opens in

BROWSER_EXE = {"chrome": "chrome.exe", "edge": "msedge.exe", "firefox": "firefox.exe", "brave": "brave.exe",
               "opera": "opera.exe", "vivaldi": "vivaldi.exe"}
BROWSER_NAME = {"chrome": "Chrome", "edge": "Edge", "firefox": "Firefox", "brave": "Brave", "opera": "Opera",
                "vivaldi": "Vivaldi", "system": "Windows default"}
BROWSER_DIRS = {
    "chrome": [r"%ProgramFiles%\Google\Chrome\Application", r"%ProgramFiles(x86)%\Google\Chrome\Application",
               r"%LOCALAPPDATA%\Google\Chrome\Application"],
    "edge": [r"%ProgramFiles(x86)%\Microsoft\Edge\Application", r"%ProgramFiles%\Microsoft\Edge\Application"],
    "firefox": [r"%ProgramFiles%\Mozilla Firefox", r"%ProgramFiles(x86)%\Mozilla Firefox"],
    "brave": [r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application",
              r"%LOCALAPPDATA%\BraveSoftware\Brave-Browser\Application"],
    "opera": [r"%LOCALAPPDATA%\Programs\Opera"],
    "vivaldi": [r"%LOCALAPPDATA%\Vivaldi\Application"],
}
BROWSER_BASES = set(BROWSER_EXE.values())
_BROWSER_FOUND = {}


def browser_exe(name):
    """Full path of chrome.exe / msedge.exe / ... if that browser is installed."""
    if name not in _BROWSER_FOUND:
        path, exe = None, BROWSER_EXE.get(name)
        if exe and IS_WIN:
            for p in app_paths(exe) + [os.path.join(os.path.expandvars(d), exe) for d in BROWSER_DIRS.get(name, [])]:
                if p and os.path.isfile(p):
                    path = p
                    break
        _BROWSER_FOUND[name] = path
    return _BROWSER_FOUND[name]


def installed_browsers():
    if ARGS.demo or not IS_WIN:
        return ["chrome", "edge", "firefox"]
    return [b for b in BROWSER_EXE if browser_exe(b)]


def open_url(url, browser=""):
    """Open a website in the browser chosen for that button (or config.json's "browser", or Windows' default)."""
    b = (browser or CONFIG.get("browser") or "system").lower()
    if not IS_WIN:
        log.info("[preview] would open %s in %s", url, BROWSER_NAME.get(b, b))
        return
    exe = browser_exe(b) if b in BROWSER_EXE else None
    if exe:
        subprocess.Popen([exe, url], close_fds=True)
        return
    if b in BROWSER_EXE:
        log.info("%s isn't installed, opening %s in the Windows default browser", BROWSER_NAME[b], url)
    os.startfile(url)


# --------------------------------------------------------------------------- real app icons for the Deck

ICON_DIR = BASE / "icon-cache"


def png_encode(width, height, rgba):
    """Tiny PNG writer (RGBA, 8 bits per channel) so no image library is needed."""
    stride = width * 4
    raw = b"".join(b"\x00" + bytes(rgba[y * stride:(y + 1) * stride]) for y in range(height))

    def chunk(tag, data):
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 9)) + chunk(b"IEND", b""))


def exe_icon_png(path):
    """The icon Windows shows for an .exe / .ico / shortcut, as PNG bytes (or None).
    A picture file (.png / .jpg / .webp / .gif / .svg) is used as it is."""
    if not path or not os.path.exists(path):
        return None
    if path.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")):
        return Path(path).read_bytes()
    if not IS_WIN:
        return None
    from ctypes import wintypes as W
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32

    class ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", W.BOOL), ("xHotspot", W.DWORD), ("yHotspot", W.DWORD),
                    ("hbmMask", W.HBITMAP), ("hbmColor", W.HBITMAP)]

    class BIH(ctypes.Structure):
        _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                    ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                    ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                    ("biClrImportant", W.DWORD)]

    user32.PrivateExtractIconsW.argtypes = [W.LPCWSTR, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                            ctypes.POINTER(W.HICON), ctypes.POINTER(W.UINT), W.UINT, W.UINT]
    user32.PrivateExtractIconsW.restype = W.UINT
    user32.GetIconInfo.argtypes = [W.HICON, ctypes.POINTER(ICONINFO)]
    user32.DestroyIcon.argtypes = [W.HICON]
    user32.GetDC.argtypes = [W.HWND]
    user32.GetDC.restype = W.HDC
    user32.ReleaseDC.argtypes = [W.HWND, W.HDC]
    gdi32.GetDIBits.argtypes = [W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p, ctypes.POINTER(BIH), W.UINT]
    gdi32.DeleteObject.argtypes = [W.HGDIOBJ]

    for size in (128, 96, 64, 48, 32):
        hicon, iid = W.HICON(), W.UINT()
        n = user32.PrivateExtractIconsW(path, 0, size, size, ctypes.byref(hicon), ctypes.byref(iid), 1, 0)
        if n in (0, 0xFFFFFFFF) or not hicon:
            continue
        ii = ICONINFO()
        try:
            if not user32.GetIconInfo(hicon, ctypes.byref(ii)) or not ii.hbmColor:
                continue
            hdc = user32.GetDC(None)
            try:
                def bits(hbm):
                    bih = BIH(biSize=ctypes.sizeof(BIH), biWidth=size, biHeight=-size, biPlanes=1, biBitCount=32)
                    buf = (ctypes.c_ubyte * (size * size * 4))()
                    return bytes(buf) if gdi32.GetDIBits(hdc, hbm, 0, size, buf, ctypes.byref(bih), 0) else None
                color = bits(ii.hbmColor)
                mask = bits(ii.hbmMask) if ii.hbmMask else None
            finally:
                user32.ReleaseDC(None, hdc)
            if not color:
                continue
            px = bytearray(color)
            has_alpha = any(px[i] for i in range(3, len(px), 4))
            for i in range(0, len(px), 4):           # BGRA -> RGBA
                b, g, r, a = px[i], px[i + 1], px[i + 2], px[i + 3]
                if not has_alpha:
                    a = 0 if (mask and mask[i]) else 255
                px[i], px[i + 1], px[i + 2], px[i + 3] = r, g, b, a
            return png_encode(size, size, px)
        finally:
            if ii.hbmColor:
                gdi32.DeleteObject(ii.hbmColor)
            if ii.hbmMask:
                gdi32.DeleteObject(ii.hbmMask)
            user32.DestroyIcon(hicon)
    return None


def app_paths(name):
    """Where Windows says an app like chrome.exe is installed (the 'App Paths' registry list)."""
    if not IS_WIN or not name:
        return []
    import winreg
    exe = name if name.lower().endswith(".exe") else name + ".exe"
    found = []
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            with winreg.OpenKey(root, rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                value, _ = winreg.QueryValueEx(k, None)
                found.append(os.path.expandvars(str(value).strip('"')))
        except OSError:
            pass
    return found


# Where the standard buttons' apps usually live, so an older config.json still gets real icons.
ICON_HINTS = {
    "vs code": {"icon_path": r"%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe"},
    "chrome": {"icon_path": r"%ProgramFiles%\Google\Chrome\Application\chrome.exe"},
    "jupyter": {"icon_url": "jupyter.org"},
    "terminal": {"icon_path": r"%SystemRoot%\System32\cmd.exe"},
    "files": {"icon_path": r"%SystemRoot%\explorer.exe"},
    "calculator": {"icon_path": r"%SystemRoot%\System32\calc.exe"},
    "spotify": {"icon_path": r"%APPDATA%\Spotify\Spotify.exe", "icon_url": "open.spotify.com"},
    "task manager": {"icon_path": r"%SystemRoot%\System32\Taskmgr.exe"},
    "screenshot": {"icon_path": r"%SystemRoot%\System32\SnippingTool.exe"},
    "settings": {"icon_path": r"%SystemRoot%\ImmersiveControlPanel\SystemSettings.exe"},
}


def icon_sources(sc):
    """Places to take a button's real icon from, best first: ("exe", path) or ("site", url)."""
    out = []
    if sc.get("real_icon") is False:
        return out
    hint = {} if (sc.get("icon_path") or sc.get("icon_url")) else ICON_HINTS.get(str(sc.get("label", "")).strip().lower(), {})
    if sc.get("icon_path") or hint.get("icon_path"):
        out.append(("exe", os.path.expandvars(sc.get("icon_path") or hint["icon_path"])))
    if sc.get("icon_url") or hint.get("icon_url"):
        out.append(("site", sc.get("icon_url") or hint["icon_url"]))
    target = (sc.get("target") or "").strip()
    if re.match(r"https?://", target, re.I):
        out.append(("site", target))
    elif sc.get("type") in ("run", "open") and target and not re.match(r"^[a-z-]+:", target, re.I):
        words = [w for w in target.replace('""', " ").split() if w]
        if words and words[0].lower() == "start":
            words = words[1:]
        if words:
            name = words[0].strip('"')
            if os.path.isabs(name):
                out.append(("exe", name))
            for p in app_paths(name):
                out.append(("exe", p))
            w = shutil.which(name)
            if w:
                wp = Path(w)
                if wp.suffix.lower() in (".cmd", ".bat"):      # e.g. VS Code: ...\bin\code.cmd -> ...\Code.exe
                    out.append(("exe", str(wp.parent.parent / (wp.stem + ".exe"))))
                else:
                    out.append(("exe", w))
    return out


async def site_icon(client, url):
    domain = re.sub(r"^[a-z]+://", "", url, flags=re.I).split("/")[0] or url
    r = await client.get("https://www.google.com/s2/favicons", params={"domain": domain, "sz": 128},
                         follow_redirects=True)
    if r.status_code == 200 and (r.content[:4] in (b"\x89PNG", b"GIF8") or r.content[:3] == b"\xff\xd8\xff"):
        return r.content
    return None


PICTURE_EXT = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".svg")
ICON_VERSION = "3"            # bump to make every button look its icon up again
_SHELL = {"pool": None}


def _shell_pool():
    """One worker thread with COM set up the way Windows' shell expects."""
    if _SHELL["pool"] is None:
        def init():
            try:
                ctypes.windll.ole32.CoInitializeEx(None, 0x2)      # COINIT_APARTMENTTHREADED
            except Exception:
                pass
        _SHELL["pool"] = concurrent.futures.ThreadPoolExecutor(max_workers=1, initializer=init, thread_name_prefix="icons")
    return _SHELL["pool"]


async def in_shell(fn, *args):
    return await asyncio.get_running_loop().run_in_executor(_shell_pool(), fn, *args)


def _hbitmap_png(hbm):
    from ctypes import wintypes as W
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32

    class BITMAP(ctypes.Structure):
        _fields_ = [("bmType", W.LONG), ("bmWidth", W.LONG), ("bmHeight", W.LONG), ("bmWidthBytes", W.LONG),
                    ("bmPlanes", W.WORD), ("bmBitsPixel", W.WORD), ("bmBits", ctypes.c_void_p)]

    class BIH(ctypes.Structure):
        _fields_ = [("biSize", W.DWORD), ("biWidth", W.LONG), ("biHeight", W.LONG), ("biPlanes", W.WORD),
                    ("biBitCount", W.WORD), ("biCompression", W.DWORD), ("biSizeImage", W.DWORD),
                    ("biXPelsPerMeter", W.LONG), ("biYPelsPerMeter", W.LONG), ("biClrUsed", W.DWORD),
                    ("biClrImportant", W.DWORD)]

    gdi32.GetObjectW.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p]
    gdi32.GetDIBits.argtypes = [W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p, ctypes.POINTER(BIH), W.UINT]
    user32.GetDC.argtypes = [W.HWND]
    user32.GetDC.restype = W.HDC
    user32.ReleaseDC.argtypes = [W.HWND, W.HDC]
    bm = BITMAP()
    if not gdi32.GetObjectW(hbm, ctypes.sizeof(bm), ctypes.byref(bm)):
        return None
    w, h = bm.bmWidth, abs(bm.bmHeight)
    if not (0 < w <= 512 and 0 < h <= 512):
        return None
    bih = BIH(biSize=ctypes.sizeof(BIH), biWidth=w, biHeight=-h, biPlanes=1, biBitCount=32)
    buf = (ctypes.c_ubyte * (w * h * 4))()
    hdc = user32.GetDC(None)
    try:
        if not gdi32.GetDIBits(hdc, hbm, 0, h, buf, ctypes.byref(bih), 0):
            return None
    finally:
        user32.ReleaseDC(None, hdc)
    px = bytearray(buf)
    has_alpha = any(px[i] for i in range(3, len(px), 4))
    for i in range(0, len(px), 4):                       # BGRA -> RGBA
        px[i], px[i + 2] = px[i + 2], px[i]
        if not has_alpha:
            px[i + 3] = 255
    if not any(px[i] for i in range(3, len(px), 4)):
        return None
    return png_encode(w, h, px)


def shell_icon_png(name, size=128):
    """The icon Windows itself shows (taskbar / Start menu / File Explorer) for an .exe, a folder,
    a file or a Start-menu app ("shell:AppsFolder\\<app id>"), as PNG bytes."""
    if not IS_WIN or not name:
        return None
    from ctypes import wintypes as W
    shell32, ole32 = ctypes.windll.shell32, ctypes.windll.ole32

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                    ("Data4", ctypes.c_ubyte * 8)]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]

    ole32.IIDFromString.argtypes = [W.LPCWSTR, ctypes.POINTER(GUID)]
    ole32.IIDFromString.restype = ctypes.c_long
    shell32.SHCreateItemFromParsingName.argtypes = [W.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    shell32.SHCreateItemFromParsingName.restype = ctypes.c_long
    iid = GUID()
    if ole32.IIDFromString("{BCC18B79-BA16-442F-80C4-8A59C30C463B}", ctypes.byref(iid)) != 0:   # IShellItemImageFactory
        return None
    item = ctypes.c_void_p()
    if shell32.SHCreateItemFromParsingName(name, None, ctypes.byref(iid), ctypes.byref(item)) != 0 or not item.value:
        return None
    vtbl = ctypes.cast(item, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtbl[2])
    try:
        get_image = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, SIZE, ctypes.c_int,
                                       ctypes.POINTER(W.HBITMAP))(vtbl[3])
        hbm = W.HBITMAP()
        if get_image(item, SIZE(size, size), 0x4, ctypes.byref(hbm)) != 0 or not hbm:   # SIIGBF_ICONONLY
            return None
        try:
            return _hbitmap_png(hbm)
        finally:
            ctypes.windll.gdi32.DeleteObject(hbm)
    finally:
        release(item)


# Apps in the Start menu (desktop and Microsoft Store apps), so a button can show the same icon as Windows
START = {"apps": [], "at": 0.0}
START_NAMES = {"vs code": ["visual studio code"], "chrome": ["google chrome"], "files": ["file explorer"],
               "terminal": ["command prompt", "terminal"], "screenshot": ["snipping tool"], "edge": ["microsoft edge"],
               "jupyter": ["jupyter notebook"], "task manager": ["task manager"], "settings": ["settings"],
               "store": ["microsoft store"], "outlook": ["outlook (new)", "outlook"], "photos": ["photos"]}


def start_apps():
    if not IS_WIN:
        return []
    if START["at"] and time.time() - START["at"] < 900:
        return START["apps"]
    apps = []
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; Get-StartApps | ForEach-Object { $_.Name + [char]9 + $_.AppID }"],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        apps = [tuple(x.split("\t", 1)) for x in out.stdout.splitlines() if "\t" in x]
        log.info("Start menu apps found: %d", len(apps))
    except Exception as e:
        log.info("Couldn't list Start menu apps (%s)", e)
    START["apps"], START["at"] = apps, time.time()
    return apps


def start_app_id(name, exact_only=False):
    """Start-menu app id for a button / window name ("VS Code" -> Visual Studio Code's id)."""
    n = str(name or "").strip().lower()
    if not n:
        return None
    apps = start_apps()
    wanted = START_NAMES.get(n, []) + [n]
    for w in wanted:
        for nm, aid in apps:
            if nm.strip().lower() == w:
                return aid
    if exact_only:
        return None
    for w in wanted:                          # "Jupyter Notebook (anaconda3)", "Word 2016"
        for nm, aid in apps:
            if nm.strip().lower().startswith(w + " "):
                return aid
    return None


def icon_plan(sc):
    """Where to take a button's icon from, best first."""
    if sc.get("real_icon") is False:
        return []
    kind, out = sc.get("type", "open"), []
    ip = os.path.expandvars(str(sc.get("icon_path") or "")).strip()
    if ip.lower().endswith(PICTURE_EXT):
        out.append(("file", ip))                                   # your own picture always wins
    target = os.path.expandvars(str(sc.get("target", ""))).strip()
    if kind == "open" and target and ntpath.isabs(target) and os.path.exists(target):
        out.append(("shell", target))                              # a folder / file: what Explorer shows for it
    if kind in ("open", "run") or (kind == "keys" and sc.get("icon_path")):
        aid = start_app_id(sc.get("label"), exact_only=is_site(sc))
        if aid:
            out.append(("shell", "shell:AppsFolder\\" + aid))     # the Start-menu / taskbar icon
    for k, where in icon_sources(sc):
        if k == "exe":
            out.append(("file" if where.lower().endswith(PICTURE_EXT) else "exe", where))
        else:
            out.append(("site", where))
    return out


def wants_icon(sc):
    if sc.get("real_icon") is False:
        return False
    kind = sc.get("type", "open")
    return kind in ("open", "run") or bool(sc.get("icon_path") or sc.get("icon_url"))


async def find_icon(sc):
    for kind, where in await asyncio.to_thread(icon_plan, sc):
        try:
            if kind == "file":
                data = Path(where).read_bytes() if os.path.isfile(where) else None
            elif kind == "shell":
                data = await in_shell(shell_icon_png, where)
            elif kind == "exe":
                data = (await in_shell(shell_icon_png, where)) if os.path.exists(where) else None
                data = data or await asyncio.to_thread(exe_icon_png, where)
            else:
                data = await site_icon(client, where)
            if data:
                return data
        except Exception as e:
            log.info("Icon for %s from %s failed: %s", sc.get("label"), where, e)
    log.info("No icon found for %s", sc.get("label"))
    return None


async def icon_response(sc):
    """The real icon for a button (cached in icon-cache/), or 404."""
    key = hashlib.md5(json.dumps([ICON_VERSION, sc.get("label")] + [sc.get(k) for k in ("icon_path", "icon_url", "target", "type")]).encode()).hexdigest()[:12]
    hit, miss = ICON_DIR / f"{key}.png", ICON_DIR / f"{key}.none"
    headers = {"Cache-Control": "max-age=86400"}
    if hit.exists():
        data = hit.read_bytes()
        return Response(content=data, media_type=sniff_image(data), headers=headers)
    if miss.exists() and time.time() - miss.stat().st_mtime < 6 * 3600:
        raise HTTPException(404)
    data = await find_icon(sc)
    ICON_DIR.mkdir(exist_ok=True)
    if not data:
        miss.write_text("")
        raise HTTPException(404)
    hit.write_bytes(data)
    return Response(content=data, media_type=sniff_image(data), headers=headers)


# --------------------------------------------------------------------------- the Deck: config.json buttons + websites added on the phone

SITE_RE = re.compile(r"^https?://", re.I)
PALETTE = ["#4f8cff", "#3ddc84", "#ff5a5f", "#f5b544", "#b18cff", "#2dd4bf"]


def is_site(sc):
    return sc.get("type", "open") == "open" and bool(SITE_RE.match(str(sc.get("target", "")).strip()))


def deck_saved():
    d = load_data().get("deck") or {}
    return {"hidden": [str(x) for x in d["hidden"]] if isinstance(d.get("hidden"), list) else None,
            "order": [str(x) for x in d.get("order", []) if x],
            "custom": [c for c in d.get("custom", []) if isinstance(c, dict) and c.get("id") and c.get("url")],
            "over": {str(k): v for k, v in (d.get("over") or {}).items() if isinstance(v, dict)}}


def save_deck(dk):
    d = load_data()
    d["deck"] = dk
    save_data(d)


def deck_entries(dk=None):
    """Every button in display order: {"id", "sc" (what it runs), "site", "custom", "hidden"}."""
    dk = dk or deck_saved()
    out, seen = [], set()
    for i, sc in enumerate(CONFIG.get("shortcuts", [])):
        sid = "s:" + str(sc.get("label") or f"#{i}")
        while sid in seen:
            sid += "+"
        seen.add(sid)
        s2, site, over = dict(sc), is_site(sc), dk["over"].get(sid, {})
        if over.get("label"):
            s2["label"] = over["label"]
        if site and over.get("url"):
            s2["target"] = over["url"]
        if site and "browser" in over:
            s2["browser"] = over["browser"]
        out.append({"id": sid, "sc": s2, "site": site, "custom": False, "cfg_hidden": bool(sc.get("hidden"))})
    for c in dk["custom"]:
        n = int(hashlib.md5(c["url"].encode()).hexdigest(), 16)
        out.append({"id": c["id"], "site": True, "custom": True, "cfg_hidden": False,
                    "sc": {"label": c.get("label") or "Website", "type": "open", "target": c["url"], "icon": "globe",
                           "color": c.get("color") or PALETTE[n % len(PALETTE)], "browser": c.get("browser", "")}})
    hidden = set(dk["hidden"]) if dk["hidden"] is not None else {e["id"] for e in out if e["cfg_hidden"]}
    rank = {k: i for i, k in enumerate(dk["order"])}
    out = [e for _, e in sorted(enumerate(out), key=lambda p: (rank.get(p[1]["id"], 10_000 + p[0]), p[0]))]
    for e in out:
        e["hidden"] = e["id"] in hidden
    return out


def deck_public():
    items = []
    for e in deck_entries():
        sc = e["sc"]
        d = {"id": e["id"], "label": sc.get("label", "?"), "icon": sc.get("icon", "globe" if e["site"] else ""),
             "color": sc.get("color", ""), "real": wants_icon(sc), "confirm": bool(sc.get("confirm")),
             "hidden": e["hidden"], "custom": e["custom"], "site": e["site"]}
        if e["site"]:
            d["url"], d["browser"] = sc.get("target", ""), sc.get("browser", "")
        items.append(d)
    default = (CONFIG.get("browser") or "system").lower()
    return {"items": items, "default_browser": default,
            "hidden": [str(i["id"])[2:] for i in items if i["hidden"] and not i["custom"]],     # for older pages
            "browsers": [{"id": b, "name": BROWSER_NAME[b]} for b in installed_browsers()]}


def clean_url(u):
    u = str(u or "").strip()
    if not u:
        return None
    if not re.match(r"^[a-z][a-z0-9+.-]*://", u, re.I):
        u = "https://" + u
    host = re.sub(r"^[a-z]+://", "", u, flags=re.I).split("/")[0]
    if not SITE_RE.match(u) or len(u) > 500 or re.search(r"\s", u) or not host or ("." not in host and not host.startswith("localhost")):
        return None
    return u


def clean_browser(b):
    b = str(b or "").lower()
    return b if b in BROWSER_EXE or b in ("", "system") else ""


# ---- which buttons are open on the laptop right now (green ring on the phone)

RUN = {"ids": {}, "wins": {}, "rules": {}}
CLIENT = {"at": 0.0}
EXE_ALIASES = {"cmd.exe": {"windowsterminal.exe"}, "powershell.exe": {"windowsterminal.exe"},
               "calc.exe": {"calculatorapp.exe"}, "taskmgr.exe": set()}
HOST_SKIP = ("www.", "m.", "web.")


def _site_words(sc):
    host = re.sub(r"^[a-z]+://", "", str(sc.get("target", "")), flags=re.I).split("/")[0].lower()
    for p in HOST_SKIP:
        if host.startswith(p):
            host = host[len(p):]
    parts, words = host.split("."), {str(sc.get("label", "")).strip().lower()}
    if len(parts) == 2 or (len(parts) == 3 and parts[1] in ("co", "com", "org", "net", "ac", "gov", "edu")):
        words.add(parts[0])          # youtube.com -> "youtube" (mail.google.com has no safe word: uses the name only)
    return {w for w in words if len(w) >= 3}


def match_rule(e):
    """How to spot a button's app among the open windows."""
    sc = e["sc"]
    key = json.dumps([e["id"], sc.get("label"), sc.get("target"), sc.get("type")])
    if key in RUN["rules"]:
        return RUN["rules"][key]
    rule = None
    label = str(sc.get("label", "")).strip().lower()
    target = os.path.expandvars(str(sc.get("target", ""))).strip()
    if isinstance(sc.get("running"), list):                           # config.json: "running": ["Jupyter"]
        rule = {"words": {str(w).lower() for w in sc["running"] if str(w).strip()}, "exes": set(), "any": True}
    elif e["site"]:
        rule = {"words": _site_words(sc), "exes": BROWSER_BASES, "exact": label}
    elif sc.get("type") in ("open", "run", "keys") and sc.get("real_icon") is not False:
        exes = set()
        if sc.get("type") == "open" and target and ntpath.isabs(target) and not ntpath.splitext(target)[1]:
            rule = {"folder": ntpath.basename(target.rstrip("\\/")).lower()}       # a folder like Downloads
        else:
            for kind, where in icon_sources(sc):
                if kind == "exe" and where.lower().endswith(".exe"):
                    exes.add(ntpath.basename(where).lower())
            if sc.get("type") == "run":
                words = [w.strip('"') for w in target.split() if w.lower() != "start"]
                if words and (len(words) == 1 or not words[0].lower().startswith(("cmd", "powershell"))):
                    exes.add(ntpath.basename(words[0]).lower() + ("" if words[0].lower().endswith(".exe") else ".exe"))
            for x in list(exes):
                exes |= EXE_ALIASES.get(x, set())
            if exes or (label and sc.get("type") != "keys"):
                rule = {"exes": exes, "uwp": label}
    RUN["rules"][key] = rule
    return rule


def _page_title(w):
    """'Song - YouTube - Google Chrome' -> 'Song - YouTube' (drop the browser's own name)."""
    t = w["title"]
    if w["base"] in BROWSER_BASES and " - " in t:
        t = t.rsplit(" - ", 1)[0]
    return t.lower()


def _has_word(text, word):
    return re.search(r"(?<![a-z0-9])" + re.escape(word) + r"(?![a-z0-9])", text) is not None


def win_matches(rule, w):
    title = w["title"].lower()
    if "folder" in rule:
        return w["base"] == "explorer.exe" and (title == rule["folder"] or title.startswith(rule["folder"] + " - "))
    if rule.get("any"):
        return any(_has_word(title, x) for x in rule["words"])
    if "words" in rule:                                                # a website
        if w["base"] in rule["exes"]:
            return any(_has_word(_page_title(w), x) for x in rule["words"])
        return bool(rule.get("exact")) and title == rule["exact"]      # its desktop app / installed web app
    if w["base"] in rule["exes"]:
        return True
    lab = rule.get("uwp")
    return bool(w["uwp"] and lab and (title == lab or title.endswith(" - " + lab) or title.startswith(lab + " - ")))


def compute_running():
    wins, fg = enum_windows()
    ids, hw = {}, {}
    for e in deck_entries():
        rule = match_rule(e)
        if not rule:
            continue
        hits = [w["hwnd"] for w in wins if win_matches(rule, w)]
        if hits:
            hw[e["id"]] = hits
            ids[e["id"]] = 2 if fg in hits else 1
    return ids, hw


async def run_loop():
    while True:
        if time.time() - CLIENT["at"] < 15 and not LOCK["locked"]:   # only while the phone is looking
            try:
                RUN["ids"], RUN["wins"] = await asyncio.to_thread(compute_running)
            except Exception as e:
                log.debug("open-app check failed: %s", e)
        await asyncio.sleep(2)


# --------------------------------------------------------------------------- lyrics (from LRCLIB, a free, open lyrics library)

LYRICS_DIR = BASE / "lyrics-cache"
LYR = {"mem": {}, "tasks": {}}
LRC_TIME = re.compile(r"\[(\d+):(\d+(?:[.:]\d+)?)\]")


def parse_lrc(text):
    """'[01:02.50] words' lines -> [[62.5, 'words'], ...] sorted by time."""
    offset, lines = 0.0, []
    for raw in str(text or "").splitlines():
        m = re.match(r"^\s*\[offset:\s*([+-]?\d+)\s*\]", raw, re.I)
        if m:
            offset = int(m.group(1)) / 1000
            continue
        stamps = LRC_TIME.findall(raw)
        if not stamps:
            continue
        words = re.sub(r"<\d+:\d+(?:[.:]\d+)?>", "", LRC_TIME.sub("", raw)).strip()
        for mm, ss in stamps:
            lines.append([round(int(mm) * 60 + float(ss.replace(":", ".")) - offset, 2), words])
    lines.sort(key=lambda x: x[0])
    return lines


def _norm(s):
    s = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", str(s or "").lower())
    return re.sub(r"\s+", " ", re.sub(r"[^\w]+", " ", s)).strip()


def _search_title(t):
    t = re.sub(r"\s*[\(\[]\s*(feat|ft|with)\.?\s[^\)\]]*[\)\]]", "", t, flags=re.I)
    t = re.sub(r"\s+-\s+(\d{4}\s+)?(remaster(ed)?|live|radio edit|mono|stereo).*$", "", t, flags=re.I)
    return t.strip() or t


# Record labels / channels that upload songs: their name is not the singer, so it can't confirm a match.
LABEL_CHANNEL = re.compile(
    r"^(t[\s\-]?series|sony music.*|zee music.*|saregama.*|tips (official|music|films)|speed records|yrf|"
    r"white hill.*|desi melodies|times music.*|eros now.*|venus.*|shemaroo.*|crown records|aditya music.*|"
    r"lahari music.*|think music.*|universal music.*|warner music.*|vevo|geet mp3|jjust music|"
    r"music|unknown|various artists|.*\brecords?|.*music company|.*music india|.*\bfilms?)$", re.I)


def _core(t):
    """Song name without extras: 'Kesariya (From "Brahmastra") [Lofi] - Remastered 2011' -> 'kesariya'."""
    t = re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", str(t or ""))
    t = re.sub(r"\s+-\s+.*\b(remaster(ed)?|live|version|edit|mix|mono|stereo|from)\b.*$", "", t, flags=re.I)
    t = re.sub(r"\s+(feat|ft)\.?\s.*$", "", t, flags=re.I)
    return _norm(t)


def _people(a):
    a = re.sub(r"\s*-\s*topic$|vevo$|\s+official$|\s+music$", "", str(a or ""), flags=re.I)
    names = re.split(r"\s*(?:,|&|/|;|\+|\bx\b|\band\b|\bfeat\.?|\bft\.?|\bwith\b)\s*", a, flags=re.I)
    return {_norm(n) for n in names if _norm(n)}


def singer_known(artist):
    a = str(artist or "").strip()
    return bool(a) and not LABEL_CHANNEL.match(a)


def same_people(a, b):
    pa, pb = _people(a), _people(b)
    if not pa or not pb:
        return False
    for x in pa:
        for y in pb:
            if x == y or (len(x) > 3 and len(y) > 3 and (x in y or y in x)):
                return True
    return False


def title_match(a, b):
    a, b = _core(a), _core(b)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    r = difflib.SequenceMatcher(None, a, b).ratio()
    short, long_ = sorted((a, b), key=len)
    if len(short) >= 4 and short in long_ and len(short) / len(long_) >= 0.6:
        r = max(r, 0.9)
    return r


def rank_lyrics(results, title, artist, duration, from_browser):
    """Only versions that are really this song: same name, same singer (when we know the singer),
    same length. A wrong song's lyrics are worse than none."""
    tol = 6.0 if from_browser else 3.0          # videos are often a few seconds longer than the song
    known = singer_known(artist)
    out, seen = [], set()
    for r in results:
        if not isinstance(r, dict) or r.get("id") in seen:
            continue
        seen.add(r.get("id"))
        if not (r.get("syncedLyrics") or r.get("plainLyrics") or r.get("instrumental")):
            continue
        tm = title_match(r.get("trackName"), title)
        if tm < 0.82:
            continue
        d = r.get("duration")
        diff = abs(float(d) - duration) if (duration and d) else None
        if diff is not None and diff > tol:
            continue
        people = same_people(r.get("artistName"), artist) if known else False
        if known and not people:
            continue                              # same name, different singer: a different song
        if not known and diff is None:
            continue                              # nothing to confirm it with
        score = (10 if r.get("syncedLyrics") else 4) + tm * 5 + (4 if people else 0) - (diff or 0) * 0.6
        out.append((score, r))
    out.sort(key=lambda x: -x[0])
    return [r for _, r in out[:5]]


def lyrics_result(r):
    if not r:
        return {"status": "none"}
    match = " - ".join(x for x in (r.get("trackName"), r.get("artistName")) if x)
    if r.get("syncedLyrics"):
        lines = parse_lrc(r["syncedLyrics"])
        if lines:
            return {"status": "synced", "lines": lines, "src": "LRCLIB", "match": match}
    if r.get("plainLyrics"):
        return {"status": "plain", "plain": [x.rstrip() for x in r["plainLyrics"].splitlines()], "src": "LRCLIB",
                "match": match}
    if r.get("instrumental"):
        return {"status": "instrumental", "src": "LRCLIB", "match": match}
    return {"status": "none"}


async def fetch_lyrics(title, artist, album, duration, from_browser=False):
    """Candidates from LRCLIB, best first (an empty list = no trustworthy lyrics)."""
    async def call(path, params):
        r = await client.get("https://lrclib.net/api" + path, params=params, timeout=8)
        if r.status_code in (400, 404):
            return None
        r.raise_for_status()
        return r.json()

    found = []
    singer = artist if singer_known(artist) else ""
    if singer and duration:                                    # 1. exact match (Spotify gives all of this)
        p = {"track_name": title, "artist_name": singer, "duration": round(duration)}
        if album:
            p["album_name"] = album
        j = await call("/get", p)
        if isinstance(j, dict):
            found.append(j)
    t = _search_title(title)
    core = re.sub(r"\s+", " ", re.sub(r"[\(\[][^\)\]]*[\)\]]", " ", t)).strip() or t
    queries = ([{"track_name": core, "artist_name": singer}] if singer else []) + [{"q": f"{core} {singer}".strip()}]
    if singer:
        queries.append({"track_name": core})
    for p in queries:
        j = await call("/search", p)
        if isinstance(j, list):
            found.extend(j)
        if len(rank_lyrics(found, title, artist, duration, from_browser)) >= 3:
            break
    return rank_lyrics(found, title, artist, duration, from_browser)


def lyrics_key(st):
    raw = f'v2|{_norm(st.get("title"))}|{_norm(st.get("artist"))}|{round(st.get("duration") or 0)}'
    return hashlib.md5(raw.encode()).hexdigest()[:16]


def lyrics_view(entry):
    """What the phone gets: the chosen version (entry["pick"]), or nothing if the user hid them all."""
    cands, pick = entry.get("cands") or [], int(entry.get("pick") or 0)
    if entry.get("status") == "error":
        return {"status": "error"}
    if not cands:
        return {"status": "none", "versions": 0, "pick": 0}
    if pick >= len(cands):
        return {"status": "hidden", "versions": len(cands), "pick": pick}
    return dict(lyrics_result(cands[pick]), versions=len(cands), pick=pick)


def _save_lyrics(key, entry):
    if len(LYR["mem"]) > 200:
        LYR["mem"].clear()
    LYR["mem"][key] = entry
    if entry.get("status") == "error":
        return
    try:
        LYRICS_DIR.mkdir(exist_ok=True)
        (LYRICS_DIR / f"{key}.json").write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
    except Exception:
        pass


async def _lyrics_lookup(key, st):
    try:
        cands = await fetch_lyrics(st.get("title", ""), st.get("artist", ""), st.get("album", ""), st.get("duration"),
                                   st.get("app") in BROWSERS)
    except Exception as e:
        log.info("Lyrics lookup failed (%s)", e.__class__.__name__)
        return {"status": "error"}
    keep = ("id", "trackName", "artistName", "duration", "syncedLyrics", "plainLyrics", "instrumental")
    entry = {"cands": [{k: c.get(k) for k in keep} for c in cands], "pick": 0, "at": time.time()}
    _save_lyrics(key, entry)
    log.info("Lyrics for %s: %s", st.get("title"),
             f"{len(cands)} matching version(s)" if cands else "none that really match")
    return entry


async def lyrics_entry(st):
    key = lyrics_key(st)
    if key in LYR["mem"]:
        return key, LYR["mem"][key]
    f = LYRICS_DIR / f"{key}.json"
    try:
        if f.exists():
            d = json.loads(f.read_text(encoding="utf-8"))
            if d.get("cands") or time.time() - f.stat().st_mtime < 86400:   # missing ones: look again tomorrow
                LYR["mem"][key] = d
                return key, d
    except Exception:
        pass
    task = LYR["tasks"].get(key)
    if task is None:
        task = LYR["tasks"][key] = asyncio.ensure_future(_lyrics_lookup(key, dict(st)))
        task.add_done_callback(lambda _t: LYR["tasks"].pop(key, None))
    return key, await asyncio.shield(task)


async def lyrics_for(st):
    _, entry = await lyrics_entry(st)
    return lyrics_view(entry)


async def lyrics_next(st):
    """'Wrong lyrics': show the next matching version; after the last one, hide lyrics for this song."""
    key, entry = await lyrics_entry(st)
    if entry.get("status") == "error":
        return {"status": "error"}
    n = len(entry.get("cands") or [])
    entry = dict(entry, pick=(int(entry.get("pick") or 0) + 1) % (n + 1) if n else 0)
    _save_lyrics(key, entry)
    return lyrics_view(entry)


# --------------------------------------------------------------------------- wallpapers (your own pictures)

WALL_DIR = BASE / "wallpapers"
WALL_EXT = (".jpg", ".jpeg", ".png", ".webp", ".gif")


def wallpaper_names():
    try:
        return sorted(p.name for p in WALL_DIR.iterdir() if p.is_file() and p.suffix.lower() in WALL_EXT)
    except Exception:
        return []


# --------------------------------------------------------------------------- laptop volume

VOL = {"level": None, "muted": None, "ep": None, "at": 0.0, "demo": {"level": 42, "muted": False}}


def _endpoint():
    """Windows master-volume control (pycaw). Re-found every 10 s so new headphones are picked up."""
    if VOL["ep"] is not None and time.time() - VOL["at"] < 10:
        return VOL["ep"]
    if not hasattr(sys, "coinit_flags"):
        sys.coinit_flags = 0          # same COM mode as the music code (multi-threaded)
    from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume
    dev = AudioUtilities.GetSpeakers()
    ep = getattr(dev, "EndpointVolume", None)
    if ep is None:                    # older pycaw
        from comtypes import CLSCTX_ALL
        iface = dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
        ep = ctypes.cast(iface, ctypes.POINTER(IAudioEndpointVolume))
    VOL["ep"], VOL["at"] = ep, time.time()
    return ep


def read_volume():
    if ARGS.demo or not IS_WIN:
        d = VOL["demo"]
        return d["level"], d["muted"]
    try:
        ep = _endpoint()
        return round(ep.GetMasterVolumeLevelScalar() * 100), bool(ep.GetMute())
    except Exception as e:
        VOL["ep"] = None
        log.debug("volume read failed: %s", e)
        return None, None


def write_volume(level=None, muted=None, step=None):
    if ARGS.demo or not IS_WIN:
        d = VOL["demo"]
        if level is not None:
            d["level"] = max(0, min(100, int(level)))
        if step is not None:
            d["level"] = max(0, min(100, d["level"] + int(step)))
        if muted is not None:
            d["muted"] = bool(muted)
        return read_volume()
    try:
        ep = _endpoint()
        if step is not None:
            level = max(0, min(100, round(ep.GetMasterVolumeLevelScalar() * 100) + int(step)))
        if level is not None:
            ep.SetMasterVolumeLevelScalar(max(0, min(100, float(level))) / 100, None)
            if level > 0 and ep.GetMute():
                ep.SetMute(0, None)
        if muted is not None:
            ep.SetMute(1 if muted else 0, None)
        return read_volume()
    except Exception as e:            # no pycaw: fall back to the volume keys
        log.info("volume control via keys (%s)", e)
        if muted is not None:
            press_keys("volume_mute")
        elif step:
            press_keys("volume_up" if step > 0 else "volume_down", max(1, abs(int(step)) // 2))
        return None, None


# --------------------------------------------------------------------------- open apps on the laptop

SKIP_EXE = {"textinputhost.exe", "shellexperiencehost.exe", "searchhost.exe", "searchapp.exe", "startmenuexperiencehost.exe",
            "lockapp.exe", "widgets.exe", "systemsettingsbroker.exe", "gamebar.exe", "nvidia share.exe", "python.exe",
            "pythonw.exe"}
APPS = {"map": {}, "names": {}}
DEMO_APPS = [("Visual Studio Code", "server.py - desk-dock", "Code.exe"),
             ("Google Chrome", "Lo-fi beats to study to - YouTube - Google Chrome", "chrome.exe"),
             ("Spotify", "Spotify Premium", "Spotify.exe"), ("File Explorer", "Downloads", "explorer.exe"),
             ("Jupyter Notebook", "C:\\WINDOWS\\system32\\cmd.exe - jupyter notebook", "cmd.exe"),
             ("Microsoft Word", "Report.docx - Word", "WINWORD.EXE"),
             ("Calculator", "Calculator", "ApplicationFrameHost.exe")]


def _file_description(path):
    """Friendly app name from the .exe ('Visual Studio Code', 'Google Chrome')."""
    if path in APPS["names"]:
        return APPS["names"][path]
    name = ""
    try:
        ver = ctypes.windll.version
        size = ver.GetFileVersionInfoSizeW(path, None)
        if size:
            buf = ctypes.create_string_buffer(size)
            ver.GetFileVersionInfoW(path, 0, size, buf)
            ptr, ln = ctypes.c_void_p(), ctypes.c_uint()
            if ver.VerQueryValueW(buf, "\\VarFileInfo\\Translation", ctypes.byref(ptr), ctypes.byref(ln)) and ln.value >= 4:
                lang, cp = ctypes.cast(ptr, ctypes.POINTER(ctypes.c_ushort * 2)).contents
                key = "\\StringFileInfo\\%04x%04x\\FileDescription" % (lang, cp)
                if ver.VerQueryValueW(buf, key, ctypes.byref(ptr), ctypes.byref(ln)) and ln.value:
                    name = ctypes.wstring_at(ptr, ln.value - 1).strip()
    except Exception:
        pass
    if not name or len(name) > 40:
        name = Path(path).stem.replace("_", " ").title()
    APPS["names"][path] = name
    return name


def enum_windows():
    """Every app window on the laptop's screen: hwnd, exe path, exe name, title, uwp.
    Also returns the window you are using right now (the foreground one)."""
    if ARGS.demo or not IS_WIN:
        demo = APPS.setdefault("demo", list(DEMO_APPS))
        wins = [{"hwnd": i + 1, "exe": "C:\\demo\\" + exe, "base": exe.lower(), "title": title, "name": name,
                 "uwp": exe.lower() == "applicationframehost.exe"} for i, (name, title, exe) in enumerate(demo)]
        return wins, (1 if wins else 0)
    from ctypes import wintypes as W
    user32, dwm = ctypes.windll.user32, ctypes.windll.dwmapi
    own = os.getpid()
    wins, exes = [], {}
    PROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

    def visit(hwnd, _):
        try:
            if not user32.IsWindowVisible(hwnd) or user32.GetWindow(hwnd, 4):        # GW_OWNER
                return True
            ex = user32.GetWindowLongW(hwnd, -20)                                    # GWL_EXSTYLE
            if ex & 0x80 and not ex & 0x40000:                                       # tool window
                return True
            cloaked = W.DWORD()
            dwm.DwmGetWindowAttribute(hwnd, 14, ctypes.byref(cloaked), ctypes.sizeof(cloaked))
            if cloaked.value:
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            if n == 0:
                return True
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            title = buf.value.strip()
            if not title or title == "Program Manager":
                return True
            pid = W.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value == own:
                return True
            if pid.value not in exes:
                try:
                    exes[pid.value] = psutil.Process(pid.value).exe()
                except Exception:
                    exes[pid.value] = ""
            exe = exes[pid.value]
            base = Path(exe).name.lower()
            if base in SKIP_EXE:
                return True
            wins.append({"hwnd": int(hwnd or 0), "exe": exe, "base": base, "title": title, "name": None,
                         "uwp": base == "applicationframehost.exe"})
        except Exception:
            pass
        return True

    user32.EnumWindows(PROC(visit), 0)
    user32.GetAncestor.restype = W.HWND
    user32.GetAncestor.argtypes = [W.HWND, W.UINT]
    fg = user32.GetAncestor(user32.GetForegroundWindow(), 3)                      # GA_ROOTOWNER
    return wins, int(fg or 0)


def list_apps():
    """Apps with a visible window, one entry per app: name, window count, newest title, in use or not."""
    wins, fg = enum_windows()
    groups = {}
    for w in wins:
        solo = w["uwp"] or not w["exe"]
        key = ("uwp:" + w["title"]) if solo else w["exe"].lower()
        g = groups.setdefault(key, {"hwnds": [], "exe": "" if solo else w["exe"], "title": w["title"],
                                    "name": w["name"] or (w["title"] if solo else _file_description(w["exe"]))})
        g["hwnds"].append(w["hwnd"])
    out, real = [], IS_WIN and not ARGS.demo
    APPS["map"] = {}
    for key, g in groups.items():
        gid = hashlib.md5(key.encode()).hexdigest()[:10]
        if real and not g["exe"]:                 # Store apps (Calculator, WhatsApp, Settings...): find them in Start
            t = g["title"]
            for cand in (t, t.rsplit(" - ", 1)[-1], t.split(" - ", 1)[0]):
                g["aid"] = start_app_id(cand, exact_only=True)
                if g["aid"]:
                    g["name"] = cand
                    break
        APPS["map"][gid] = g
        out.append({"id": gid, "name": g["name"], "title": g["title"], "count": len(g["hwnds"]),
                    "icon": real and bool(g["exe"] or g.get("aid")), "fg": fg in g["hwnds"]})
    return out


def show_window(hwnd):
    """Bring a window to the front (restoring it if minimised)."""
    if ARGS.demo or not IS_WIN:
        demo = APPS.get("demo", [])
        if 1 <= hwnd <= len(demo):
            demo.insert(0, demo.pop(hwnd - 1))
            log.info("[preview] would switch to %s", demo[0][0])
        return True
    user32 = ctypes.windll.user32
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                # SW_RESTORE
    user32.keybd_event(0x12, 0, 0, 0)             # a tap of Alt lets Windows bring the window forward
    ok = bool(user32.SetForegroundWindow(hwnd))
    user32.keybd_event(0x12, 0, 2, 0)
    return ok


def app_action(gid, action):
    g = APPS["map"].get(gid)
    if not g:
        return False
    if action == "show":
        return show_window(g["hwnds"][0])
    if action != "close":
        return False
    if ARGS.demo or not IS_WIN:
        log.info("[preview] would close %s", g["name"])
        APPS["demo"] = [d for d in APPS.get("demo", []) if d[0] != g["name"]]
        return True
    for h in g["hwnds"]:                          # polite close: the app can still ask to save your work
        ctypes.windll.user32.PostMessageW(h, 0x0010, 0, 0)  # WM_CLOSE
    return True


# --------------------------------------------------------------------------- laptop lock state

LOCK = {"locked": False, "demo": False}


def windows_locked():
    """True while Windows shows the lock / sign-in screen (Win+L, after sleep, etc.)."""
    if not IS_WIN:
        return LOCK["demo"]
    try:
        user32 = ctypes.windll.user32
        user32.OpenDesktopW.restype = ctypes.c_void_p
        user32.OpenDesktopW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_bool, ctypes.c_uint]
        user32.SwitchDesktop.argtypes = [ctypes.c_void_p]
        user32.CloseDesktop.argtypes = [ctypes.c_void_p]
        desk = user32.OpenDesktopW("Default", 0, False, 0x0100)  # DESKTOP_SWITCHDESKTOP
        if not desk:
            return True
        try:
            return not user32.SwitchDesktop(desk)  # fails while the lock screen is up
        finally:
            user32.CloseDesktop(desk)
    except Exception:
        try:
            return any((p.info.get("name") or "").lower() == "logonui.exe"
                       for p in psutil.process_iter(["name"]))
        except Exception:
            return False


async def lock_loop():
    last = None
    while True:
        LOCK["locked"] = await asyncio.to_thread(windows_locked)
        if LOCK["locked"] != last:
            log.info("Laptop %s -> phone %s", "locked" if LOCK["locked"] else "unlocked",
                     "locked" if LOCK["locked"] else "unlocked")
            last = LOCK["locked"]
        await asyncio.sleep(0.8)


def require_unlocked():
    if LOCK["locked"]:
        raise HTTPException(status_code=423, detail="laptop is locked")


# --------------------------------------------------------------------------- optional: keep the laptop's Mobile hotspot on

async def hotspot_loop():
    """If config has "auto_hotspot": true, switch on Windows Mobile hotspot so the phone
    always finds the laptop at 192.168.137.1 (handy when campus Wi-Fi blocks devices)."""
    if not IS_WIN or not CONFIG.get("auto_hotspot"):
        return
    try:
        from winrt.windows.networking.connectivity import NetworkInformation
        from winrt.windows.networking.networkoperators import (
            NetworkOperatorTetheringManager, TetheringOperationalState,
        )
    except Exception as e:
        log.warning("auto_hotspot needs the winrt networking packages (run setup.bat again): %s", e)
        return
    while True:
        try:
            profile = NetworkInformation.get_internet_connection_profile()
            if profile is not None:
                mgr = NetworkOperatorTetheringManager.create_from_connection_profile(profile)
                if mgr.tethering_operational_state != TetheringOperationalState.ON:
                    res = await mgr.start_tethering_async()
                    log.info("Mobile hotspot switched on (status %s)", getattr(res, "status", "?"))
        except Exception as e:
            log.info("Could not switch on the hotspot yet (%s)", e)
        await asyncio.sleep(60)


# --------------------------------------------------------------------------- stats + weather

STATS = {"cpu": None, "ram": None, "battery": None, "plugged": None, "temp": None}
WEATHER = {"at": 0.0, "data": None}


async def stats_loop():
    psutil.cpu_percent(None)
    while True:
        try:
            STATS["cpu"] = round(psutil.cpu_percent(None))
            STATS["ram"] = round(psutil.virtual_memory().percent)
            b = psutil.sensors_battery()
            STATS["battery"] = round(b.percent) if b else None
            STATS["plugged"] = bool(b.power_plugged) if b else None
            if ARGS.demo and b is None:  # pretend laptop for previews
                STATS["battery"], STATS["plugged"] = 84, True
        except Exception:
            pass
        try:
            VOL["level"], VOL["muted"] = read_volume()
        except Exception:
            pass
        await asyncio.sleep(1)


# CPU temperature. Windows has no simple API for it, so ask (in order):
#  1. LibreHardwareMonitor / OpenHardwareMonitor, if one is running (most accurate)
#  2. Windows' own "thermal zone" sensor (works without extra apps, but on some
#     laptops it is only a rough or fixed value)
TEMP_PS = r"""
$t = $null
foreach ($ns in 'root/LibreHardwareMonitor','root/OpenHardwareMonitor') {
  if (-not $t) { try {
    $s = Get-CimInstance -Namespace $ns -ClassName Sensor -ErrorAction Stop |
      Where-Object { $_.SensorType -eq 'Temperature' -and $_.Name -match 'CPU Package|Tctl|Core Max|CPU Core' } |
      Sort-Object Value -Descending | Select-Object -First 1
    if ($s) { $t = [double]$s.Value }
  } catch {} }
}
if (-not $t) { try {
  $z = Get-CimInstance -ClassName Win32_PerfFormattedData_Counters_ThermalZoneInformation -ErrorAction Stop
  $hp = ($z | Measure-Object -Property HighPrecisionTemperature -Maximum).Maximum
  if ($hp) { $t = $hp / 10 - 273.15 } else {
    $k = ($z | Measure-Object -Property Temperature -Maximum).Maximum
    if ($k) { $t = $k - 273.15 } }
} catch {} }
if ($t) { [int][math]::Round($t) }
"""


def read_cpu_temp():
    if not IS_WIN:
        return None
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", TEMP_PS],
            capture_output=True, text=True, timeout=25,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        lines = [x.strip() for x in out.stdout.splitlines() if x.strip()]
        v = int(lines[-1]) if lines else None
        return v if v is not None and 5 < v < 120 else None
    except Exception:
        return None


async def temp_loop():
    while True:
        if ARGS.demo:
            STATS["temp"] = 46 + int(9 * abs(math.sin(time.time() / 60)))
        else:
            STATS["temp"] = await asyncio.to_thread(read_cpu_temp)
        await asyncio.sleep(15)


async def get_weather(client, demo=False):
    if demo:
        return {"temp": 19, "code": 1, "is_day": 0, "hi": 26, "lo": 11, "name": CONFIG["location"].get("name", "")}
    if WEATHER["data"] and time.time() - WEATHER["at"] < 600:
        return WEATHER["data"]
    loc = CONFIG.get("location") or {}
    r = await client.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": loc.get("lat"), "longitude": loc.get("lon"),
        "current": "temperature_2m,weather_code,is_day",
        "daily": "temperature_2m_max,temperature_2m_min",
        "timezone": "auto", "forecast_days": 1,
    })
    r.raise_for_status()
    j = r.json()
    cur, daily = j.get("current", {}), j.get("daily", {})
    WEATHER["data"] = {
        "temp": round(cur.get("temperature_2m", 0)), "code": cur.get("weather_code", 0),
        "is_day": cur.get("is_day", 1),
        "hi": round((daily.get("temperature_2m_max") or [0])[0]),
        "lo": round((daily.get("temperature_2m_min") or [0])[0]),
        "name": loc.get("name", ""),
    }
    WEATHER["at"] = time.time()
    return WEATHER["data"]


# --------------------------------------------------------------------------- secure connection (HTTPS)
#
# The laptop makes its own small certificate authority once (tls/ca.key never leaves this folder).
# The phone installs the certificate one time (setup page); after that Chrome trusts https://<laptop>:8766
# like any proper website: everything is encrypted, and only this laptop can pretend to be the station.
# The authority is limited to home-network addresses, so it can't be used for real websites.

TLS_DIR = BASE / "tls"
CA_CRT = TLS_DIR / "desk-station-ca.crt"
CA_KEY = TLS_DIR / "ca.key"
SRV_CRT = TLS_DIR / "server.crt"
SRV_KEY = TLS_DIR / "server.key"
SECURE = {"on": False, "wanted": False, "port": None, "https_port": None, "server": None, "ips": None}
LINK_ADDRS = []          # the laptop's current network addresses (kept fresh by link_loop)
HOTSPOT_IP = "192.168.137.1"


HOME_NETS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8")


def tls_ips(addrs):
    """Addresses for the certificate. Only home-network ones: the certificate authority is limited to them,
    and one outside address (a VPN, say) would make the whole certificate invalid."""
    nets = [ipaddress.ip_network(n) for n in HOME_NETS]
    ips = {"127.0.0.1", HOTSPOT_IP}
    for _, ip in addrs:
        try:
            if any(ipaddress.ip_address(ip) in n for n in nets):
                ips.add(ip)
        except ValueError:
            pass
    return sorted(ips, key=lambda x: tuple(int(p) for p in x.split(".")))


def make_tls(addrs):
    """Returns True if the certificate authority was made just now (first secure start)."""
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID

    TLS_DIR.mkdir(exist_ok=True)
    now = datetime.now(timezone.utc)
    pem = serialization.Encoding.PEM
    nokey = serialization.NoEncryption()
    fresh = False
    try:
        ca_key = serialization.load_pem_private_key(CA_KEY.read_bytes(), None)
        ca = x509.load_pem_x509_certificate(CA_CRT.read_bytes())
        if ca.not_valid_after_utc < now:
            raise ValueError("expired")
    except Exception:
        ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        host = re.sub(r"[^\w\-]", "", socket.gethostname())[:30] or "laptop"
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Desk Dock on {host}"),
                          x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Desk Dock (home network only)")])
        homes = [x509.DNSName("localhost")] + [x509.IPAddress(ipaddress.ip_network(n)) for n in HOME_NETS]
        ca = (x509.CertificateBuilder().subject_name(name).issuer_name(name)
              .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
              .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=3650))
              .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
              .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=False,
                                           data_encipherment=False, key_agreement=False, key_cert_sign=True,
                                           crl_sign=True, encipher_only=False, decipher_only=False), critical=True)
              .add_extension(x509.NameConstraints(permitted_subtrees=homes, excluded_subtrees=None), critical=True)
              .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
              .sign(ca_key, hashes.SHA256()))
        CA_KEY.write_bytes(ca_key.private_bytes(pem, serialization.PrivateFormat.TraditionalOpenSSL, nokey))
        CA_CRT.write_bytes(ca.public_bytes(pem))
        SRV_CRT.unlink(missing_ok=True)
        fresh = True
        log.info("Made a new security certificate. The phone installs it from the setup page (http://<laptop>:8765).")
    write_server_cert(addrs, ca, ca_key)
    return fresh


def write_server_cert(addrs, ca=None, ca_key=None):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    if ca is None:
        ca_key = serialization.load_pem_private_key(CA_KEY.read_bytes(), None)
        ca = x509.load_pem_x509_certificate(CA_CRT.read_bytes())
    ips = tls_ips(addrs)
    try:
        key = serialization.load_pem_private_key(SRV_KEY.read_bytes(), None)
    except Exception:
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        SRV_KEY.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                              serialization.NoEncryption()))
    now = datetime.now(timezone.utc)
    san = [x509.DNSName("localhost")] + [x509.IPAddress(ipaddress.ip_address(ip)) for ip in ips]
    cert = (x509.CertificateBuilder()
            .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Desk Dock")]))
            .issuer_name(ca.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
            .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=390))
            .add_extension(x509.SubjectAlternativeName(san), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.KeyUsage(digital_signature=True, content_commitment=False, key_encipherment=True,
                                         data_encipherment=False, key_agreement=False, key_cert_sign=False,
                                         crl_sign=False, encipher_only=False, decipher_only=False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
            .sign(ca_key, hashes.SHA256()))
    SRV_CRT.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    SECURE["ips"] = ips


def refresh_server_cert(addrs):
    """The laptop got a new address (other Wi-Fi): give the running https server a certificate that includes it."""
    if not SECURE["on"] or tls_ips(addrs) == SECURE["ips"]:
        return
    try:
        write_server_cert(addrs)
        srv = SECURE["server"]
        ctx = getattr(getattr(srv, "config", None), "ssl", None)
        if ctx is not None:
            ctx.load_cert_chain(str(SRV_CRT), str(SRV_KEY))
        log.info("Certificate updated for the new address(es): %s", ", ".join(SECURE["ips"]))
    except Exception as e:
        log.warning("Couldn't update the certificate (%s). Restart the station.", e)


def ca_fingerprint():
    """SHA-256 of the certificate, as Android shows it (Settings > Trusted credentials > User)."""
    h = hashlib.sha256(ca_der()).hexdigest().upper()
    return ":".join(h[i:i + 2] for i in range(0, len(h), 2))


def ca_der():
    from cryptography import x509
    from cryptography.hazmat.primitives import serialization
    return x509.load_pem_x509_certificate(CA_CRT.read_bytes()).public_bytes(serialization.Encoding.DER)


def _addr(ip):
    try:
        a = ipaddress.ip_address(str(ip).split("%")[0])
        return a.ipv4_mapped or a if a.version == 6 else a
    except ValueError:
        return None


def is_local(ip):
    a = _addr(ip)
    return bool(a and a.is_loopback)


def is_home_network(ip):
    """Loopback, or an address in the home-network ranges (or only the laptop's hotspot, if "only_hotspot")."""
    a = _addr(ip)
    if not a:
        return False
    if a.is_loopback:
        return True
    if a.version == 6:
        return (a.is_link_local or a in ipaddress.ip_network("fc00::/7")) and not CONFIG.get("only_hotspot")
    if CONFIG.get("only_hotspot"):
        return a in ipaddress.ip_network(HOTSPOT_IP.rsplit(".", 1)[0] + ".0/24")
    return any(a in ipaddress.ip_network(n) for n in HOME_NETS)


SEC_HEADERS = [(b"x-content-type-options", b"nosniff"), (b"referrer-policy", b"no-referrer"),
               (b"x-frame-options", b"DENY"), (b"cross-origin-opener-policy", b"same-origin")]
PAGE_CSP = (b"default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
            b"img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; media-src 'self'; "
            b"object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
DATA_CSP = b"default-src 'none'; sandbox"            # pictures and JSON can never run anything
GOOD_HOSTS = {"localhost", "127.0.0.1", "[::1]", HOTSPOT_IP}


def _header(scope, name):
    for k, v in scope.get("headers") or []:
        if k == name:
            return v.decode("latin-1")
    return ""


def _host_ok(host):
    """Stops DNS-rebinding: a web page can only talk to the station through the station's own addresses."""
    h = host.strip().lower()
    h = h[:h.rindex("]") + 1] if h.startswith("[") else h.split(":")[0]
    return h in GOOD_HOSTS or h in {ip for _, ip in (LINK_ADDRS or [])}


async def _reply(send, status, body, ctype=b"application/json", extra=()):
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", ctype), (b"content-length", str(len(body)).encode()),
                            (b"cache-control", b"no-store")] + SEC_HEADERS + list(extra)})
    await send({"type": "http.response.body", "body": body})


def setup_page(host):
    html = (STATIC / "setup.html").read_text(encoding="utf-8")
    return (html.replace("{{HTTPS_PORT}}", str(SECURE["https_port"]))
                .replace("{{HOTSPOT}}", HOTSPOT_IP)).encode("utf-8")


async def plain_http(scope, send):
    """What the plain http:// address shows to the phone once the station is secure: only the one-time
    setup (certificate download + link to the https address). No key, no data, no controls."""
    path = scope.get("path", "/")
    if path in ("/", "/index.html", "/setup"):
        return await _reply(send, 200, setup_page(""), b"text/html; charset=utf-8")
    if path in ("/desk-dock.crt", "/desk-station.crt", "/desk-station-ca.crt"):
        return await _reply(send, 200, ca_der(), b"application/x-x509-ca-cert",
                            [(b"content-disposition", b'attachment; filename="desk-dock.crt"')])
    if path == "/api/state":   # a phone page from before the update: make it reload into the setup page
        return await _reply(send, 200, json.dumps({"locked": True, "v": "secure", "media": {"active": False},
                                                   "stats": {}, "time": time.time()}).encode())
    if path == "/api/hello":
        return await _reply(send, 200, b'{"ok":true,"secure":false}')
    if path == "/favicon.ico":
        return await _reply(send, 404, b"")
    return await _reply(send, 403, b'{"detail":"Use the secure https address"}')


class Guard:
    """Only devices on your own network get an answer; plain http only gets the setup page."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        ip = (scope.get("client") or ("", 0))[0]
        if not is_home_network(ip):
            return await _reply(send, 403, b'{"detail":"Desk Dock only answers devices on your own network"}')
        if not _host_ok(_header(scope, b"host")):
            return await _reply(send, 421, b'{"detail":"Unknown address"}')
        method = scope.get("method")
        if method not in ("GET", "HEAD"):
            origin = _header(scope, b"origin")
            if origin and origin != "null" and origin.split("://", 1)[-1].lower() != _header(scope, b"host").lower():
                return await _reply(send, 403, b'{"detail":"Request from another website"}')
            if not _header(scope, b"content-type").lower().startswith("application/json"):
                return await _reply(send, 415, b'{"detail":"JSON only"}')
        if scope.get("scheme") != "https" and not is_local(ip):
            if SECURE["on"]:
                if method not in ("GET", "HEAD"):
                    return await _reply(send, 403, b'{"detail":"Use the secure https address"}')
                return await plain_http(scope, send)
            if SECURE["wanted"]:      # https was asked for but couldn't start: never fall back to plain http
                return await _reply(send, 503, NOT_SECURE_PAGE, b"text/html; charset=utf-8")
        page = scope.get("path") in ("/", "/index.html")

        async def send2(msg):
            if msg["type"] == "http.response.start":
                csp = PAGE_CSP if page else DATA_CSP
                msg = dict(msg, headers=list(msg.get("headers") or []) + SEC_HEADERS + [(b"content-security-policy", csp)])
            await send(msg)

        return await self.app(scope, receive, send2)


NOT_SECURE_PAGE = (b"<!DOCTYPE html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
                   b"<body style='background:#12110f;color:#ece3d0;font:16px system-ui;padding:6vh 6vw'>"
                   b"<h2>Desk Dock isn't secure yet</h2><p>The encrypted connection couldn't start, so the station "
                   b"won't answer the phone over plain http.</p><p>On the laptop, run <b>setup.bat</b> once more, then "
                   b"start the station again. <code>station.log</code> says what went wrong.</p>")


# --------------------------------------------------------------------------- updates (GitHub Releases)

import updater  # noqa: E402  (updater.py, next to this file)

UPDATE = {"available": None, "checked": 0.0, "stage": None, "pct": 0, "error": "", "result": None}


def read_update_result():
    """After an update the new version tells the phone how it went (once, for 10 minutes)."""
    try:
        st = json.loads(updater.STATUS.read_text(encoding="utf-8"))
        if st.get("state") == "done" and time.time() - st.get("at", 0) < 600:
            UPDATE["result"] = {k: st.get(k) for k in ("result", "from", "to", "error")}
            log.info("Update %s: %s -> %s %s", st.get("result"), st.get("from"), st.get("to"), st.get("error") or "")
    except Exception:
        pass


async def check_update():
    try:
        info = await asyncio.to_thread(updater.latest, CONFIG.get("update_repo") or updater.REPO)
    except Exception as e:
        log.info("Update check failed (%s)", e.__class__.__name__)
        return None
    UPDATE["checked"] = time.time()
    if info and updater.is_newer(info["version"], VERSION):
        if not UPDATE["available"] or UPDATE["available"]["version"] != info["version"]:
            log.info("New version available: %s", info["version"])
        UPDATE["available"] = info
    else:
        UPDATE["available"] = None
    return UPDATE["available"]


async def update_loop():
    for _ in range(60):                  # just updated? the updater writes the result a few seconds after we start
        read_update_result()
        if UPDATE["result"] or not updater.STATUS.exists():
            break
        try:
            if json.loads(updater.STATUS.read_text(encoding="utf-8")).get("state") == "done":
                break
        except Exception:
            break
        await asyncio.sleep(3)
    if ARGS.demo and not updater.TEST_API:
        return
    await asyncio.sleep(45)
    while True:
        if CONFIG.get("update_check", True):
            await check_update()
        await asyncio.sleep(12 * 3600)


def update_public():
    a = UPDATE["available"]
    out = {}
    if a:
        out = {"version": a["version"], "name": a["name"], "notes": a["notes"], "date": a["date"]}
    if UPDATE["stage"] or UPDATE["error"]:
        out.update(stage=UPDATE["stage"], pct=UPDATE["pct"], error=UPDATE["error"])
    return out or None


async def run_update():
    info = UPDATE["available"]
    try:
        UPDATE.update(stage="download", pct=0, error="")
        folder = await asyncio.to_thread(updater.download, info, lambda p: UPDATE.__setitem__("pct", p))
        UPDATE.update(stage="install", pct=100)
        me = [sys.executable, str(Path(__file__).resolve())] + sys.argv[1:]
        port = int(SECURE.get("port") or CONFIG.get("port", 8765))
        await asyncio.to_thread(updater.start_install, folder, me, port, VERSION)
        log.info("Installing version %s: restarting", info["version"])
        await asyncio.sleep(1.5)            # let the phone see "installing" first
        shutdown_station()
    except Exception as e:
        log.warning("Update not installed: %s", e)
        UPDATE.update(stage=None, pct=0, error=str(e)[:300])


def shutdown_station():
    """Stop so the updater can replace the files (open phone connections mustn't keep us waiting)."""
    for srv in SECURE.get("servers") or []:
        srv.should_exit = True

    def hard_exit():
        try:
            PID_PATH.unlink(missing_ok=True)
        finally:
            os._exit(0)

    t = threading.Timer(3, hard_exit)
    t.daemon = True
    t.start()


# --------------------------------------------------------------------------- web app

ARGS = None
LINK_LINES = None
media: Media = None
client: httpx.AsyncClient = None


async def link_loop(lines_for):
    """Keep phone-link.txt right when Wi-Fi connects after the station has started."""
    last = None
    while True:
        try:
            addrs = lan_addresses()
            LINK_ADDRS[:] = addrs
            if addrs != last:
                last = addrs
                refresh_server_cert(addrs)
                (BASE / "phone-link.txt").write_text("\n".join(lines_for(addrs)) + "\n", encoding="utf-8")
        except Exception:
            pass
        await asyncio.sleep(20)


async def media_loop():
    while True:
        await media.poll()
        await asyncio.sleep(0.7)


@asynccontextmanager
async def lifespan(app):
    global client
    client = httpx.AsyncClient(timeout=8, headers={"User-Agent": "DeskDock/1.0 (personal desk dashboard; github.com/Srijan-106/desk-dock)"})
    await media.init()
    tasks = [asyncio.create_task(media_loop()), asyncio.create_task(stats_loop()),
             asyncio.create_task(link_loop(LINK_LINES)),
             asyncio.create_task(lock_loop()), asyncio.create_task(hotspot_loop()),
             asyncio.create_task(temp_loop()), asyncio.create_task(run_loop()),
             asyncio.create_task(asyncio.to_thread(start_apps)), asyncio.create_task(update_loop())]
    yield
    for t in tasks:
        t.cancel()
    await client.aclose()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


app.add_middleware(Guard)
KEY_FAILS = {}   # ip -> {"keys": set of wrong keys tried, "since": time, "until": blocked until}


def require_key(request: Request):
    ip = request.client.host if request.client else ""
    now = time.time()
    f = KEY_FAILS.get(ip)
    if f and f["until"] > now:
        raise HTTPException(status_code=429, detail="Too many wrong keys. Wait 5 minutes, then try again.")
    real = norm_key(CONFIG["key"])
    if len(real) < 12:
        raise HTTPException(status_code=503, detail="The station has no safe key yet. Restart it.")
    k = request.headers.get("x-key") or ""
    if not k and request.method in ("GET", "HEAD"):     # pictures (<img src>) can't send headers
        k = request.query_params.get("key") or ""
    k = norm_key(k)
    if secrets.compare_digest(k.encode("utf-8", "replace"), real.encode()):
        return
    if len(KEY_FAILS) > 500:
        KEY_FAILS.clear()
    if not f or now - f["since"] > 600:
        f = KEY_FAILS[ip] = {"keys": set(), "since": now, "until": 0}
    f["keys"].add(k)            # the same wrong key (from many pictures at once) counts once
    if len(f["keys"]) >= 8:
        f["until"] = now + 300
        log.warning("%s typed 8 wrong keys: blocked for 5 minutes", ip)
    raise HTTPException(status_code=401, detail="wrong key")


api = APIRouter(prefix="/api", dependencies=[Depends(require_key)])


PAGE_V = {"mtime": None, "v": ""}


def page_version():
    try:
        m = (STATIC / "index.html").stat().st_mtime
        if m != PAGE_V["mtime"]:
            PAGE_V["v"] = hashlib.md5((STATIC / "index.html").read_bytes()).hexdigest()[:10]
            PAGE_V["mtime"] = m
    except Exception:
        pass
    return PAGE_V["v"]


@app.get("/api/hello")
def hello(request: Request):
    return {"ok": True, "secure": request.url.scheme == "https", "version": VERSION}


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})


@api.get("/config")
def get_config():
    return {"name": CONFIG.get("name", ""), "clock_24h": CONFIG.get("clock_24h", False), "version": VERSION,
            "auto_music_tab": CONFIG.get("auto_music_tab", True),
            "theme": CONFIG.get("theme", "retro"),
            "wallpaper_minutes": CONFIG.get("wallpaper_minutes", 10),
            "lyrics": bool(CONFIG.get("lyrics", True)),
            "location": (CONFIG.get("location") or {}).get("name", ""),
            "media_available": media.available,
            "shortcuts": [{"id": i, "label": s.get("label", "?"), "icon": s.get("icon", ""), "color": s.get("color", ""),
                           "real": wants_icon(s), "confirm": bool(s.get("confirm"))}
                          for i, s in enumerate(CONFIG.get("shortcuts", []))]}


@api.get("/state")
def get_state():
    if LOCK["locked"]:  # nothing private goes to the phone while the laptop is locked
        return {"locked": True, "media": {"active": False}, "media_available": media.available,
                "stats": {}, "time": time.time(), "v": page_version()}
    CLIENT["at"] = time.time()
    return {"locked": False, "media": media.state, "media_available": media.available, "run": RUN["ids"],
            "stats": STATS, "volume": {"level": VOL["level"], "muted": VOL["muted"]}, "time": time.time(),
            "v": page_version(), "update": update_public(), "updated": UPDATE["result"]}


@api.post("/update/check", dependencies=[Depends(require_unlocked)])
async def update_check_now():
    if UPDATE["stage"]:
        return {"update": update_public()}
    await check_update()
    return {"update": update_public(), "version": VERSION, "checked": bool(UPDATE["checked"])}


@api.post("/update/start", dependencies=[Depends(require_unlocked)])
async def update_start(request: Request):
    body = await request.json()
    a = UPDATE["available"]
    if UPDATE["stage"]:
        raise HTTPException(409, "An update is already running")
    if not a or body.get("version") != a["version"]:
        raise HTTPException(409, "No such update")
    asyncio.ensure_future(run_update())
    return {"ok": True}


@api.post("/demo/lock")
def demo_lock():
    if not ARGS.demo:
        raise HTTPException(404)
    LOCK["demo"] = not LOCK["demo"]
    LOCK["locked"] = LOCK["demo"]
    return {"locked": LOCK["demo"]}


@api.get("/art/{art_id}", dependencies=[Depends(require_unlocked)])
def get_art(art_id: str):
    item = media.art.get(art_id)
    if not item:
        raise HTTPException(404)
    data, ctype = item
    return Response(content=data, media_type=ctype, headers={"Cache-Control": "max-age=86400"})


@api.post("/media/{action}", dependencies=[Depends(require_unlocked)])
async def media_action(action: str, request: Request):
    if action == "seek":
        body = await request.json()
        return {"ok": await media.seek(float(body.get("position", 0)))}
    if action not in ("playpause", "next", "prev"):
        raise HTTPException(400, "unknown action")
    ok = await media.control(action)
    await asyncio.sleep(0.25)
    await media.poll()
    return {"ok": ok, "media": media.state}


def deck_find(iid):
    e = next((x for x in deck_entries() if x["id"] == str(iid)), None)
    if not e:
        raise HTTPException(404, "no such button")
    return e


@api.post("/deck/run", dependencies=[Depends(require_unlocked)])
async def deck_run(request: Request):
    e = deck_find((await request.json()).get("id"))
    sc = e["sc"]
    try:
        hits = RUN["wins"].get(e["id"]) or []
        if hits and RUN["ids"].get(e["id"]) == 1 and sc.get("type") in ("open", "run") and not sc.get("confirm"):
            if await asyncio.to_thread(show_window, hits[0]):          # already open: bring it to the front
                log.info("Switched to: %s", sc.get("label"))
                RUN["ids"][e["id"]] = 2
                return {"ok": True, "switched": True}
        if sc.get("type") == "media":
            await media.control(sc.get("target", "playpause"))
        elif e["site"]:
            await asyncio.to_thread(open_url, sc["target"], sc.get("browser", ""))
        else:
            await asyncio.to_thread(run_shortcut, sc)
        log.info("Button: %s", sc.get("label"))
        return {"ok": True}
    except Exception as ex:
        log.warning("Button %s failed: %s", sc.get("label"), ex)
        return JSONResponse({"ok": False, "error": str(ex)}, status_code=500)


@api.get("/deck/icon", dependencies=[Depends(require_unlocked)])
async def deck_icon(id: str = ""):
    return await icon_response(deck_find(id)["sc"])


def _config_entry(idx):
    items = CONFIG.get("shortcuts", [])
    if not 0 <= idx < len(items):
        raise HTTPException(404)
    sid = "s:" + str(items[idx].get("label") or f"#{idx}")
    return next((e for e in deck_entries() if e["id"] == sid), None) or {"id": sid, "sc": items[idx], "site": is_site(items[idx])}


@api.get("/icon/{idx}", dependencies=[Depends(require_unlocked)])
async def old_icon(idx: int):              # used by phone pages from the previous version
    return await icon_response(_config_entry(idx)["sc"])


@api.post("/shortcut/{idx}", dependencies=[Depends(require_unlocked)])
async def old_shortcut(idx: int):          # used by phone pages from the previous version
    e = _config_entry(idx)
    sc = e["sc"]
    try:
        if sc.get("type") == "media":
            await media.control(sc.get("target", "playpause"))
        elif e["site"]:
            await asyncio.to_thread(open_url, sc["target"], sc.get("browser", ""))
        else:
            await asyncio.to_thread(run_shortcut, sc)
        return {"ok": True}
    except Exception as ex:
        return JSONResponse({"ok": False, "error": str(ex)}, status_code=500)


@api.get("/wallpapers", dependencies=[Depends(require_unlocked)])
def wallpapers():
    return {"files": wallpaper_names()}


@api.get("/wallpaper/{name}", dependencies=[Depends(require_unlocked)])
def wallpaper(name: str):
    if name not in wallpaper_names():
        raise HTTPException(404)
    return FileResponse(WALL_DIR / name, headers={"Cache-Control": "max-age=86400"})


@api.get("/data", dependencies=[Depends(require_unlocked)])
def get_data():
    return load_data()


@api.post("/data", dependencies=[Depends(require_unlocked)])
async def put_data(request: Request):
    body = await request.json()
    d = {"todos": [], "countdowns": []}
    for t in body.get("todos", [])[:200]:
        if str(t.get("text", "")).strip():
            d["todos"].append({"id": str(t.get("id") or secrets.token_hex(4)),
                               "text": str(t["text"])[:200], "done": bool(t.get("done"))})
    for c in body.get("countdowns", [])[:100]:
        if str(c.get("name", "")).strip() and re.match(r"^\d{4}-\d{2}-\d{2}(T\d{2}:\d{2})?$", str(c.get("date", ""))):
            d["countdowns"].append({"id": str(c.get("id") or secrets.token_hex(4)),
                                    "name": str(c["name"])[:80], "date": c["date"]})
    old = load_data()
    if "deck" in old:
        d["deck"] = old["deck"]
    save_data(d)
    return {"todos": d["todos"], "countdowns": d["countdowns"]}


@api.get("/deck", dependencies=[Depends(require_unlocked)])
def get_deck():
    return deck_public()


@api.post("/deck/save", dependencies=[Depends(require_unlocked)])
async def deck_save(request: Request):
    """Add a website (no id) or change a button's name / link / browser."""
    body = await request.json()
    dk = deck_saved()
    label = re.sub(r"\s+", " ", str(body.get("label", ""))).strip()[:24]
    browser = clean_browser(body.get("browser"))
    iid = str(body.get("id") or "")
    if not iid:
        url = clean_url(body.get("url"))
        if not url:
            raise HTTPException(400, "That link doesn't look like a website")
        if len(dk["custom"]) >= 60:
            raise HTTPException(400, "Too many websites")
        if not label:
            host = re.sub(r"^[a-z]+://", "", url, flags=re.I).split("/")[0]
            host = re.sub(r"^(www|m|web)\.", "", host)
            label = host.split(".")[0].capitalize()[:24]
        iid = "c:" + secrets.token_hex(4)
        dk["custom"].append({"id": iid, "label": label, "url": url, "browser": browser})
    else:
        e = deck_find(iid)
        url = clean_url(body.get("url")) if e["site"] and body.get("url") else None
        if e["site"] and body.get("url") and not url:
            raise HTTPException(400, "That link doesn't look like a website")
        if e["custom"]:
            for c in dk["custom"]:
                if c["id"] == iid:
                    c["label"] = label or c["label"]
                    c["url"] = url or c["url"]
                    c["browser"] = browser
        else:
            over = dk["over"].setdefault(iid, {})
            orig = next((s for s in CONFIG.get("shortcuts", []) if "s:" + str(s.get("label")) == iid), {})
            if label and label != orig.get("label"):
                over["label"] = label
            else:
                over.pop("label", None)
            if e["site"]:
                if url and url != orig.get("target"):
                    over["url"] = url
                elif url:
                    over.pop("url", None)
                over["browser"] = browser
            if not over:
                dk["over"].pop(iid, None)
    save_deck(dk)
    log.info("Deck button saved: %s", label or iid)
    return dict(deck_public(), saved=iid)


@api.post("/deck/hide", dependencies=[Depends(require_unlocked)])
async def deck_hide(request: Request):
    body = await request.json()
    dk = deck_saved()
    entries = deck_entries(dk)
    hidden = {e["id"] for e in entries if e["hidden"]}
    iid = deck_find(body.get("id"))["id"]
    (hidden.add if body.get("hidden") else hidden.discard)(iid)
    dk["hidden"] = [e["id"] for e in entries if e["id"] in hidden]
    save_deck(dk)
    return deck_public()


@api.post("/deck/move", dependencies=[Depends(require_unlocked)])
async def deck_move(request: Request):
    body = await request.json()
    dk = deck_saved()
    order = [e["id"] for e in deck_entries(dk)]
    iid = deck_find(body.get("id"))["id"]
    i = order.index(iid)
    j = max(0, min(len(order) - 1, i + (1 if int(body.get("dir", 1)) > 0 else -1)))
    order[i], order[j] = order[j], order[i]
    dk["order"] = order
    save_deck(dk)
    return deck_public()


@api.post("/deck/remove", dependencies=[Depends(require_unlocked)])
async def deck_remove(request: Request):
    iid = str((await request.json()).get("id", ""))
    dk = deck_saved()
    if not iid.startswith("c:"):
        raise HTTPException(400, "Buttons from config.json can be hidden, not deleted")
    dk["custom"] = [c for c in dk["custom"] if c["id"] != iid]
    dk["order"] = [x for x in dk["order"] if x != iid]
    if dk["hidden"] is not None:
        dk["hidden"] = [x for x in dk["hidden"] if x != iid]
    save_deck(dk)
    return deck_public()


@api.get("/lyrics", dependencies=[Depends(require_unlocked)])
async def lyrics(id: str = ""):
    st = media.state
    if not st.get("active"):
        return {"id": None, "status": "none"}
    if id and id != st.get("id"):
        return {"id": st.get("id"), "status": "stale"}
    if not CONFIG.get("lyrics", True):
        return {"id": st["id"], "status": "off"}
    res = media.demo_lyrics() if ARGS.demo else await lyrics_for(st)
    return dict(res, id=st["id"])


@api.post("/lyrics/next", dependencies=[Depends(require_unlocked)])
async def lyrics_other(request: Request):
    body = await request.json()
    st = media.state
    if not st.get("active") or body.get("id") != st.get("id"):
        return {"id": st.get("id"), "status": "stale"}
    if ARGS.demo:
        return dict(media.demo_lyrics_next(), id=st["id"])
    return dict(await lyrics_next(st), id=st["id"])


@api.post("/volume", dependencies=[Depends(require_unlocked)])
async def set_volume(request: Request):
    body = await request.json()
    level, muted = write_volume(body.get("level"), body.get("muted"), body.get("step"))
    if level is not None:
        VOL["level"], VOL["muted"] = level, muted
    return {"level": VOL["level"], "muted": VOL["muted"]}


@api.get("/apps", dependencies=[Depends(require_unlocked)])
async def apps():
    return {"apps": await asyncio.to_thread(list_apps)}


@api.post("/apps/{gid}/{action}", dependencies=[Depends(require_unlocked)])
async def apps_action(gid: str, action: str):
    if action not in ("close", "show"):
        raise HTTPException(400)
    ok = await asyncio.to_thread(app_action, gid, action)
    log.info("App %s: %s", action, APPS["map"].get(gid, {}).get("name", gid))
    return {"ok": ok}


@api.get("/appicon/{gid}", dependencies=[Depends(require_unlocked)])
async def app_icon_running(gid: str):
    g = APPS["map"].get(gid)
    src = g and (g.get("exe") or (("shell:AppsFolder\\" + g["aid"]) if g.get("aid") else ""))
    if not src:
        raise HTTPException(404)
    key = hashlib.md5((ICON_VERSION + "|" + src).lower().encode()).hexdigest()[:12]
    hit = ICON_DIR / f"app-{key}.png"
    if not hit.exists():
        data = await in_shell(shell_icon_png, src)
        if not data and g.get("exe"):
            data = await asyncio.to_thread(exe_icon_png, g["exe"])
        if not data:
            raise HTTPException(404)
        ICON_DIR.mkdir(exist_ok=True)
        hit.write_bytes(data)
    return Response(content=hit.read_bytes(), media_type=sniff_image(hit.read_bytes()), headers={"Cache-Control": "max-age=86400"})


@api.get("/weather")
async def weather():
    try:
        return await get_weather(client, ARGS.demo)
    except Exception as e:
        return JSONResponse({"error": str(e.__class__.__name__)}, status_code=503)


app.include_router(api)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def lan_addresses():
    out = []
    try:
        stats = psutil.net_if_stats()
        for name, addrs in psutil.net_if_addrs().items():
            if name in stats and not stats[name].isup:
                continue
            for a in addrs:
                if a.family == 2 and not a.address.startswith(("127.", "169.254.")):
                    out.append((name, a.address))
    except Exception:
        pass
    return out


def main():
    global ARGS, media
    p = argparse.ArgumentParser(description="Desk Dock server")
    p.add_argument("--demo", action="store_true", help="fake music data, for previewing the page")
    p.add_argument("--port", type=int, default=None)
    p.add_argument("--https-port", type=int, default=None)
    ARGS = p.parse_args()
    media = Media(demo=ARGS.demo)
    port = ARGS.port or int(CONFIG.get("port", 8765))
    https_port = ARGS.https_port or int(CONFIG.get("https_port") or port + 1)
    try:
        WALL_DIR.mkdir(exist_ok=True)
        note = WALL_DIR / "put your pictures here.txt"
        if not note.exists():
            note.write_text("Put .jpg / .png / .webp pictures in this folder.\n"
                            "On the phone, tap the look button and turn on Wallpaper.\n", encoding="utf-8")
    except Exception:
        pass

    secure_note = ""
    LINK_ADDRS[:] = lan_addresses()
    SECURE["wanted"] = bool(CONFIG.get("secure", True))
    if SECURE["wanted"]:
        try:
            make_tls(LINK_ADDRS)
            SECURE.update(on=True, port=port, https_port=https_port)
        except ImportError:
            secure_note = "!! The phone can't connect yet: run setup.bat once more (it installs the 'cryptography' package)."
            log.warning("HTTPS needs the 'cryptography' package: run setup.bat again. The phone can't connect until then.")
        except Exception as e:
            secure_note = f"!! The phone can't connect yet: couldn't make the certificate ({e}). Run setup.bat again."
            log.error("Couldn't make the HTTPS certificate (%s). The phone can't connect until it's fixed.", e)

    def lines_for(addrs):
        key = show_key(CONFIG["key"])
        if SECURE["on"]:
            good = set(tls_ips(addrs))
            addrs = [(n, ip) for n, ip in addrs if ip in good]       # a VPN address can't be used for https
            out = [f"Your key: {key}", "",
                   "On the phone (connected to this laptop's Mobile hotspot, or the same Wi-Fi), open Chrome and type:"]
            for name, ip in addrs:
                hint = "   <- Mobile hotspot (never changes)" if ip == HOTSPOT_IP else ""
                out.append(f"   https://{ip}:{https_port}      ({name}){hint}")
            if not addrs:
                out.append("   (no network found - turn on Mobile hotspot or connect to Wi-Fi)")
            first = next((ip for _, ip in addrs if ip == HOTSPOT_IP), addrs[0][1] if addrs else HOTSPOT_IP)
            out += ["", "Then type the key above when the page asks for it.", "",
                    "First time on the phone (one-time setup of the security certificate), open:",
                    f"   http://{first}:{port}",
                    "After installing it, check it's really this laptop's: on the phone open Settings > search",
                    "'Trusted credentials' > User > Desk Dock, and compare its SHA-256 fingerprint with this one:",
                    f"   {ca_fingerprint()}",
                    "", f"On this laptop you can open: http://localhost:{port}  (then type the key)"]
            return out
        out = [f"Your key: {key}", "", "On the phone (same Wi-Fi or the laptop's Mobile hotspot), open Chrome and type:"]
        for name, ip in addrs:
            hint = "   <- laptop Mobile hotspot (this address never changes)" if ip == HOTSPOT_IP else ""
            out.append(f"   http://{ip}:{port}      ({name}){hint}")
        if not addrs:
            out.append("   (no network found - connect to Wi-Fi or turn on Mobile hotspot)")
        out += ["", "Then type the key above when the page asks for it.",
                f"On this laptop you can open: http://localhost:{port}  (then type the key)"]
        if secure_note:
            out = [f"Your key: {key}", "", secure_note,
                   f"On this laptop you can still open: http://localhost:{port}  (then type the key)"]
        return out

    global LINK_LINES
    LINK_LINES = lines_for
    lines = lines_for(lan_addresses())
    try:
        (BASE / "phone-link.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    except Exception:
        pass

    for want in ([port, https_port] if SECURE["on"] else [port]):
        probe = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        if not IS_WIN:   # Linux/Mac: ignore sockets that are only waiting to close
            probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            probe.bind(("0.0.0.0", want))
        except OSError:
            print(f"\n  Desk Dock is already running (probably in the background), or port {want} is in use.")
            print(("  " + "\n  ".join(lines) + "\n") if HAS_CONSOLE else "  The key and phone address are in phone-link.txt.\n")
            return
        finally:
            probe.close()

    try:
        PID_PATH.write_text(str(os.getpid()))
        import atexit
        atexit.register(lambda: PID_PATH.unlink(missing_ok=True))
    except Exception:
        pass
    print(f"\n  Desk Dock {VERSION} is running" + ("  [DEMO MODE]" if ARGS.demo else "") + ("  (secure: https)" if SECURE["on"] else ""))
    print("  ------------------------------------------------------------")
    if HAS_CONSOLE:
        print("  " + "\n  ".join(lines))
    else:                 # running hidden: this goes to station.log, which people share when asking for help
        print("  The key and phone address are in phone-link.txt.")
    print("\n  Keep this window open. Close it (or run stop.bat) to stop.\n")

    if not SECURE["on"]:
        plain = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning", proxy_headers=False))
        SECURE["servers"] = [plain]
        try:
            asyncio.run(plain.serve())
        except KeyboardInterrupt:
            pass
        return
    secure_srv = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=https_port, log_level="warning",
                                               ssl_certfile=str(SRV_CRT), ssl_keyfile=str(SRV_KEY), lifespan="on",
                                               proxy_headers=False))
    setup_srv = uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=port, log_level="warning", lifespan="off",
                                              proxy_headers=False))
    SECURE["server"] = secure_srv
    SECURE["servers"] = [secure_srv, setup_srv]

    async def both():
        await asyncio.gather(secure_srv.serve(), setup_srv.serve())

    try:
        asyncio.run(both())
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
