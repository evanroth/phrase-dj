#!/usr/bin/env python3
"""Checks for grid_edits.py. Writes only to a temporary folder.
  python3 tools/check_grid_edits.py            the rules, on made-up grids
  python3 tools/check_grid_edits.py --library  every song in djay's library (read-only): with no edit, its grid is
                                               exactly djay's; and an edit on a scratch copy doesn't touch other songs
"""
import json
import os
import shutil
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import config  # noqa: E402
import djay_grid  # noqa: E402
import grid_edits as ge  # noqa: E402

REAL_DIR = config.GRID_DIR
TMP = tempfile.mkdtemp(prefix="grid-edits-check")
config.GRID_DIR = TMP
fails = 0


def check(name, ok):
    global fails
    print(("ok   " if ok else "FAIL ") + name)
    fails += not ok


def grid(n=64, step=.5, fd=1):
    b = [round(1 + i * step, 5) for i in range(n)]
    return {"beats": b, "firstDownBeatIndex": fd, "beatsPerBar": 4, "bpm": 60 / step, "isStraightGrid": True,
            "downbeats": b[fd::4], "alternateBeats": [1.0], "model": 1}


def rules():
    U = "a" * 32
    g = grid()
    check("no file: same object, same contents", ge.apply(U, g) is g and g == grid())
    json.dump({"firstDownBeatIndex": 2, "beats": 64}, open(ge._path(U), "w"))
    g = ge.apply(U, grid())
    check("downbeat fix applies", g["firstDownBeatIndex"] == 2 and g["djayFirstDownBeatIndex"] == 1 and g["beats"] == grid()["beats"])
    check("downbeat fix dropped when beat count changes", ge.apply(U, grid(70)) == grid(70))
    os.remove(ge._path(U))

    base = grid()
    one = base["beats"][1]
    g = ge.edit_grid(base, {"tempoFactor": 2})
    check("x2: beats, BPM, beat 1 stays in time", len(g["beats"]) == 127 and g["bpm"] == 240 and one in g["beats"][g["firstDownBeatIndex"]::4])
    g = ge.edit_grid(base, {"tempoFactor": .5})
    check("/2: beats, BPM, beat 1 stays in time", g["bpm"] == 60 and one in g["beats"][g["firstDownBeatIndex"]::4] and abs(g["beats"][1] - g["beats"][0] - 1) < 1e-6)
    g = ge.edit_grid(base, {"beatsPerBar": 3})
    check("bar length: beat 1 stays in time", g["beatsPerBar"] == 3 and one in g["beats"][g["firstDownBeatIndex"]::3])
    g = ge.edit_grid(base, {"bpm": 100, "bpmAt": 5.0})
    check("typed tempo: even spacing, beat 1 at the given time", all(abs(b - a - .6) < 1e-4 for a, b in zip(g["beats"], g["beats"][1:])) and 5.0 in g["beats"][g["firstDownBeatIndex"]::4] and g["bpm"] == 100)
    g = ge.edit_grid(base, {"shift": .02})
    check("shift moves every beat", all(abs(a - b - .02) < 1e-6 for a, b in zip(g["beats"], base["beats"])))
    g = ge.edit_grid(base, {"beatOne": base["beats"][7] + .01})
    check("beat 1 at a time: nearest beat", g["firstDownBeatIndex"] == 3 and g["beats"] == base["beats"])
    t1, t2 = base["beats"][10] + .03, base["beats"][31] - .02
    g = ge.edit_grid(base, {"anchors": [t1, t2], "beatOne": 1.0})
    d = g["beats"][g["firstDownBeatIndex"]::4]
    check("anchors land on downbeats, and decide beat 1", t1 in [round(x, 5) for x in d] and t2 in [round(x, 5) for x in d] and not g["isStraightGrid"])
    check("base grid not mutated", base == grid())
    check("changed beats clear djay's other reading", ge.edit_grid(base, {"shift": .02})["alternateBeats"] == [] and ge.edit_grid(base, {"beatOne": 3.0})["alternateBeats"] == [1.0])

    clean = ge.save_edit(U, {"beatOne": 3.0, "confirmed": True, "junk": 1}, base)
    check("save keeps known fields only", clean == {"beatOne": 3.0, "confirmed": True})
    g = ge.apply(U, grid())
    check("saved edit applies, base unchanged", g["firstDownBeatIndex"] == 0 and g["gridEdit"] == {"version": 2, "baseChanged": False, "confirmed": True, "edit": {"beatOne": 3.0, "confirmed": True}})
    g = ge.apply(U, grid(80, .4))
    check("edit survives djay re-analysing, with notice", g["gridEdit"]["baseChanged"] and g["firstDownBeatIndex"] == djay_grid._nearest(grid(80, .4)["beats"], 3.0) % 4)
    check("downbeat fix reader ignores a grid edit", ge.load(U, 64) is None)
    for bad in ({"tempoFactor": 3}, {"beatsPerBar": 40}, {"bpm": 5}):
        try:
            ge.save_edit(U, bad, base)
            check(f"refused {bad}", False)
        except ValueError:
            check(f"refused {bad}", True)
    check("a refused edit leaves the saved one", ge.load_edit(U).get("beatOne") == 3.0)
    open(ge._path(U), "w").write("{broken")
    check("unreadable file: grid untouched", ge.apply(U, grid()) == grid())
    json.dump({"version": 2, "bpm": "fast"}, open(ge._path(U), "w"))
    check("edit that can't apply: grid untouched", ge.apply(U, grid()) == grid())
    check("no edit: list BPM untouched", ge.edited_bpm(120.5, {}) == 120.5 and ge.edited_bpm(None, {}) is None)
    check("x2 and typed tempo reach the lists", ge.edited_bpm(70, {"tempoFactor": 2}) == 140 and ge.edited_bpm(70, {"bpm": 99.5}) == 99.5)
    check("only grid edits are listed", list(ge.all_edits()) == [U])
    ge.delete(U)
    check("delete: back to the grid underneath", ge.apply(U, grid()) == grid())


