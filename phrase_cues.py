"""Your hot cues for a song, kept in Phrase DJ: djay's library is never written here (only "Update djay Pro" does that,
djay_cues.py). A list beside the settings, uuid -> {cues: [{hotcue 1-8, time, endTime?, name?}], at}. A song with a list
here shows it in place of djay's cues everywhere (the decks, PHRASE EDITOR, the phrase analysis, exports): djay_export.get
lays it over djay's record (overlay). A cue with an endTime is a saved loop, as in djay. No entry: djay's cues, as before.
Without djay at all (songs dropped into the app), this is where every hot cue lives. Standard library only."""
import math
import os
import threading
import time

import config
import datafile

FILE = os.path.join(os.path.dirname(config.SETTINGS_FILE), "hot-cues.json")
LOCK = threading.Lock()
MAX_CUE = 8
_cache = (None, {})


def _stamp():
    try:
        return os.path.getmtime(FILE)
    except OSError:
        return None


def all_cues():
    """{uuid: {cues, at}}, read again only when the file changed."""
    global _cache
    st = _stamp()
    if st != _cache[0]:
        _cache = (st, datafile.read_or_empty(FILE, {}))
    return _cache[1]


def get(uuid):
    """The song's own cues ([] is a list too: you cleared them all), or None: djay's."""
    e = all_cues().get(uuid)
    return list(e["cues"]) if isinstance(e, dict) and isinstance(e.get("cues"), list) else None


def clean(cues, duration=None):
    """The cues as kept: one per number 1-8 (the last given wins), sorted, times rounded; a loop's end after its start.
    Raises ValueError on anything else."""
    if not isinstance(cues, list):
        raise ValueError("cues must be a list")
    out = {}
    for c in cues:
        if not isinstance(c, dict):
            raise ValueError("a cue must be an object")
        n, t = c.get("hotcue"), c.get("time")
        if not isinstance(n, int) or isinstance(n, bool) or not 1 <= n <= MAX_CUE:
            raise ValueError(f"a hot cue's number must be 1-{MAX_CUE}")
        if not isinstance(t, (int, float)) or isinstance(t, bool) or not math.isfinite(t) or t < 0 or (duration and t > duration + 1):
            raise ValueError(f"hot cue {n}'s time isn't in the song")
        q = {"hotcue": n, "time": round(float(t), 4)}
        e = c.get("endTime")
        if e is not None:
            if not isinstance(e, (int, float)) or isinstance(e, bool) or not math.isfinite(e) or e <= t or (duration and e > duration + 1):
                raise ValueError(f"hot cue {n}'s loop must end after it starts, in the song")
            q["endTime"] = round(float(e), 4)
        name = str(c.get("name") or "").strip()[:80]
        if name:
            q["name"] = name
        out[n] = q
    return [out[n] for n in sorted(out)]


def set_cues(uuid, cues, duration=None):
    """Keep the song's cues (None: drop yours, djay's again). Returns what's kept (None after a drop)."""
    v = None if cues is None else clean(cues, duration)
    with LOCK:
        d = dict(datafile.read(FILE) or {})   # (as it is now: one that can't be read raises, and nothing is saved over it)
        if v is None:
            d.pop(uuid, None)
        else:
            d[uuid] = {"cues": v, "at": round(time.time())}
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        datafile.write(FILE, d, indent=1, ensure_ascii=False)
        global _cache
        _cache = (_stamp(), d)
    return v


def overlay(uuid, rec):
    """djay's mediaItemUserData record (or None) with your cues in place of its cuePoints, in djay's own shape
    (number, time, endTime, comment), so everything that reads djay's cues reads yours. Unchanged when you have none."""
    mine = get(uuid)
    if mine is None:
        return rec
    out = dict(rec or {})
    pts = []
    for c in mine:
        p = {"number": c["hotcue"], "time": c["time"]}
        if c.get("endTime") is not None:
            p["endTime"] = c["endTime"]
        if c.get("name"):
            p["comment"] = c["name"]
        pts.append(p)
    out["cuePoints"] = pts
    return out
