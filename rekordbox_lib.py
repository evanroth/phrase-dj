"""rekordbox's own library (rekordbox 6 and 7 on this Mac): its songs, playlists, history, beat grids, keys and hot cues,
ready to import into Phrase DJ (in the same shape as onelibrary.read_drive, so the import is shared). Only read: the
database is read from a copy (onelib_worker.py), its analysis files directly; nothing of rekordbox's is changed.

Where it is (rekordboxAgent's options.json says, else the defaults):
    ~/Library/Pioneer/rekordbox/master.db      the library (SQLCipher, rekordbox's own fixed key): djmdContent (songs:
                                               FolderPath the file, BPM ×100, KeyID, Length in seconds, AnalysisDataPath),
                                               djmdPlaylist (Attribute 0 a playlist, 1 a folder, 4 smart; ParentID
                                               "root" at the top), djmdSongPlaylist, djmdCue, djmdHistory, djmdSongHistory
    ~/Library/Pioneer/rekordbox/share/PIONEER/USBANLZ/...
                                               each song's analysis files: beat grid as on a USB drive (onelibrary.analysis)
Deleted rows stay in the tables (rb_local_deleted 1): left out. So are rekordbox's own sounds (its sampler's one-shots
and the demo tracks it installs) and its "CUE Analysis Playlist".

Hot cues are djmdCue rows: Kind 1, 2, 3 are A, B, C, then 5-9 are D-H (4 isn't used); 0 a memory cue (Phrase DJ has
none). OutMsec is a saved loop's end (-1: none).

Times are on rekordbox's timeline: onelibrary.offset_s, except an MP3 with a Xing / Info frame, which desktop rekordbox
puts one MP3 frame (1152 samples, 26.1 ms at 44.1 kHz) later than djay, not the 50 ms of a drive. Measured 2026-11-20
against djay's grids (rekordbox 7.2.20): FLAC within about ±5 ms of djay with no offset (20 songs whose grids agree);
MP3 27.2 ms (Toe Touch, LAME 320k) and 34.1 ms (Ouda, ffmpeg 320k). Only two MP3s: to check with more.
Standard library only."""
import json
import os

from onelibrary import _mp3_info_frame, _worker, analysis, grid_of, key_index, offset_s

OPTIONS = os.path.expanduser("~/Library/Application Support/Pioneer/rekordboxAgent/storage/options.json")
DEFAULT_DB = os.path.expanduser("~/Library/Pioneer/rekordbox/master.db")
DEFAULT_SHARE = os.path.expanduser("~/Library/Pioneer/rekordbox/share")
OWN_SOUNDS = (os.path.expanduser("~/Music/rekordbox/Sampler/"), os.path.expanduser("~/Music/PioneerDJ/Demo Tracks/"))
CUE_ANALYSIS = "CUE Analysis Playlist"
HOT = {1: 1, 2: 2, 3: 3, 5: 4, 6: 5, 7: 6, 8: 7, 9: 8}   # (djmdCue Kind -> hot cue A-H as 1-8)
TABLES = ("djmdContent", "djmdArtist", "djmdAlbum", "djmdGenre", "djmdKey", "djmdPlaylist", "djmdSongPlaylist",
          "djmdCue", "djmdHistory", "djmdSongHistory")


def where():
    """(master.db, the analysis files' root), from rekordbox's options when it says."""
    db, share = DEFAULT_DB, DEFAULT_SHARE
    try:
        opts = dict(json.load(open(OPTIONS)).get("options") or [])
        db = opts.get("db-path") or db
        share = opts.get("analysis-data-root-path") or share
    except (OSError, ValueError, TypeError):
        pass
    return db, share


def libraries():
    """rekordbox's library on this Mac, if there is one: [{root (master.db), name, modified, version}]."""
    db, _ = where()
    if not os.path.isfile(db):
        return []
    version = None
    try:
        version = dict(json.load(open(OPTIONS)).get("options") or []).get("app_ver")
    except (OSError, ValueError, TypeError):
        pass
    return [{"root": db, "name": "rekordbox", "version": version, "modified": max(os.path.getmtime(p) for p in (db, db + "-wal") if os.path.exists(p))}]


def desktop_offset(path, rate=None):
    """Seconds desktop rekordbox's times are later than Phrase DJ's for this file (see above)."""
    if path.lower().endswith(".mp3") and _mp3_info_frame(path):
        return 1152 / (rate or 44100)
    return offset_s(path, rate)


def _live(rows):
    return [r for r in rows or [] if not r.get("rb_local_deleted")]


def _own_sound(path):
    return any(path.startswith(d) for d in OWN_SOUNDS)


