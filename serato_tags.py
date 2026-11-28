"""Serato's beat grid and hot cues / saved loops, which it keeps in each song's own tags (not in its database), for
serato_lib.py. Only reads the files. Run in the stems Python (mutagen). stdin: a JSON list of paths; stdout: a JSON list of
{path, title, artist, duration, markers: [[seconds, beats to the next | null], ..., [seconds, bpm]] or null,
cues: [{index, ms, color, name}], loops: [{index, ms, endMs, name}]} or {path, error}.

Where Serato keeps them (layouts as documented by Jan Holthuis's serato-tags, https://github.com/Holzhaus/serato-tags):
    MP3, AIFF, WAV   ID3 GEOB frames "Serato BeatGrid" and "Serato Markers2"
    FLAC, Ogg        Vorbis comments SERATO_BEATGRID / SERATO_MARKERS_V2: base64 of "application/octet-stream\\0\\0<name>\\0" + the frame
    M4A / MP4        freeform atoms ----:com.serato.dj:beatgrid / markersv2: the same as FLAC's
Markers2's frame is 01 01 and then base64 again (lines of 72, padding often left off)."""
import base64
import json
import struct
import sys

import mutagen

from song_tags import read as basics


def _b64(s):
    s = bytes(c for c in (s if isinstance(s, bytes) else s.encode("latin1")) if c not in b"\n\r \0")
    # (Serato writes padding as "A"s, and often leaves it off; one character over a multiple of 4 is completed with
    # "A==", as serato-tags does: "=" alone can't make that valid base64)
    return base64.b64decode(s + (b"A==" if len(s) % 4 == 1 else b"=" * (-len(s) % 4)))


def _unwrap(raw, name):
    """A FLAC / MP4 value: base64 of a GEOB-like header, then the frame."""
    b = _b64(raw)
    head = b"application/octet-stream\0\0" + name.encode() + b"\0"
    return b[len(head):] if b.startswith(head) else None


def frames(path):
    """{"Serato BeatGrid": bytes, "Serato Markers2": bytes} as found in the file."""
    f = mutagen.File(path)
    out = {}
    if f is None or f.tags is None:
        return out
    tags = f.tags
    if hasattr(tags, "getall"):   # ID3 (MP3, AIFF, WAV)
        for fr in tags.getall("GEOB"):
            if fr.desc in ("Serato BeatGrid", "Serato Markers2"):
                out[fr.desc] = bytes(fr.data)
        return out
    keys = {"Serato BeatGrid": ("serato_beatgrid", "----:com.serato.dj:beatgrid"),
            "Serato Markers2": ("serato_markers_v2", "----:com.serato.dj:markersv2")}
    have = {k.lower(): k for k in tags.keys()}
    for name, cands in keys.items():
        for c in cands:
            if c in have:
                v = tags[have[c]]
                v = v[0] if isinstance(v, list) else v
                v = bytes(v) if not isinstance(v, str) else v
                try:
                    data = _unwrap(v, name)
                except ValueError:
                    data = None
                if data:
                    out[name] = data
                break
    return out


def beatgrid(b):
    """Markers: [[seconds, beats to the next]..., [seconds, bpm]] (the last one holds the tempo from there on)."""
    if not b or len(b) < 6 or b[:2] != b"\x01\x00":
        return None
    n = struct.unpack(">I", b[2:6])[0]
    if n == 0 or len(b) < 6 + 8 * n:
        return None
    out = []
    for i in range(n):
        raw = b[6 + 8 * i:14 + 8 * i]
        pos = struct.unpack(">f", raw[:4])[0]
        out.append([pos, struct.unpack(">f", raw[4:])[0] if i == n - 1 else struct.unpack(">I", raw[4:])[0]])
    return out


def markers2(b):
    """Hot cues and saved loops: ([{index, ms, color, name}], [{index, ms, endMs, name}])."""
    cues, loops = [], []
    if not b or b[:2] != b"\x01\x01":
        return cues, loops
    try:
        d = _b64(b[2:].split(b"\0")[0])
    except ValueError:
        return cues, loops
    i = 2 if d[:2] == b"\x01\x01" else 0
    while i < len(d):
        j = d.find(b"\0", i)
        if j <= i:
            break
        kind = d[i:j].decode("latin1")
        if j + 5 > len(d):
            break
        n = struct.unpack(">I", d[j + 1:j + 5])[0]
        v = d[j + 5:j + 5 + n]
        i = j + 5 + n
        if kind == "CUE" and len(v) >= 13:
            name = v[12:].split(b"\0")[0].decode("utf-8", "replace")
            cues.append({"index": v[1], "ms": struct.unpack(">I", v[2:6])[0], "color": v[7:10].hex(), "name": name})
        elif kind == "LOOP" and len(v) >= 21:
            name = v[20:].split(b"\0")[0].decode("utf-8", "replace")
            loops.append({"index": v[1], "ms": struct.unpack(">I", v[2:6])[0], "endMs": struct.unpack(">I", v[6:10])[0], "name": name})
    return cues, loops


def read(p):
    out = basics(p)
    fr = frames(p)
    cues, loops = markers2(fr.get("Serato Markers2"))
    out.update({"markers": beatgrid(fr.get("Serato BeatGrid")), "cues": cues, "loops": loops})
    return out


def main():
    out = []
    for p in json.load(sys.stdin):
        try:
            out.append(read(p))
        except Exception as e:  # noqa: BLE001 - one bad file doesn't stop the rest
            out.append({"path": p, "error": str(e) or type(e).__name__})
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
