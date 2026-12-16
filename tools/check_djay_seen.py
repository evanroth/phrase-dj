#!/usr/bin/env python3
"""djay 6's beat grid as djay draws it (djay_seen.py): worked out from the app's readings of djay's waveform, which song
djay shows, and where the grid is kept and used (phrase_grids.set_seen, grid_edits.grid_source). On made-up readings
with djay's habits: each seek a few ms off, lines snapped to whole pixels, the clock to the hundredth. Standard library
only; everything written is in a temporary folder. Run: python3 tools/check_djay_seen.py"""
import copy
import os
import random
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import config  # noqa: E402
import djay_hints  # noqa: E402
import djay_seen as Z  # noqa: E402
import grid_edits  # noqa: E402
import phrase_grids  # noqa: E402

scratch = tempfile.TemporaryDirectory()
phrase_grids.DIR = os.path.join(scratch.name, "phrase-grids")
Z.DIR = os.path.join(scratch.name, "djay-seen")
config.GRID_DIR = os.path.join(scratch.name, "grid-edits")
config.DRIVE = None
config.SETTINGS["grids"] = {"useDjay": True, "algorithm": "hybrid"}
fails = 0
rnd = random.Random(7)


def ok(name, v):
    global fails
    print(("ok   " if v else "FAIL ") + name)
    fails += not v


ZOOM, WIDTH = 6.9018e-3, 2608   # (s per pixel; djay's window at 1304 points, captured at 2x)


def readings(beats, fd, D, session="s1", bar_at=None, step=None, uuid="a" * 32):
    """What the app would read off djay for a song with these beats: seek 0 and 1, then shots tiling the song (each
    seek up to 5 ms off). bar_at(i): whether beat i is drawn as a bar line (default: every 4th from fd)."""
    bar_at = bar_at or (lambda i: (i - fd) % 4 == 0)
    span = WIDTH * ZOOM
    step = step or 0.85 * span
    vs = sorted({0, 1} | {min(127, round(127 * k * step / D)) for k in range(1, int(D / step) + 2)})
    shots = []
    for v in vs:
        at = D * v / 127 + (0 if v == 0 else rnd.uniform(-0.005, 0.005))
        play = WIDTH / 2 - 0.5
        lines = [[float(round(play + (b - at) / ZOOM - 0.5) + 0.5), bar_at(i)] for i, b in enumerate(beats)
                 if abs(b - at) / ZOOM < WIDTH / 2 - 4 and abs(b - at) / ZOOM > 3]
        start = play - at / ZOOM if at / ZOOM < WIDTH / 2 - 80 else None
        end = play + (D - at) / ZOOM if (D - at) / ZOOM < WIDTH / 2 - 80 else None
        shots.append({"v": v, "clock": round(D - D * v / 127, 2), "playhead": play, "width": WIDTH,
                      "songStart": None if start is None else round(start - 0.5) + 0.5,
                      "songEnd": None if end is None else round(end - 0.5) + 0.5, "lines": lines})
    return {"uuid": uuid, "session": session, "djayBPM": round(60 / ((beats[-1] - beats[0]) / (len(beats) - 1)), 1),
            "clock0": round(D, 2), "shots": shots}


def worst_ms(got, want):
    return max(min(abs(g - w) for g in got) for w in want) * 1000


# ---- a steady song: one beat length, fitted through every line, djay's zoom and length with it
D, BEAT, T0 = 200.0, 60 / 124, 0.317
steady = [T0 + BEAT * k for k in range(int((D - T0) / BEAT) + 1)]
r = readings(steady, 2, D)
g = Z.solve(r, ZOOM * 1.002)   # (a session zoom 0.2% off: a steady song fits its own)
ok("a steady song: straight", g and g["steady"])
ok("... every beat within 2.5 ms (each seek a few ms off)", g and worst_ms(g["beats"], steady) < 2.5)
ok("... beat 1 where djay draws its bar lines", g and abs(g["beats"][g["firstDownBeatIndex"]] - steady[2]) < 0.002)
ok("... djay's zoom fitted to 0.05%", g and g["zoomFrom"] == "song" and abs(g["zoom"] / 1000 / ZOOM - 1) < 5e-4)
ok("... the whole song covered", g and g["coverage"] == 1.0 and g["beats"][0] < BEAT and g["beats"][-1] > D - BEAT)
ok("the seek 0/1 pair alone gives the zoom to 0.5%", abs(Z.pair_zoom(r) / ZOOM - 1) < 5e-3)

