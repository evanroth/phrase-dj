"""Songs dropped straight into Phrase DJ, without djay. The file stays where it is and nothing is written to djay; this
is only a list, beside the settings: id -> {title, artist, duration, path, added, from?} (from: the watched folder it
came in from, Settings ▸ Library; a song dropped by hand has none). Standard library only.

A song's id is made as djay makes its own (song_id), so a song later added to djay usually arrives with the same id, and
everything kept by id (edits, sections, stems, playlists) is simply still there. djay_export.get answers for these songs
where djay's library has no row; the server's library hands one over to djay when djay gets it (Library.refresh)."""
import hashlib
import os
import threading
import time
import unicodedata

import config
import datafile
import phrase_grids

FILE = os.path.join(os.path.dirname(config.SETTINGS_FILE), "own-songs.json")
AUDIO = (".mp3", ".m4a", ".aac", ".mp4", ".flac", ".wav", ".aif", ".aiff")
MAX_FILES = 5000   # (one drop; a whole disk dropped by accident stops here)
LOCK = threading.Lock()
_cache = (None, {})


def song_id(title, artist, duration):
    """djay's id for a song: 1,066 of 1,186 ids in the library it was worked out from match (the rest were retitled later)."""
    return hashlib.md5(f"{title or ''}\t{artist or ''}\t{round(duration or 0)}".lower().encode()).hexdigest()


def same_path(p):
    """A file's path in the form the library compares (macOS hands out both forms of an accented letter)."""
    return unicodedata.normalize("NFC", os.path.realpath(p))


def stamp():
    try:
        return os.path.getmtime(FILE)
    except OSError:
        return None


def songs():
    """{id: song}, read again only when the file changed (the Auto-DJ helper asks often, and sees a new song at once)."""
    global _cache
    st = stamp()
    if st != _cache[0]:
        _cache = (st, datafile.read_or_empty(FILE, {}))
    return _cache[1]


def _for_change():
    """The file as it is now, to change and save: a file that's there but can't be read raises datafile.Unreadable
    (it read as empty, and the next change saved that over every dropped song)."""
    return dict(datafile.read(FILE) or {})


def _write(d):
    os.makedirs(os.path.dirname(FILE), exist_ok=True)
    datafile.write(FILE, d, indent=1)


def add(rows):
    """rows: {id, title, artist, duration, path, from?}."""
    with LOCK:
        d = _for_change()
        for r in rows:
            d[r["id"]] = {"title": r["title"], "artist": r["artist"], "duration": r["duration"], "path": r["path"], "added": time.time()}
            if r.get("from"):
                d[r["id"]]["from"] = r["from"]
        _write(d)


def relink(moves):
    """moves: {id: (path, from or None)}: songs whose file moved, found again (by their id: title, artist and length).
    Everything kept by id (edits, cues, stems, playlists) stays theirs."""
    with LOCK:
        d = _for_change()
        for u, (path, src) in moves.items():
            if u in d:
                d[u] = {**d[u], "path": path}
                if src:
                    d[u]["from"] = src
        _write(d)


def remove(ids):
    with LOCK:
        d = _for_change()
        for u in ids:
            d.pop(u, None)
        _write(d)


def record(collection, uuid):
    """What djay's library would hold for this song, in its shape; None if it isn't one of ours."""
    s = songs().get(uuid)
    if not s:
        return None
    if collection == "mediaItems":
        est = phrase_grids.load(uuid) or {}   # (a grid and key from a DJ app, or the demo songs': its key, as djay's would be)
        return {"uuid": uuid, "title": s["title"], "duration": s["duration"], "addedDate": None,
                "titleID": {"uuid": uuid, "title": s["title"], "artist": s["artist"], "duration": s["duration"]},
                **({"musicalKeySignatureIndex": est["key"]} if est.get("trusted") and est.get("key") is not None else {})}
    if collection == "localMediaItemLocations":
        return {"uuid": uuid, "sourceURIs": [s["path"]]}   # (a plain path: url_path takes it as it is)
    return None


def expand(paths, limit=MAX_FILES):
    """What was dropped, as audio files: (files, skipped [{path, why}]). A folder gives the audio inside it. limit: None
    for a watched folder (it's read a part at a time)."""
    files, skipped = [], []
    def one(p):
        if p.lower().endswith(".stem.mp4"):
            skipped.append({"path": p, "why": "it's a stem file"})
        elif os.path.splitext(p)[1].lower() in AUDIO:
            files.append(p)
        else:
            skipped.append({"path": p, "why": "not an audio file Phrase DJ can play"})
    for p in paths:
        if not isinstance(p, str) or not os.path.exists(p):
            skipped.append({"path": str(p), "why": "the file wasn't found"})
        elif os.path.isdir(p):
            for root, dirs, names in os.walk(p):
                dirs[:] = sorted(d for d in dirs if not d.startswith("."))
                for n in sorted(names):
                    if n.startswith("."):
                        continue
                    if os.path.splitext(n)[1].lower() in AUDIO:
                        one(os.path.join(root, n))
        else:
            one(p)
    if limit is not None and len(files) > limit:
        skipped.append({"path": paths[0], "why": f"only the first {limit} files of one drop are added"})
        files = files[:limit]
    return files, skipped
