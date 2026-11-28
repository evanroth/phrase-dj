"""Where things live. Standard library only (imported by the server, phrasing and stems code).

Phrase DJ's own settings (settings.json, in ~/Library/Application Support/PhraseDJ; PHRASEDJ_SETTINGS
overrides where, for test copies) say where djay Pro's library is, whether Phrase may use it, and the
data folder: stem files and this project's data (phrasing edits, stem records / waveforms / analysis).
djay's own library is never moved or modified (the one exception, hot cues written back with
"Update djay Pro", only while settings' djay.allowCueWrites is on: djay_cues.py).

With no settings file, the onboarding (welcome.html) writes them.
"""
import json
import os
import sys
import unicodedata
from urllib.parse import unquote, urlparse

SETTINGS_FILE = os.environ.get("PHRASEDJ_SETTINGS") or os.path.expanduser("~/Library/Application Support/PhraseDJ/settings.json")
DJAY_LIBRARY = os.path.expanduser("~/Music/djay/djay Media Library.djayMediaLibrary")
DJAY_METADATA = os.path.expanduser("~/Library/Group Containers/VJXTL73S8G.com.algoriddim.userdata/"
                                   "Library/Application Support/Algoriddim/Metadata")
DEFAULT_DATA_ROOT = os.path.expanduser("~/Music/Phrase DJ")


# How songs get their beat grids (Settings ▸ Library). algorithm: what estimate_worker.py makes a grid with (hybrid:
# beatgrid where it fits, Beat This! where the tempo moves; the benchmark: research/beat-grids-2026-11). useDjay: djay Pro's
# grid wins wherever djay has one; off, Phrase DJ's own estimate wins, and djay's grid is the fallback until there is one.
# auto: every song without a grid gets an estimate on its own, in the background (and at once when it's loaded on a deck)
GRID_ALGORITHMS = ("hybrid", "beat_this", "beatgrid")


def _defaults():
    return {"onboarded": False, "djay": {"enabled": True, "library": DJAY_LIBRARY, "metadata": DJAY_METADATA, "allowCueWrites": False},
            "grids": {"useDjay": True, "algorithm": "hybrid", "auto": True}, "dataRoot": DEFAULT_DATA_ROOT, "musicRoot": None}


def load_settings():
    """The settings, filled out with the defaults (a missing or broken file: the defaults)."""
    s = _defaults()
    try:
        with open(SETTINGS_FILE) as f:
            got = json.load(f)
        s.update({k: v for k, v in got.items() if k not in ("djay", "grids")})
        s["djay"].update(got.get("djay") or {})
        s["grids"].update(got.get("grids") or {})
    except (OSError, ValueError):
        pass
    if s["grids"].get("algorithm") not in GRID_ALGORITHMS:
        s["grids"]["algorithm"] = "hybrid"
    return s


def grids():
    """{useDjay, algorithm}: this process's grid settings (the server keeps SETTINGS current; helpers read it at start)."""
    return SETTINGS["grids"]


def save_settings(s):
    os.makedirs(os.path.dirname(SETTINGS_FILE), exist_ok=True)
    tmp = SETTINGS_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f, indent=2)
    os.replace(tmp, SETTINGS_FILE)


def _volume_of(path):
    """The volume a path is on, if it's an external one (/Volumes/<name>), else None."""
    parts = os.path.abspath(path).split(os.sep)
    return os.sep.join(parts[:3]) if len(parts) > 2 and parts[1] == "Volumes" else None


def url_path(u):
    """file:///a/b%20c.m4a -> /a/b c.m4a ; plain paths pass through (here, not in the server, so helpers import it cheaply)."""
    u = (u or "").strip()
    if u.startswith("file://"):
        u = unquote(urlparse(u).path)
    return unicodedata.normalize("NFC", u)


SETTINGS = load_settings()
STEMS_ROOT = SETTINGS["dataRoot"]                            # <mirrored path>.stem.mp4
MUSIC_ROOT = SETTINGS.get("musicRoot")                       # originals: read-only (None: songs anywhere)
DRIVE = _volume_of(STEMS_ROOT)                               # the data folder's drive (None: this Mac's own disk)
META_ROOT = os.path.join(STEMS_ROOT, "META-DATA")
STEMS_META = os.path.join(META_ROOT, "stems")                # <uuid>/{meta.json, peaks.json, bars.npz}
EDITS_DIR = os.path.join(META_ROOT, "phrasing-edits")        # <uuid>.json
COLORS_DIR = os.path.join(META_ROOT, "section-colors")    # <uuid>.json: section colors picked by the dice, for a song with no section edits
GRID_DIR = os.path.join(META_ROOT, "grid-edits")             # <uuid>.json: your downbeat, overriding djay's