# ---- a grid that bends (a live drummer): djay's own lines, gaps filled
bend, t = [], 0.4
while t < 180:
    bend.append(t)
    t += 60 / (112 + 4 * __import__("math").sin(t / 20))
r = readings(bend, 1, 180.0)
g = Z.solve(r, ZOOM)
ok("a grid that bends: not straight", g and not g["steady"])
ok("... every beat within 8 ms (each seek a few ms off)", g and worst_ms(g["beats"], bend) < 8)
ok("... beat 1 kept", g and abs(g["beats"][g["firstDownBeatIndex"]] - bend[1]) < 0.01)
ok("... its tempo range said", g and g["bpmRange"][0] < 110 and g["bpmRange"][1] > 114)
g_gap = Z.solve(readings(bend, 1, 180.0, step=WIDTH * ZOOM * 1.6), ZOOM)
ok("shots with gaps between them: the gaps filled, beat count right", g_gap and abs(len(g_gap["beats"]) - len(bend)) <= 1)
ok("... the song all seen: no holes", g and g["holes"] == [] and not Z.again(g))
ok("... the gaps said as holes, to learn again", g_gap and g_gap["holes"] and Z.again(g_gap) and "unseen" in Z.describe(g_gap))
kept = rnd.getstate()   # (the checks below pass with seed 7's jitter as it was: this one mustn't use it up)
r = readings(bend, 1, 180.0)
rnd.setstate(kept)
lost = r["shots"].pop(len(r["shots"]) // 2)   # (a shot the app couldn't read)
g_lost = Z.solve(r, ZOOM)
at = 180.0 * lost["v"] / 127
ok("a lost shot: its span a hole", g_lost and any(a <= at <= b for a, b in g_lost["holes"]) and Z.summary(g_lost)["again"])
ok("... asked for: learned again too", Z.again({**g, "again": True}) and "learned again" in Z.describe({**g, "again": True}))

# ---- a line halfway between two beats (djay draws one now and then, near a song's end): not a beat
for name, beats, fd, length in (("steady", steady, 2, D), ("bending", bend, 1, 180.0)):
    r = readings(beats, fd, length)
    last = r["shots"][-1]
    xs = sorted(x for x, _ in last["lines"])
    last["lines"].append([(xs[-3] + xs[-2]) / 2, False])
    g = Z.solve(r, ZOOM)
    ok(f"a stray line between two beats ({name}): left out", g and abs(len(g["beats"]) - len(beats)) <= 1 and worst_ms(g["beats"], beats) < 8)

# ---- djay moves beat 1 once (a downbeat marker)
shifted = Z.solve(readings(steady, 0, D, bar_at=lambda i: (i if i < 260 else i - 2) % 4 == 0), ZOOM)
ok("beat 1 moving within the song is noticed", shifted and shifted["barShifts"] == 1)
ok("... beat 1 is where most of the song has it", shifted and shifted["firstDownBeatIndex"] == 0)

# ---- no lines: djay has no grid for the song
ok("no beat lines: no grid", Z.solve({"uuid": "b" * 32, "clock0": 10.0, "shots": [
    {"v": 0, "clock": 10.0, "playhead": 1303.5, "width": WIDTH, "songStart": 1303.5, "songEnd": None, "lines": []},
    {"v": 1, "clock": 9.92, "playhead": 1303.5, "width": WIDTH, "songStart": 1292.5, "songEnd": None, "lines": []}]}, ZOOM) is None)

# ---- the session's zoom: a steady song's own, once there's one
Z.save_readings({**readings(steady, 2, D, session="s2", uuid="c" * 32), "songZoom": ZOOM})
ok("a session's zoom: its steady song's", abs(Z.session_zoom("s2") / ZOOM - 1) < 1e-9)
ok("no steady song and fewer than 5 pairs: none yet", Z.session_zoom("nothing") is None)
Z.save_readings({**readings(steady, 2, D, session="1-2608", uuid="e" * 32), "songZoom": ZOOM})
Z.save_readings(readings(bend, 1, 180.0, session="2-2608", uuid="f" * 32))
ok("a session with no steady song yet: an earlier one's at the same width", abs((Z.session_zoom("2-2608") or 0) / ZOOM - 1) < 1e-9)
Z.save_readings(readings(bend, 1, 180.0, session="3-2942", uuid="f" * 32))
ok("... not at another width", Z.session_zoom("3-2942") is None)

# ---- which song djay shows
songs = [{"uuid": "1", "title": "I Am In Love", "artist": "Jennifer Lara"},
         {"uuid": "2", "title": "Ana Wil Leyl (Instrumental) - روبير معلوف", "artist": "Robert Maalouf"},
         {"uuid": "3", "title": "HENNY POP", "artist": "NUPS3E"},
         {"uuid": "4", "title": "Close", "artist": "Ellen Arkbro"},
         {"uuid": "5", "title": "Close (instrumental)", "artist": "Someone"},
         {"uuid": "6", "title": "I Can't Call It", "artist": "X"}]
ok("a title read as it is", Z.identify("HENNY POP", "", songs) == "3")
ok("an I read as 1", Z.identify("1 Am In Love", "Jennifer Lara", songs) == "1")
ok("| for I", Z.identify("| Can't Call It", "", songs) == "6")
ok("a long title with its end read wrong", Z.identify("Ana Wil LeylInstrumental)Ggles 9", "", songs) == "2")
ok("a stylised title not read: its artist", Z.identify("dod ANNIH", "NUPS3E", songs) == "3")
ok("two titles alike: the exact one", Z.identify("Close", "", songs) == "4")
songs.append({"uuid": "7", "title": "Ouda = عودة", "artist": "Hamid El Shari = حميد الشاعري"})
songs.append({"uuid": "8", "title": "Oud", "artist": "Someone Else"})
ok("a title partly in Arabic, that part read as Latin garbage", Z.identify("Ouda = öugc", "Hamid El Shari = Josll aol", songs) == "7")
ok("... with its artist not read", Z.identify("Ouda = öugc", "", songs) == "7")
ok("nothing like it: none", Z.identify("Something Else Entirely", "Nobody", songs) is None)

# ---- djay 6's sections, off the bar under djay's overview (span: the song, 2561 px here for 160 s)
ok("a section's name: whole", Z.section_name("Chorus") == "Chorus")
ok("... cut short, its last letter misread", [Z.section_name(x) for x in ("Instrumenta", "Ins", "Chorr", "Drol", "Buildi", "Pre-chorus")]
   == ["Instrumental", "Instrumental", "Chorus", "Drop", "Buildup", "Pre-Chorus"])
ok("... not a name", Z.section_name("1") is None and Z.section_name("Trin") == "Trim")
beats160 = [0.5 * k for k in range(321)]   # (120 BPM; each section starts on a beat)
X0, X1 = 23, 2584
px = lambda t: round(X0 + t / 160 * (X1 - X0))
bar = {"span": [X0, X1], "texts": [[px(10), "Intro"], [px(40), "Vers"], [px(70), "Chorr"]],
       "segments": [[X0, px(1.9), [32, 34, 35]], [px(2.0), px(30) - 3, [14, 33, 53]], [px(30), px(60) - 3, [14, 37, 32]],
                    [px(60), px(80) - 3, [45, 25, 32]], [px(80), px(100) - 3, [45, 25, 32]],
                    [px(100), px(150) - 3, [30, 26, 54]], [px(150), X1, [14, 33, 53]]]}
sec = Z.sections(bar, 160.0, beats160)
names = [z["name"] for z in (sec or {}).get("sections", [])]
ok("the sections: names read, else by colour (Intro and Outro by where they are)", names == ["Trim", "Intro", "Verse", "Chorus", "Chorus", "Drop", "Outro"])
ok("... each start on its beat", sec and all(abs(z["start"] - min(beats160, key=lambda b: abs(b - z["start"]))) < 1e-9 for z in sec["sections"][1:])
   and [z["start"] for z in sec["sections"]][1:4] == [2.0, 30.0, 60.0])
ok("... which names were read", [z["read"] for z in sec["sections"]] == [False, True, True, True, False, False, False])
ok("... in a few words", Z.describe_sections(sec) == "djay 6's sections: Intro, Verse, Chorus x2, Drop, Outro")
ok("no bar: none", Z.sections({"span": [0, 50], "segments": []}, 100.0) is None)
grey = Z.sections({"span": [X0, X1], "segments": [[X0, X1, [32, 34, 35]]], "texts": [[px(80), "Trim"]]}, 160.0, beats160)
ok("only djay's grey Trim: no sections, kept as read", grey and grey["sections"] == [] and Z.describe_sections(grey) == "djay shows no sections for it")
W6 = "9" * 32
phrase_grids.set_sections(W6, sec, "t", "a")
phrase_grids.save(W6, {"beats": beats160, "bpm": 120.0, "firstDownBeatIndex": 0, "beatsPerBar": 4})
ok("kept beside the grid, an estimate saved later keeps them", phrase_grids.sections(W6) == sec)
try:   # (phrasing/: with the phrasing venv only)
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "phrasing"))
    import analyze
