"""The demo songs a new copy of Phrase DJ comes with (tools/make_demo.py makes them): on the server's first start, each
song's mix and STEM file go into the data folder's "Demo songs", and it's added as a Phrase DJ song with its stems,
djay's grid and key, the named hot cues and the phrase sections, all in one playlist; TWO DECK then loads them on
decks 1 and 2 (load_once). Done once: a song deleted later stays deleted. A Mac whose library already has a song (the
one they were made on) is left as it is. Standard library only."""
import json
import os
import shutil
import threading
import time

import config
import own_songs
import phrase_cues
import phrase_grids
import sidebar

SRC = os.path.join(config.BUNDLE or config.PROJECT, "demo")
STATE = os.path.join(config.SUPPORT_DIR, "demo-songs.json")   # {done, load: [uuid, ...] and playlist until TWO DECK has them}
LOCK = threading.Lock()


def _state():
    try:
        return json.load(open(STATE))
    except (OSError, ValueError):
        return {}


def _save(s):
    os.makedirs(os.path.dirname(STATE), exist_ok=True)
    tmp = STATE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(s, f)
    os.replace(tmp, STATE)


def _write_json(path, data):
    tmp = f"{path}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


def seed(lib, log=print):
    """Adds the demo songs, once (lib: the server's Library, refreshed by the caller)."""
    with LOCK:
        if _state().get("done"):
            return
        # Source checkouts include the track list but not the recordings.
        if not config.BUNDLE and not os.path.isdir(os.path.join(SRC, "files")):
            return
        try:
            with open(os.path.join(SRC, "songs.json")) as f:
                spec = json.load(f)
        except (OSError, ValueError):
            return   # (a source checkout without them: tools/make_demo.py)
        if not config.drive_ready():
            log(f"demo songs: {config.drive_label()} isn't connected; added next time")
            return
        have = {t["uuid"] for t in lib.tracks}
        new = [s for s in spec["songs"] if s["uuid"] not in have]
        if len(new) < len(spec["songs"]):   # (the Mac they came from, or a library that has them anyway)
            _save({"done": time.time(), "load": []})
            log("demo songs: already in the library; nothing added")
            return
        dest = os.path.join(config.STEMS_ROOT, "Demo songs")
        os.makedirs(dest, exist_ok=True)
        rows = []
        for s in new:
            u, files = s["uuid"], os.path.join(SRC, "files", s["uuid"])
            audio, stem = os.path.join(dest, s["name"] + ".m4a"), os.path.join(dest, s["name"] + ".stem.mp4")
            for src, out in ((s["name"] + ".m4a", audio), (s["name"] + ".stem.mp4", stem)):
                if not os.path.exists(out):
                    shutil.copyfile(os.path.join(files, src), out + ".part")
                    os.replace(out + ".part", out)
            rec = os.path.join(config.STEMS_META, u)
            config.makedirs_on_drive(rec)
            for f in ("peaks.json", "bars.npz"):
                shutil.copyfile(os.path.join(files, f), os.path.join(rec, f))
            _write_json(os.path.join(rec, "meta.json"), {**s["stemMeta"], "uuid": u, "file": stem, "source": audio,
                                                         "sourceMtime": os.path.getmtime(audio), "sourceSize": os.path.getsize(audio)})
            if not phrase_grids.load(u):
                phrase_grids.save(u, s["grid"], s["title"], s["artist"])
            if phrase_cues.get(u) is None:
                phrase_cues.set_cues(u, s["cues"], s["duration"])
            edits = os.path.join(config.EDITS_DIR, f"{u}.json")
            if not os.path.exists(edits):
                config.makedirs_on_drive(config.EDITS_DIR)
                _write_json(edits, {**s["phrasing"], "updated": time.strftime("%Y-%m-%dT%H:%M:%S")})
            rows.append({"id": u, "title": s["title"], "artist": s["artist"], "duration": s["duration"], "path": audio})
        own_songs.add(rows)
        lib.refresh()
        pl = sidebar.change(lib, {"op": "new-playlist", "name": spec["playlist"], "tracks": [r["id"] for r in rows], "index": 0}).get("id")
        _save({"done": time.time(), "load": [r["id"] for r in rows], "playlist": pl})
        log(f"demo songs: added {', '.join(r['title'] for r in rows)} (playlist {spec['playlist']!r}) in {dest}")


def load_once():
    """{load: the songs TWO DECK loads on decks 1 and 2, playlist: the one its library shows}, the first time it opens
    ({load: []} after that)."""
    with LOCK:
        s = _state()
        out = {"load": s.get("load") or [], "playlist": s.get("playlist")}
        if out["load"]:
            _save({**s, "load": [], "playlist": None})
        return out
