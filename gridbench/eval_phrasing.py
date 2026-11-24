#!/usr/bin/env python3
"""Does section finding hold up on Phrase's own grid? The phrasing analysis runs twice per song, on djay's grid and
on Phrase's, and both are scored against the same thing: the times of the user's hot cues on djay's downbeats, as in
phrasing/evaluate.py (test half). Run with phrasing/.venv. Read-only for djay; its feature cache is kept apart."""
import json
import os
import sys
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "phrasing"))

import numpy as np  # noqa: E402

import evaluate as ev  # noqa: E402
import features  # noqa: E402
import segment  # noqa: E402
import track as tr  # noqa: E402

OUT = os.path.join(ROOT, "work", "grid-bench")
features.CACHE = os.path.join(OUT, "feature-cache")
GRIDS = json.load(open(os.path.join(OUT, "grids_bars.json")))


def with_grid(t, g):
    beats, fd, bpb = g["beats"], g["firstDownBeatIndex"], g["beatsPerBar"]
    down = beats[fd::bpb]
    bar = (down[-1] - down[0]) / max(1, len(down) - 1)
    return {**t, "beats": beats, "firstDownBeatIndex": fd, "beatsPerBar": bpb, "barStarts": down,
            "barEnds": down[1:] + [min(t["duration"], down[-1] + bar)], "bpm": g["bpm"]}


def sections(t):
    feats, source, _ = features.bar_features(t, True)
    nov = segment.novelty(feats)
    o, conf = segment.phrase_phase(nov)
    pred = [b for b in segment.segment(nov, o, conf)[:-1] if 0 < b < len(t["barStarts"])]
    return [t["barStarts"][b] for b in pred], source


def one(u):
    try:
        t = tr.load(u)
        if not t:
            return None
        refs = ev.ref_bars(t)
        if not refs or refs[-1] >= len(t["barStarts"]):
            return None
        ref_t = [t["barStarts"][b] for b in refs]
        bar = float(np.median(np.diff(t["barStarts"])))
        d, src = sections(t)
        p, _ = sections(with_grid(t, GRIDS[u]))
        return {"uuid": u, "ref": ref_t, "bar": bar, "djay": d, "phrase": p, "source": src, "clean": GRIDS[u]["barsClean"], "name": t["title"]}
    except Exception as e:  # noqa: BLE001
        return {"uuid": u, "error": f"{type(e).__name__}: {e}"[:200]}


if __name__ == "__main__":
    ids = sorted(u for u in GRIDS if ev.half(u) == "test")
    path = os.path.join(OUT, "phrasing.jsonl")
    done = {json.loads(l)["uuid"] for l in open(path)} if os.path.exists(path) else set()
    todo = [u for u in ids if u not in done]
    print(len(ids), "test-half songs,", len(todo), "to do", flush=True)
    with ProcessPoolExecutor(4) as ex, open(path, "a") as f:
        for n, r in enumerate(ex.map(one, todo, chunksize=2)):
            f.write(json.dumps(r or {"uuid": todo[n], "skip": True}) + "\n")
            f.flush()
            if n % 25 == 0:
                print(n, flush=True)
