#!/usr/bin/env python3
"""djay 6's beat grid, worked out from what djay Pro 6 keeps readable (djay_hints.py), and where it's kept and used
(phrase_grids.set_djay6, grid_edits.grid_source). On made-up songs; standard library only; everything written is in a
temporary folder. Run: python3 tools/check_djay_hints.py"""
import copy
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import config  # noqa: E402
import djay_hints as H  # noqa: E402
import grid_edits  # noqa: E402
import phrase_grids  # noqa: E402

scratch = tempfile.TemporaryDirectory()
phrase_grids.DIR = os.path.join(scratch.name, "phrase-grids")
config.GRID_DIR = os.path.join(scratch.name, "grid-edits")
config.DRIVE = None
config.SETTINGS["grids"] = {"useDjay": True, "algorithm": "hybrid"}   # (the defaults, whatever this Mac's settings say)
fails = 0


def ok(name, v):
    global fails
    print(("ok   " if v else "FAIL ") + name)
    fails += not v


BPM, T = 124.0, 60 / 124.0
START = 0.5 + 8 * T   # the Magic start cue: beat 9 of a grid whose first beat is at 0.5 s


def cue(t, name=None, n=1, color=True, end=-1.0):
    c = {"time": t, "endTime": end, "number": n}
    if name:
        c["comment"] = name
    if color:
        c["colorIndex"] = 10
    return c


def song(cues=(), start=START, bpm=BPM, straight=None, edits=None, magic=True, loops=()):
    local = {"magicStartCueTime": start} if start is not None else {}
    if magic:
        local["magicCuePointsRevision"] = 6
    an = {"bpm": bpm, **({"isStraightGrid": straight} if straight is not None else {})}
    ud = {"cuePoints": list(cues), **({"magicCuePointsSuperseded": True} if magic else {}),
          **({"beatGridEdits": edits} if edits else {}), **({"loopRegions": list(loops)} if loops else {})}
    return H.collect(local, an, ud, 300.0)


def bar(n):   # the time of bar n's beat 1 (bar 0 at the start cue)
    return START + 4 * n * T


def is_downbeat(block, t, tol=0.002):
    beats, fd, bpb = block["beats"], block["firstDownBeatIndex"], block["beatsPerBar"]
    return any(abs(b - t) <= tol for b in beats[fd::bpb])


# ---- collect: what counts, and how much
ev = song([cue(bar(8), "Chorus"), cue(bar(16), "Verse", color=False), cue(bar(24), "Verse 2"), cue(bar(4) + 0.3, None),
           cue(bar(12), "1"), cue(bar(20), "Drop", end=bar(20) + 16 * T)],
          edits={"firstDownbeatPosition": bar(2), "downbeatMarkers": [{"position": bar(30)}], "nrOfBeatShift": 0})
by = {round(p["t"], 3): p for p in ev["points"]}
ok("the Magic start cue is an exact downbeat", by[round(START, 3)]["src"] == "start" and by[round(START, 3)]["exact"])
ok("a Magic Cue named for a section is an exact downbeat", by[round(bar(8), 3)]["src"] == "magic" and by[round(bar(8), 3)]["exact"])
ok("a Magic Cue with no colour (djay 6 before 6.0.2) still is", by[round(bar(16), 3)]["src"] == "magic")
ok("a cue you named yourself (\"Verse 2\") is only a vote", by[round(bar(24), 3)]["src"] == "cue" and not by[round(bar(24), 3)]["exact"])
ok("a cue named \"1\" is an exact downbeat", by[round(bar(12), 3)]["src"] == "hint" and by[round(bar(12), 3)]["exact"])
ok("a saved loop is a beat with its length", by[round(bar(20), 3)]["kind"] == "beat" and abs(by[round(bar(20), 3)]["len"] - 16 * T) < 1e-3)
ok("djay 6 grid edits are exact downbeats", by[round(bar(2), 3)]["src"] == "edit" and by[round(bar(30), 3)]["src"] == "marker")
no_magic = song([cue(bar(8), "Chorus")], magic=False)
ok("with no Magic Cue Points on the song, a section name is only a vote", no_magic["points"][-1]["src"] == "cue")
ok("a song djay 6 hasn't analysed has no evidence", H.collect(None, {"bpm": 120}, {}) is None)
ok("the evidence has a signature that changes with it", H.sig(ev) != H.sig(song([cue(bar(8), "Chorus")])))