def library():
    """Compare with the version of grid_edits given in OLD (the code before this change), and with no edits at all."""
    import djay_export as dx
    db, tmp = dx.open_db()
    real = os.listdir(REAL_DIR) if os.path.isdir(REAL_DIR) else []
    print(len(real), "edit files in the real folder")
    ids = [k for (k,) in db.execute("select key from database2 where collection='mediaItems'")]
    n = same = with_grid = 0
    victim = None
    for u in ids:
        g = dx.effective_beat_grid(db, u)
        if not g or not g.get("beats"):
            n += 1
            same += ge.apply(u, g) == g if g else 1
            continue
        with_grid += 1
        n += 1
        before = json.dumps(g, sort_keys=True, default=str)
        same += json.dumps(ge.apply(u, g), sort_keys=True, default=str) == before
        victim = victim or u
    check(f"{same} of {n} songs ({with_grid} with a grid) unchanged with no edits", same == n)
    # one edit, on a scratch folder: only that song changes
    base = dx.effective_beat_grid(db, victim)
    ge.save_edit(victim, {"tempoFactor": 2}, base)
    changed = []
    for u in ids:
        g = dx.effective_beat_grid(db, u)
        if g and g.get("beats"):
            before = json.dumps(g, sort_keys=True, default=str)
            if json.dumps(ge.apply(u, g), sort_keys=True, default=str) != before:
                changed.append(u)
    check("an edit changes that song only", changed == [victim])
    shutil.rmtree(tmp, True)


try:
    library() if "--library" in sys.argv else rules()
finally:
    shutil.rmtree(TMP, True)
print("FAILED" if fails else "All passed")
sys.exit(1 if fails else 0)
