#!/usr/bin/env python3
"""Export everything djay Pro knows about a track to JSON.

Usage:  python3 djay_export.py "Watermelon Man" [-o out.json] [--full]

Reads (never writes) two sources:
  1. ~/Music/djay/djay Media Library.djayMediaLibrary/MediaLibrary.db
     (copied to a temp dir first, so djay can stay open)
  2. ~/Library/Group Containers/VJXTL73S8G.com.algoriddim.userdata/
       Library/Application Support/Algoriddim/Metadata/<xx>/<uuid>.djayMetadata
     (per-track analysis: beat grid, song structure, waveform, key, gain)

--full also includes the large arrays (transient activation curve, color waveform).
"""
import argparse
import datetime as dt
import glob
import json
import os
import plistlib
import shutil
import sqlite3
import struct
import sys
import tempfile
import zlib

from tsaf import decode
import djay_grid
import own_songs
import phrase_cues

import config  # noqa: E402  (where djay's library is: Phrase DJ's settings, else djay's own default places)

LIB = config.SETTINGS["djay"].get("library") or config.DJAY_LIBRARY
META = config.SETTINGS["djay"].get("metadata") or config.DJAY_METADATA
ENABLED = config.SETTINGS["djay"].get("enabled", True)   # (off in Settings: no library at all, as if djay weren't there)


def available():
    """djay's library is in use: turned on, and its database is there."""
    return ENABLED and os.path.isfile(os.path.join(LIB, "MediaLibrary.db"))
APPLE_EPOCH = 978307200  # NSDate reference date, 2001-01-01


def nsdate(t):
    return dt.datetime.fromtimestamp(t + APPLE_EPOCH).isoformat(timespec="seconds") if t else None


def open_db():
    tmp = tempfile.mkdtemp(prefix="djay-")
    if not available():   # (no djay library, or turned off: an empty one, so every reader just finds no songs)
        db = sqlite3.connect(os.path.join(tmp, "MediaLibrary.db"), check_same_thread=False)
        db.execute('create table database2 (rowid integer primary key, collection char not null, key char not null, data blob, metadata blob)')
        return db, tmp
    for f in glob.glob(os.path.join(LIB, "MediaLibrary.db*")):
        shutil.copy2(f, tmp)
    return sqlite3.connect(os.path.join(tmp, "MediaLibrary.db"), check_same_thread=False), tmp


def get(db, collection, key, mine=True):
    """A record of djay's library. mine: as Phrase DJ uses it (your hot cues over djay's, phrase_cues; a song dropped
    into Phrase DJ answers in djay's shape); False: djay's alone."""
    row = db.execute("select data from database2 where collection=? and key=?",
                     (collection, key)).fetchone()
    if not mine:
        return decode(row[0]) if row else None
    rec = decode(row[0]) if row else own_songs.record(collection, key)   # (a song dropped into Phrase DJ, not in djay)
    return phrase_cues.overlay(key, rec) if collection == "mediaItemUserData" else rec


def _with_edits(a, edits):
    """The analysis with djay's own grid edits applied to its beat grid (djay_grid)."""
    if a and a.get("beatGrid"):
        a["beatGrid"] = djay_grid.effective_grid(a["beatGrid"], edits)
    return a


def effective_beat_grid(db, uuid, full=False):
    """djay's beat grid for a track as djay uses it: the analysis grid plus your edits in djay ({} if none)."""
    a = analysis(uuid, full) or {}
    if not a.get("beatGrid"):
        return {}
    return djay_grid.effective_grid(a["beatGrid"], (get(db, "mediaItemUserData", uuid) or {}).get("beatGridEdits"))


def find_tracks(db, query):
    q = query.lower()
    out = []
    for key, data in db.execute("select key, data from database2 where collection='mediaItems'"):
        item = decode(data)
        hay = f"{item.get('title', '')} {item['titleID'].get('artist', '')}".lower()
        if q in hay:
            out.append((key, item))
    return out


def be_floats(blob):
    if not blob:
        return []
    try:
        raw = zlib.decompress(blob)
    except zlib.error:  # a few analysis files hold truncated arrays
        return []
    return list(struct.unpack(f">{len(raw) // 4}f", raw))


def clean_cue(c):
    if not c or c.get("time", -1) < 0:
        return None
    cue = {"hotcue": c.get("number"), "time": round(c["time"], 4)}
    if c.get("endTime", -1) >= 0:
        cue["endTime"] = round(c["endTime"], 4)  # set => saved loop
    if c.get("comment"):
        cue["name"] = c["comment"]
    return cue


# djay's analysis files are in its Group Container, another app's data: macOS asks the user before each read it hasn't
# been told to remember ("would like to access data from other apps"). PHRASE EDITOR reads a song's again after every
# edit (phrasing/analyze.py, a new process each time), so a copy is kept in Phrase DJ's own cache and djay's file is
# looked at again only when the copy was last checked over TRUST_S ago (then its date first; read again if it changed),
# or after Resync with djay Pro (forget_checks). A song with no file is remembered as such for TRUST_S too.
TRUST_S = 300
ACACHE = os.path.join(config.FEATURE_CACHE, "djay-analysis")