# ---- rebuilt: the start cue and Magic Cues whole bars apart at djay's BPM
steady = song([cue(bar(8), "Chorus"), cue(bar(16), "Verse"), cue(bar(32), "Outro")])
b = H.solve(steady)
ok("steady song: rebuilt at djay's BPM", b and b["how"] == "rebuilt" and abs(b["bpm"] - BPM) < 1e-6)
ok("rebuilt: every Magic Cue lands on beat 1", b and all(is_downbeat(b, bar(n)) for n in (0, 8, 16, 32)))
ok("rebuilt: evenly spaced, from the start of the song", b and b["beats"][0] < T and max(abs(y - x - T) for x, y in zip(b["beats"], b["beats"][1:])) < 1e-4)
ok("rebuilt: the worst point is off by under a millisecond", b and b["worstMs"] < 1)
ok("rebuilt: says so in one line", "rebuilt at 124.00 BPM" in H.describe(b))
ok("one start cue alone: no rebuild, unless djay says the grid is straight",
   H.solve(song([])) is None and (H.solve(song([], straight=True)) or {}).get("how") == "rebuilt")
half = song([cue(bar(8) + 2 * T, "Chorus"), cue(bar(16) + 2 * T, "Verse"), cue(bar(24) + 2 * T, "Drop")])
b = H.solve(half)
ok("bar phase: three Magic Cues outvote the start cue two beats off", b and is_downbeat(b, bar(8) + 2 * T) and not is_downbeat(b, START))

# ---- a tempo that moves: no rebuild; Phrase DJ's estimate pinned instead
drift = [START + i * T * (1 + 0.0001 * i) for i in range(0, 400)]   # (the song slows: 2% by the middle, 4% by the end)
moving = song([cue(drift[64], "Chorus"), cue(drift[128], "Verse"), cue(drift[256], "Outro")])
ok("moving tempo, no estimate: no grid yet (no constant grid fits)", H.solve(moving) is None)
raw = {"beats": [0.5 + i * T for i in range(8)] + [d + 0.012 for d in drift], "firstDownBeatIndex": 1, "beatsPerBar": 4}
b = H.solve(moving, raw)
ok("moving tempo, with an estimate: pinned", b and b["how"] == "pinned")
ok("pinned: djay's points are beat 1", b and all(is_downbeat(b, drift[i], tol=0.0125) for i in (0, 64, 128, 256)))
ok("pinned: beats within 30 ms of djay's points stay where the estimate put them",
   b and all(abs(x - y) < 1e-4 for x, y in zip(b["beats"], raw["beats"])))
far = {**raw, "beats": [x + 0.05 for x in raw["beats"]]}
b = H.solve(moving, far)
ok("pinned: an estimate 50 ms off is moved onto djay's points", b and all(is_downbeat(b, drift[i]) for i in (0, 64, 128, 256)))
off_bar = song([cue(drift[64], "Chorus"), cue(drift[128], "Verse"), cue(drift[258], "Outro")])
b = H.solve(off_bar, raw)
ok("pinned: a point not whole bars from the rest is left out", b and any(q["used"] == "dropped" for q in b["points"])
   and len(b["beats"]) == len(raw["beats"]))

# ---- the estimate's tempo octave and downbeat
grid = [0.5 + i * T for i in range(400)]
dbl = {"beats": sorted(grid + [x + T / 2 for x in grid]), "firstDownBeatIndex": 0, "beatsPerBar": 4}
b = H.solve(song([], straight=False), dbl)
ok("a double-time estimate is halved to djay's BPM", b and b.get("octave") == 2 and abs(H._median_step(b["beats"]) - T) < 1e-3)
ok("... keeping the half djay's start cue sits on, as beat 1", b and b["how"] == "pinned" and is_downbeat(b, START))
dbl_off = {**dbl, "beats": [x + T / 2 for x in dbl["beats"]]}
b = H.solve(song([], straight=False), dbl_off)
ok("... whichever half that is", b and is_downbeat(b, START) and abs(H._median_step(b["beats"]) - T) < 1e-3)
slow = {"beats": grid[::2], "firstDownBeatIndex": 0, "beatsPerBar": 4}
b = H.solve(song([], start=None), slow)
ok("a half-time estimate is doubled to djay's BPM (BPM alone)", b and b["how"] == "octave" and abs(H._median_step(b["beats"]) - T) < 1e-3)
wrong = {"beats": grid, "firstDownBeatIndex": 2, "beatsPerBar": 4}
b = H.solve(song([cue(grid[17], "mine"), cue(grid[33], "mine 2"), cue(grid[49])], start=None), wrong)
ok("no exact point: your hot cues vote the estimate's downbeat", b and b["how"] == "voted" and b["firstDownBeatIndex"] == 1)
ok("nothing to change: no grid", H.solve(song([], start=None), {"beats": grid, "firstDownBeatIndex": 0, "beatsPerBar": 4}) is None)
three = {"beats": [0.5 + i * T * 2 / 3 for i in range(600)], "firstDownBeatIndex": 0, "beatsPerBar": 4}
b = H.solve(song([cue(bar(8), "Chorus")], straight=False), three)
ok("a 3:2 estimate: rebuilt from djay's points instead", b and b["how"] == "rebuilt" and is_downbeat(b, bar(8)))