def read_library(root=None):
    """What rekordbox's library holds, ready to import: the same shape as onelibrary.read_drive. cid: its content id."""
    db, share = where()
    root = root or db
    if root != db or not os.path.isfile(db):
        raise ValueError("no rekordbox library there (master.db)")
    t = {k: _live(v) for k, v in _worker({"cmd": "read-master", "db": db, "tables": list(TABLES)})["tables"].items()}
    names = lambda tab, col: {r["ID"]: r.get(col) for r in t.get(tab) or []}
    artist, album, genre, keyn = names("djmdArtist", "Name"), names("djmdAlbum", "Name"), names("djmdGenre", "Name"), names("djmdKey", "ScaleName")
    cues_of = {}
    for q in sorted(t.get("djmdCue") or [], key=lambda q: q.get("InMsec") or 0):
        n = HOT.get(q.get("Kind"))
        if not n:
            continue
        cue = {"hotcue": n, "ms": q.get("InMsec") or 0, "endMs": q.get("OutMsec") if (q.get("OutMsec") or -1) > (q.get("InMsec") or 0) else None,
               "name": q.get("Comment") or ""}
        cues_of.setdefault(q["ContentID"], {})[n] = cue   # (one per pad)
    songs = []
    for c in t.get("djmdContent") or []:
        path = c.get("FolderPath") or ""
        if not path or _own_sound(path):
            continue
        exists = os.path.isfile(path)
        off = desktop_offset(path, c.get("SampleRate")) if exists else 0.0
        ap = c.get("AnalysisDataPath")
        a = analysis(os.path.join(share, ap.lstrip("/"))) if ap and os.path.isfile(os.path.join(share, ap.lstrip("/"))) else {"beats": []}
        bpm = (c.get("BPM") or 0) / 100 or None
        cues = []
        for q in sorted((cues_of.get(c["ID"]) or {}).values(), key=lambda q: q["hotcue"]):
            cue = {"hotcue": q["hotcue"], "time": round(max(0.0, q["ms"] / 1000 - off), 4)}
            if q["endMs"]:
                cue["endTime"] = round(q["endMs"] / 1000 - off, 4)
            if q["name"]:
                cue["name"] = q["name"]
            cues.append(cue)
        try:
            size = os.path.getsize(path) if exists else c.get("FileSize")
        except OSError:
            size = None
        songs.append({"cid": c["ID"], "title": c.get("Title") or os.path.splitext(os.path.basename(path))[0],
                      "artist": artist.get(c.get("ArtistID")) or "", "album": album.get(c.get("AlbumID")) or "",
                      "genre": genre.get(c.get("GenreID")) or "", "duration": c.get("Length"), "path": path,
                      "fileName": os.path.basename(path), "size": size, "exists": exists, "bpm": bpm,
                      "key": key_index(keyn.get(c.get("KeyID"))), "rating": c.get("Rating"),
                      "grid": grid_of(a["beats"], bpm, off) if exists else None, "cues": cues if exists else [],
                      "offset": round(off, 4), "djay": None})
    known = {s["cid"] for s in songs}
    members = {}
    for r in sorted(t.get("djmdSongPlaylist") or [], key=lambda r: r.get("TrackNo") or 0):
        if r.get("ContentID") in known:
            members.setdefault(r["PlaylistID"], []).append(r["ContentID"])
    pls = [p for p in t.get("djmdPlaylist") or [] if p.get("Name") != CUE_ANALYSIS]
    by_parent = {}
    for p in pls:
        by_parent.setdefault(p.get("ParentID") or "root", []).append(p)
    playlists = []
    def walk(parent):   # (parents first, each level in rekordbox's order)
        for p in sorted(by_parent.get(parent, []), key=lambda p: p.get("Seq") or 0):
            playlists.append({"id": p["ID"], "name": p.get("Name") or "Playlist", "parent": None if parent == "root" else parent,
                              "folder": p.get("Attribute") == 1, "smart": p.get("Attribute") == 4, "songs": members.get(p["ID"], [])})
            if p.get("Attribute") == 1:
                walk(p["ID"])
    walk("root")
    hmem = {}
    for r in sorted(t.get("djmdSongHistory") or [], key=lambda r: r.get("TrackNo") or 0):
        if r.get("ContentID") in known:
            hmem.setdefault(r["HistoryID"], []).append(r["ContentID"])
    history = [{"id": h["ID"], "name": h.get("Name") or "History", "songs": hmem[h["ID"]]}
               for h in sorted(t.get("djmdHistory") or [], key=lambda h: (h.get("DateCreated") or "", h.get("Seq") or 0)) if hmem.get(h["ID"])]
    return {"root": db, "name": "rekordbox", "app": "rekordbox", "songs": songs, "playlists": playlists, "history": history}


if __name__ == "__main__":   # (a look at the library: python3 rekordbox_lib.py)
    print(json.dumps(libraries(), indent=1))
    if libraries():
        r = read_library()
        print(f"{len(r['songs'])} songs, {sum(1 for s in r['songs'] if s['exists'])} found, "
              f"{sum(1 for s in r['songs'] if s['grid'])} with a grid, {sum(1 for s in r['songs'] if s['cues'])} with cues, "
              f"{sum(1 for s in r['songs'] if s['key'] is not None)} with a key; {len(r['history'])} history sessions")
        for p in r["playlists"]:
            print(("  [folder] " if p["folder"] else "  [smart] " if p["smart"] else "  ") + p["name"], len(p["songs"]), "parent:", p["parent"])
