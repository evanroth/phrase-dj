#!/usr/bin/env python3
"""Simulate an Auto-DJ set offline (read-only; history is kept in memory, not saved).
Usage: phrasing/.venv/bin/python autodj/simulate.py [songs] [first-track-uuid] [key range]"""
import json
import os
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "phrasing"))
sys.path.insert(0, HERE)
import analyze  # noqa: E402
import choose  # noqa: E402
import planner  # noqa: E402

items = json.load(urllib.request.urlopen("http://127.0.0.1:8777/api/library/stems"))["items"]
keys = {it["uuid"]: it.get("key") for it in items}
tracks = {}
for it in items:
    r = analyze.analyze(it["uuid"])
    if r and r.get("barVocals"):
        tracks[it["uuid"]] = planner.Track(r)
n = int(sys.argv[1]) if len(sys.argv) > 1 else 12
if not tracks:
    sys.exit("No tracks with vocal analysis are available.")
if len(sys.argv) > 2 and sys.argv[2]:
    if sys.argv[2] not in tracks:
        sys.exit(f"No track with vocal analysis for UUID {sys.argv[2]}.")
    cur = tracks[sys.argv[2]]
else:
    cur = max(tracks.values(), key=lambda t: sum(1 for x in tracks.values() if abs(x.bpm / t.bpm - 1) <= 0.05))
h = {"round": 1, "played": {}}
choose.record_play(h, cur.uuid, 0, 0)
def key_note(pl):
    k = pl.get("key") or {}
    if k.get("in"):
        return f" · key: in {k['in']:+d} (match {k['base']}→{k['score']})"
    if k.get("outMusic") is not None:
        return f" · key: out music {k['outMusic']:+d} (match {k['base']}→{k['score']})"
    return f" · key match {k.get('score')}"


cam = lambda u: "".join(map(str, choose.camelot(keys.get(u)) or ("?",)))
print(f"Start: {cur.title} · {cur.bpm:.1f} BPM · {cam(cur.uuid)}")
at = 0  # the bar the current song came in at (its plan can't start before it)
shift = {"music": 0, "vocals": 0}  # the current song's key change (semitones)
kr = int(sys.argv[3]) if len(sys.argv) > 3 else 2
for k in range(n):
    got = choose.choose_next(cur, tracks, h, {"minBar": at + 8, "oShift": shift, "keyRange": kr}, key_of=lambda t: keys.get(t.uuid))
    if not got:
        print("   no next song fits the BPM range"); break
    nxt, pl = got
    errs = planner.check(pl, cur, nxt)
    print(f"{k + 1:>2}. → {nxt.title[:38]:<38} {nxt.bpm:6.1f} BPM ({(nxt.bpm / cur.bpm - 1) * 100:+.1f}%) {cam(nxt.uuid):>3} · style {pl['style']} at "
          f"{cur.title[:20]} bar {pl['startOBar'] + 1} ({(pl['startOBar']) / cur.bars:.0%}), {pl['lengthBars']} bars, in at its bar {pl['inEntryBar'] + 1}, phrases {pl['align']['matched']}/{pl['align']['points']}{key_note(pl)}{'' if not errs else ' · RULES: ' + str(errs)}")
    choose.record_play(h, nxt.uuid, pl["inEntryBar"], pl["startOBar"])
    cur, at = nxt, pl["inBarAtEnd"]
    shift = {"music": pl["key"]["in"], "vocals": pl["key"]["in"]}
