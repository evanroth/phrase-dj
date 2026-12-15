#!/usr/bin/env python3
"""Build a self-contained track page from a djay_export.py JSON (run the export with --full).

Usage:  python3 djay_export.py "<title>" --full -o song.json && python3 build_viz.py song.json -o viz/song.html
"""
import argparse
import base64
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def wave_colors(a, step=4):
    """djay's own waveform colours for the page: its per-sample RGB565 (little-endian, ~172/s) averaged over
    groups of `step` (~43/s, smoother, as djay blends them when zoomed out), as base64 RGB bytes."""
    cw = a.get("colorWaveform") or {}
    if not cw.get("hex") or not cw.get("sampleRate"):
        return None
    raw = bytes.fromhex(cw["hex"])
    vals = [raw[i] | (raw[i + 1] << 8) for i in range(0, len(raw) - 1, 2)]
    out = bytearray()
    for i in range(0, len(vals), step):
        g = vals[i:i + step]
        out += bytes((round(sum((v >> 11) & 31 for v in g) * 255 / 31 / len(g)),
                      round(sum((v >> 5) & 63 for v in g) * 255 / 63 / len(g)),
                      round(sum(v & 31 for v in g) * 255 / 31 / len(g))))
    return {"rate": cw["sampleRate"] / step, "rgb": base64.b64encode(bytes(out)).decode()}


def compact(d):
    a = d["analysis"] or {}
    g = a.get("beatGrid", {})
    act = a.get("transientActivation") or {}
    wave = a.get("waveform", {})
    spec = a.get("spectralColors", {})
    return {
        "track": d["track"],
        "uuid": d["uuid"],
        "files": d["files"],
        "user": d["user"],
        "history": d["history"],
        "key": a.get("key"),
        "keyBase": d.get("keyBase"),   # (the key without yours, for PHRASE EDITOR's key picker)
        "gain": a.get("gain"),
        "structure": a.get("songStructure"),
        "grid": {k: g.get(k) for k in ("bpm", "analyzedBPM", "bpmConfidence", "beatsPerBar",
                                       "firstDownBeatIndex", "djayFirstDownBeatIndex", "beats", "alternateBeats", "model",
                                       "djayEdits", "djayAutoFirstDownBeatIndex", "gridEdit", "editedBeatsPerBar", "estimate", "djay6")},
        "transients": a.get("transients", []),
        "activation": {"fps": act.get("fps"),
                       "v": [round(x * 100) for x in act.get("values", [])]},
        "wave": {"rate": wave.get("sampleRate"), "rms": wave.get("rms", []), "max": wave.get("max", [])},
        "spectral": spec,
        "colors": wave_colors(a),
        "sources": {"analysis": a.get("file")},
    }


def _drive():
    """The data folder's drive name, as config.with_drive escapes it (standalone runs without settings: a plain wording)."""
    try:
        import config
        return config.with_drive("__DRIVE__")
    except Exception:
        return "The data drive"


def _page(title, c):
    """The template filled in: the song's data (compact's) last, so nothing in it is taken for a placeholder."""
    data = json.dumps(c, separators=(",", ":")).replace("</", "<\\/")
    with open(os.path.join(HERE, "viz_template.html")) as f:
        tpl = f.read()
    return tpl.replace("__DRIVE__", _drive()).replace("__TITLE__", title).replace("__DATA__", data)


def render(d):
    """Return the track page body (no doctype/head skeleton) for an export dict."""
    return _page(d["track"]["title"], compact(d))


def render_empty():
    """SINGLE with no song loaded: the same page over a silent 8-second stand-in (data.empty tells the page to show
    the empty deck and the library, and to leave the stand-in alone)."""
    secs = 8.0
    d = {"track": {"title": "", "artist": "", "album": None, "genres": [], "year": None, "duration": secs, "bpm": None,
                   "manualBPM": None, "keyIndex": None, "sampleRate": 44100, "bitRate": None, "contentType": None,
                   "addedDate": None, "modifiedDate": None},
         "uuid": "", "files": [], "history": [],
         "user": {"playCount": 0, "rating": None, "colorIndex": None, "tags": None, "manualGain": None, "startPoint": None,
                  "hotCues": [], "loops": None, "beatGridEdits": None},
         "analysis": {"beatGrid": {"bpm": 120.0, "analyzedBPM": 120.0, "bpmConfidence": 0.0, "beatsPerBar": 4,
                                   "firstDownBeatIndex": 0, "beats": [i * 0.5 for i in range(17)], "alternateBeats": []},
                      "transientActivation": {"fps": 105.0, "values": [0.0] * int(secs * 105)},
                      "waveform": {"sampleRate": 20.0, "rms": [0] * int(secs * 20), "max": [0] * int(secs * 20)},
                      "spectralColors": {"sampleRate": 4.921875, "channels": [[0] * 40, [0] * 40, [0] * 40]}}}
    c = compact(d)
    c["empty"] = True
    return _page("Single", c)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("export")
    ap.add_argument("-o", "--out", default=None)
    args = ap.parse_args()
    with open(args.export) as f:
        d = json.load(f)
    html = render(d)
    out = args.out or os.path.join(HERE, "viz", os.path.splitext(os.path.basename(args.export))[0] + ".html")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    with open(out, "w") as f:
        f.write(html)
    print(f"{out} ({len(html) // 1024} KB)")


if __name__ == "__main__":
    main()
