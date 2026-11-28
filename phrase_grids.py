"""Phrase DJ's own estimate of a song's beat grid and key. One file per song on the data drive, only ever made because
you asked (estimate_worker.py works it out from the audio; never djay's files). grid_edits.estimate_wins decides when one
is used: by default, only for a song with no djay grid (Settings ▸ Library can prefer it). Standard library only."""
import datetime
import json
import os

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


def load(uuid):
    """The song's estimate, or None (no file, or one that can't be used)."""
    try:
        with open(_path(uuid)) as f:
            e = json.load(f)
    except (OSError, ValueError):
        return None
    ok = isinstance(e, dict) and e.get("version") == VERSION and len(e.get("beats") or []) >= 2
    return e if ok else None


_SUMMARIES = {}   # uuid -> ((mtime, size) of its file, its summary or None): a file is read again only when it changed


def summaries():
    """{uuid: the estimate's details without its beats} for the song lists, reading only the files there are (and of
    those, only the ones changed since the last call)."""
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
            e = load(u)
            hit = _SUMMARIES[u] = ((st.st_mtime_ns, st.st_size), {k: e.get(k) for k in SUMMARY} if e else None)
        if hit[1]:
            out[u] = dict(hit[1])
    for u in set(_SUMMARIES) - {n[:-5] for n in names}:   # (files gone)
        _SUMMARIES.pop(u, None)
    return out


def save(uuid, est, title=None, artist=None):
    config.makedirs_on_drive(DIR)
    out = _path(uuid)
    tmp = f"{out}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump({"version": VERSION, "uuid": uuid, "title": title, "artist": artist,
                   "created": datetime.datetime.now().isoformat(timespec="seconds"), **est}, f)
    os.replace(tmp, out)