def _put(path, data, mode="w"):
    try:
        os.makedirs(ACACHE, exist_ok=True)
        tmp = f"{path}.{os.getpid()}"
        with open(tmp, mode) as f:
            f.write(data)
        os.replace(tmp, path)
    except OSError:
        pass   # (no cache: djay's file is read each time, as before)


def _meta_file(uuid):
    """djay's analysis file for a song: (its path, its bytes), or None if djay has none."""
    import time
    j, c = os.path.join(ACACHE, uuid + ".json"), os.path.join(ACACHE, uuid + ".plist")
    try:
        with open(j) as f:
            st = json.load(f)
    except (OSError, ValueError):
        st = {}
    have = os.path.exists(c)
    if st and time.time() - st.get("checked", 0) < TRUST_S and (st.get("src") is None or have):
        return (st["src"], open(c, "rb").read()) if st.get("src") else None
    src, mtime = st.get("src"), None
    if src:
        try:
            mtime = os.path.getmtime(src)
        except OSError:
            src = None
    if not src:
        hits = glob.glob(os.path.join(META, "*", uuid + ".djayMetadata"))  # (shard dir isn't derived from uuid)
        if not hits:
            _put(j, json.dumps({"src": None, "checked": time.time()}))
            return None
        src, mtime = hits[0], os.path.getmtime(hits[0])
    if have and st.get("src") == src and st.get("mtime") == mtime:
        with open(c, "rb") as f:
            data = f.read()
    else:
        with open(src, "rb") as f:
            data = f.read()
        _put(c, data, "wb")
    _put(j, json.dumps({"src": src, "mtime": mtime, "checked": time.time()}))
    return src, data


def forget_checks():
    """Resync with djay Pro: look at djay's analysis files again on their next use."""
    for f in glob.glob(os.path.join(ACACHE, "*.json")):
        try:
            os.remove(f)
        except OSError:
            pass


def analysis(uuid, full):
    if not ENABLED:
        return None
    hit = _meta_file(uuid)
    if not hit:
        return None
    p = plistlib.loads(hit[1])
    out = {"file": hit[0]}

    if b := p.get("deepBeatTrackerInfo"):
        beats = be_floats(b.get("compressedBeats"))
        first_db = b.get("firstDownBeatIndex", 0)
        meter = b.get("timeSignatureIndex", 4)
        out["beatGrid"] = {
            "bpm": b.get("bpm"),
            "analyzedBPM": b.get("analyzedBPM"),
            "bpmConfidence": b.get("bpmConfidence"),
            "isStraightGrid": b.get("straightGrid"),
            "beatsPerBar": meter,
            "firstDownBeatIndex": first_db,
            "beats": [round(x, 4) for x in beats],
            "downbeats": [round(x, 4) for x in beats[first_db::meter]],
            "alternateBeats": [round(x, 4) for x in be_floats(b.get("compressedAlternateBeats"))],
            "bpmChangeTimes": be_floats(b.get("compressedBPMChangeTimes")),
            "prevalentBPMs": be_floats(b.get("compressedPrevalentBPMs")),
            "model": b.get("deepBeatTrackerModelName"),
        }
        pos = be_floats(b.get("compressedTransientPositions"))
        en = be_floats(b.get("compressedTransientEnergies"))
        out["transients"] = [[round(t, 4), round(e, 4)] for t, e in zip(pos, en)]
        if full:
            out["transientActivation"] = {
                "fps": b.get("transientActivationFPS"),
                "values": [round(x, 4) for x in be_floats(b.get("compressedTransientActivation"))],
            }

    if k := p.get("keyInfo"):
        out["key"] = {k2: k[k2] for k2 in ("keyIndex", "secondKeyIndex", "keyConfidence",
                                           "keyReferenceTuning") if k2 in k}

    if s := p.get("songStructureInfo"):
        out["songStructure"] = {k2: v for k2, v in s.items() if k2 != "version"}

    if g := p.get("newGainInfo"):
        out["gain"] = {"autoGainDb": g.get("AutoTitleGain"),
                       "loudnessRange": g.get("AutoTitleGainLoudnessRange")}

    if w := p.get("waveInfoCompact"):
        out["waveform"] = {
            "sampleRate": w.get("lowRateWaveFinalSampleRate"),
            "peak": w.get("lowRateWavePeak"),
            "rms": list(zlib.decompress(w["compressedLowRateWaveSamples"])) if "compressedLowRateWaveSamples" in w else [],
            "max": list(zlib.decompress(w["compressedLowRateWaveSamplesMax"])) if "compressedLowRateWaveSamplesMax" in w else [],
        }
    if (c := p.get("waveColorsInfo")) and "compressedLowRateWaveColors" in c:
        raw = zlib.decompress(c["compressedLowRateWaveColors"])
        vals = struct.unpack(f">{len(raw) // 2}e", raw)  # 3 float16 channels per sample
        out["spectralColors"] = {
            "sampleRate": c.get("lowRateSampleRate"),
            "channels": [[round(x, 3) for x in vals[i::3]] for i in range(3)],
        }
    # djay's per-sample waveform colours (RGB565, little-endian); stored compressed or, in files djay
    # has rewritten more recently, uncompressed
    if full and (c := p.get("waveColorsInfo")) and ("compressedNormalRateWaveSamplesColors" in c or "normalRateWaveSamplesColors" in c):
        raw = (zlib.decompress(c["compressedNormalRateWaveSamplesColors"]) if "compressedNormalRateWaveSamplesColors" in c
               else bytes(c["normalRateWaveSamplesColors"]))
        out["colorWaveform"] = {"sampleRate": c.get("normalRateSampleRate"), "bytesPerSample": 2, "hex": raw.hex()}
    return out


