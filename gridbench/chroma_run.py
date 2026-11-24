#!/usr/bin/env python3
"""Save each sampled song's average chroma, so key detectors can be compared without reading audio again."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "phrasing")]

import librosa  # noqa: E402
import numpy as np  # noqa: E402

import audio  # noqa: E402
import eval_grid as ev  # noqa: E402

truth = ev.truth_all()
ids = [u for u in ev.sample_order(truth) if truth[u]["key"] is not None][:400]
path = os.path.join(ev.OUT, "chroma.jsonl")
done = {json.loads(l)["uuid"] for l in open(path)} if os.path.exists(path) else set()
print(len(ids), "songs,", len(done), "done", flush=True)
with open(path, "a") as f:
    for n, u in enumerate(ids):
        if u in done:
            continue
        try:
            y = audio.load(truth[u]["file"])
            sr = audio.SR
            tune = float(librosa.estimate_tuning(y=y, sr=sr))
            c = librosa.feature.chroma_cqt(y=y, sr=sr, tuning=tune, hop_length=2048, n_octaves=6, fmin=librosa.note_to_hz("C2"))
            loud = c.sum(axis=0)
            full = c.mean(axis=1)
            weighted = (c * loud).sum(axis=1) / max(loud.sum(), 1e-9)
            bass = librosa.feature.chroma_cqt(y=y, sr=sr, tuning=tune, hop_length=2048, n_octaves=2, fmin=librosa.note_to_hz("C1")).mean(axis=1)
            f.write(json.dumps({"uuid": u, "full": full.round(5).tolist(), "weighted": weighted.round(5).tolist(), "bass": bass.round(5).tolist()}) + "\n")
        except Exception as e:  # noqa: BLE001
            f.write(json.dumps({"uuid": u, "error": str(e)[:200]}) + "\n")
        f.flush()
        if n % 25 == 0:
            print(n, flush=True)
