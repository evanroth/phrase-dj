#!/usr/bin/env python3
"""A song's Phrase DJ data as a DJSON document (djson/SPEC.md). Reads only: djay's files and your edits are untouched, and
a file is written only when you ask. Every claim stays private (the default), so nothing here is ready to share.
Standard library only; hashing uses ffmpeg.

    python3 djson_phrase.py "Watermelon Man"            print it
    python3 djson_phrase.py "Watermelon Man" -o a.djson write it to a file
    python3 djson_phrase.py "Watermelon Man" --save     write it beside the song (<song file>.djson)
"""
import argparse
import datetime
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
from urllib.parse import unquote, urlparse

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "djson"))

import config  # noqa: E402
import djay_export as dx  # noqa: E402
import djay_grid  # noqa: E402
import djson  # noqa: E402
import grid_edits  # noqa: E402

DIR = os.path.join(config.META_ROOT, "djson")
PHRASING_OUT = config.PHRASING_OUT
ON_BEAT = 0.03   # seconds: a section this near a beat gets that beat's bar number as a hint
MAJOR = ("C", "Db", "D", "Eb", "E", "F", "F#", "G", "Ab", "A", "Bb", "B")   # djay's key index: even is major, from C upward,
MINOR = ("A", "Bb", "B", "C", "C#", "D", "Eb", "E", "F", "F#", "G", "G#")   # odd is the relative minor of the one before it
EVENTS = ("drums", "bass", "vocals", "melody")


def phrase_version():
    try:
        with open(os.path.join(ROOT, "VERSION")) as f:
            return f.read().strip()
    except OSError:
        return None


TOOL = {"name": "Phrase DJ", "version": phrase_version()}


def key_name(index):
    if not isinstance(index, int) or not 0 <= index <= 23:
        return None
    return f"{MINOR[index >> 1]} minor" if index & 1 else f"{MAJOR[index >> 1]} major"