except ImportError:
    analyze = None
    print("skip phrasing: djay 6's sections as a song's sections (needs phrasing/.venv)")
if analyze:
    t = {"beats": beats160, "beatsPerBar": 4, "firstDownBeatIndex": 0, "barStarts": beats160[::4]}
    got = analyze.load_djay_sections(W6, t)
    secs, end_gb = got or ([], None)
    ok("phrasing: djay 6's sections in your edits' form, after djay's Trim", [(z["startBar"], z["startBeat"]) for z in secs][:3] == [(2, 1), (16, 1), (31, 1)]
       and [z.get("type") or z.get("role") for z in secs] == ["Intro", "Verse", "Chorus", "Chorus", "Chorus", "Outro"])
    ok("... Drop is a Chorus with a note", secs[4].get("note") == "Drop")
phrase_grids.set_sections(W6, None)
os.remove(phrase_grids._path(W6))

# ---- where it's kept, and whose grid a song gets
V = "d" * 32
seen = Z.solve(readings(steady, 2, D, uuid=V), ZOOM)
hint = {"how": "pinned", "version": djay_hints.ALGO, "beats": [0.1 * i for i in range(100)], "firstDownBeatIndex": 0,
        "beatsPerBar": 4, "bpm": 120.0, "points": [], "rawSig": None}
