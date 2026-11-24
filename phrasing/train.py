#!/usr/bin/env python3
"""Learn how to place section boundaries from the tracks you've edited by hand.

Ground truth: the section starts (and trimmed start / end) you saved in the viewer, per edited track.
Each bar line is scored by boundaries.signals (novelty, phrase grid, hot cues, stems coming in or out,
stem level changes); the weights are fitted to your edits by coordinate search on F1 (a predicted
boundary within ±1 bar of one of yours counts), then saved to META-DATA/phrasing-model.json, which
analyze.py uses for every track.

Honest numbers: each track is also predicted by a model trained on the *other* edited tracks only
(leave one out), and compared with the old method and with the hand-set starting weights.

Usage:  phrasing/.venv/bin/python phrasing/train.py [--dry-run]
"""
import argparse
import datetime
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import analyze  # noqa: E402  (also puts the project root on sys.path)
import boundaries as bd  # noqa: E402
import config  # noqa: E402
import features  # noqa: E402
import label  # noqa: E402
import segment  # noqa: E402
import track as tr  # noqa: E402

OLD = {"nov": 1.0, "grid": 0.45, "cue": 0.0, "event": 0.0, "stemstep": 0.0, "alpha": 0.5, "keep": 99}  # before this change
GRIDS = {"nov": [0.6, 0.8, 1.0, 1.2, 1.5], "grid": [0.2, 0.45, 0.7, 1.0], "cue": [0, 0.3, 0.6, 0.9, 1.2, 1.6],
         "event": [0, 0.15, 0.35, 0.6, 0.9], "stemstep": [0, 0.1, 0.2, 0.4, 0.7], "alpha": [0.3, 0.4, 0.5, 0.6, 0.7, 0.85, 1.0],
         "keep": [0, 0.6, 0.8, 1.0, 1.2, 1.4, 1.7, 2.0, 99]}


def truth_bars(t, uuid):
    """Your boundaries as bar lines (0-based), plus the range you kept (trimmed start / end)."""
    loaded = analyze.load_edits(uuid, t)
    if not loaded:
        return None
    secs, end_gb = loaded
    fd, bpb, n = t["firstDownBeatIndex"], t["beatsPerBar"], len(t["barStarts"])
    to_line = lambda gb: int(round((gb - fd) / bpb))  # a cut on beat 2 belongs to its bar's line, beat 3+ to the next
    lines = sorted({to_line(z["gb"]) for z in secs} | ({to_line(end_gb)} if end_gb is not None else set()))
    lo, hi = to_line(secs[0]["gb"]), (to_line(end_gb) if end_gb is not None else n)
    return {"lines": [b for b in lines if 0 < b < n], "lo": lo, "hi": hi}


def prepare(uuid):
    t = tr.load(uuid)
    if not t:
        return None
    gt = truth_bars(t, uuid)
    if not gt:
        return None
    feats, source, _ = features.bar_features(t, True)
    nov = segment.novelty(feats)
    o, conf = segment.phrase_phase(nov)
    series = label.bar_series(feats)
    S = bd.signals(t, feats, nov, o, conf, series)
    has_stems = "stem_drums" in feats
    return {"uuid": uuid, "title": t["title"], "artist": t["artist"], "feats": feats, "nov": nov, "o": o, "conf": conf,
            "S": S, "E": label.repetition_matrix(feats) if any(k in feats for k in ("mfcc", "bands", "chroma")) else None,
            "gt": gt, "stems": has_stems, "cues": len(bd.cue_bars(t)), "source": source}


def predict(d, w):
    """The pipeline analyze.py runs, boundaries only: segment on the weighted gain, then merge
    same-sounding neighbours except across protected lines."""
    pieces = segment.segment(d["nov"], d["o"], d["conf"], gain=bd.gain(d["S"], w))
    lets = label.letters(d["feats"], pieces, E=d["E"]) if d["E"] is not None else [chr(65 + i) for i in range(len(pieces) - 1)]
    bounds, _, _ = label.merge_repeats(pieces, lets, keep=bd.protected(d["S"], w))
    return bounds


