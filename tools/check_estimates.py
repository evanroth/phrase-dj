#!/usr/bin/env python3
"""Phrase's estimate is used for a song with no djay grid, or one you edited on the estimate, and, with Settings ▸ Use djay
Pro's beat grids off, wherever there is one. Standard library only; everything here is in a temporary folder.
Run: python3 tools/check_estimates.py"""
import copy
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import config  # noqa: E402
import grid_edits  # noqa: E402
import phrase_grids  # noqa: E402

tmp = tempfile.mkdtemp()
phrase_grids.DIR = os.path.join(tmp, "phrase-grids")
config.GRID_DIR = os.path.join(tmp, "grid-edits")
config.makedirs_on_drive = lambda p: os.makedirs(p, exist_ok=True)
config.SETTINGS["grids"] = {"useDjay": True, "algorithm": "hybrid"}   # (the defaults, whatever this Mac's settings say)
U = "a" * 32
EST = {"beats": [i * .5 for i in range(40)], "firstDownBeatIndex": 2, "beatsPerBar": 4, "bpm": 120.0, "key": 7, "keyMargin": .1,
       "phaseShare": .9, "barsClean": .8, "model": "beat_this-final0"}
DJAY = {"beats": [.1 + i * .6 for i in range(40)], "firstDownBeatIndex": 1, "beatsPerBar": 4, "bpm": 100.0}
fails = 0


def ok(name, v):
    global fails
    print(("ok   " if v else "FAIL ") + name)
    fails += not v


ok("nothing saved: no grid stays no grid", grid_edits.apply(U, {}) == {})
d = copy.deepcopy(DJAY)
ok("nothing saved: djay's grid untouched", grid_edits.apply(U, d) == DJAY)
phrase_grids.save(U, EST)
g = grid_edits.apply(U, {})
ok("no djay grid: the estimate is used", g["beats"] == EST["beats"] and g["firstDownBeatIndex"] == 2 and g["bpm"] == 120.0 and g["estimate"]["key"] == 7)
d = copy.deepcopy(DJAY)
ok("a djay grid: the estimate is ignored, the grid identical", grid_edits.apply(U, d) == DJAY)
ok("the song lists see it, without its beats", "beats" not in phrase_grids.summaries()[U] and phrase_grids.summaries()[U]["bpm"] == 120.0)
base = grid_edits.base_estimate(U, {})
grid_edits.save_edit(U, {"tempoFactor": 2}, base)
ok("an edit on the estimate says so", json.load(open(os.path.join(config.GRID_DIR, U + ".json")))["baseSource"] == "phrase")
g = grid_edits.apply(U, {})
ok("the edit applies to the estimate", len(g["beats"]) == 79 and g["bpm"] == 240.0 and g["gridEdit"]["baseChanged"] is False)
d = copy.deepcopy(DJAY)
g = grid_edits.apply(U, d)
ok("djay analyses it later: your edit stays on the estimate", len(g["beats"]) == 79 and g["bpm"] == 240.0)
grid_edits.delete(U) if False else os.remove(os.path.join(config.GRID_DIR, U + ".json"))
d = copy.deepcopy(DJAY)
ok("the edit removed: djay's grid", grid_edits.apply(U, d) == DJAY)
grid_edits.save_edit(U, {"tempoFactor": 2}, DJAY)
d = copy.deepcopy(DJAY)
g = grid_edits.apply(U, d)
ok("an edit on djay's grid stays on djay's grid", "baseSource" not in json.load(open(os.path.join(config.GRID_DIR, U + ".json"))) and g["bpm"] == 200.0 and "estimate" not in g)
open(phrase_grids._path("b" * 32), "w").write("{not json")
ok("a damaged estimate is no estimate", grid_edits.apply("b" * 32, {}) == {})
LATE = {**DJAY, "firstDownBeatIndex": 6, "alternateBeats": [1.0], "isStraightGrid": True}   # (beats finer than an edit rounds to; beat 1 past the first bar)
grid_edits.save_edit("c" * 32, {"confirmed": True}, LATE)
g = grid_edits.apply("c" * 32, copy.deepcopy(LATE))
ok("confirming changes no beat, bar or tempo", all(g[k] == LATE[k] for k in LATE) and g["gridEdit"]["confirmed"])
grid_edits.save_edit("d" * 32, {"confirmed": True}, grid_edits.base_estimate("d" * 32, {}))
phrase_grids.save("d" * 32, EST)
g = grid_edits.apply("d" * 32, {})
ok("confirming an estimate keeps it the estimate", g["beats"] == EST["beats"] and g["firstDownBeatIndex"] == 2 and g["estimate"]["key"] == 7 and g["gridEdit"]["confirmed"])
config.SETTINGS["grids"]["useDjay"] = False   # Settings ▸ Use djay Pro's beat grids: off
E = "e" * 32
ok("Phrase's grids preferred, no estimate yet: djay's grid is the fallback", grid_edits.apply(E, copy.deepcopy(DJAY)) == DJAY)
phrase_grids.save(E, EST)
g = grid_edits.apply(E, copy.deepcopy(DJAY))
ok("Phrase's grids preferred: the estimate replaces djay's grid", g["beats"] == EST["beats"] and g["bpm"] == 120.0 and g["estimate"]["key"] == 7)
g = grid_edits.apply(U, copy.deepcopy(DJAY))
ok("Phrase's grids preferred: an edit made on djay's grid keeps djay's grid", g["bpm"] == 200.0 and "estimate" not in g)
config.SETTINGS["grids"]["useDjay"] = True
ok("djay's grids preferred again: djay's grid", grid_edits.apply(E, copy.deepcopy(DJAY)) == DJAY)
print("all passed" if not fails else f"{fails} FAILED")
sys.exit(bool(fails))