phrase_grids.set_djay6(V, hint, "t", "a")
phrase_grids.set_seen(V, seen, "t", "a")
six, _ = phrase_grids.load_djay6(V)
ok("the grid seen in djay over djay_hints' worked-out one", six and six["how"] == "seen")
ok("... and in the song lists", phrase_grids.djay6_summaries()[V]["how"] == "seen")
phrase_grids.save(V, {"beats": [0.5 * i for i in range(50)], "bpm": 120.0, "firstDownBeatIndex": 0, "beatsPerBar": 4})
ok("an estimate saved later keeps it", (phrase_grids.read(V) or {}).get("djaySeen") == seen)
phrase_grids.set_djay6(V, None)
ok("djay_hints' grid removed: the seen one stays", phrase_grids.load_djay6(V)[0]["how"] == "seen")
g = grid_edits.apply(V, {})
ok("a song with only a seen grid gets it, labelled, straight", g.get("djay6", {}).get("how") == "seen" and g.get("isStraightGrid")
   and not g.get("estimate") and abs(g["beats"][g["firstDownBeatIndex"]] - steady[2]) < 0.003)
five = {"beats": [1.0 + i for i in range(40)], "firstDownBeatIndex": 0, "beatsPerBar": 4, "bpm": 60.0, "downbeats": [1.0]}
ok("a djay 5 grid is left exactly as it came, seen grid or not", grid_edits.apply(V, copy.deepcopy(five)) == five)
ok("seen counts as djay's own grid", "seen" in phrase_grids.EXACT)
phrase_grids.set_seen(V, None)
phrase_grids.set_djay6(V, None)
os.remove(phrase_grids._path(V))
ok("removed: nothing left", phrase_grids.load_djay6(V) == (None, None))

print("all passed" if not fails else f"{fails} failed")
sys.exit(1 if fails else 0)
