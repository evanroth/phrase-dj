"""Phrase DJ's own estimate of a song's beat grid and key. One file per song on the data drive, only ever made because
you asked (estimate_worker.py works it out from the audio; never djay's files). grid_edits.grid_source decides when one
is used: by default, only for a song with no djay grid (Settings ▸ Library can prefer it). Standard library only.

The same file keeps the song's djay 6 grid, as "djay6" (djay_hints.py: worked out from what djay Pro 6 keeps readable,
by the server whenever that changes; set_djay6). It lives here so everything that reads grids, the Auto-DJ helper too,
sees it change with the file. A file can hold only that, with no estimate."""
import datetime
import json
import os
import threading

import config

VERSION = 1
DIR = os.path.join(config.META_ROOT, "phrase-grids")
SUMMARY = ("bpm", "key", "keyMargin", "phaseShare", "barsClean", "model", "algorithm", "picked", "review", "created", "trusted")
# algorithm: the setting it was made with (config.GRID_ALGORITHMS; none: before there was a choice, so out of date);
# picked: whose grid the hybrid kept, beatgrid or beat_this; review: beatgrid's reasons to check the grid by ear
# trusted: a grid and key from a DJ app (a OneLibrary import: onelibrary.py), not estimated here: shown and used as djay's
# are (not in Grids to check; the key syncs and matches); "model" says where it came from


def _path(uuid):
    return os.path.join(DIR, f"{uuid}.json")


_LOCK = threading.Lock()   # (the estimate and the djay 6 grid are saved from different threads: one at a time)


def read(uuid):
    """The song's whole file (an estimate, a djay 6 grid, or both), or None."""
    try:
        with open(_path(uuid)) as f:
            e = json.load(f)
    except (OSError, ValueError):
        return None
    return e if isinstance(e, dict) and e.get("version") == VERSION else None


def has_estimate(e):
    return bool(e) and len(e.get("beats") or []) >= 2


def load(uuid):
    """The song's estimate, or None (no file, or one that can't be used, or one with only a djay 6 grid)."""
    e = read(uuid)
    return e if has_estimate(e) else None


def load_djay6(uuid):
    """(the song's djay 6 grid, its estimate): either can be None. The grid only while it still fits the estimate it was
    worked out on (djay_hints.usable)."""
    import djay_hints
    e = read(uuid)
    raw = e if has_estimate(e) else None
    six = (e or {}).get("djay6")
    return (six if djay_hints.usable(six, raw) else None), raw


def set_djay6(uuid, block, title=None, artist=None):
    """Save the song's djay 6 grid beside its estimate (None: remove it; a file left with nothing goes)."""
    with _LOCK:
        e = read(uuid)
        if block is None:
            if not e or "djay6" not in e:
                return
            e.pop("djay6")
            if not has_estimate(e):
                os.remove(_path(uuid))
                return
        else:
            e = e or {"version": VERSION, "uuid": uuid, "title": title, "artist": artist,
                      "created": datetime.datetime.now().isoformat(timespec="seconds")}
            e["djay6"] = block
        _write(uuid, e)


def _write(uuid, e):
    config.makedirs_on_drive(DIR)
    out = _path(uuid)
    tmp = f"{out}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w") as f:
        json.dump(e, f)
    os.replace(tmp, out)


_SUMMARIES = {}   # uuid -> ((mtime, size) of its file, the estimate's summary, the djay 6 grid's, the djay 6 grid's state):
# read again only when it changed


def _scan(part):
    try:
        names = os.listdir(DIR)
    except OSError:
        return {}
    out = {}
    for n in names:
        if not n.endswith(".json"):
            continue
        u = n[:-5]
        try:
            st = os.stat(os.path.join(DIR, n))
        except OSError:
            continue
        hit = _SUMMARIES.get(u)
        if hit is None or hit[0] != (st.st_mtime_ns, st.st_size):
            import djay_hints
            e = read(u)
            raw = e if has_estimate(e) else None
            six = (e or {}).get("djay6")
            state = {"has": bool(six), "version": (six or {}).get("version"), "sig": (six or {}).get("sig"),
                     "rawSig": (six or {}).get("rawSig"), "raw": djay_hints.raw_sig(raw)}
            hit = _SUMMARIES[u] = ((st.st_mtime_ns, st.st_size), {k: raw.get(k) for k in SUMMARY} if raw else None,
                                   djay_hints.summary(six) if djay_hints.usable(six, raw) else None, state)
        if hit[part]:
            out[u] = dict(hit[part])
    for u in set(_SUMMARIES) - {n[:-5] for n in names}:   # (files gone)
        _SUMMARIES.pop(u, None)
    return out


def summaries():
    """{uuid: the estimate's details without its beats} for the song lists, reading only the files there are (and of
    those, only the ones changed since the last call)."""
    return _scan(1)


def djay6_summaries():
    """{uuid: the djay 6 grid's details without its beats (djay_hints.summary)}, as summaries() does it."""
    return _scan(2)


def djay6_state():
    """{uuid: what the server needs to tell whether the song's djay 6 grid is up to date}, for every file, as summaries()
    does it: has (a djay 6 grid), its version, sig and rawSig (djay_hints.solve), and raw (the estimate's raw_sig now)."""
    return _scan(3)


def save(uuid, est, title=None, artist=None):
    """Save the song's estimate. Its djay 6 grid stays (worked out on the old estimate, it's set aside by load_djay6 until
    the server works it out again)."""
    with _LOCK:
        six = (read(uuid) or {}).get("djay6")
        _write(uuid, {"version": VERSION, "uuid": uuid, "title": title, "artist": artist,
                      "created": datetime.datetime.now().isoformat(timespec="seconds"), **est, **({"djay6": six} if six else {})})
