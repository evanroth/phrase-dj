#!/usr/bin/env python3
"""Compare key detectors on work/grid-bench/chroma.jsonl against djay's key. The learned template is scored only on
songs it did not learn from (two folds)."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "phrasing")]

import numpy as np  # noqa: E402

import eval_grid as ev  # noqa: E402
import phrase_grid as pg  # noqa: E402

truth = ev.truth_all()
rows = [json.loads(l) for l in open(os.path.join(ev.OUT, "chroma.jsonl"))]
rows = [r for r in rows if "error" not in r]
print(len(rows), "songs")
P = {
    "Krumhansl": (pg.MAJOR, pg.MINOR),
    "Temperley": ([.748, .060, .488, .082, .670, .460, .096, .715, .104, .366, .057, .400], [.712, .084, .474, .618, .049, .460, .105, .747, .404, .067, .133, .330]),
    "Albrecht-Shanahan": ([.238, .006, .111, .006, .137, .094, .016, .214, .009, .080, .008, .081], [.220, .006, .104, .123, .019, .103, .012, .214, .062, .022, .061, .052]),
    "Shaath": ([6.6, 2.0, 3.5, 2.3, 4.6, 4.0, 2.5, 5.2, 2.4, 3.7, 2.3, 3.4], [6.5, 2.7, 3.5, 5.4, 2.6, 3.5, 2.5, 5.2, 4.0, 2.7, 4.3, 3.2]),
}


def z(v):
    v = np.asarray(v, float)
    return (v - v.mean()) / (v.std() + 1e-9)


def predict(ch, prof):
    ch = z(ch)
    best = max(((float(np.dot(ch, np.roll(z(p), t))), m, t) for m, p in ((True, prof[0]), (False, prof[1])) for t in range(12)))
    return pg.djay_key(best[1], best[2])


def tonic_of(k):
    """djay's index -> (major, tonic)."""
    return (True, k >> 1) if not k & 1 else (False, ((k >> 1) - 3) % 12)


def result(preds, label):
    ok = [p == truth[r["uuid"]]["key"] for r, p in preds]
    close = [ev.close_key(p, truth[r["uuid"]]["key"]) for r, p in preds]
    same_pc = [p >> 1 == truth[r["uuid"]]["key"] >> 1 for r, p in preds]
    print(f"  {label:<38} exact {np.mean(ok):.1%}  major/minor pair right {np.mean(same_pc):.1%}  mix-safe {np.mean(close):.1%}")


def feat(r, kind):
    return np.array(r[kind]) if kind != "both" else z(r["weighted"]) + .5 * z(r["bass"])


for kind in ("full", "weighted", "bass", "both"):
    print(kind)
    for name, prof in P.items():
        result([(r, predict(feat(r, kind), prof)) for r in rows], name)
    # learned from djay's keys, cross-validated
    preds = []
    for fold in (0, 1):
        tr_ = [r for i, r in enumerate(rows) if i % 2 == fold]
        te = [r for i, r in enumerate(rows) if i % 2 != fold]
        maj, mnr = [], []
        for r in tr_:
            m, t = tonic_of(truth[r["uuid"]]["key"])
            (maj if m else mnr).append(np.roll(z(feat(r, kind)), -t))
        prof = (np.mean(maj, axis=0), np.mean(mnr, axis=0))
        preds += [(r, predict(feat(r, kind), prof)) for r in te]
    result(preds, f"learned ({len(maj)} major, {len(mnr)} minor)")
keys = [truth[r["uuid"]]["key"] for r in rows]
print("share of songs djay calls minor:", f"{np.mean([k & 1 for k in keys]):.0%}")
