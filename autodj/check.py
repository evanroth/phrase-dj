#!/usr/bin/env python3
"""Offline checks for the Auto-DJ planner on your tracks with stems (read-only).

Plans transitions for random pairs with several settings, checks every plan against the rules
(planner.check), and prints a few timelines to read.  Usage: phrasing/.venv/bin/python autodj/check.py [pairs]
"""
import json
import os
import random
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "phrasing"))
sys.path.insert(0, HERE)
import analyze  # noqa: E402
import planner  # noqa: E402

ids = [it["uuid"] for it in json.load(urllib.request.urlopen("http://127.0.0.1:8777/api/library/stems"))["items"]]
tracks = {}
for u in ids:
    r = analyze.analyze(u)
    if r and r.get("barVocals"):
        tracks[u] = planner.Track(r)
print(f"{len(tracks)} tracks with stems and vocals analysed")
random.seed(3)
pairs = [tuple(random.sample(list(tracks), 2)) for _ in range(int(sys.argv[1]) if len(sys.argv) > 1 else 50)]
settings = [{}, {"blendMin": 8, "blendMax": 32, "transitionMax": 64}, {"blendMin": 2, "blendMax": 8, "transitionMax": 16, "playTime": 0.3}, {"transitionMax": 0}]
stats, shown = {}, 0
for k, ps in enumerate(settings):
    ok = bad = none = 0
    styles = {}
    for a, b in pairs:
        o, i = tracks[a], tracks[b]
        pl = planner.plan(o, i, ps)
        if not pl:
            none += 1; continue
        styles[pl["style"]] = styles.get(pl["style"], 0) + 1
        errs = planner.check(pl, o, i, ps)
        if errs:
            bad += 1
            if bad <= 3: print(f"   ✗ {o.title} → {i.title}: {errs}")
        else:
            ok += 1
            if shown < 3 and k < 2:
                shown += 1
                print(f"\n   {o.title} → {i.title} · style {pl['style']}, {pl['lengthBars']} bars, blend {pl['blendBars']} · "
                      f"{o.bpm:.1f}→{i.bpm:.1f} BPM")
                for line in pl["timeline"]: print("     " + line)
    print(f"\nsettings {ps or 'defaults'}: {ok} plans pass every rule, {bad} break one, {none} found no musical plan · styles {styles}")
