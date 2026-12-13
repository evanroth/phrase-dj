"""Serato DJ's library: its songs, crates, beat grids, keys and hot cues, ready to import into Phrase DJ (in the same shape
as onelibrary.read_drive, so the import is shared). Only read: nothing of Serato's, and none of the songs, is changed.

Serato keeps one _Serato_ folder per drive: ~/Music/_Serato_ for songs on the startup disk, /Volumes/<drive>/_Serato_ for
songs on that drive (their paths written from the drive's root, with no leading slash):
    database V2          every song: tagged records (4-letter tag, big-endian length; text in UTF-16BE). "otrk" a song,
                         holding "pfil" its path, "tsng" title, "tart" artist, "talb" album, "tgen" genre, "tbpm", "tkey"
    Subcrates/*.crate    a crate each, its songs in order ("otrk" → "ptrk" path); "%%" in the name: a crate in a crate
    neworder.pref        the crates' order in Serato's sidebar ("[crate]<name>" lines, UTF-16BE)
    SmartCrates/         smart crates (rules, not songs: not imported, as OneLibrary's smart playlists aren't)
Each song's beat grid, hot cues and saved loops are in the song's own tags (serato_tags.py, run in the stems Python).

Times: Serato counts a lossy file from its very start, as rekordbox does, so onelibrary.offset_s applies. Measured
2026-11-20 against djay's grids for the same 59 songs: where the two agree on the grid (spread under 15 ms),
FLAC within ±7 ms with no offset; MP3 with a Xing / Info frame 45 to 52 ms later in Serato (offset_s: 50 ms). Standard
library only."""
import json
import os
import struct
import subprocess

import config
from onelibrary import hot_cue, key_index, offset_s

HERE = os.path.dirname(os.path.abspath(__file__))
HOME_LIB = os.path.expanduser("~/Music/_Serato_")


# ---- the tagged records ----

def records(b):
    """[(tag, value bytes)] at one level."""
    out, i = [], 0
    while i + 8 <= len(b):
        tag = b[i:i + 4].decode("latin1")
        n = struct.unpack(">I", b[i + 4:i + 8])[0]
        out.append((tag, b[i + 8:i + 8 + n]))
        i += 8 + n
    return out


def _text(v):
    return v.decode("utf-16-be", "replace").rstrip("\0")


def _fields(v):
    """A song record's text fields: {"pfil": ..., "tsng": ...}."""
    return {t: _text(x) for t, x in records(v) if t[0] in "tp"}


# ---- where the libraries are ----

def _places():
    """Where a library may be: [(root (the _Serato_ folder), base (what its paths start from), name)]."""
    cands = [(HOME_LIB, "/", "This Mac")]
    try:
        vols = sorted(os.listdir("/Volumes"))
    except OSError:
        vols = []
    for n in vols:
        v = os.path.join("/Volumes", n)
        if os.path.realpath(v) != "/":   # (the startup disk's own entry: ~/Music's library covers it)
            cands.append((os.path.join(v, "_Serato_"), v, n))
    return cands


def libraries():
    """Serato libraries on this Mac and its drives: [{root (the _Serato_ folder), base (what its paths start from), name,
    songs, crates, modified}]."""
    out = []
    for root, base, name in _places():
        db = os.path.join(root, "database V2")
        if not os.path.isfile(db):
            continue
        try:
            with open(db, "rb") as f:
                n_songs = sum(1 for t, _ in records(f.read()) if t == "otrk")
            crates = [f for f in os.listdir(os.path.join(root, "Subcrates")) if f.endswith(".crate")] if os.path.isdir(os.path.join(root, "Subcrates")) else []
        except OSError:
            continue
        if n_songs or crates:
            out.append({"root": root, "base": base, "name": name, "songs": n_songs, "crates": len(crates),
                        "modified": os.path.getmtime(db)})
    return out


def _path(base, p):
    return os.path.join(base, p.lstrip("/"))


def _order(root):
    """Crate names in Serato's sidebar order (neworder.pref), or []."""
    try:
        with open(os.path.join(root, "neworder.pref"), "rb") as f:
            b = f.read()
    except OSError:
        return []
    t = b.decode("utf-16-be", "replace")
    return [ln[len("[crate]"):] for ln in t.splitlines() if ln.startswith("[crate]")]


def crates(root):
    """[(name parts, [paths as Serato writes them])], in Serato's order."""
    d = os.path.join(root, "Subcrates")
    try:
        files = [f[:-len(".crate")] for f in os.listdir(d) if f.endswith(".crate") and not f.startswith(".")]
    except OSError:
        return []
    order = {n: k for k, n in enumerate(_order(root))}
    files.sort(key=lambda n: (order.get(n, len(order)), n.lower()))
    out = []
    for n in files:
        try:
            with open(os.path.join(d, n + ".crate"), "rb") as f:
                b = f.read()
        except OSError:
            continue
        paths = [_text(x) for t, v in records(b) if t == "otrk" for tt, x in records(v) if tt == "ptrk"]
        out.append((n.split("%%"), paths))
    return out


# ---- a song's grid: Serato's markers -> Phrase DJ's beats ----

