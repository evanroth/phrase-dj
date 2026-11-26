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
        e = json.load(open(_path(uuid)))
    except (OSError, ValueError):
        return None
    ok = isinstance(e, dict) and e.get("version") == VERSION and len(e.get("beats") or []) >= 2
    return e if ok else None


def summaries():
    """{uuid: the estimate's details without its beats} for the song lists, reading only the files there are."""
    try:
        names = os.listdir(DIR)
    except OSError:
        return {}
    found = {n[:-5]: load(n[:-5]) for n in names if n.endswith(".json")}
    return {u: {k: e.get(k) for k in SUMMARY} for u, e in found.items() if e}


def save(uuid, est, title=None, artist=None):
    config.makedirs_on_drive(DIR)
    out = _path(uuid)
    tmp = f"{out}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump({"version": VERSION, "uuid": uuid, "title": title, "artist": artist,
                   "created": datetime.datetime.now().isoformat(timespec="seconds"), **est}, f)
    os.replace(tmp, out)
