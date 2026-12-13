"""OneLibrary (rekordbox's USB format, formerly Device Library Plus; djay Pro reads and writes it too): import a drive's
playlists, songs, beat grids, keys and hot cues into Phrase DJ. The drive is only read: its database through a copy
(onelib_worker.py), its analysis files directly.

A drive holds:
    PIONEER/rekordbox/exportLibrary.db   the library (SQLCipher): songs, playlists, folders, history, keys
    PIONEER/USBANLZ/Pxxx/xxxxxxxx/ANLZ0000.DAT / .EXT / .2EX
                                         per song: beat grid (PQTZ), cues (PCOB; PCO2 in .EXT, with names), waveforms
    Contents/<artist>/<album>/<file>     the songs (rekordbox and djay copy them there)

Times: rekordbox counts a lossy file from its very start; Phrase DJ's decks (AVFoundation) and djay skip what the encoder
put before the music. Measured on djay's own export (2026-11-16, 12 songs; djay converts its times on the way out), its
cues sit later than in djay's library by: FLAC 0; AAC (.m4a) 2048 samples (46.4 ms); MP3 with a Xing / Info frame 50.0
ms (three files: LAME at 44.1 kHz and ffmpeg's encoder at 48 kHz alike), without one 476 samples (10.8 ms, one file).
offset_s gives that per file; worst cue against djay's 0.6 ms. Few files: more exports would firm up the MP3 rule.

Imported songs are treated as analysed by a DJ app: their grid and key go in phrase_grids marked trusted (not an
estimate, not in Grids to check; the key syncs and matches), their hot cues in phrase_cues. A song already in the
library keeps its grid and cues: it only joins the imported playlists. Standard library only."""
from __future__ import annotations

import json
import os
import re
import shutil
import statistics
import struct
import subprocess
import threading
import time
from _thread import LockType
from typing import TypedDict

import config

HERE = os.path.dirname(os.path.abspath(__file__))
DB_REL = os.path.join("PIONEER", "rekordbox", "exportLibrary.db")
NOTES = ["C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B"]
_ALIAS = {"C#": "Db", "D#": "Eb", "Gb": "F#", "G#": "Ab", "A#": "Bb", "Cb": "B", "Fb": "E", "E#": "F", "B#": "C"}


# ---- keys: rekordbox's names ("G#m", "Db") <-> Phrase DJ's index (0-23: 2·n a major key, 2·n+1 its relative minor) ----

def key_index(name):
    """'G#m' -> 23, 'D' -> 4; also Camelot ('4A') and Open Key ('9m'). None for anything else."""
    s = (name or "").strip().replace("♯", "#").replace("♭", "b")
    m = re.fullmatch(r"(1[0-2]|[1-9])\s*([AB])", s, re.I)
    if m:   # Camelot: 8B = C major, each step a fifth
        n, minor = int(m.group(1)), m.group(2).upper() == "A"
        semis = ((n - 8) * 7) % 12
        return 2 * semis + 1 if minor else 2 * semis
    m = re.fullmatch(r"(1[0-2]|[1-9])\s*([md])", s)
    if m:   # Open Key: 1d = C major
        n, minor = int(m.group(1)), m.group(2) == "m"
        semis = ((n - 1) * 7) % 12
        return 2 * semis + 1 if minor else 2 * semis
    m = re.fullmatch(r"([A-Ga-g])([#b]?)\s*(m|min|minor|maj|major)?", s)
    if not m:
        return None
    note = m.group(1).upper() + m.group(2)
    note = _ALIAS.get(note, note)
    if note not in NOTES:
        return None
    semis = NOTES.index(note)
    if (m.group(3) or "").startswith("m") and m.group(3) not in ("maj", "major"):
        return 2 * ((semis + 3) % 12) + 1   # (a minor key sits with its relative major)
    return 2 * semis