def history(db, uuid):
    sessions = {}
    plays = []
    needle = uuid.encode()
    for (data,) in db.execute("select data from database2 where collection='historySessionItems' "
                              "and instr(data, ?) > 0", (needle,)):
        h = decode(data)
        if h.get("titleID", {}).get("uuid") != uuid:
            continue
        sid = h.get("sessionUUID")
        if sid not in sessions:
            sessions[sid] = get(db, "historySessions", sid) or {}
        plays.append({"playedAt": nsdate(h.get("startTime")), "deck": h.get("deckNumber"),
                      "session": sid, "device": sessions[sid].get("deviceName")})
    return sorted(plays, key=lambda x: x["playedAt"] or "")


def export(db, uuid, item, full):
    ud = get(db, "mediaItemUserData", uuid) or {}
    loc = get(db, "localMediaItemLocations", uuid) or {}
    ad = get(db, "mediaItemAnalyzedData", uuid) or {}
    artist = item["titleID"].get("artist")
    album = get(db, "mediaAlbums", item.get("albumUUID", "")) or {}
    genres = [get(db, "mediaGenres", g) or {} for g in item.get("genreUUIDs", [])]

    grid_edits = ud.get("beatGridEdits")
    if grid_edits:
        grid_edits = {k: v for k, v in grid_edits.items() if k != "__class__"}

    return {
        "uuid": uuid,
        "track": {
            "title": item.get("title"), "artist": artist,
            "album": album.get("name") or album.get("title"),
            "genres": [g.get("name") for g in genres if g],
            "year": item.get("year"), "duration": item.get("duration"),
            "bpm": item.get("bpm"), "manualBPM": ad.get("manualBPM"),
            "keyIndex": item.get("musicalKeySignatureIndex"),
            "sampleRate": item.get("sampleRate"), "bitRate": item.get("bitRate"),
            "contentType": item.get("contentType"),
            "addedDate": nsdate(item.get("addedDate")),
            "modifiedDate": nsdate(item.get("modifiedDate")),
        },
        "files": loc.get("sourceURIs", []),
        "user": {
            "playCount": ud.get("playCount"), "rating": ud.get("rating"),
            "colorIndex": ud.get("colorIndex"), "tags": ud.get("tags"),
            "manualGain": ud.get("manualGain"),
            "startPoint": clean_cue(ud.get("startPoint")),
            "hotCues": [c for c in map(clean_cue, ud.get("cuePoints", [])) if c],
            "hotCuesMine": phrase_cues.get(uuid) is not None,   # (yours, kept in Phrase DJ, over djay's)
            "djayHotCues": [c for c in map(clean_cue, (get(db, "mediaItemUserData", uuid, mine=False) or {}).get("cuePoints", [])) if c],
            "inDjay": get(db, "mediaItems", uuid, mine=False) is not None,
            "loops": [c for c in map(clean_cue, ud.get("loops", [])) if c] or None,
            "beatGridEdits": grid_edits,
        },
        "analysis": _with_edits(analysis(uuid, full), grid_edits),
        "history": history(db, uuid),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query", help="part of the title or artist")
    ap.add_argument("-o", "--out", help="output JSON path (default: <title>.json)")
    ap.add_argument("--full", action="store_true", help="include large raw arrays")
    args = ap.parse_args()

    db, tmp = open_db()
    try:
        hits = find_tracks(db, args.query)
        if not hits:
            sys.exit(f"No track matching {args.query!r}")
        if len(hits) > 1:
            print("Multiple matches; exporting all:", file=sys.stderr)
        for uuid, item in hits:
            data = export(db, uuid, item, args.full)
            name = args.out if args.out and len(hits) == 1 else \
                "".join(c if c.isalnum() or c in " -_" else "_" for c in
                        f"{data['track']['artist']} - {data['track']['title']}") + ".json"
            with open(name, "w") as f:
                json.dump(data, f, indent=1)
            g = (data["analysis"] or {}).get("beatGrid", {})
            print(f"{data['track']['artist']} - {data['track']['title']}: "
                  f"{len(data['user']['hotCues'])} hot cues, {len(g.get('beats', []))} beats, "
                  f"{len(data['history'])} plays -> {name}", file=sys.stderr)
    finally:
        db.close()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
