"""Load one track's beat grid, cues and file paths from djay (read-only).

The library database is read from a temp copy (djay_export.open_db), and the
.djayMetadata analysis files are only opened for reading. Nothing here writes
to djay's data.
"""
import atexit
import os
import shutil
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import djay_export as dx  # noqa: E402
import djay_grid  # noqa: E402
import grid_edits  # noqa: E402
from djay_server import url_path  # noqa: E402

_db = None


def db():
    global _db
    if _db is None:
        _db, tmp = dx.open_db()
        atexit.register(shutil.rmtree, tmp, True)
    return _db


def reset_db():
    """Read djay's library again (a fresh copy) on the next db() call: cues etc. changed in djay since."""
    global _db
    if _db is not None:
        try:
            _db.close()
        except Exception:  # noqa: BLE001
            pass
    _db = None


def find(query):
    return [(uuid, item) for uuid, item in dx.find_tracks(db(), query)]


def all_uuids():
    return [k for (k,) in db().execute("select key from database2 where collection='mediaItems'")]


def load(uuid):
    """Everything the phrasing pipeline needs, or None if the track has no usable beat grid."""
    item = dx.get(db(), "mediaItems", uuid)
    if not item:
        return None
    a = dx.analysis(uuid, full=True) or {}
    ud = dx.get(db(), "mediaItemUserData", uuid) or {}
    # djay's grid with the edits you made in djay (markers, "the 1"...), then your downbeat fix from this app
    g = grid_edits.apply(uuid, djay_grid.effective_grid(a.get("beatGrid") or {}, ud.get("beatGridEdits")))
    beats = g.get("beats") or []
    bpb = g.get("beatsPerBar") or 4
    fd = g.get("firstDownBeatIndex") or 0
    if len(beats) < bpb * 4:
        return None
    downbeats = beats[fd::bpb]
    dur = item.get("duration") or beats[-1]
    bar_len = (downbeats[-1] - downbeats[0]) / max(1, len(downbeats) - 1)
    bar_starts = downbeats
    bar_ends = downbeats[1:] + [min(dur, downbeats[-1] + bar_len)]

    cues = [c["time"] for c in ud.get("cuePoints", []) if c and c.get("time", -1) >= 0]
    # named cues ("Verse 2", "chorus"...): label.cue_section turns the section words into section starts
    named = [(c["time"], str(c["comment"])) for c in ud.get("cuePoints", []) if c and c.get("time", -1) >= 0 and c.get("comment")]
    loc = dx.get(db(), "localMediaItemLocations", uuid) or {}
    paths = [url_path(u) for u in loc.get("sourceURIs", []) if "/.file/" not in u]

    return {
        "uuid": uuid,
        "title": item.get("title") or item["titleID"].get("title"),
        "artist": item["titleID"].get("artist"),
        "duration": dur,
        "bpm": g.get("bpm"),
        "beats": beats,
        "beatsPerBar": bpb,
        "firstDownBeatIndex": fd,
        "djayFirstDownBeatIndex": g.get("djayFirstDownBeatIndex", fd),
        "barStarts": bar_starts,
        "barEnds": bar_ends,
        "cues": cues,
        "namedCues": named,
        "gridSig": djay_grid.signature(beats, fd, g.get("editedBeatsPerBar")),
        "djayEdits": g.get("djayEdits"),
        "structure": a.get("songStructure") or {},
        "paths": paths,
        "djay": {  # coarse features for the no-audio fallback
            "wave": a.get("waveform") or {},
            "activation": a.get("transientActivation") or {},
            "transients": a.get("transients") or [],
            "spectral": a.get("spectralColors") or {},
        },
    }
