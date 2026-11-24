#!/usr/bin/env python3
"""Benchmark phrasing boundaries against the user's own hot cues.

Reference boundaries: hot cues that sit on a downbeat (cue at bar 1 excluded,
since the track start is always a boundary). A predicted section start within
±1 bar of a cue counts as a hit. Recall is compared with plain grids
(a boundary every 8 or 16 bars), reported at each method's boundary density.

Tracks are split deterministically into tune / test halves by uuid.

Usage:
  phrasing/.venv/bin/python phrasing/evaluate.py                 # extract + report on test half
  phrasing/.venv/bin/python phrasing/evaluate.py --sweep         # tune settings on the tune half
  phrasing/.venv/bin/python phrasing/evaluate.py --limit 200 --workers 6
"""
import argparse
import bisect
import hashlib
import itertools
import os
import sys
from concurrent.futures import ProcessPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import numpy as np  # noqa: E402

import features  # noqa: E402
import segment  # noqa: E402
import track as tr  # noqa: E402


def ref_bars(t):
    beats, fd, bpb = t["beats"], t["firstDownBeatIndex"], t["beatsPerBar"]
    out = set()
    for c in t["cues"]:
        j = bisect.bisect_left(beats, c)
        cand = [x for x in (j - 1, j) if 0 <= x < len(beats)]
        i = min(cand, key=lambda x: abs(beats[x] - c))
        iv = beats[min(i + 1, len(beats) - 1)] - beats[max(i - 1, 0)]
        if abs(beats[i] - c) < 0.08 * iv and (i - fd) % bpb == 0 and i > fd:
            out.add((i - fd) // bpb)
    return sorted(out)


def extract(uuid):
    try:
        t = tr.load(uuid)
        if not t:
            return None
        refs = ref_bars(t)
        if not refs:
            return None
        feats, source, _ = features.bar_features(t, True)
        return {"uuid": uuid, "refs": refs, "nbars": len(t["barStarts"]), "feats": feats, "source": source,
                "name": f"{t['artist']} - {t['title']}"}
    except Exception as e:
        return {"uuid": uuid, "error": f"{type(e).__name__}: {e}"}


def half(uuid):
    return "tune" if int(hashlib.md5(uuid.encode()).hexdigest(), 16) % 2 == 0 else "test"


def score(pred, refs, tol=1):
    pred = sorted(b for b in pred if b > 0)
    hits = sum(1 for r in refs if any(abs(r - p) <= tol for p in pred))
    exact = sum(1 for r in refs if r in pred)
    return hits, exact, len(refs), len(pred)


def run(data, method):
    H = E = R = P = B = 0
    for d in data:
        pred = method(d)
        h, e, r, p = score(pred, d["refs"])
        H += h; E += e; R += r; P += p; B += d["nbars"]
    return {"recall": H / R, "exact": E / R, "barsPerBoundary": B / max(P, 1), "n": len(data)}


def ours(**kw):
    def m(d):
        if "nov" not in d:
            d["nov"] = segment.novelty(d["feats"])
            d["phase"] = segment.phrase_phase(d["nov"])
        o, conf = d["phase"]
        return segment.segment(d["nov"], o, conf, **kw)[:-1]
    return m


def grid(step, use_phase=False):
    def m(d):
        o = 0
        if use_phase:
            if "nov" not in d:
                d["nov"] = segment.novelty(d["feats"])
                d["phase"] = segment.phrase_phase(d["nov"])
            o = d["phase"][0]
        return list(range(o % step, d["nbars"], step))
    return m


def report(data, label):
    print(f"\n{label}: {len(data)} tracks, {sum(len(d['refs']) for d in data)} on-beat cues "
          f"({sum(d['source'] == 'audio' for d in data)} from audio)")
    rows = [("Every 16 bars from bar 1", grid(16)), ("Every 8 bars from bar 1", grid(8)),
            ("Every 8 bars, estimated phase", grid(8, True)), ("Every 4 bars from bar 1", grid(4)),
            ("Phrasing analysis", ours())]
    print(f"  {'Method':<32}{'Hit ±1 bar':>11}{'Exact':>8}{'Bars per boundary':>19}")
    for name, m in rows:
        r = run(data, m)
        print(f"  {name:<32}{r['recall']:>10.0%}{r['exact']:>8.0%}{r['barsPerBoundary']:>19.1f}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--workers", type=int, default=max(2, (os.cpu_count() or 4) - 2))
    ap.add_argument("--sweep", action="store_true")
    a = ap.parse_args()

    ids = sorted(tr.all_uuids())
    if a.limit:
        ids = ids[:a.limit]
    with ProcessPoolExecutor(a.workers) as ex:
        res = list(ex.map(extract, ids, chunksize=4))
    errs = [r for r in res if r and "error" in r]
    data = [r for r in res if r and "error" not in r]
    if errs:
        print(f"{len(errs)} tracks failed, e.g. {errs[0]['uuid']}: {errs[0]['error']}")
    tune = [d for d in data if half(d["uuid"]) == "tune"]
    test = [d for d in data if half(d["uuid"]) == "test"]

    if a.sweep:
        print(f"Sweeping on tune half ({len(tune)} tracks)…")
        best = []
        for alpha, pw in itertools.product([0.3, 0.4, 0.5, 0.6, 0.7, 0.8], [0.2, 0.45, 0.7, 1.0]):
            r = run(tune, ours(alpha=alpha, phase_weight=pw))
            best.append((r["recall"], alpha, pw, r["barsPerBoundary"], r["exact"]))
        print(f"  {'alpha':>6}{'phase w':>9}{'Hit ±1':>8}{'Exact':>7}{'Bars/boundary':>15}")
        for rec, alpha, pw, bpb, ex_ in sorted(best, key=lambda x: (round(x[3]), -x[0])):
            print(f"  {alpha:>6}{pw:>9}{rec:>8.0%}{ex_:>7.0%}{bpb:>15.1f}")
        report(tune, "Tune half")
    else:
        report(test, "Test half")


if __name__ == "__main__":
    main()
