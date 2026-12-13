"""Where stem files go, and the safety rules around it (standard library only:
imported by both phrasedj_server.py and stems/separate.py).

A file under MUSIC_ROOT gets one NI STEM file at the mirrored path under STEMS_ROOT:
  MUSIC-LIBRARY/2026/07/01 - WIPEOUT.flac -> MUSIC-LIBRARY-STEMS/2026/07/01 - WIPEOUT.stem.mp4
Files elsewhere have no default; the viewer asks for a destination each time.
Records (meta.json, peaks.json, bars.npz) live in META-DATA/stems/<uuid>/.
"""
import glob
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402
from config import MUSIC_ROOT, STEMS_ROOT, META_ROOT, drive_ready, require_drive  # noqa: E402,F401

CACHE = config.STEMS_META
STEM_ORDER = ("drums", "bass", "other", "vocals")  # track order inside the .stem.mp4, after the mix
STEM_EXT = ".stem.mp4"

# Never write stems inside these (the user's library, djay's data, our own records)
FORBIDDEN = [p for p in [
    MUSIC_ROOT,
    META_ROOT,
    os.path.expanduser("~/Music/djay"),
    os.path.expanduser("~/Library/Group Containers/VJXTL73S8G.com.algoriddim.userdata"),
    os.path.expanduser("~/Library/Containers/com.algoriddim.djay-iphone-free"),
] if p]


def _inside(path, root):
    if not root:
        return False
    path, root = os.path.realpath(path), os.path.realpath(root)
    return path == root or path.startswith(root + os.sep)


def pick_source(paths):
    """Prefer a reachable copy inside MUSIC_ROOT, else the first reachable copy."""
    reachable = [p for p in paths if p and os.path.isfile(p)]
    inside = [p for p in reachable if _inside(p, MUSIC_ROOT)]
    return (inside or reachable or [None])[0]


def default_dest(src):
    """Mirrored .stem.mp4 path for a file under MUSIC_ROOT, else None (must ask). With no MUSIC_ROOT set (a
    music library anywhere: the beta's), the song's own path mirrored under STEMS_ROOT: from the home folder
    (~/Music/x.mp3 -> STEMS_ROOT/Music/x.stem.mp4), else from the disk's root (Volumes/<drive>/...)."""
    if src and not MUSIC_ROOT:
        real, home = os.path.realpath(src), os.path.realpath(os.path.expanduser("~"))
        rel = os.path.relpath(real, home) if _inside(real, home) else real.lstrip(os.sep)
        return os.path.join(STEMS_ROOT, os.path.splitext(rel)[0] + STEM_EXT)
    if not src or not _inside(src, MUSIC_ROOT):
        return None
    rel = os.path.relpath(os.path.realpath(src), os.path.realpath(MUSIC_ROOT))
    return os.path.join(STEMS_ROOT, os.path.splitext(rel)[0] + STEM_EXT)


def suggested_dest(artist, title):
    safe = "".join(c if c not in '/:\\' else "-" for c in f"{artist or 'Unknown'} - {title or 'Untitled'}").strip()
    return os.path.join(STEMS_ROOT, "_other", safe + STEM_EXT)


def meta_path(uuid):
    return os.path.join(CACHE, uuid, "meta.json")


def read_meta(uuid):
    try:
        return json.load(open(meta_path(uuid)))
    except (OSError, ValueError):
        return None


def our_files():
    out = set()
    for p in glob.glob(os.path.join(CACHE, "*", "meta.json")):
        try:
            with open(p) as meta:
                f = json.load(meta).get("file")
            if f:
                out.add(os.path.realpath(f))
        except (OSError, ValueError):
            pass
    return out


def check_dest(dest, uuid=None):
    """Raise ValueError if a STEM file may not be written to `dest` (a file path)."""
    if not dest or not os.path.isabs(dest):
        raise ValueError(f"the destination must be a full path, like {os.path.join(STEMS_ROOT, '…')}")
    if not dest.endswith(STEM_EXT):
        raise ValueError(f"the destination must end in {STEM_EXT}")
    if config.DRIVE and dest.startswith(config.DRIVE + os.sep) and not drive_ready():   # (DRIVE: None on this Mac's own disk)
        raise ValueError(f"{os.path.basename(config.DRIVE)} isn't connected")
    for root in FORBIDDEN:
        if _inside(dest, root):
            raise ValueError(f"won't write inside {root}: that's your library, djay's data or the project records")
    parent = os.path.dirname(dest)
    probe = parent
    while probe and not os.path.exists(probe):
        probe = os.path.dirname(probe)
    if not probe or not os.access(probe, os.W_OK):
        raise ValueError(f"can't write to {parent}")
    if os.path.exists(dest) and os.path.realpath(dest) not in our_files():
        raise ValueError(f"{dest} already exists and wasn't made by this tool, so it won't be overwritten")


def free_bytes(path):
    probe = path
    while probe and not os.path.exists(probe):
        probe = os.path.dirname(probe)
    try:
        st = os.statvfs(probe or os.sep)
        return st.f_bavail * st.f_frsize
    except OSError:
        return None