def key_name(i):
    """Phrase DJ's index -> rekordbox's name ('G#m', 'D')."""
    if i is None:
        return None
    major = NOTES[i // 2]
    if i % 2 == 0:
        return major
    minor = NOTES[(i // 2 + 9) % 12]
    return {"Db": "C#", "Ab": "G#", "Eb": "D#", "Bb": "Bb"}.get(minor, minor) + "m"


# ---- analysis files (ANLZ): tagged sections, big-endian; layout as documented by Deep Symmetry's "rekordbox analysis
# files" notes (djl-analysis.deepsymmetry.org) and pyrekordbox ----

def anlz_tags(path):
    """[(tag, raw bytes of the section)]: [] for a missing or unreadable file."""
    try:
        with open(path, "rb") as f:
            b = f.read()
    except OSError:
        return []
    if b[:4] != b"PMAI":
        return []
    i, out = struct.unpack(">I", b[4:8])[0], []
    while i + 12 <= len(b):
        n = struct.unpack(">I", b[i + 8:i + 12])[0]
        if n < 12:
            break
        out.append((b[i:i + 4].decode("latin1"), b[i:i + n]))
        i += n
    return out


def _pqtz(raw):
    """Beat grid: [(beat in its bar 1-4, BPM × 100, time in ms)]."""
    n = struct.unpack(">I", raw[20:24])[0]
    return [struct.unpack(">HHI", raw[24 + 8 * k:32 + 8 * k]) for k in range(n)]


def _pcob(raw):
    """Cues (the .DAT's list, without names): kind 1 hot cues, 0 memory cues."""
    hl = struct.unpack(">I", raw[4:8])[0]
    kind, _, n = struct.unpack(">IHH", raw[12:20])
    out, i = [], hl
    for _ in range(n):
        e = raw[i:]
        el = struct.unpack(">I", e[8:12])[0]
        hot = struct.unpack(">I", e[12:16])[0]
        t, lt = struct.unpack(">II", e[32:40])
        out.append({"hot": hot if kind == 1 else 0, "loop": e[28] == 2, "ms": t, "endMs": lt if e[28] == 2 and lt != 0xFFFFFFFF else None, "name": ""})
        i += el
    return out


def _pco2(raw):
    """Cues with names (the .EXT's list)."""
    hl = struct.unpack(">I", raw[4:8])[0]
    kind, n = struct.unpack(">IH", raw[12:18])
    out, i = [], hl
    for _ in range(n):
        e = raw[i:]
        el = struct.unpack(">I", e[8:12])[0]
        hot = struct.unpack(">I", e[12:16])[0]
        t, lt = struct.unpack(">II", e[20:28])
        clen = struct.unpack(">I", e[40:44])[0] if el >= 44 else 0
        name = e[44:44 + clen].decode("utf-16-be", "replace").rstrip("\x00") if clen else ""
        out.append({"hot": hot if kind == 1 else 0, "loop": e[16] == 2, "ms": t, "endMs": lt if e[16] == 2 and lt != 0xFFFFFFFF else None, "name": name})
        i += el
    return out


def analysis(dat_path):
    """A song's beat grid and cues from its analysis files: {"beats": [(beat in bar, bpm×100, ms)], "cues": [...]}."""
    dat = anlz_tags(dat_path)
    ext = anlz_tags(dat_path[:-4] + ".EXT") if dat_path.upper().endswith(".DAT") else []
    try:
        beats = [b for t, raw in dat if t == "PQTZ" for b in _pqtz(raw)]
        cues = [c for t, raw in ext if t == "PCO2" for c in _pco2(raw)] or [c for t, raw in dat if t == "PCOB" for c in _pcob(raw)]
    except struct.error:   # (a damaged file, its counts past its end: no grid or cues from it, the rest of the drive still reads)
        beats, cues = [], []
    return {"beats": beats, "cues": cues}


def grid_of(anlz_beats, bpm, off):
    """Phrase DJ's grid from an analysis file's beats ([(beat in bar, bpm×100, ms)]), on Phrase DJ's timeline; None
    when there's too little of one. bpm: the app's own (else the beats')."""
    if len(anlz_beats) < 18:
        return None
    beats = [round(ms / 1000 - off, 4) for _, _, ms in anlz_beats]
    fd = next((k for k, (n, _, _) in enumerate(anlz_beats[:8]) if n == 1), 0)
    steps = [y - x for x, y in zip(beats, beats[1:])]
    return {"beats": beats, "firstDownBeatIndex": fd % 4, "beatsPerBar": 4,
            "bpm": bpm or (round(60 / statistics.median(steps), 2) if steps else None)}


# ---- times: rekordbox's timeline against Phrase DJ's (see the module notes) ----

def _mp3_info_frame(path):
    """Whether an MP3 starts with a Xing / Info frame (the header gapless players read). The ID3 tag before it (cover art:
    often over the 512 KB read) is skipped by seeking past it."""
    try:
        with open(path, "rb") as f:
            h = f.read(10)
            if h[:3] == b"ID3" and len(h) == 10:
                f.seek(10 + ((h[6] << 21) | (h[7] << 14) | (h[8] << 7) | h[9]) + (10 if h[5] & 0x10 else 0))
            else:
                f.seek(0)
            b = f.read(1 << 19)
    except OSError:
        return False
    i = 0
    while i < len(b) - 4 and not (b[i] == 0xFF and (b[i + 1] & 0xE0) == 0xE0):
        i += 1
    if i >= len(b) - 4:
        return False
    h = struct.unpack(">I", b[i:i + 4])[0]
    mpeg1, mono = ((h >> 19) & 3) == 3, ((h >> 6) & 3) == 3
    side = (17 if mono else 32) if mpeg1 else (9 if mono else 17)
    return b[i + 4 + side:i + 8 + side] in (b"Xing", b"Info")


def offset_s(path, rate=44100):
    """Seconds rekordbox's times are later than Phrase DJ's for this file."""
    ext = os.path.splitext(path)[1].lower()
    rate = rate or 44100
    if ext == ".mp3":
        return 0.050 if _mp3_info_frame(path) else 476 / 44100
    if ext in (".m4a", ".mp4", ".aac", ".alac"):
        return 2048 / rate
    return 0.0


def hot_cue(n, ms, end_ms, name, off):
    """A hot cue in Phrase DJ's shape from one on another app's timeline (ms; off: offset_s); end_ms a saved loop's end."""
    cue = {"hotcue": n, "time": round(max(0.0, ms / 1000 - off), 4)}
    if end_ms and end_ms > ms:
        cue["endTime"] = round(end_ms / 1000 - off, 4)
    if name:
        cue["name"] = name
    return cue


# ---- djay Pro's own per-song data (its djay_content table): a compact tagged encoding. Each value starts with a byte:
# low four bits the type (3 integer, 5 decimal, 7 text, 11 list, 12 map), high four bits its length (12: one length byte
# follows, 13: two, 14: four). Numbers are stored as their text ----

def djay_blob(b):
    def read(b, i):
        t = b[i]
        typ, ln = t & 0x0F, t >> 4
        i += 1
        if ln == 0xC:
            ln, i = b[i], i + 1
        elif ln == 0xD:
            ln, i = int.from_bytes(b[i:i + 2], "big"), i + 2
        elif ln == 0xE:
            ln, i = int.from_bytes(b[i:i + 4], "big"), i + 4
        body = b[i:i + ln]
        if typ == 7:
            return body.decode("utf-8", "replace"), i + ln
        if typ == 3:
            return int(body.decode()), i + ln
        if typ == 5:
            return float(body.decode()), i + ln
        if typ in (0xB, 0xC):
            out, j = [], 0
            while j < ln:
                v, j = read(body, j)
                out.append(v)
            return (dict(zip(out[::2], out[1::2])) if typ == 0xC else out), i + ln
        return None, i + ln
    try:
        return read(b, 0)[0]
    except (IndexError, ValueError):
        return None


# ---- a drive ----

def _worker(q, timeout=120):
    py = os.environ.get("PHRASEDJ_ONELIB_PY")   # (testing: a Python with sqlcipher3 other than the stems one)
    run = ["arch", "-arm64", py] if py else list(config.STEMS_RUN)
    r = subprocess.run([*run, os.path.join(HERE, "onelib_worker.py")], input=json.dumps(q), capture_output=True, text=True, timeout=timeout)
    if r.returncode or not r.stdout.strip():
        raise ValueError((r.stderr.strip().splitlines() or ["the OneLibrary reader didn't answer"])[-1][:300])
    out = json.loads(r.stdout)
    if out.get("error"):
        raise ValueError("couldn't read the drive's library: " + ("the SQLCipher library is missing" if "sqlcipher3" in out["error"] else out["error"]))
    return out


def drives():
    """Mounted volumes with a OneLibrary: [{root, name, app}]."""
    out = []
    try:
        names = sorted(os.listdir("/Volumes"))
    except OSError:
        names = []
    for n in names:
        root = os.path.join("/Volumes", n)
        if os.path.isfile(os.path.join(root, DB_REL)):
            out.append({"root": root, "name": n, "modified": os.path.getmtime(os.path.join(root, DB_REL))})
    return out


def read_drive(root):
    """What a drive holds, ready to import: {name, app, songs: [...], playlists: [...], history: [...]}. A song: {cid,
    title, artist, album, duration, path (on the drive), size, bpm, key, rating, grid (Phrase DJ's shape, on its
    timeline), cues ([{hotcue, time, endTime?, name?}]), djay (djay Pro's own data, when it wrote the drive)}."""
    db = os.path.join(root, DB_REL)
    if not os.path.isfile(db):
        raise ValueError("no OneLibrary on that drive (PIONEER/rekordbox/exportLibrary.db)")
    t = _worker({"cmd": "read", "db": db})["tables"]
    names = lambda tab, col: {r[f"{tab}_id"]: r.get(col) for r in t.get(tab) or []}
    artist, album, genre, keyn = names("artist", "name"), names("album", "name"), names("genre", "name"), names("key", "name")
    blobs = {}
    for r in t.get("djay_content") or []:
        d = r.get("data")
        b = bytes.fromhex(d["hex"]) if isinstance(d, dict) else d.encode("latin1") if isinstance(d, str) else None
        blobs[r["content_id"]] = djay_blob(b) if b else None
    prop = (t.get("property") or [{}])[0]
    songs = []
    for c in t.get("content") or []:
        path = os.path.join(root, (c.get("path") or "").lstrip("/"))
        dj = blobs.get(c["content_id"]) or {}
        duration = ((dj.get("metadata") or {}).get("duration")) or c.get("length")
        a = analysis(os.path.join(root, (c.get("analysisDataFilePath") or "").lstrip("/"))) if c.get("analysisDataFilePath") else {"beats": [], "cues": []}
        off = offset_s(path, c.get("samplingRate"))
        grid = grid_of(a["beats"], (c.get("bpmx100") or 0) / 100, off)
        cues = [hot_cue(q["hot"], q["ms"], q["endMs"] if q["loop"] else None, q["name"], off)
                for q in a["cues"] if 1 <= q["hot"] <= 8]   # (memory cues: Phrase DJ has none)
        songs.append({"cid": c["content_id"], "title": c.get("title") or os.path.splitext(c.get("fileName") or "")[0],
                      "artist": artist.get(c.get("artist_id_artist")) or "", "album": album.get(c.get("album_id")) or "",
                      "genre": genre.get(c.get("genre_id")) or "", "duration": duration, "path": path,
                      "fileName": c.get("fileName") or os.path.basename(path), "size": c.get("fileSize"),
                      "exists": os.path.isfile(path), "bpm": (c.get("bpmx100") or 0) / 100 or None,
                      "key": key_index(keyn.get(c.get("key_id"))), "rating": c.get("rating"), "grid": grid, "cues": cues,
                      "offset": round(off, 4), "djay": dj or None})
    pls = sorted(t.get("playlist") or [], key=lambda p: (p.get("playlist_id_parent") or 0, p.get("sequenceNo") or 0))
    members = {}
    for r in sorted(t.get("playlist_content") or [], key=lambda r: r.get("sequenceNo") or 0):
        members.setdefault(r["playlist_id"], []).append(r["content_id"])
    playlists = [{"id": p["playlist_id"], "name": p.get("name") or "Playlist", "parent": p.get("playlist_id_parent") or None,
                  "folder": p.get("attribute") == 1, "smart": p.get("attribute") == 4, "songs": members.get(p["playlist_id"], [])}
                 for p in pls]
    hmem = {}
    for r in sorted(t.get("history_content") or [], key=lambda r: r.get("sequenceNo") or 0):
        hmem.setdefault(r["history_id"], []).append(r["content_id"])
    history = [{"id": h["history_id"], "name": h.get("name") or "History", "songs": hmem.get(h["history_id"], [])}
               for h in sorted(t.get("history") or [], key=lambda h: h.get("sequenceNo") or 0) if hmem.get(h["history_id"])]
    return {"root": root, "name": prop.get("deviceName") or os.path.basename(root), "app": "djay Pro" if "djay_content" in t else "rekordbox",
            "songs": songs, "playlists": playlists, "history": history}


# ---- an import, in the background (the songs are copied: a drive is unplugged sooner or later) ----

class _ExportJob(TypedDict):
    lock: LockType
    state: dict | None


JOB: _ExportJob = {"lock": threading.Lock(), "state": None}


def status():
    with JOB["lock"]:
        return dict(JOB["state"] or {"running": False})


def _set(**kw):
    with JOB["lock"]:
        JOB["state"] = {**(JOB["state"] or {}), **kw}


# ---- export: a drive rekordbox, the players and djay Pro read. Songs are copied to Contents/, each with analysis files
# (grid, hot cues with names, waveforms from the audio: onelib_wave.py) and rows in the library. A library already on the
# drive is kept: its songs, playlists and history stay, a song already there (same file) isn't copied again but gets
# Phrase DJ's grid, cues and details, and a playlist of the same name in the same place is filled again. Section layouts as djay Pro 5 writes them (2026-11-16)
# where the documentation (pyrekordbox, Deep Symmetry) leaves a value open ----

TEMPLATE = os.path.join(HERE, "onelib_template.json")
FILE_TYPES = {".mp3": 1, ".m4a": 4, ".mp4": 4, ".aac": 4, ".flac": 5, ".wav": 11, ".aif": 12, ".aiff": 12}
WAVE_RATE = 150


def _sect(tag, extra, body=b""):
    hl = 12 + len(extra)
    return tag.encode() + struct.pack(">II", hl, hl + len(body)) + extra + body


def _anlz(sections):
    body = b"".join(sections)
    return b"PMAI" + struct.pack(">II", 28, 28 + len(body)) + bytes(16) + body


def _ppth(path):
    p = path.encode("utf-16-be") + b"\0\0"
    return _sect("PPTH", struct.pack(">I", len(p)), p)


def _pool(a, n):
    """a (bytes, one per column) reduced to n columns, each the most of its stretch."""
    if not a:
        return bytes(n)
    return bytes(max(a[int(k * len(a) / n):max(int(k * len(a) / n) + 1, int((k + 1) * len(a) / n))]) for k in range(n))


def _cue_sections(cues):
    """PCOB (hot cues, then an empty memory-cue list) and PCO2 (with names), times in rekordbox's ms."""
    pcpt = b""
    for c in cues:
        pcpt += b"PCPT" + struct.pack(">IIIIIHHBBHII", 0x1C, 0x38, c["hot"], 0, 0, 0, 0, 2 if c["endMs"] is not None else 1, 0,
                                      1000, c["ms"], 0xFFFFFFFF if c["endMs"] is None else c["endMs"]) + b"\xff" * 16
    pcob = _sect("PCOB", struct.pack(">IHHi", 1, 0, len(cues), 0), pcpt) + _sect("PCOB", struct.pack(">IHHi", 0, 0, 0, 0))
    pcp2 = b""
    for c in cues:
        name = (c["name"].encode("utf-16-be") + b"\0\0") if c["name"] else b""
        ln = max(96, (48 + len(name) + 3) // 4 * 4)
        e = b"PCP2" + struct.pack(">IIIB", 0x10, ln, c["hot"], 2 if c["endMs"] is not None else 1) + b"\x00\x03\xe8" \
            + struct.pack(">II", c["ms"], 0xFFFFFFFF if c["endMs"] is None else c["endMs"]) + bytes(8) + struct.pack(">HHI", 0, 0, len(name)) + name
        pcp2 += e + bytes(ln - len(e))
    return pcob, _sect("PCO2", struct.pack(">IHH", 1, len(cues), 0), pcp2)


def anlz_files(drive_path, beats, cues, wave):
    """A song's three analysis files (.DAT, .EXT, .2EX) as bytes. beats: [(beat in bar 1-4, bpm × 100, ms)], cues:
    [{hot, ms, endMs, name}], wave: onelib_wave.py's columns (decoded to bytes) or None."""
    import base64
    w = {k: base64.b64decode(wave[k]) for k in ("amp", "low", "mid", "high")} if wave else {k: b"" for k in ("amp", "low", "mid", "high")}
    n = len(w["amp"])
    amp, low, mid, high = w["amp"], w["low"], w["mid"], w["high"]
    def colour(k):   # (0-7 each: low red, mid green, high blue, as rekordbox colours them)
        m = max(low[k], mid[k], high[k]) or 1
        return round(7 * low[k] / m), round(7 * mid[k] / m), round(7 * high[k] / m)
    def white(k):
        m = max(low[k], mid[k], high[k]) or 1
        return min(7, round(1 + 6 * high[k] / m))
    detail = bytes((white(k) << 5) | round(amp[k] * 31 / 255) for k in range(n))
    pv = lambda a, m: [round(v * m / 255) for v in _pool(a, 400)]
    h400, w400 = pv(amp, 31), [min(7, round(1 + 6 * x / max(1, y))) for x, y in zip(_pool(high, 400), _pool(bytes(max(t) for t in zip(low, mid, high)) if n else b"", 400))]
    pwav = bytes((wh << 5) | h for wh, h in zip(w400, h400))
    pwv2 = bytes(round(v * 15 / 255) for v in _pool(amp, 100))
    pwv5 = b"".join(struct.pack(">H", (r << 13) | (g << 10) | (b << 7) | (round(amp[k] * 31 / 255) << 2)) for k in range(n) for r, g, b in [colour(k)])
    a12, l12, m12, h12 = _pool(amp, 1200), _pool(low, 1200), _pool(mid, 1200), _pool(high, 1200)
    pwv4 = b"".join(bytes((round(a12[k] * 107 / 255), 255, 127, round(l12[k] * 60 / 255), round(m12[k] * 60 / 255), round(h12[k] * 60 / 255))) for k in range(1200))
    pwv6 = b"".join(bytes((round(m12[k] * 53 / 255), round(h12[k] * 53 / 255), round(l12[k] * 53 / 255))) for k in range(1200))
    pwv7 = b"".join(bytes((round(mid[k] * 124 / 255), round(high[k] * 124 / 255), round(low[k] * 124 / 255))) for k in range(n))
    pqtz = _sect("PQTZ", struct.pack(">III", 0, 0x80000, len(beats)), b"".join(struct.pack(">HHI", *b) for b in beats))
    ends = (beats[0], beats[-1]) if beats else ((1, 0, 0), (1, 0, 0))
    pqt2 = _sect("PQT2", struct.pack(">IIIHHIHHIIIII", 0, 0x01010002, 0, *ends[0], *ends[1], 0, 0, 0, 0))
    pcob, pco2 = _cue_sections(cues)
    pp = _ppth(drive_path)
    dat = _anlz([pp, _sect("PVBR", bytes(4), bytes(1604)), pqtz, _sect("PWAV", struct.pack(">II", 400, 0x10000), pwav),
                 _sect("PWV2", struct.pack(">II", 100, 0x10000), pwv2), pcob])
    ext = _anlz([pp, _sect("PWV3", struct.pack(">III", 1, n, 0x00960000), detail), _sect("PWV4", struct.pack(">III", 6, 1200, 0), pwv4),
                 _sect("PWV5", struct.pack(">III", 2, n, 0x00960305), pwv5), pcob, pco2, pqt2])
    ex2 = _anlz([pp, _sect("PWV6", struct.pack(">II", 3, 1200), pwv6), _sect("PWV7", struct.pack(">III", 3, n, 0x00960000), pwv7)])
    return dat, ext, ex2


def _safe(s, fallback):
    s = re.sub(r'[/:\\\x00-\x1f]', "_", str(s or "")).strip().strip(".") or fallback   # (as djay names them)
    return s[:80]


def _anlz_dir(drive_path):
    import hashlib
    h = hashlib.md5(drive_path.encode("utf-8")).hexdigest()
    return f"/PIONEER/USBANLZ/P{int(h[:3], 16) % 0x400:03X}/{h[3:11].upper()}/ANLZ0000.DAT"


def beats_of(grid, offset):
    """Phrase DJ's grid -> PQTZ entries on rekordbox's timeline."""
    bt = [b for b in (grid or {}).get("beats") or [] if isinstance(b, (int, float))]
    fd, bpb = (grid or {}).get("firstDownBeatIndex") or 0, (grid or {}).get("beatsPerBar") or 4
    out = []
    for k, t in enumerate(bt):
        step = (bt[k + 1] - t) if k + 1 < len(bt) else (t - bt[k - 1]) if k else 0.5
        out.append(((k - fd) % bpb % 4 + 1, max(1, min(65535, round(6000 / step))) if step > 0 else 12000, max(0, round((t + offset) * 1000))))
    return out


def export_drive(root, songs, playlists, progress=lambda done, total, phase: None):
    """Write songs and playlists to a drive's OneLibrary (made if there's none). songs: [{uuid, title, artist, album?,
    genre?, path (the file), duration, bpm, keyIndex, rating, grid, cues ([{hotcue, time, endTime?, name?}]), added}],
    playlists: [{id, name, parent (an id or None), folder, songs: [keys]}] in order, parents first. Returns counts."""
    db = os.path.join(root, DB_REL)
    have = os.path.isfile(db)
    if have:
        cur = _worker({"cmd": "read", "db": db}, timeout=300)
        schema, tables = cur["schema"], cur["tables"]
    else:
        with open(TEMPLATE) as f:
            tpl = json.load(f)
        schema, tables = tpl["schema"], {t: [] for t in tpl["schema"]}
        tables.update({t: [dict(r) for r in rows] for t, rows in tpl["rows"].items()})
    T = lambda name: tables.setdefault(name, [])
    def ids(name, col="name"):
        return {r.get(col): r[f"{name}_id"] for r in T(name)}
    def get_id(name, value, extra=None):
        if value in (None, ""):
            return None
        m = ids(name)
        if value not in m:
            nid = max([r[f"{name}_id"] for r in T(name)] or [0]) + 1
            T(name).append({f"{name}_id": nid, "name": value, **(extra or {})})
            m[value] = nid
        return m[value]
    by_path = {r.get("path"): r for r in T("content")}
    by_file = {}   # (a song already there under another path, as djay or rekordbox named it: same size, and name or title)
    for r in T("content"):
        by_file[(r.get("fileSize"), (r.get("fileName") or "").lower())] = r
        by_file.setdefault((r.get("fileSize"), "title:" + (r.get("title") or "").lower()), r)
    next_cid = max([r["content_id"] for r in T("content")] or [0]) + 1
    cid_of, copied, kept = {}, 0, 0
    today = time.strftime("%Y-%m-%d")
    for k, s in enumerate(songs):
        progress(k, len(songs), "Copying songs")
        path = s["path"]
        ext = os.path.splitext(path)[1].lower()
        wave = None   # (waveforms, sample rate and the file's album and genre: read from the file here, not the copy)
        try:
            r = subprocess.run([*config.HELPER_RUN, os.path.join(HERE, "onelib_wave.py"), path, str(offset_s(path, 44100))],
                               capture_output=True, text=True, timeout=300)
            wave = json.loads(r.stdout) if not r.returncode else None
        except (subprocess.TimeoutExpired, ValueError):
            pass
        s = {**s, "album": s.get("album") or (wave or {}).get("album"), "genre": s.get("genre") or (wave or {}).get("genre"),
             "year": s.get("year") or (wave or {}).get("year")}
        filename = os.path.basename(path)
        rel = "/Contents/" + "/".join((_safe(s.get("artist"), "Unknown Artist"), _safe(s.get("album"), "Unknown Album"), _safe(filename, "song" + ext)))
        size = os.path.getsize(path)
        row = by_path.get(rel) or by_file.get((size, filename.lower())) or by_file.get((size, "title:" + (s.get("title") or "").lower()))
        if row and os.path.isfile(os.path.join(root, (row.get("path") or "").lstrip("/"))):
            rel = row["path"]
        dest = os.path.join(root, rel.lstrip("/"))   # (on the drive already: the file stays, its grid, cues and details are written again)
        if os.path.exists(dest) and os.path.getsize(dest) == size:
            kept += 1
        else:
            os.makedirs(os.path.dirname(dest), exist_ok=True)
            shutil.copyfile(path, dest + ".part")
            os.replace(dest + ".part", dest)
            copied += 1
        rate = (wave or {}).get("rate") or 44100
        off = offset_s(dest, rate)
        cues = []
        for c in s.get("cues") or []:
            cues.append({"hot": c["hotcue"], "ms": max(0, round((c["time"] + off) * 1000)),
                         "endMs": round((c["endTime"] + off) * 1000) if c.get("endTime") is not None else None, "name": c.get("name") or ""})
        anlz = (row or {}).get("analysisDataFilePath") or _anlz_dir(rel)
        files = anlz_files(rel, beats_of(s.get("grid"), off), cues, wave)
        base = os.path.join(root, anlz.lstrip("/"))[:-4]
        os.makedirs(os.path.dirname(base), exist_ok=True)
        for suffix, data in zip((".DAT", ".EXT", ".2EX"), files):
            with open(base + suffix + ".part", "wb") as f:
                f.write(data)
            os.replace(base + suffix + ".part", base + suffix)
        cid = (row or {}).get("content_id") or next_cid
        next_cid = max(next_cid, cid + 1)
        artist = get_id("artist", s.get("artist") or "", {"nameForSearch": s.get("artist") or ""}) if s.get("artist") else None
        new = {"content_id": cid, "title": s.get("title") or os.path.splitext(filename)[0],
               "bpmx100": round((s.get("bpm") or 0) * 100), "length": round(s.get("duration") or 0),
               "artist_id_artist": artist, "album_id": get_id("album", s.get("album"), {"artist_id": artist, "image_id": None, "isComplation": 0, "nameForSearch": None}),
               "genre_id": get_id("genre", s.get("genre")), "key_id": get_id("key", key_name(s.get("keyIndex"))),
               "rating": max(0, min(5, int(s.get("rating") or 0))), "djComment": "", "releaseYear": s.get("year"), "dateAdded": s.get("added") or today,
               "path": rel, "fileName": os.path.basename(rel), "fileSize": size, "fileType": FILE_TYPES.get(ext, 0),
               "bitrate": (wave or {}).get("bitrate") or 0, "bitDepth": (wave or {}).get("bits") or 16, "samplingRate": rate,
               "djPlayCount": 0, "isHotCueAutoLoadOn": 0, "masterDbId": 0, "masterContentId": 0, "analysisDataFilePath": anlz,
               "analysedBits": 41 if wave else 1, "contentLink": 788224, "hasModified": 0}
        if row:
            row.update(new)   # (what we don't set, as its artwork, stays)
        else:
            T("content").append(new)
            by_path[rel] = new
        cid_of[s["uuid"]] = cid
    if "djay_content" in tables:   # (djay Pro's own data for the songs written: out of date now)
        written = set(cid_of.values())
        tables["djay_content"][:] = [r for r in tables["djay_content"] if r.get("content_id") not in written]
    progress(len(songs), len(songs), "Writing the library")
    # playlists: one of the same name under the same parent is filled again, others are added
    pl_of, made = {}, 0
    for p in playlists:
        parent = pl_of.get(p["parent"], 0)
        row = next((r for r in T("playlist") if r.get("name") == p["name"] and (r.get("playlist_id_parent") or 0) == parent
                    and (r.get("attribute") == 1) == bool(p.get("folder"))), None)
        if not row:
            row = {"playlist_id": max([r["playlist_id"] for r in T("playlist")] or [0]) + 1,
                   "sequenceNo": 1 + max([r.get("sequenceNo") or 0 for r in T("playlist") if (r.get("playlist_id_parent") or 0) == parent] or [0]),
                   "name": p["name"], "image_id": None, "attribute": 1 if p.get("folder") else 0, "playlist_id_parent": parent}
            T("playlist").append(row)
        pl_of[p["id"]] = row["playlist_id"]
        if not p.get("folder"):
            T("playlist_content")[:] = [r for r in T("playlist_content") if r["playlist_id"] != row["playlist_id"]]
            cids = [cid_of[k] for k in p["songs"] if k in cid_of]
            T("playlist_content").extend({"playlist_id": row["playlist_id"], "content_id": c, "sequenceNo": i + 1} for i, c in enumerate(cids))
            made += 1
    prop = T("property")
    if not prop:
        prop.append({"deviceName": os.path.basename(root), "dbVersion": "1000", "numberOfContents": 0,
                     "createdDate": time.strftime("%Y-%m-%d %H:%M:%S"), "backGroundColorType": 0, "myTagMasterDBID": 0})
    prop[0]["numberOfContents"] = len(T("content"))
    _worker({"cmd": "write", "db": db, "schema": schema, "tables": tables, "replace": have}, timeout=300)
    return {"copied": copied, "already": kept, "playlists": made, "songs": len(songs)}