def grid(markers, duration, bpm=None, off=0.0):
    """Phrase DJ's grid from Serato's markers. Each marker is on a downbeat: [seconds, beats to the next], the last
    [seconds, bpm] from there to the end. Beats before the first marker are filled in at the first stretch's tempo."""
    if not markers or not duration:
        return None
    markers = [[t - off, n] for t, n in markers]
    beats = []
    for (t, n), (t2, _) in zip(markers, markers[1:]):
        n = int(n)
        if n <= 0 or t2 <= t:
            return None
        beats += [t + (t2 - t) * k / n for k in range(n)]
    t, tempo = markers[-1]
    if not tempo or tempo <= 0:
        return None
    step = 60.0 / tempo
    k = 0
    while t + k * step < duration:
        beats.append(t + k * step)
        k += 1
    if len(beats) < 2:
        return None
    first = beats[1] - beats[0]
    back = 0
    while beats[0] - first * (back + 1) >= 0:
        back += 1
    beats = [beats[0] - first * j for j in range(back, 0, -1)] + beats
    return {"beats": [round(b, 4) for b in beats], "firstDownBeatIndex": back % 4, "beatsPerBar": 4,
            "bpm": bpm or round(tempo, 2)}


def cues_of(t, off=0.0):
    """Phrase DJ's hot cues from Serato's: cues 1-8 on their own pads, saved loops on the pads left over."""
    out = [hot_cue(c["index"] + 1, c["ms"], None, c["name"], off) for c in t.get("cues") or [] if 0 <= c["index"] <= 7]
    free = [n for n in range(1, 9) if n not in {c["hotcue"] for c in out}]
    for lp in sorted(t.get("loops") or [], key=lambda x: x["index"]):
        if not free or lp["endMs"] <= lp["ms"]:
            continue
        out.append(hot_cue(free.pop(0), lp["ms"], lp["endMs"], lp["name"], off))
    return sorted(out, key=lambda c: c["hotcue"])


def _tags(paths, timeout=None):
    if not paths:
        return []
    pr = subprocess.run([*config.STEMS_RUN, os.path.join(HERE, "serato_tags.py")], input=json.dumps(paths),
                        capture_output=True, text=True, timeout=timeout or 60 + len(paths))
    if pr.returncode:
        raise RuntimeError(((pr.stderr or "").strip().splitlines() or ["reading the songs' tags failed"])[-1])
    return json.loads(pr.stdout)


def read_library(root):
    """What a Serato library holds, ready to import: the same shape as onelibrary.read_drive. A song's cid is its path."""
    place = next(((base, name) for r, base, name in _places() if r == root), None)
    db = os.path.join(root, "database V2")
    if not place or not os.path.isfile(db):
        raise ValueError("no Serato library there (_Serato_/database V2)")
    base, lib_name = place
    with open(db, "rb") as f:
        rows = [_fields(v) for t, v in records(f.read()) if t == "otrk"]
    rows = [r for r in rows if r.get("pfil")]
    paths = [_path(base, r["pfil"]) for r in rows]
    found = [p for p in paths if os.path.isfile(p)]
    tags = {t["path"]: t for t in _tags(found)}
    found = set(found)
    songs = []
    for r, p in zip(rows, paths):
        t = tags.get(p) or {}
        ok = p in found and not t.get("error")
        dur = t.get("duration")
        off = offset_s(p) if ok else 0.0
        try:
            bpm = float(r.get("tbpm") or 0) or None
        except ValueError:
            bpm = None
        try:
            size = os.path.getsize(p)
        except OSError:
            size = None
        songs.append({"cid": r["pfil"], "title": t.get("title") or r.get("tsng") or os.path.splitext(os.path.basename(p))[0],
                      "artist": t.get("artist") or r.get("tart") or "", "album": r.get("talb") or "", "genre": r.get("tgen") or "",
                      "duration": dur, "path": p, "fileName": os.path.basename(p), "size": size, "exists": ok,
                      "bpm": bpm, "key": key_index(r.get("tkey")), "rating": None,
                      "grid": grid(t.get("markers"), dur, bpm, off) if ok else None, "cues": cues_of(t, off) if ok else [],
                      "offset": round(off, 4), "djay": None})
    known = {s["cid"] for s in songs}
    playlists, folders = [], {}
    for parts, members in crates(root):
        parent = None
        for k in range(len(parts) - 1):   # (the crates a crate sits in: folders here, made once)
            key = tuple(parts[:k + 1])
            if key not in folders:
                folders[key] = "/".join(key) + "/"
                playlists.append({"id": folders[key], "name": parts[k], "parent": parent, "folder": True, "smart": False, "songs": []})
            parent = folders[key]
        playlists.append({"id": "%%".join(parts), "name": parts[-1], "parent": parent, "folder": False, "smart": False,
                          "songs": [m for m in members if m in known]})
    return {"root": root, "name": lib_name, "app": "Serato", "songs": songs, "playlists": playlists, "history": []}


if __name__ == "__main__":   # (a look at a library: python3 serato_lib.py [<_Serato_ folder>])
    import sys
    libs = libraries()
    print(json.dumps(libs, indent=1))
    root = sys.argv[1] if len(sys.argv) > 1 else (libs[0]["root"] if libs else None)
    if root:
        r = read_library(root)
        print(f"{len(r['songs'])} songs, {sum(1 for s in r['songs'] if s['exists'])} found, "
              f"{sum(1 for s in r['songs'] if s['grid'])} with a grid, {sum(1 for s in r['songs'] if s['cues'])} with cues, "
              f"{sum(1 for s in r['songs'] if s['key'] is not None)} with a key")
        for p in r["playlists"]:
            print(("  [folder] " if p["folder"] else "  ") + p["name"], len(p["songs"]), "parent:", p["parent"])
