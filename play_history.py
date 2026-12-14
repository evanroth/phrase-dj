"""Phrase DJ's own play history: the songs you played, in sets, kept beside the settings (play-history.json), so "Hide
songs in…" can leave out what you played on a given night with or without djay Pro (djay's History sessions are
listed beside these when djay is used). A song counts as played after 15 s heard on a deck (library_marks.js), in TWO
DECK, FOUR DECK, AUTO-MODE or MASHUP; listening in PHRASE EDITOR isn't a set. A set is the plays with no gap of more
than GAP between them: a break, or the app quit and opened again, the same evening stays one set.
{"sets": [{id, start, end, plays: [[uuid, time, mode]]}]}, oldest first. Standard library only."""
import os
import threading
import time
import uuid as uuidlib

import config
import datafile

FILE = os.path.join(os.path.dirname(config.SETTINGS_FILE), "play-history.json")
GAP = 2 * 3600
MODES = {"/twodeck": "TWO DECK", "/fourdeck": "FOUR DECK", "/autodj": "AUTO-MODE", "/mashup": "MASHUP"}
LOCK = threading.Lock()
_cache = (None, {"sets": []})


def _stamp():
    try:
        return os.path.getmtime(FILE)
    except OSError:
        return None


def _all():
    global _cache
    st = _stamp()
    if st != _cache[0]:
        _cache = (st, datafile.read_or_empty(FILE, {"sets": []}))
    return _cache[1]


def played(uuid, page, now=None):
    """A song heard on a deck long enough to count. page: the mode's path (/twodeck …); other pages aren't recorded.
    Returns the set it went in (None: not recorded)."""
    mode = MODES.get(page)
    if not mode or not isinstance(uuid, str) or len(uuid) != 32:
        return None
    now = now or time.time()
    with LOCK:
        d = dict(datafile.read(FILE) or {"sets": []})   # (as it is now: one that can't be read raises, nothing saved over it)
        sets = list(d.get("sets") or [])
        if not sets or now - sets[-1]["end"] > GAP:
            sets.append({"id": str(uuidlib.uuid4()).upper(), "start": now, "end": now, "plays": []})
        s = dict(sets[-1])
        s["plays"] = s["plays"] + [[uuid, round(now), mode]]
        s["end"] = now
        sets[-1] = s
        d["sets"] = sets
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        datafile.write(FILE, d, indent=1)
        global _cache
        _cache = (_stamp(), d)
        return s["id"]


def sets(known=None):
    """The sets, newest first, shaped as the server's History sessions: {id, name, date, history, tracks (each song once,
    in the order played; known: only songs still in the library), modes, source}."""
    out = []
    for s in _all().get("sets") or []:
        tracks = list(dict.fromkeys(p[0] for p in s["plays"] if known is None or p[0] in known))
        if not tracks:
            continue
        when = time.localtime(s["start"])
        modes = list(dict.fromkeys(p[2] for p in s["plays"]))
        out.append({"id": s["id"], "name": "Set · " + time.strftime("%a %-d %b %Y, %H:%M", when), "date": s["start"],
                    "end": s["end"], "path": [], "history": True, "tracks": tracks, "modes": modes, "source": "phrase"})
    out.sort(key=lambda h: h["date"], reverse=True)
    return out
