#!/usr/bin/env python3
"""How much hand-fixing would Phrase's grids need? Applies the editor's actions to each saved grid (built from the
model's downbeats) until it agrees with djay's: beat 1, x2 / /2, bar length, then anchors. Read-only."""
import collections
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "phrasing"), os.path.dirname(HERE)]

import numpy as np  # noqa: E402

import djay_grid  # noqa: E402
import eval_grid as ev  # noqa: E402

truth = ev.truth_all()
grids = json.load(open(os.path.join(ev.OUT, "grids_bars.json")))


def ok(t, beats, fd, bpb):
    rb, eb = np.array(t["beats"]), np.array(beats)
    if len(eb) < 8 or not abs(np.median(np.diff(eb)) / np.median(np.diff(rb)) - 1) < .03:
        return False
    rd, ed = rb[t["fd"]::t["bpb"]], eb[fd::bpb]
    if len(rd) < 2 or len(ed) < 2:
        return False
    lo, hi = max(rd[0], ed[0]) - .07, min(rd[-1], ed[-1]) + .07
    return ev.within(rd, ed[(ed >= lo) & (ed <= hi)], .07) >= .8


def tempo_variants(b, fd):
    arr = np.array(b)
    yield "as is", list(b), fd, 0
    yield "x2", list(np.sort(np.r_[arr, (arr[1:] + arr[:-1]) / 2])), fd * 2, 1
    yield "/2", list(arr[fd % 2::2]), (fd - fd % 2) // 2, 1


def best(t, g):
    """The fewest non-anchor actions that make the grid agree, or None; plus the tempo-fixed beats to anchor."""
    found = None
    for name, b, fd, c in tempo_variants(g["beats"], g["firstDownBeatIndex"]):
        for bpb in (g["beatsPerBar"], 7 - g["beatsPerBar"]):
            c2 = c + (bpb != g["beatsPerBar"])
            for off in range(bpb):
                cost = c2 + (off != 0)
                if ok(t, b, (fd + off) % bpb, bpb) and (found is None or cost < found[0]):
                    found = (cost, name, bpb != g["beatsPerBar"], off != 0)
    return found


def with_anchors(t, g):
    """Anchors where the bar phase against djay's downbeats changes: the fewest found by walking the song."""
    for name, b, _fd, c in tempo_variants(g["beats"], g["firstDownBeatIndex"]):
        arr = np.array(b)
        if not abs(np.median(np.diff(arr)) / np.median(np.diff(t["beats"])) - 1) < .03:
            continue
        bpb = t["bpb"]
        td = np.array(t["beats"][t["fd"]::bpb])
        idx = np.clip(np.searchsorted(arr, td), 1, len(arr) - 1)
        idx = np.where(np.abs(arr[idx - 1] - td) < np.abs(arr[idx] - td), idx - 1, idx)
        markers, phase, i, runs = [], None, 0, list(idx % bpb)
        while i < len(runs):
            j = i
            while j + 1 < len(runs) and runs[j + 1] == runs[i]:
                j += 1
            if j - i + 1 >= 4 and runs[i] != phase:
                markers.append(float(td[i]))
                phase = runs[i]
            i = j + 1
        if markers:
            laid = djay_grid._with_markers(list(b), bpb, markers)
            if laid and ok(t, laid[0], laid[1], bpb):
                return len(markers), c
    return None


tally, anchors = collections.Counter(), []
kinds = collections.Counter()
for u, g in grids.items():
    if len(g["beats"]) < 8:
        continue
    t = truth[u]
    f = best(t, g)
    if f:
        tally[f[0]] += 1
        kinds[("x2 or /2 " if f[1] != "as is" else "") + ("bar length " if f[2] else "") + ("beat 1" if f[3] else "") or "nothing"] += 1
    else:
        a = with_anchors(t, g)
        if a:
            tally["anchors"] += 1
            anchors.append(a[0])
        else:
            tally["not fixed"] += 1
n = sum(tally.values())
print(n, "songs")
for k, v in sorted(tally.items(), key=str):
    print(f"  {k}: {v} ({v / n:.1%})")
print("which:", {k: f"{v / n:.1%}" for k, v in kinds.most_common()})
if anchors:
    a = np.array(anchors)
    print(f"anchors needed: median {np.median(a):.0f}, 75th {np.percentile(a, 75):.0f}, 95th {np.percentile(a, 95):.0f}, at most 3: {(a <= 3).mean():.0%}")

# The songs nothing fixed: why?
print("\nNot fixed: why")
why = collections.Counter()
shares = []
for u, g in grids.items():
    if len(g["beats"]) < 8:
        continue
    t = truth[u]
    if best(t, g) or with_anchors(t, g):
        continue
    r = ev.score(t, g)
    rb = np.array(t["beats"])
    # does a straight whole-grid nudge solve it, at any tempo factor?
    solved = False
    for name, b, fd, c in tempo_variants(g["beats"], g["firstDownBeatIndex"]):
        b = np.array(b)
        for off_ms in range(-120, 121, 20):
            for ph in range(g["beatsPerBar"]):
                if ok(t, b + off_ms / 1000, (fd + ph) % g["beatsPerBar"], g["beatsPerBar"]):
                    solved = True
    ratio = float(np.median(np.diff(g["beats"])) / np.median(np.diff(rb)))
    near = min(abs(ratio - x) for x in (1, 2, .5))
    if solved:
        why["a whole-grid nudge fixes it"] += 1
    elif near >= .06:
        why["tempo not 1x, 2x or 1/2x djay's (e.g. triplet feel, 3/4)"] += 1
    elif r["varying"]:
        why["tempo moves in djay's grid"] += 1
    elif r["beatF"] < .8:
        why["beats themselves disagree"] += 1
    else:
        why["steady, beats agree, downbeats still mixed"] += 1
    shares.append(r["dbShare"])
print(" ", dict(why), "median downbeat share", f"{np.median(shares):.0%}")
