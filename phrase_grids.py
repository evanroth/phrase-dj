"""Phrase DJ's own estimate of a song's beat grid and key. One file per song on the data drive, only ever made because
you asked (estimate_worker.py works it out from the audio; never djay's files). grid_edits.grid_source decides when one
is used: by default, only for a song with no djay grid (Settings ▸ Library can prefer it). Standard library only.

The same file keeps the song's djay 6 grid, as "djay6" (djay_hints.py: worked out from what djay Pro 6 keeps readable,
by the server whenever that changes; set_djay6), and as "djaySeen" (djay_seen.py: djay's grid as djay draws it, learned
by watching djay; set_seen). The seen one is djay's own, so it's the song's djay 6 grid wherever there's one. And djay
6's sections as djay draws them, as "djaySections" (djay_seen.sections; set_sections): the song's sections wherever you
haven't made your own (phrasing/analyze.py). They live here so everything that reads grids, the Auto-DJ helper too,
sees them change with the file. A file can hold only those, with no estimate."""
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
KEPT = ("djay6", "djaySeen", "djaySections")   # (what djay 6 gives a song: kept when its estimate is saved again)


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


EXACT = ("rebuilt", "seen")   # (djay 6 grids that are djay's own, not Phrase DJ's estimate moved onto djay's points)


def djay6_of(e):
    """A file's djay 6 grid: the one seen in djay (djay_seen) if there's one, else djay_hints' while it still fits the
    estimate it was worked out on. None: neither."""
    import djay_hints
    import djay_seen
    seen = (e or {}).get("djaySeen")
    if djay_seen.usable(seen):
        return seen
    six = (e or {}).get("djay6")
    return six if djay_hints.usable(six, e if has_estimate(e) else None) else None


def load_djay6(uuid):
    """(the song's djay 6 grid, its estimate): either can be None (djay6_of)."""
    e = read(uuid)
    return djay6_of(e), (e if has_estimate(e) else None)


def set_djay6(uuid, block, title=None, artist=None, key="djay6"):
    """Save the song's djay 6 grid beside its estimate (None: remove it; a file left with nothing goes). key: "djay6"
    (djay_hints'), "djaySeen" (set_seen) or "djaySections" (set_sections)."""
    with _LOCK:
        e = read(uuid)
        if block is None:
            if not e or key not in e:
                return
            e.pop(key)
            if not has_estimate(e) and not any(k in e for k in KEPT):
                os.remove(_path(uuid))
                return
        else:
            e = e or {"version": VERSION, "uuid": uuid, "title": title, "artist": artist,
                      "created": datetime.datetime.now().isoformat(timespec="seconds")}
            e[key] = block
        _write(uuid, e)


def set_seen(uuid, block, title=None, artist=None):
    """Save the song's grid as seen in djay (djay_seen.solve), or remove it (None)."""
    set_djay6(uuid, block, title, artist, key="djaySeen")


def set_sections(uuid, block, title=None, artist=None):
    """Save the song's sections as djay 6 draws them (djay_seen.sections), or remove them (None)."""
    set_djay6(uuid, block, title, artist, key="djaySections")


def sections(uuid):
    """The song's djay 6 sections (djay_seen.sections' block), or None."""
    return (read(uuid) or {}).get("djaySections")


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
            import djay_seen
            six = (e or {}).get("djay6")
            state = {"has": bool(six), "version": (six or {}).get("version"), "sig": (six or {}).get("sig"),
                     "rawSig": (six or {}).get("rawSig"), "raw": djay_hints.raw_sig(raw)}
            use = djay6_of(e)
            hit = _SUMMARIES[u] = ((st.st_mtime_ns, st.st_size), {k: raw.get(k) for k in SUMMARY} if raw else None,
                                   (djay_seen.summary(use) if use and use["how"] == "seen" else djay_hints.summary(use)), state)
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
    """Save the song's estimate. Its djay 6 grids stay (djay_hints', worked out on the old estimate, is set aside by
    load_djay6 until the server works it out again)."""
    with _LOCK:
        old = read(uuid) or {}
        _write(uuid, {"version": VERSION, "uuid": uuid, "title": title, "artist": artist,
                      "created": datetime.datetime.now().isoformat(timespec="seconds"), **est,
                      **{k: old[k] for k in KEPT if old.get(k)}})
