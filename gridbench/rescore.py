#!/usr/bin/env python3
"""Rescore saved Beat This! results without rerunning the model: how each conversion to a grid compares with djay's
grid and with the user's hot cues, and whether the app could tell when its grid is unsafe. Read-only."""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "phrasing")]

import numpy as np  # noqa: E402

import eval_grid as ev  # noqa: E402
import phrase_grid as pg  # noqa: E402

truth = ev.truth_all()
rs = [json.loads(l) for l in open(os.path.join(ev.OUT, "results_final0.jsonl"))]
rs = [r for r in rs if "error" not in r and r["uuid"] in truth and len(r["beats"]) >= 8]


def scored(get):
    return [{**ev.score(truth[r["uuid"]], {**r, **get(r)}), "g": get(r), "uuid": r["uuid"], "r": r} for r in rs]


def summary(label, rows):
    same = [x for x in rows if x["tempo"] == "same"]
    on = sum(x["djayOn1"] for x in rows)
    print(f"\n== {label}: {len(rows)} songs")
    print(f"  tempo: " + ", ".join(f"{k} {np.mean([x['tempo'] == k for x in rows]):.1%}" for k in ("same", "half", "double", "other")))
    print(f"  all songs phase>=80%: {np.mean([x['phaseOK'] for x in rows]):.1%}; same-tempo songs ({len(same)}): {np.mean([x['phaseOK'] for x in same]):.1%}")
    print(f"  hand-fixed songs phase>=80%: {np.mean([x['phaseOK'] for x in rows if x['edited']]):.1%}; steady tempo: {np.mean([x['phaseOK'] for x in rows if not x['varying']]):.1%}")
    print(f"  hot cues on djay's 1 also on Phrase's 1: {sum(x['phraseOn1_70'] for x in rows) / on:.1%}")


single = scored(lambda r: {})
bars = scored(lambda r: pg.to_grid_bars(r["beats"], r["rawDownbeats"]))
summary("single phase (as benchmarked)", single)
summary("built from downbeats", bars)

print("\n== Could the app know when not to trust a grid? (built from downbeats, all songs)")
print("   'right' = same tempo as djay and >=80% of downbeats agree; 'half ok' = half tempo with downbeats on djay's")
for lo, hi in ((0, .5), (.5, .7), (.7, .85), (.85, .95), (.95, 1.01)):
    b = [x for x in bars if lo <= x["g"]["barsClean"] < hi]
    if b:
        hk = np.mean([x["tempo"] == "half" and x["dbShare"] >= .8 for x in b])
        print(f"  clean bars {lo:.2f}-{hi:.2f}: {len(b):4} songs, right {np.mean([x['phaseOK'] for x in b]):.0%}, half ok {hk:.0%}")
for name, rows, conf in (("downbeat chain", bars, lambda x: x["g"]["barsClean"]), ("phase vote", single, lambda x: x["r"]["phaseShare"])):
    for th in (.7, .8, .9, .95):
        b = [x for x in rows if conf(x) >= th]
        print(f"  {name} confidence>={th}: covers {len(b) / len(rows):.0%} of songs; right {np.mean([x['phaseOK'] for x in b]):.0%}; right or half ok {np.mean([x['phaseOK'] or (x['tempo'] == 'half' and x['dbShare'] >= .8) for x in b]):.0%}")

print("\n== Who is right when they disagree? Same tempo, not agreeing, 2+ cues on a beat (built from downbeats)")


def beat_vote(beats, fd, bpb, cues):
    on = tot = 0
    for c in cues:
        i = int(np.argmin(np.abs(beats - c)))
        if abs(beats[i] - c) <= .05:
            tot += 1
            on += (i - fd) % bpb == 0
    return on, tot


win = collections.Counter()
for x in bars:
    t = truth[x["uuid"]]
    if x["tempo"] != "same" or x["phaseOK"]:
        continue
    g = x["g"]
    d_on, d_tot = beat_vote(np.array(t["beats"]), t["fd"], t["bpb"], t["cues"])
    p_on, p_tot = beat_vote(np.array(g["beats"]), g["firstDownBeatIndex"], g["beatsPerBar"], t["cues"])
    if d_tot < 2 or p_tot < 2:
        win["too few cues"] += 1
    else:
        a, b = d_on / d_tot, p_on / p_tot
        win["djay" if a > b + .1 else "Phrase" if b > a + .1 else "tie"] += 1
print(" ", dict(win))

print("\n== Doubling slow tempos? Phrase BPM under 80 (built from downbeats)")
slow = [x for x in bars if x["g"]["bpm"] and x["g"]["bpm"] < 80]
print(f"  {len(slow)} songs: " + ", ".join(f"{k} {np.mean([x['tempo'] == k for x in slow]):.0%}" for k in ("same", "half", "double", "other")))
json.dump({x["uuid"]: {k: x["g"][k] for k in ("beats", "firstDownBeatIndex", "beatsPerBar", "bpm", "barsClean")} for x in bars},
          open(os.path.join(ev.OUT, "grids_bars.json"), "w"))