PROJECT = os.path.dirname(os.path.abspath(__file__))
# The packaged app (PHRASEDJ_BUNDLE: its Resources folder, set by the app when it starts this server) holds its own
# Python, ffmpeg (on PATH) and stem models; this code sits read-only inside it, so whatever's written goes to the
# user's Library. Run from the project folder (development) everything is where it always was: the venvs, Homebrew's
# ffmpeg, stems/models, work/ and audio_cache/ here.
BUNDLE = os.environ.get("PHRASEDJ_BUNDLE")
SUPPORT_DIR = os.path.dirname(SETTINGS_FILE)                 # settings.json, sidebar.json; the app's lasting state
if BUNDLE:
    CACHE_ROOT = os.path.expanduser("~/Library/Caches/PhraseDJ")
    WORK_DIR = os.path.join(CACHE_ROOT, "work")              # scratch for separation (large temp WAVs)
    AUDIO_CACHE = os.path.join(CACHE_ROOT, "audio_cache")    # regenerable
    ART_CACHE = os.path.join(CACHE_ROOT, "art_cache")        # album art thumbnails (regenerable)
    STATE_DIR = SUPPORT_DIR                                  # the stem queue, its quality, djay backups (not a cache)
    FEATURE_CACHE = os.path.join(CACHE_ROOT, "phrasing")
    PHRASING_OUT = os.path.join(CACHE_ROOT, "phrasing-out")
    STEM_MODELS = os.path.join(BUNDLE, "models")
    HELPER_PY = STEMS_PY = sys.executable                    # one Python for the server and every helper
    STEMS_RUN = [STEMS_PY]                                   # (native: the whole app is arm64)
    HELPER_RUN = [HELPER_PY]
else:
    WORK_DIR = os.path.join(PROJECT, "work")
    AUDIO_CACHE = os.path.join(PROJECT, "audio_cache")
    ART_CACHE = os.path.join(AUDIO_CACHE, "art")            # album art thumbnails (inside the ignored folder)
    STATE_DIR = WORK_DIR
    FEATURE_CACHE = os.path.join(PROJECT, "phrasing", "cache")
    PHRASING_OUT = os.path.join(PROJECT, "phrasing", "out")
    STEM_MODELS = os.path.join(PROJECT, "stems", "models")
    HELPER_PY = os.path.join(PROJECT, "phrasing", ".venv", "bin", "python")   # numpy, scipy: the Auto-DJ, phrasing, peaks
    STEMS_PY = os.path.join(PROJECT, "stems", ".venv", "bin", "python")       # audio-separator, torch
    STEMS_RUN = ["arch", "-arm64", STEMS_PY]                 # (this server runs under Rosetta; the stems venv is native)
    HELPER_RUN = ["arch", "-arm64", HELPER_PY]               # (the phrasing venv is native too since 2026-11-14: started from
    #                                                          the server under Rosetta, it ran x86_64 and numpy wouldn't load)
    # (a server run by a macOS framework Python, as Homebrew's python3 is, has __PYVENV_LAUNCHER__ set: a venv's Python
    # started from it took that Python's place and had none of its own packages, so every helper failed at once)
    os.environ.pop("__PYVENV_LAUNCHER__", None)

# Phrase labels: each section has one of these types plus an optional free-text note ("Piano solo").
SECTION_TYPES = ("Verse", "Chorus", "Bridge", "Break", "Instrumental", "Intro", "Outro")
NOTE_MAX = 60


class DriveNotReady(OSError):
    pass


def drive_ready():
    """True only when the data folder's drive is actually mounted (always, for a folder on this Mac's own
    disk). If it isn't, writing to /Volumes/<name>/... would create a plain folder on the internal disk (and
    the drive would then mount as "<name> 1"), so every write under the data folder must check this first."""
    return DRIVE is None or os.path.ismount(DRIVE)


def drive_label():
    """The data folder's drive, by name, for messages (the drive's name; "Phrase DJ's data folder" on this Mac's own disk)."""
    return os.path.basename(DRIVE) if DRIVE else "Phrase DJ's data folder"


def with_drive(text):
    """A page or script with __DRIVE__ (inside its JS strings) replaced by drive_label(), escaped for any JS string."""
    j = json.dumps(drive_label())[1:-1]
    for c in "'`$<>&":
        j = j.replace(c, "\\u%04x" % ord(c))
    return text.replace("__DRIVE__", j)


def require_drive():
    if not drive_ready():
        raise DriveNotReady(f"{os.path.basename(DRIVE)} isn't connected")


def makedirs_on_drive(path):
    """os.makedirs for paths under DRIVE, refusing when the volume isn't mounted."""
    if DRIVE and (os.path.realpath(path).startswith(os.path.realpath(DRIVE) + os.sep) or path.startswith(DRIVE + os.sep)):
        require_drive()
    os.makedirs(path, exist_ok=True)