# ---- kept beside the estimate, and used where it wins
U, V = "a" * 32, "b" * 32
est = {"beats": grid, "firstDownBeatIndex": 2, "beatsPerBar": 4, "bpm": 124.0, "key": 3, "model": "beat_this-final0", "algorithm": "hybrid"}
phrase_grids.save(U, est)
blk = H.solve(steady, est)
phrase_grids.set_djay6(U, blk, "t", "a")
six, raw2 = phrase_grids.load_djay6(U)
ok("saved beside the estimate, both read back", six and six["how"] == "rebuilt" and raw2 and raw2["beats"] == grid)
ok("the song lists see both, without beats", "beats" not in phrase_grids.djay6_summaries()[U] and phrase_grids.summaries()[U]["bpm"] == 124.0)
phrase_grids.save(U, {**est, "beats": [x + .1 for x in grid]})
ok("a new estimate keeps the djay 6 grid, set aside until worked out again", phrase_grids.read(U).get("djay6") and phrase_grids.load_djay6(U)[0] is None)
phrase_grids.set_djay6(V, H.solve(steady), "t", "a")
ok("a djay 6 grid with no estimate: a file of its own, not an estimate", phrase_grids.load(V) is None and phrase_grids.load_djay6(V)[0])
phrase_grids.set_djay6(V, None)
ok("removed: the file goes with it", not os.path.exists(os.path.join(phrase_grids.DIR, V + ".json")))

S = {"how": "rebuilt"}
P = {"how": "pinned"}
O = {"how": "octave"}
gs = grid_edits.grid_source
ok("djay 5's analysis file over djay 6's rebuilt grid", gs(True, None, True, S) == "djay")
ok("... and over its pinned one", gs(True, None, True, P) == "djay")
ok("... and over one only voted on", gs(True, None, True, O) == "djay")
ok("no djay grid: the voted djay 6 grid over the bare estimate", gs(False, None, True, O) == "djay6")
ok("pinned over the estimate", gs(False, None, True, P) == "djay6")
ok("an edit on the estimate stays there", gs(False, {"baseSource": "phrase"}, True, S) == "phrase")
ok("an edit on djay 6's grid stays there", gs(False, {"baseSource": "djay6"}, True, S) == "djay6")
ok("an edit on djay's file stays there", gs(True, {"anchors": [1.0]}, True, S) == "djay")
config.SETTINGS["grids"]["useDjay"] = False
ok("Settings prefers Phrase DJ's grids: the estimate", gs(True, None, True, S) == "phrase")
config.SETTINGS["grids"]["useDjay"] = True

phrase_grids.set_djay6(V, H.solve(steady), "t", "a")
g = grid_edits.apply(V, {})
ok("a song with only djay 6's grid gets it, labelled", g.get("beats") and g.get("djay6", {}).get("how") == "rebuilt" and "estimate" not in g)
five = {"beats": [1.0 + i for i in range(40)], "firstDownBeatIndex": 0, "beatsPerBar": 4, "bpm": 60.0, "downbeats": [1.0],
        "bpmChangeTimes": [3.0]}
ok("a djay 5 grid is left exactly as it came, djay 6 grid or not", grid_edits.apply(V, copy.deepcopy(five)) == five)
kept = grid_edits.save_edit(V, {"shift": .01}, grid_edits.base_estimate(V, {}))
ok("an edit made on djay 6's grid is saved as made on it", grid_edits.load_edit(V).get("baseSource") == "djay6" and kept)

print("all passed" if not fails else f"{fails} failed")
sys.exit(1 if fails else 0)
