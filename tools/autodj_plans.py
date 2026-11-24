#!/usr/bin/env python3
"""Real AUTO-MODE plans for tools/autodj_drawcheck.js (read only): pairs of songs with stems within 6% in tempo, planned
with the defaults and with long blends, each with both songs' beat grids as the page gets them.
Usage: phrasing/.venv/bin/python tools/autodj_plans.py out.json [songs=200]"""
import json, os, random, sys, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [os.path.join(HERE, "..", "phrasing"), os.path.join(HERE, "..", "autodj")]
import analyze, planner  # noqa: E402
API = "http://127.0.0.1:8777"
ids = [it["uuid"] for it in json.load(urllib.request.urlopen(f"{API}/api/library/stems"))["items"]]
random.seed(11); ids = random.sample(ids, min(len(ids), int(sys.argv[2]) if len(sys.argv) > 2 else 200))
T = {}
for u in ids:
    r = analyze.analyze(u)
    if r and r.get("barVocals"):
        T[u] = planner.Track(r)
pairs = [(a, b) for a in T for b in T if a != b and abs(T[a].bpm / T[b].bpm - 1) < 0.06]
random.shuffle(pairs)
info, out = {}, []
def grid(u):
    if u not in info:
        j = json.load(urllib.request.urlopen(f"{API}/api/autodj/track/{u}"))
        info[u] = {k: j[k] for k in ("beats", "firstDownBeatIndex", "beatsPerBar", "bpm", "duration", "title")}
    return info[u]
for a, b in pairs:
    for ps in ({}, {"blendMin": 8, "blendMax": 32, "transitionMax": 64}):
        pl = planner.plan(T[a], T[b], ps)
        if pl:
            out.append({"O": grid(a), "I": grid(b), "pl": pl})
    if len(out) >= 240:
        break
json.dump(out, open(sys.argv[1], "w"))
print(len(out), "plans")
