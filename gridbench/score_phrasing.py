#!/usr/bin/env python3
"""Score work/grid-bench/phrasing.jsonl: section starts on djay's grid vs Phrase's, against the same cue times."""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "phrasing")]

import numpy as np  # noqa: E402

import eval_grid as ev  # noqa: E402

truth = ev.truth_all()
rows = [json.loads(l) for l in open(os.path.join(ev.OUT, "phrasing.jsonl"))]
errs = [r for r in rows if "error" in r]
rows = [r for r in rows if "ref" in r]
grids = json.load(open(os.path.join(ev.OUT, "grids_bars.json")))
print(f"{len(rows)} songs with on-beat cues; {len(errs)} errors" + (f", e.g. {errs[0]['error']}" if errs else "") + f"; from audio: {sum(r['source'] == 'audio' for r in rows)}")
for r in rows:
    r["sc"] = ev.score(truth[r["uuid"]], {**grids[r["uuid"]]})


def sc(rs, key):
    H = E = R = P = 0
    dur = 0.0
    for r in rs:
        pred = np.array(sorted(r[key]))
        for c in r["ref"]:
            d = np.abs(pred - c).min() if len(pred) else 1e9
            H += d <= r["bar"] + .07
            E += d <= .25 * r["bar"]
        R += len(r["ref"]); P += len(pred)
        dur += r["bar"] * (r["ref"][-1] / r["bar"])
    return H / R, E / R, R, sum(len(r[key]) for r in rs) / max(len(rs), 1)


def show(label, rs):
    if not rs:
        return
    a, b = sc(rs, "djay"), sc(rs, "phrase")
    print(f"{label:<42}{len(rs):>5} songs {a[2]:>5} cues | djay: hit {a[0]:.0%} exact {a[1]:.0%} ({a[3]:.1f} sections) | Phrase: hit {b[0]:.0%} exact {b[1]:.0%} ({b[3]:.1f} sections)")


show("All", rows)
show("Same tempo as djay", [r for r in rows if r["sc"]["tempo"] == "same"])
show("Same tempo, downbeats agree", [r for r in rows if r["sc"]["phaseOK"]])
show("Same tempo, downbeats disagree", [r for r in rows if r["sc"]["tempo"] == "same" and not r["sc"]["phaseOK"]])
show("Half tempo", [r for r in rows if r["sc"]["tempo"] == "half"])
show("Double tempo", [r for r in rows if r["sc"]["tempo"] == "double"])
show("Other tempo", [r for r in rows if r["sc"]["tempo"] == "other"])
show("Clean bars >= 0.95", [r for r in rows if r["clean"] >= .95])
show("Clean bars < 0.85", [r for r in rows if r["clean"] < .85])
