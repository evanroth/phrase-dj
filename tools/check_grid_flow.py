#!/usr/bin/env python3
"""Does a grid edit reach everything built on the grid? On real songs with saved sections and stems, in temporary
folders: djay's data and the real edits are only read, and nothing is written outside the temporary folder.
  phrasing/.venv/bin/python tools/check_grid_flow.py [--songs 3]
"""
import argparse
import glob
import json
import os
import shutil
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "phrasing"), os.path.join(ROOT, "autodj")]

import config  # noqa: E402

REAL_EDITS = config.EDITS_DIR
TMP = tempfile.mkdtemp(prefix="grid-flow-check")
config.GRID_DIR, config.EDITS_DIR = os.path.join(TMP, "grid"), os.path.join(TMP, "edits")
os.makedirs(config.GRID_DIR)
os.makedirs(config.EDITS_DIR)

import analyze  # noqa: E402
import features  # noqa: E402
import grid_edits as ge  # noqa: E402
import service  # noqa: E402
import track as tr  # noqa: E402

analyze.EDITS, features.CACHE, service.DISK = config.EDITS_DIR, os.path.join(TMP, "features"), os.path.join(TMP, "disk")
fails = []


def check(what, ok, detail=""):
    if not ok:
        fails.append(f"{what} {detail}")
    print(f"    {'ok  ' if ok else 'FAIL'} {what} {detail if not ok else ''}", flush=True)


def cut_times(info):
    b, fd, n = info["beats"], info["firstDownBeatIndex"], info["beatsPerBar"]
    return [b[max(0, min(len(b) - 1, fd + (z["startBar"] - 1) * n + (z["startBeat"] - 1)))] for z in info["sections"]]


def song(u):
    shutil.copy(os.path.join(REAL_EDITS, f"{u}.json"), config.EDITS_DIR)
    t0 = time.time()
    _, base = service.get(u)
    base_t = tr.load(u)
    grid = {k: base_t[k] for k in ("beats", "firstDownBeatIndex", "beatsPerBar")}
    print(f"  {base['artist']} - {base['title']}: {len(base['sections'])} saved sections, {base['bars']} bars ({time.time() - t0:.0f} s)", flush=True)
    saved = json.load(open(os.path.join(config.EDITS_DIR, f"{u}.json")))
    saved_t = [z["t"] for z in saved["sections"]]
    b, fd, n = grid["beats"], grid["firstDownBeatIndex"], grid["beatsPerBar"]
    mid = fd + (len(b) - fd) // (2 * n) * n
    cases = {
        "beat 1 moved": {"beatOne": b[fd + 1]},
        "x2": {"tempoFactor": 2},
        "/2": {"tempoFactor": .5},
        "3 beats to a bar": {"beatsPerBar": 3},
        "typed tempo": {"bpm": round(60 / ((b[-1] - b[0]) / (len(b) - 1)) * 1.002, 2), "bpmAt": b[fd]},
        "anchors": {"anchors": [b[mid] + .03, b[mid + 16 * n] - .02]},
    }
    for name, edit in cases.items():
        print(f"   {name}", flush=True)
        t0 = time.time()
        ge.save_edit(u, edit, grid)
        trk, info = service.get(u)
        t = tr.load(u)
        check("helper picked up the edit", info and info["beats"] == t["beats"] and (info["beats"], info["firstDownBeatIndex"], info["beatsPerBar"]) != (base["beats"], base["firstDownBeatIndex"], base["beatsPerBar"]))
        check("bars match the new grid", info["bars"] == len(t["barStarts"]) and all(a < e for a, e in zip(t["barStarts"], t["barEnds"])))
        ibi = (t["beats"][-1] - t["beats"][0]) / (len(t["beats"]) - 1)
        # your sections are still yours, and still at the same places in the music
        kept = analyze.load_edits(u, t)
        check("saved sections kept", bool(kept))
        now = cut_times(info)
        tol = max(ibi * .75, .12)
        # (a cut at or before the first bar stays the song's start: it follows bar 1 when bar 1 moves)
        first_bar = t["barStarts"][0]
        far = [round(s, 2) for s in saved_t if min(abs(s - x) for x in now) > tol and not (s < first_bar and now[0] == first_bar)]
        check("every saved cut within a beat of where it was", not far, f"{far[:6]} tol {tol:.2f}")
        check("stem data lines up", trk.vact is None or len(trk.vact) == info["bars"])
        fx, _, _ = features.bar_features(t, True)
        check("features line up, stems included", all(len(v) == info["bars"] for k, v in fx.items() if getattr(v, "ndim", 1) >= 1) and (any(k.startswith("stem_") for k in fx)))
        print(f"    ({time.time() - t0:.0f} s)", flush=True)
    ge.delete(u)
    _, again = service.get(u)
    check("Reset: exactly as before", json.dumps(again, sort_keys=True, default=str) == json.dumps(base, sort_keys=True, default=str))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--songs", type=int, default=3)
    a = ap.parse_args()
    before = {f: os.path.getmtime(f) for f in glob.glob(os.path.join(REAL_EDITS, "*.json"))}
    ids = sorted(os.path.basename(f)[:-5] for f in before)
    # a spread: the first, middle and last of the songs with saved sections
    pick = [ids[i * (len(ids) - 1) // max(1, a.songs - 1)] for i in range(a.songs)]
    try:
        for u in pick:
            song(u)
        check("real section edits untouched", before == {f: os.path.getmtime(f) for f in glob.glob(os.path.join(REAL_EDITS, "*.json"))})
    finally:
        shutil.rmtree(TMP, True)
    print("\n" + (f"{len(fails)} FAILED:\n  " + "\n  ".join(fails) if fails else "All passed"))
    sys.exit(1 if fails else 0)