def score(d, w):
    gt = d["gt"]
    pred = [b for b in predict(d, w) if gt["lo"] < b < gt["hi"]]  # outside the part you kept doesn't count
    truth = [b for b in gt["lines"] if gt["lo"] < b < gt["hi"]]
    tp_p = sum(1 for p in pred if any(abs(p - r) <= 1 for r in truth))
    tp_r = sum(1 for r in truth if any(abs(p - r) <= 1 for p in pred))
    exact = sum(1 for r in truth if r in pred)
    P = tp_p / len(pred) if pred else (1.0 if not truth else 0.0)
    R = tp_r / len(truth) if truth else 1.0
    return {"f1": 2 * P * R / (P + R) if P + R else 0.0, "p": P, "r": R, "exact": exact / len(truth) if truth else 1.0,
            "pred": pred, "truth": truth}


def mean_f1(data, w):
    return float(np.mean([score(d, w)["f1"] for d in data])) if data else 0.0


def fit(data, start=None, passes=3):
    """Coordinate search: each weight in turn takes its best grid value, a few passes over all."""
    w = dict(start or bd.DEFAULT)
    best = mean_f1(data, w)
    for _ in range(passes):
        changed = False
        for k, vals in GRIDS.items():
            for v in vals:
                if v == w[k]:
                    continue
                trial = {**w, k: v}
                f = mean_f1(data, trial)
                if f > best + 1e-9:
                    best, w, changed = f, trial, True
        if not changed:
            break
    return w, best


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true", help="report only; don't save the model")
    a = ap.parse_args()
    config.require_drive()
    ids = [os.path.basename(p)[:-5] for p in sorted(glob.glob(os.path.join(config.EDITS_DIR, "*.json")))]
    data = [d for d in map(prepare, ids) if d]
    if len(data) < 3:
        print(f"Only {len(data)} edited track(s) usable; edit a few more first.")
        return
    print(f"{len(data)} tracks you've edited ({sum(d['stems'] for d in data)} with stems, {sum(d['cues'] for d in data)} on-beat cues)\n")

    loo = {}
    for i, d in enumerate(data):
        w, _ = fit(data[:i] + data[i + 1:])
        loo[d["uuid"]] = score(d, w)
    rows = [("Old method", {d["uuid"]: score(d, OLD) for d in data}),
            ("New signals, hand-set weights", {d["uuid"]: score(d, bd.DEFAULT) for d in data}),
            ("Learned from your other edits", loo)]
    print(f"  {'Track':<34}" + "".join(f"{n:>32}" for n, _ in rows))
    for d in data:
        cells = []
        for _, res in rows:
            r = res[d["uuid"]]
            cells.append(f"F1 {r['f1']:.2f} (found {sum(1 for t in r['truth'] if any(abs(p - t) <= 1 for p in r['pred']))}/{len(r['truth'])}, {len(r['pred'])} cuts)")
        print(f"  {(d['title'] or '')[:33]:<34}" + "".join(f"{c:>32}" for c in cells))
    summary = {n: (float(np.mean([r["f1"] for r in res.values()])), float(np.mean([r["exact"] for r in res.values()]))) for n, res in rows}
    print(f"  {'Mean':<34}" + "".join(f"{f'F1 {f:.2f} · exact {e:.0%}':>32}" for f, e in summary.values()))

    w, f_all = fit(data)
    print("\nWeights learned from all edited tracks: " + ", ".join(f"{k} {v:g}" for k, v in w.items()))
    if a.dry_run:
        print("Dry run: model not saved.")
        return
    bd.save_model(w, {"trainedOn": [f"{d['artist']} - {d['title']}" for d in data], "tracks": len(data),
                      "f1Train": round(f_all, 3), "f1LeaveOneOut": round(summary["Learned from your other edits"][0], 3),
                      "f1Old": round(summary["Old method"][0], 3),
                      "updated": datetime.datetime.now().isoformat(timespec="seconds")})
    print(f"Saved {bd.MODEL}")


if __name__ == "__main__":
    main()