def key_index(name):
    """key_name backwards ("F# minor", "Gb minor" alike), or None."""
    m = re.fullmatch(r"\s*([A-Ga-g])([#♯b♭]?)\s*(major|minor|maj|min)\s*", str(name or ""), re.IGNORECASE)
    if not m:
        return None
    pc = ({"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}[m[1].upper()] + {"#": 1, "♯": 1, "b": -1, "♭": -1}.get(m[2], 0)) % 12
    return 2 * ((pc + 3) % 12) + 1 if m[3].lower().startswith("min") else 2 * pc


def stamp(when):
    """A saved local time ("2026-11-06T23:03:23") in full, or None."""
    try:
        return datetime.datetime.fromisoformat(when).astimezone().isoformat(timespec="seconds")
    except (TypeError, ValueError):
        return None


def provenance(kind, analyzer=None, when=None):
    out = {"kind": kind, "tool": TOOL}
    if analyzer:
        out["analyzer"] = analyzer
    if when:
        out["createdAt"] = when
    return out


def audio_path(db, uuid):
    loc = dx.get(db, "localMediaItemLocations", uuid) or {}
    for uri in loc.get("sourceURIs") or []:
        if not uri or uri.startswith("#") or "/.file/" in uri:
            continue
        path = unquote(urlparse(uri).path) if uri.startswith("file://") else uri
        if os.path.isfile(path):
            return path
    return None


# ---- Where a song's DJSON file lives (SPEC.md section 2): beside the audio, named after the whole file name
# (Song.mp3 -> Song.mp3.djson), so song and data move together; META-DATA/djson/<uuid>.djson for a song with no
# folder that can be written (streaming, a read-only volume).

SUFFIX = ".djson"
SCAN_MAX = 300           # .djson files a folder is searched through for a renamed one
_HASHES = {}             # (path, size, mtime) -> the audio's hashes (ffprobe reads the whole file)


def sidecar_path(path):
    return path + SUFFIX if path else None


def fallback_path(uuid):
    return os.path.join(DIR, f"{uuid}{SUFFIX}")


def short_names(name):
    """Other names a sidecar may have been given by hand or by other software: the file name without its extension(s)
    (x.stem.mp4 -> x.stem.djson, x.djson), stopping at a part that isn't an extension ("01. Song.mp3" -> "01. Song")."""
    out, base = [], name
    while "." in base:
        stem, ext = base.rsplit(".", 1)
        if not stem or not ext.isalnum() or len(ext) > 5:
            break
        base = stem
        out.append(base + SUFFIX)
    return out


def save_beside(doc, path, uuid):
    """Write the document beside the song (sidecar_path), or to META-DATA/djson when the song has no local file or its
    folder can't be written. Returns (file written, None) or (file written, why it isn't beside the song)."""
    why = None
    if not path:
        why = "this song has no audio file on this Mac"
    elif not os.access(os.path.dirname(path), os.W_OK):
        why = "the song's folder can't be written to"
    else:
        try:
            djson.save(doc, sidecar_path(path))
            drop_fallback(uuid)
            return sidecar_path(path), None
        except OSError as e:
            why = f"the song's folder can't be written to ({e.strerror or e})"
    config.makedirs_on_drive(DIR)
    djson.save(doc, fallback_path(uuid))
    return fallback_path(uuid), why


def drop_fallback(uuid):
    """The song's file is beside it now: remove our older copy in META-DATA/djson (never one Phrase DJ didn't write)."""
    f = fallback_path(uuid)
    try:
        if os.path.isfile(f) and is_ours(_read(f), uuid):
            os.remove(f)
    except OSError:
        pass


def is_ours(doc, uuid):
    """Did Phrase DJ write this document, for this song? (Its ext["org.phrasedj"].uuid.) Only those are rewritten by a
    bulk export or kept up to date: a file from another computer or app is left as it is."""
    ext = (doc.get("ext") or {}).get("org.phrasedj") if isinstance(doc, dict) else None
    return isinstance(ext, dict) and ext.get("uuid") == uuid


def _read(f):
    try:
        if os.path.getsize(f) <= 20 * 1024 ** 2:
            return djson.load(f)
    except (OSError, ValueError):
        pass
    return None


def target_of(path, uuid):
    """Where an export of this song goes: (file, None) beside the song, or (META-DATA/djson file, why not beside)."""
    if not path:
        return fallback_path(uuid), "this song has no audio file on this Mac"
    if not os.access(os.path.dirname(path), os.W_OK):
        return fallback_path(uuid), "the song's folder can't be written to"
    return sidecar_path(path), None


def write_song(doc, path, uuid, only_existing=False):
    """Write a song's exported document (export(..., hash_audio=False)) for a bulk export or an update. Returns
    {"result", "file", "why"}: result is "written", "unchanged" (the file already says this), "other" (a file there that
    Phrase DJ didn't write: left alone), "none" (only_existing, and the song has no file of ours) or "error".
    The audio's hashes are reused from our own file when the audio hasn't changed since it was written (no ffmpeg)."""
    if only_existing:
        files = [f for f in (sidecar_path(path), fallback_path(uuid)) if f and os.path.isfile(f)]
        files = [f for f in files if is_ours(_read(f), uuid)]
        if not files:
            return {"result": "none", "file": None, "why": None}
        f, why = files[0], None
        if f == fallback_path(uuid):   # (kept aside before: moves beside the song as soon as its folder can take it)
            f, why = target_of(path, uuid)
    else:
        f, why = target_of(path, uuid)
    old = _read(f) if os.path.isfile(f) else None
    if os.path.isfile(f) and not is_ours(old, uuid):
        return {"result": "other", "file": f, "why": "a DJSON file Phrase DJ didn't write is already there"}
    try:
        fresh = old and path and (old.get("audio") or {}).get("hashes") and os.path.getmtime(f) >= os.path.getmtime(path)
    except OSError:
        fresh = False
    if old and fresh:
        a = old["audio"]
        doc["audio"] = {"hashes": a["hashes"], **({"codec": a["codec"]} if a.get("codec") else {}), **doc["audio"]}
        sr = (old.get("timeline") or {}).get("sampleRate")
        if sr:
            doc["timeline"] = {"sampleRate": sr, **doc["timeline"]}
    else:
        doc = with_audio(doc, path)
    problems = djson.check(doc)
    if problems:
        return {"result": "error", "file": f, "why": "; ".join(problems[:2])}
    if old is not None and djson.dumps(old) == djson.dumps(doc):
        if f != fallback_path(uuid):
            drop_fallback(uuid)
        return {"result": "unchanged", "file": f, "why": why}
    try:
        djson.save(doc, f)
    except OSError as e:
        if f == fallback_path(uuid):
            return {"result": "error", "file": f, "why": e.strerror or str(e)}
        f, why = fallback_path(uuid), f"the song's folder can't be written to ({e.strerror or e})"
        config.makedirs_on_drive(DIR)
        djson.save(doc, f)
    if f != fallback_path(uuid):
        drop_fallback(uuid)
    return {"result": "written", "file": f, "why": why}


def song_hashes(path):
    """The audio's hashes (djson.audio_hashes), remembered while the file is unchanged."""
    st = os.stat(path)
    key = (path, st.st_size, st.st_mtime)
    if key not in _HASHES:
        if len(_HASHES) > 500:
            _HASHES.clear()
        _HASHES[key] = djson.audio_hashes(path)
    return _HASHES[key]


def hash_set(hashes):
    return {(h.get("alg"), h.get("value")) for h in hashes or [] if isinstance(h, dict)}


def find_sidecar(path, uuid):
    """The song's DJSON file, if it has one: (file, where). where is "beside" (named after the song file, or after it
    without its extension), "renamed" (another .djson in the song's folder whose audio fingerprint is this song's: the
    pair was renamed apart) or "data" (META-DATA/djson). (None, None) if there's none."""
    if path:
        folder, name = os.path.split(path)
        for n in [name + SUFFIX] + short_names(name):
            f = os.path.join(folder, n)
            if os.path.isfile(f):
                return f, "beside"
    if uuid and os.path.isfile(fallback_path(uuid)):
        return fallback_path(uuid), "data"
    if not path:
        return None, None
    # a renamed pair: only .djson files whose own song isn't there are candidates, and the song is hashed only then
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return None, None
    have = set(names)
    orphans = [n for n in names if n.lower().endswith(SUFFIX) and not n.startswith(".") and n[:-len(SUFFIX)] not in have]
    if orphans:   # (and no song file there starts with "<its name>.": every such start, gathered once)
        stems = {o[:i] for o in names if not o.lower().endswith(SUFFIX) for i, ch in enumerate(o) if ch == "."}
        orphans = [n for n in orphans if n[:-len(SUFFIX)] not in stems]
    if not orphans:
        return None, None
    try:
        ours = hash_set(song_hashes(path))
    except OSError:
        return None, None
    for n in orphans[:SCAN_MAX]:
        f = os.path.join(folder, n)
        try:
            if os.path.getsize(f) > 20 * 1024 ** 2:
                continue
            doc = djson.load(f)
        except (OSError, ValueError):
            continue
        if isinstance(doc, dict) and ours & hash_set((doc.get("audio") or {}).get("hashes")):
            return f, "renamed"
    return None, None


def grid_of(db, uuid):
    """The song's grid as Phrase DJ uses it: djay's, with djay's edits, then Phrase's estimate or your edit."""
    a = dx.analysis(uuid, False) or {}
    ud = dx.get(db, "mediaItemUserData", uuid) or {}
    return a, ud, grid_edits.apply(uuid, djay_grid.effective_grid(a.get("beatGrid") or {}, ud.get("beatGridEdits")))


def grid_claim(uuid, g):
    beats = g.get("beats") or []
    if not beats:
        return None
    bpb = g.get("beatsPerBar") or 4
    value = djson.grid_value(beats, g.get("bpm"), bpb, g.get("firstDownBeatIndex") or 0)
    analyzer = {"name": "Phrase DJ estimate" if g.get("estimate") else "djay Pro", "version": g.get("model")}
    edit = grid_edits.load_edit(uuid)
    info = (g.get("gridEdit") or {}).get("edit") or {}
    changed = any(info.get(k) not in (None, []) for k in grid_edits.EDIT_FIELDS if k not in ("confirmed", "bpmAt"))
    if edit and changed:
        prov = provenance("human-edited", analyzer, stamp(edit.get("updated")))
    elif edit and edit.get("confirmed"):
        prov = provenance("human-confirmed", analyzer, stamp(edit.get("updated")))
    elif "djayFirstDownBeatIndex" in g or (g.get("djayEdits") or {}).get("applied"):
        prov = provenance("human-edited", analyzer)   # (a downbeat fix here, or your edit in djay)
    else:
        prov = provenance("machine", analyzer)
    claim = {"type": "beatgrid", "value": value, "provenance": prov}
    conf = g.get("bpmConfidence")
    if prov["kind"] == "machine" and isinstance(conf, (int, float)) and 0 <= conf <= 1:
        claim["confidence"] = {"tempo": round(float(conf), 4), "basis": "self-reported"}
    return claim


def key_claim(a, item, g):
    info = a.get("key") or {}
    index = info.get("keyIndex")
    chosen = item.get("musicalKeySignatureIndex")
    estimated = (g.get("estimate") or {}).get("key")
    djay = {"name": "djay Pro", "version": None}
    if chosen is not None and chosen != index:     # (djay's library holds another key than its analysis: origin unknown)
        name, prov = key_name(chosen), provenance("imported", djay)
    elif index is not None:
        name, prov = key_name(index), provenance("machine", djay)
    elif estimated is not None:
        name = key_name(estimated)
        prov = provenance("machine", {"name": "Phrase DJ estimate", "version": g.get("model")})
    else:
        return None
    if not name:
        return None
    value = {"key": name}
    tuning = info.get("keyReferenceTuning")
    if isinstance(tuning, (int, float)) and tuning > 0 and index is not None:
        value["tuningHz"] = round(float(tuning), 3)
    claim = {"type": "key", "value": value, "provenance": prov}
    conf = info.get("keyConfidence")
    if prov["kind"] == "machine" and index is not None:
        if isinstance(conf, (int, float)) and 0 <= conf <= 1:
            claim["confidence"] = {"overall": round(float(conf), 4), "basis": "self-reported"}
        second = key_name(info.get("secondKeyIndex"))
        if second and second != name:
            claim["alternatives"] = [{"value": {"key": second}}]
    return claim


def bar_hint(t, beats, fd, bpb):
    """{"bar", "beat"} of the beat at time t, counted from the first downbeat, or {} when t isn't on a beat after it."""
    if not beats:
        return {}
    i = djay_grid._nearest(beats, t)
    if abs(beats[i] - t) > ON_BEAT or i < fd:
        return {}
    return {"bar": (i - fd) // bpb + 1, "beat": (i - fd) % bpb + 1}


def read_json(path):
    try:
        with open(path) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


def section_item(t, kind, note, g):
    beats, fd, bpb = g.get("beats") or [], g.get("firstDownBeatIndex") or 0, g.get("beatsPerBar") or 4
    item = {"t": round(max(0.0, float(t)), 5), "label": kind.lower() if kind in config.SECTION_TYPES else None}
    item.update(bar_hint(t, beats, fd, bpb))
    if note:
        item["note"] = note
    return item


def rising(items):
    """Keep sections in time order, with one for each time."""
    out = []
    for item in sorted(items, key=lambda x: x["t"]):
        if not out or item["t"] > out[-1]["t"]:
            out.append(item)
    return out


def section_claim(uuid, g, out_file):
    edits = read_json(os.path.join(config.EDITS_DIR, f"{uuid}.json"))
    saved = (edits or {}).get("sections") or []
    if saved and all(isinstance(z.get("t"), (int, float)) for z in saved):   # (your sections, by the times you saved them at)
        items = rising([section_item(z["t"], z.get("type"), z.get("note"), g) for z in saved])
        value = {"items": items}
        end = (edits.get("end") or {}).get("t") or (out_file or {}).get("trackEnd")
        if isinstance(end, (int, float)) and end > items[-1]["t"]:
            value["end"] = round(float(end), 5)
        return {"type": "sections", "value": value, "provenance": provenance("human-edited", None, stamp(edits.get("updated")))}
    secs = (out_file or {}).get("sections") or []
    if not secs or (out_file or {}).get("edited"):   # (saved sections without times: left out rather than guessed at)
        return None
    items = []
    for z in secs:
        if not isinstance(z.get("start"), (int, float)):
            continue
        item = section_item(z["start"], z.get("type"), z.get("note"), g)
        conf = z.get("confidence")
        if isinstance(conf, (int, float)) and 0 <= conf < 1:   # (1.0 means a hot cue set it, not that it's certain)
            item["confidence"] = {"label": round(float(conf), 4), "basis": "self-reported"}
        items.append(item)
    if not items:
        return None
    value = {"items": rising(items)}
    end = out_file.get("trackEnd")
    if isinstance(end, (int, float)) and end > value["items"][-1]["t"]:
        value["end"] = round(float(end), 5)
    return {"type": "sections", "value": value, "provenance": provenance("machine", phrasing_analyzer(out_file))}


def phrasing_analyzer(out_file):
    return {"name": "Phrase DJ phrasing", "version": ((out_file or {}).get("model") or {}).get("updated")}


def event_claim(out_file):
    items = []
    for e in (out_file or {}).get("events") or []:
        if not isinstance(e.get("time"), (int, float)) or e.get("change") not in ("in", "out") or not e.get("what"):
            continue
        what = e["what"] if e["what"] in EVENTS else "x-" + "".join(c if c.isalnum() else "-" for c in str(e["what"]).lower())
        items.append({"t": round(float(e["time"]), 5), "what": what, "change": e["change"]})
    if not items:
        return None
    items.sort(key=lambda x: x["t"])
    return {"type": "events", "value": {"items": items}, "provenance": provenance("machine", phrasing_analyzer(out_file))}


def cue_item(c, kind):
    c = dx.clean_cue(c)
    if not c:
        return None
    item = {"t": c["time"], "kind": kind}
    if c.get("endTime") is not None and c["endTime"] > c["time"]:
        item["end"] = c["endTime"]
        if kind == "hotcue":
            item["kind"] = "loop"
    n = c.get("hotcue")
    if isinstance(n, int) and n >= 1 and kind != "main":
        item["index"] = n - 1
    if c.get("name"):
        item["label"] = c["name"]
    return item


def cue_claim(ud):
    items = [cue_item(ud.get("startPoint"), "main")]
    items += [cue_item(c, "hotcue") for c in ud.get("cuePoints") or []]
    items += [cue_item(c, "loop") for c in ud.get("loops") or []]
    items = [x for x in items if x]
    if not items:
        return None
    return {"type": "cues", "value": {"items": items}, "provenance": provenance("human-edited")}


def ffmpeg_version():
    try:
        return subprocess.run(["ffmpeg", "-version"], capture_output=True, text=True).stdout.split()[2]
    except (OSError, IndexError):
        return None


def timeline(g, cues, sample_rate):
    """Which decoder the times belong to (NOTES/djson-plan.md has the measurements). djay's grids and your cues follow
    the decks' decoder, as far as a sample of the library shows; Phrase's estimates come from ffmpeg."""
    if g.get("estimate") and not cues:
        out = {"decoder": {"name": "ffmpeg", "version": ffmpeg_version()}, "calibration": "measured"}
    else:
        out = {"decoder": {"name": "AVFoundation", "version": "macOS " + platform.mac_ver()[0]}, "calibration": "assumed"}
    return {"sampleRate": sample_rate, **out} if sample_rate else out


def export(db, uuid, hash_audio=True):
    """The song's DJSON document, or None if there's no such song."""
    item = dx.get(db, "mediaItems", uuid)
    if not item:
        return None
    a, ud, g = grid_of(db, uuid)
    out_file = read_json(os.path.join(PHRASING_OUT, f"{uuid}.json"))
    title = item.get("titleID") or {}
    audio = {"tags": {k: v for k, v in (("title", item.get("title")), ("artist", title.get("artist"))) if v}}
    cues = cue_claim(ud)
    claims = [grid_claim(uuid, g), key_claim(a, item, g), section_claim(uuid, g, out_file), event_claim(out_file), cues]
    mark_imported(uuid, [c for c in claims if c])
    ext = {"uuid": uuid}
    ignored = (g.get("djayEdits") or {}).get("ignored")
    if ignored:
        ext["djayEditsIgnored"] = ignored
    colors = (read_json(os.path.join(config.EDITS_DIR, f"{uuid}.json")) or {}).get("colors")
    if colors:
        ext["sectionColors"] = colors
    doc = {"djson": djson.VERSION, "kind": "submission", "audio": audio, "timeline": timeline(g, cues, None),
           "claims": [c for c in claims if c], "ext": {"org.phrasedj": ext}}
    return with_audio(doc, audio_path(db, uuid)) if hash_audio else doc


# ---- What you accepted from a DJSON file or the DJSON database (META-DATA/djson-accepted.json): the claim as the song
# had it just after, by a digest of its value. While it's still that, it's exported as "imported", not as your own edit:
# a copy isn't a second opinion, so it isn't shared and doesn't count as agreement. Changed since: yours again.

ACCEPTED_FILE = os.path.join(config.META_ROOT, "djson-accepted.json")


def value_digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def note_accepted(uuid, claims, source):
    """After Accept: remember these claims (from export(), as the song has them now) as taken from source (a name)."""
    data = read_json(ACCEPTED_FILE) or {}
    mine = data.setdefault(uuid, {})
    for c in claims:
        mine[c["type"]] = {"digest": value_digest(c["value"]), "from": source}
    config.makedirs_on_drive(os.path.dirname(ACCEPTED_FILE))
    tmp = ACCEPTED_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, ACCEPTED_FILE)


def mark_imported(uuid, claims):
    got = (read_json(ACCEPTED_FILE) or {}).get(uuid) or {}
    for c in claims:
        a = got.get(c["type"])
        if a and a.get("digest") == value_digest(c["value"]):
            c["provenance"] = provenance("imported", {"name": a.get("from") or "DJSON"})
            c.pop("confidence", None)   # (the source's, not Phrase DJ's)


def with_audio(doc, path):
    """Add the audio's hashes, codec and sample rate to an exported document (ffmpeg reads the whole file: the server
    does this outside its library lock). An unreadable file costs the hashes, not the song's data."""
    if not path:
        return doc
    try:
        info = djson.probe(path)
        doc["audio"] = {"hashes": song_hashes(path), "codec": info["codec"], **doc["audio"]}
        if info["sampleRate"]:
            doc["timeline"] = {"sampleRate": info["sampleRate"], **doc["timeline"]}
    except OSError:
        pass
    return doc


# ---- Reading a DJSON document back (Stage 2): what it would change on a song, as proposals. Nothing here writes; the
# server saves what you accept, through the usual grid edit and section edit paths.

SAME_MS = 1.0          # a grid within this of the song's (every beat) is the same grid
SECTION_SAME = 0.05    # seconds: a section boundary this close is the same boundary
LABEL_TYPE = {"prechorus": "Verse", "buildup": "Break", "drop": "Chorus"}   # spec labels Phrase DJ has no type for


def check_audio(path, doc):
    """Is the document about this audio file? ("exact", why) when a hash matches, ("none", why) when the document has
    hashes and none matches (it's another copy or another song), ("unchecked", why) when it can't be told."""
    theirs = {(h.get("alg"), h.get("value")) for h in (doc.get("audio") or {}).get("hashes") or [] if isinstance(h, dict)}
    if not theirs:
        return "unchecked", "the file says nothing about which audio it was made on"
    if not path:
        return "unchecked", "this song's audio file isn't on a connected drive"
    try:
        ours = hash_set(song_hashes(path))
    except OSError as e:
        return "unchecked", f"couldn't read the audio ({e})"
    if ours & theirs:
        return "exact", "made on this exact audio"
    known = {a for a, _ in theirs} & {a for a, _ in ours}
    if not known:
        return "unchecked", "it uses an audio hash this version doesn't know"
    return "none", "it was made on different audio: another copy, another edit or another song"


def claim_of(doc, kind):
    """The document's claim of this type (the first, if there are several)."""
    return next((c for c in doc.get("claims") or [] if isinstance(c, dict) and c.get("type") == kind and isinstance(c.get("value"), dict)), None)


def who(claim):
    p = claim.get("provenance") or {}
    by = {"human-edited": "edited by hand", "human-confirmed": "checked by hand", "machine": "from analysis", "imported": "imported",
          "consensus": "pooled"}.get(p.get("kind"), p.get("kind") or "?")
    if p.get("kind") == "consensus":   # (a DJSON database's answer: how many sources gave it)
        n = (claim.get("support") or {}).get("independentSources") or 0
        return f"{by} from {n} source{'' if n == 1 else 's'}" if n else by
    name = ((p.get("analyzer") or {}).get("name") or (p.get("tool") or {}).get("name"))
    return f"{by}{f' ({name})' if name else ''}"


def grid_parts(value, until):
    """(beats, firstDownBeatIndex, beatsPerBar, bpm) from a beatgrid value, beats up to `until`."""
    beats = djson.grid_beats(value, until)
    meter = (value.get("meter") or [{}])[0]
    bpb = int(meter.get("beatsPerBar") or 4)
    fd = int(meter.get("downbeat") or 0) % bpb if beats else 0
    return beats, fd, bpb, value.get("bpm") or (value.get("last") or {}).get("bpm")


def beat_error_ms(a, b):
    """The largest and the median distance (ms) from each beat of `a` inside b's span to b's nearest beat."""
    if not a or not b:
        return None, None
    d = [abs(b[djay_grid._nearest(b, t)] - t) for t in a if b[0] - 0.05 <= t <= b[-1] + 0.05]
    if not d:
        return None, None
    d.sort()
    return round(d[-1] * 1000, 2), round(d[len(d) // 2] * 1000, 2)


def same_bars(a, fa, b, fb, bpb):
    """Do both grids put bar lines on the same beats (where the beats agree)?"""
    if not a or not b or fa >= len(a):
        return False
    t = a[fa]
    j = djay_grid._nearest(b, t)
    return abs(b[j] - t) < 0.03 and (j - fb) % bpb == 0


def grid_base(db, uuid):
    """The grid under anything you did here (djay's with djay's edits, or Phrase's estimate): what a grid edit is made on."""
    a = dx.analysis(uuid, False) or {}
    ud = dx.get(db, "mediaItemUserData", uuid) or {}
    g = djay_grid.effective_grid(a.get("beatGrid") or {}, ud.get("beatGridEdits"))
    return grid_edits.base_estimate(uuid, g, grid_edits.load_edit(uuid))


def moved_edit(edit, by, one):
    """Your grid edit with all of its times moved `by` seconds, and beat 1 at `one`."""
    e = {k: edit[k] for k in grid_edits.EDIT_FIELDS if k in edit}
    e["shift"] = round((e.get("shift") or 0) + by, 5)
    if e.get("anchors"):
        e["anchors"] = [round(t + by, 5) for t in e["anchors"]]
    if e.get("bpmAt") is not None:
        e["bpmAt"] = round(e["bpmAt"] + by, 5)
    e["beatOne"] = one
    e.pop("confirmed", None)
    return e


def edit_for(base, beats, fd, bpb, bpm, current=None, edit=None):
    """The simplest grid edit that turns `base` into these beats: only the downbeat and bar length, a shift, a straight
    tempo, your own edit moved (when the beats are yours, moved), or bar lines laid on the downbeats. Returns (edit,
    largest error in ms); the error is measured by applying it."""
    if not (base.get("beats") and beats):
        return None, None
    one = round(beats[fd] if fd < len(beats) else beats[0], 5)
    span = [t for t in beats if base["beats"][0] - 0.05 <= t <= base["beats"][-1] + 0.05]
    bb = base["beats"]
    diffs = sorted(t - bb[djay_grid._nearest(bb, t)] for t in span) or [0.0]
    shift = diffs[len(diffs) // 2]
    bar = {} if bpb == (base.get("beatsPerBar") or 4) else {"beatsPerBar": bpb}
    tries = [{**bar, "beatOne": one}]
    if abs(shift) >= 0.0002:
        tries.append({**bar, "shift": round(shift, 5), "beatOne": one})
    if bpm and 20 <= bpm <= 400:
        tries.append({**bar, "bpm": round(float(bpm), 6), "bpmAt": round(one, 5)})
    if edit and current:   # your edit, all moved by how far these beats are from yours
        cb = current
        d2 = sorted(t - cb[djay_grid._nearest(cb, t)] for t in span) or [0.0]
        e = moved_edit(edit, d2[len(d2) // 2], one)
        e.pop("beatsPerBar", None)
        tries.append({**e, **bar})   # (the bar length is the document's)
    downs = beats[fd::bpb]
    if len(downs) >= 2:
        tries.append({**bar, "anchors": [round(t, 5) for t in downs]})
    best = (None, float("inf"))
    for e in tries:
        try:
            g = grid_edits.edit_grid(base, grid_edits.clean(e))
        except (TypeError, ValueError, KeyError, IndexError):
            continue
        worst, _ = beat_error_ms(span, g["beats"])
        if worst is None or not same_bars(beats, fd, g["beats"], g["firstDownBeatIndex"], g["beatsPerBar"]):
            continue
        if worst < best[1]:
            best = (e, worst)
        if worst <= SAME_MS:
            break
    return best if best[0] is not None else (None, None)


def section_type(label):
    """A spec label as one of Phrase DJ's section types, and a note when it had to be changed."""
    lab = (label or "").lower()
    t = lab.capitalize()
    if t in config.SECTION_TYPES:
        return t, ""
    if lab in LABEL_TYPE:
        return LABEL_TYPE[lab], lab
    return "Instrumental", (lab[2:] if lab.startswith("x-") else lab if lab and lab != "other" else "")


def sections_body(value, grid):
    """A section edit (the body PHRASE EDITOR saves) from a sections value, numbered on `grid`; None if it doesn't fit."""
    beats, fd, bpb = grid.get("beats") or [], grid.get("firstDownBeatIndex") or 0, grid.get("beatsPerBar") or 4
    if not beats:
        return None
    out, seen = [], set()
    for z in value.get("items") or []:
        if not isinstance(z.get("t"), (int, float)):
            continue
        i = djay_grid._nearest(beats, z["t"])
        bar, beat = (i - fd) // bpb + 1, (i - fd) % bpb + 1
        if (bar, beat) in seen or bar < -3:
            continue
        seen.add((bar, beat))
        kind, why = section_type(z.get("label"))
        note = " ".join(x for x in (z.get("note") or "", why) if x)[:config.NOTE_MAX]
        out.append({"startBar": bar, "startBeat": beat, "type": kind, "note": note})
    if not out:
        return None
    bars = len(beats[fd::bpb])
    body = {"bars": bars, "sections": [z for z in out if z["startBar"] <= bars]}
    end = value.get("end")
    if isinstance(end, (int, float)) and end < beats[-1] - 0.5:
        i = djay_grid._nearest(beats, end)
        e = {"bar": (i - fd) // bpb + 1, "beat": (i - fd) % bpb + 1}
        last = body["sections"][-1]
        if (e["bar"], e["beat"]) > (last["startBar"], last["startBeat"]):
            body["end"] = e
    return body


def section_diff(mine, theirs):
    """Boundaries added, gone, and kept with another type, between two sections values."""
    a = [(z["t"], z.get("label")) for z in (mine or {}).get("items") or [] if isinstance(z.get("t"), (int, float))]
    b = [(z["t"], z.get("label")) for z in (theirs or {}).get("items") or [] if isinstance(z.get("t"), (int, float))]
    near = lambda t, xs: next((x for x in xs if abs(x[0] - t) <= SECTION_SAME), None)
    added = sum(1 for t, _ in b if not near(t, a))
    gone = sum(1 for t, _ in a if not near(t, b))
    as_here = lambda lab: section_type(lab)[0].lower() if lab else None   # (a label Phrase has no type for: its nearest)
    relabelled = sum(1 for t, lab in b if (m := near(t, a)) and lab and (m[1] or "") != as_here(lab))
    return {"added": added, "gone": gone, "relabelled": relabelled, "count": len(b), "same": not (added or gone or relabelled)}


def import_preview(db, uuid, doc, hash_audio=True):
    """What a DJSON document would change on this song, claim by claim. Refuses (an "error") when the document is about
    other audio. Each claim says whether it differs, in words, and whether Accept can apply it here."""
    problems = djson.check(doc) if isinstance(doc, dict) else ["not a DJSON document"]
    if problems:
        return {"error": "Not a valid DJSON file: " + "; ".join(problems[:3])}
    path = audio_path(db, uuid) if hash_audio else None
    match, why = check_audio(path, doc) if hash_audio else ("unchecked", "not checked")
    if match == "none":
        return {"error": f"This DJSON file isn't for this song's audio: {why}.", "match": match}
    out = {"match": match, "matchNote": why, "claims": []}
    a, ud, g = grid_of(db, uuid)
    item = dx.get(db, "mediaItems", uuid) or {}
    cur = export(db, uuid, hash_audio=False) or {"claims": []}
    mine = {c["type"]: c for c in cur["claims"]}
    edit = grid_edits.load_edit(uuid)

    c = claim_of(doc, "beatgrid")
    if c:
        have = g.get("beats") or []
        until = max(have[-1] if have else 0, (c["value"].get("last") or {}).get("t") or 0) + 0.0005
        beats, fd, bpb, bpm = grid_parts(c["value"], until)
        worst, median = beat_error_ms(beats, have)
        bars_same = same_bars(beats, fd, have, g.get("firstDownBeatIndex") or 0, g.get("beatsPerBar") or 4) and bpb == (g.get("beatsPerBar") or 4)
        same = worst is not None and worst <= SAME_MS and bars_same
        fit, fit_ms = (None, None) if same else edit_for(grid_base(db, uuid), beats, fd, bpb, bpm, have, edit)
        if same:
            text = "Same beat grid"
        else:
            bits = []
            if worst is not None and worst > SAME_MS:
                bits.append(f"beats up to {worst:.0f} ms apart (typically {median:.0f} ms)")
            if bpb != (g.get("beatsPerBar") or 4):
                bits.append(f"{bpb} beats a bar instead of {g.get('beatsPerBar') or 4}")
            elif not bars_same:
                bits.append("bar 1 on a different beat")
            if bpm and g.get("bpm") and abs(bpm - g["bpm"]) >= 0.05:
                bits.append(f"{bpm:.2f} BPM instead of {g['bpm']:.2f}")
            text = "Different: " + ", ".join(bits or ["the beats differ"])
        note = None
        if fit_ms is not None and fit_ms > SAME_MS:
            note = f"Accepting gets within {fit_ms:.0f} ms of it (a grid edit can't follow every beat)"
        if fit is not None and edit and (grid_edits.clean(edit) != grid_edits.clean(fit)):
            note = ((note + ". ") if note else "") + "It replaces your own grid edit"
        out["claims"].append({"type": "beatgrid", "same": same, "text": text, "by": who(c), "note": note,
                              "canAccept": not same and fit is not None, "edit": fit, "fitMs": fit_ms, "bpm": bpm, "beatsPerBar": bpb})

    c = claim_of(doc, "key")
    if c:
        now = (mine.get("key") or {}).get("value", {}).get("key")
        k = c["value"].get("key")
        out["claims"].append({"type": "key", "same": now == k, "text": f"Same key, {k}" if now == k else f"{k} (here: {now or 'unknown'})",
                              "by": who(c), "canAccept": False, "note": None if now == k else "Shown only: Phrase DJ takes the key from djay"})

    c = claim_of(doc, "sections")
    if c:
        d = section_diff((mine.get("sections") or {}).get("value"), c["value"])
        body = sections_body(c["value"], g)
        parts = [f"{d[k]} {w}" for k, w in (("added", "new"), ("gone", "removed"), ("relabelled", "with another type")) if d[k]]
        out["claims"].append({"type": "sections", "same": d["same"], "count": d["count"],
                              "text": f"Same {d['count']} sections" if d["same"] else f"{d['count']} sections: " + ", ".join(parts),
                              "by": who(c), "canAccept": not d["same"] and body is not None,
                              "note": "It replaces your own section edits" if os.path.exists(os.path.join(config.EDITS_DIR, f"{uuid}.json")) and not d["same"] else None})

    for kind, noun in (("events", "musical events"), ("cues", "cue points")):
        c = claim_of(doc, kind)
        if not c:
            continue
        theirs = c["value"].get("items") or []
        ours = ((mine.get(kind) or {}).get("value") or {}).get("items") or []
        key = lambda x: (round(x.get("t", 0), 2), x.get("what") or x.get("kind"), x.get("change") or x.get("index"))
        same = sorted(map(key, theirs)) == sorted(map(key, ours))
        out["claims"].append({"type": kind, "same": same, "text": f"Same {len(theirs)} {noun}" if same else f"{len(theirs)} {noun} (here: {len(ours)})",
                              "by": who(c), "canAccept": False,
                              "note": None if same else ("Shown only: Phrase DJ works them out from the audio" if kind == "events" else "Shown only: hot cues stay djay's")})
    out["title"] = item.get("title")
    return out


def main():
    ap = argparse.ArgumentParser(description="Export a song's Phrase DJ data as DJSON.")
    ap.add_argument("query", help="part of the title or artist")
    ap.add_argument("-o", "--out", help="write to this file")
    ap.add_argument("--save", action="store_true", help="write it beside the song, as <song file>.djson (or to META-DATA/djson if that can't be written)")
    args = ap.parse_args()
    db, _ = dx.open_db()
    q = args.query.lower()
    hits = [u for u, _ in dx.find_tracks(db, q)]
    hits += [u for u, s in dx.own_songs.songs().items() if q in f"{s.get('title') or ''} {s.get('artist') or ''}".lower() and u not in hits]
    if len(hits) != 1:
        sys.exit(f"{len(hits)} songs match {args.query!r}; give a closer title")
    doc = export(db, hits[0])
    problems = djson.check(doc)
    if problems:
        sys.exit("not written: " + "; ".join(problems))
    if args.out or args.save:
        if args.save:
            config.require_drive()
            path, why = save_beside(doc, audio_path(db, hits[0]), hits[0])
            print(path + (f"  (not beside the song: {why})" if why else ""))
        else:
            djson.save(doc, args.out)
            print(args.out)
    else:
        print(djson.dumps(doc), end="")


if __name__ == "__main__":
    main()
