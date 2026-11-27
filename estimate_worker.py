#!/usr/bin/env python3
"""Works out a song's beat grid and key from its audio, for djay_server's estimate queue. Reads one JSON line per song
on stdin ({"uuid", "path", "algorithm"}), answers one JSON line on stdout, one song at a time, at low priority. Saves
nothing. Runs in the stems Python (torch, librosa, beat_this, beatgrid):
arch -arm64 stems/.venv/bin/python estimate_worker.py

The algorithms (config.GRID_ALGORITHMS), from the benchmark of 1,171 songs against djay Pro's grids (research/beat-grids-2026-11):
  beat_this  every beat placed on its own, so it follows a band that drifts (rock, soul, funk): 79% of beats within 15 ms
             of djay's, against 64% for the grid made here before
  beatgrid   one tempo, or a few, fitted exactly: 94-98% on dance, hip hop and drum & bass, 53% on rock
  hybrid     beatgrid's grid where it agrees with Beat This!'s beats, else Beat This!'s: the best of both (81% overall)
beatgrid not installed: Beat This!'s grid, whatever the setting."""
import importlib.metadata
import json
import os
import subprocess
import sys
import warnings

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "gridbench")]

import config  # noqa: E402
import numpy as np  # noqa: E402
import phrase_grid as pg  # noqa: E402

MODEL = "final0"
FIELDS = ("beats", "firstDownBeatIndex", "beatsPerBar", "bpm", "phaseShare", "barsClean")
FLUID_SHIFT = 0.0076   # Beat This! puts beats this much after djay's (the median song); measured on half the songs, held out on the rest
AGREE_TOL, AGREE_SHARE = 0.025, 0.85   # the hybrid keeps beatgrid's grid when 85% of beats agree within 25 ms


def steady_step(beats):
    """The time between beats. The model's beats land on 20 ms frames, so one median gap is up to 1.5% out at 80 BPM;
    averaging the gaps near the median isn't, and decks sync on this."""
    gaps = sorted(b - a for a, b in zip(beats, beats[1:]))
    med = gaps[len(gaps) // 2]
    near = [x for x in gaps if abs(x - med) < .15 * med]
    return sum(near) / len(near)


def fill_ends(g, duration):
    """The model finds no beats in a beatless intro or ending. Carry the grid on at the nearby tempo to both ends of the
    file, so all of the song is on a beat and can be reached (a djay grid covers the whole file too)."""
    beats, bpb = g["beats"], g["beatsPerBar"]
    step0, step1 = steady_step(beats[:17]), steady_step(beats[-17:])
    n = int(beats[0] / step0)
    before = [round(beats[0] - i * step0, 4) for i in range(n, 0, -1)]
    after = [round(beats[-1] + i * step1, 4) for i in range(1, int((duration - beats[-1]) / step1) + 1)]
    return {**g, "beats": before + beats + after, "firstDownBeatIndex": (g["firstDownBeatIndex"] + n) % bpb}


# the tempo range a DJ grid sits in. The beat model often counts a song at half or double speed (or four times: 290 BPM
# for a 73 BPM song): on the 1,063-song benchmark, 122 of 123 estimates at 60-70 BPM were half djay's tempo, and 30 of
# 31 at 185 BPM or more were two to four times it. Folding into 72-180 BPM: the same tempo as djay 70.6% -> 84.7% of
# songs, downbeats mostly right 49.6% -> 59.7%, no song right before is wrong after (scratchpad sweep, 2026-11-16).
TEMPO_LO, TEMPO_HI = 72.0, 180.0


def fold_tempo(g):
    """The grid at a tempo in TEMPO_LO-TEMPO_HI: every other beat kept (on the downbeat's side) while too fast, a beat
    put halfway between each two while too slow. The downbeat stays where it was."""
    b, fd = list(g["beats"]), g["firstDownBeatIndex"]
    for _ in range(3):
        bpm = 60 / steady_step(b)
        if bpm >= TEMPO_HI and len(b) >= 36:
            b, fd = b[fd % 2::2], fd // 2
        elif bpm < TEMPO_LO:
            b = [x for a, c in zip(b, b[1:]) for x in (a, round((a + c) / 2, 4))] + b[-1:]
            fd *= 2
        else:
            break
    return {**g, "beats": b, "firstDownBeatIndex": fd % g["beatsPerBar"]}


def beat_this_grid(y):
    """Beat This!'s grid: bars built from its downbeats, the tempo folded into DJ range, carried to both ends, then fluid."""
    beats, downbeats = pg.beat_model(os.path.join(config.STEM_MODELS, f"beat_this-{MODEL}.ckpt"))(y, pg.audio.SR)
    g = pg.to_grid_bars(beats, downbeats)
    if len(g["beats"]) >= 18:
        g = fold_tempo(g)
    if len(g["beats"]) < 18:   # (four bars and a little, as phrasing/track.py needs)
        raise ValueError("no steady beat found in this song")
    return fluid(fill_ends(g, len(y) / pg.audio.SR))


def fluid(g):
    """Every beat on its own, the way djay's Fluid Beatgrid follows a band: the beats moved onto the attack and their
    20 ms steps smoothed (a 9-beat local fit), then each bar held at one tempo, between its downbeats, so the tempo only
    changes on bar lines (the adaptive grid Mixxx's wiki proposes: steadier loops and sync, no less accurate)."""
    from scipy.signal import savgol_filter
    b = np.array(g["beats"]) - FLUID_SHIFT
    if len(b) >= 9:
        b = savgol_filter(b, 9, 2)
    fd, n = g["firstDownBeatIndex"], g["beatsPerBar"]
    out = list(b[:fd])
    for i in range(fd, len(b) - n, n):
        out += list(np.linspace(b[i], b[i + n], n, endpoint=False))
    out += list(b[len(out):])
    drop = int(sum(x < 0 for x in out))   # (the shift can move the first beat before the start)
    return {**g, "beats": [round(float(x), 4) for x in out[drop:]], "firstDownBeatIndex": (fd - drop) % n}


def beatgrid_grid(path):
    """beatgrid's grid (github.com/tha23rd/beatgrid), segmented where the tempo changes, folded into DJ range; None if
    beatgrid isn't installed or finds no steady beat."""
    try:
        import beatgrid
    except ImportError:
        return None
    r = beatgrid.analyze(path, tempo="variable")
    g = r.get("grid")
    if not g or len(g["beats"]) < 36:
        return None
    fd = g["is_downbeat"].index(True) if True in g["is_downbeat"] else 0
    out = fold_tempo({"beats": [round(float(b), 4) for b in g["beats"]], "firstDownBeatIndex": fd % 4, "beatsPerBar": 4})
    return {**out, "review": r.get("review") or []}


def agreement(a, b, tol=AGREE_TOL):
    """How well two grids' beats agree, 0-1: the F-measure of their beats within `tol`, where both have beats."""
    a, b = np.array(a), np.array(b)
    lo, hi = max(a[0], b[0]) - tol, min(a[-1], b[-1]) + tol
    a, b = a[(a >= lo) & (a <= hi)], b[(b >= lo) & (b <= hi)]
    if len(a) < 2 or len(b) < 2:
        return 0.0

    def near(ref, x):
        j = np.clip(np.searchsorted(ref, x), 1, len(ref) - 1)
        return float((np.minimum(np.abs(ref[j] - x), np.abs(ref[j - 1] - x)) <= tol).mean())
    p, q = near(a, b), near(b, a)
    return 2 * p * q / (p + q) if p + q else 0.0


def estimate(path, algorithm="hybrid"):
    y = pg.audio.load(path)
    bg = beatgrid_grid(path) if algorithm in ("hybrid", "beatgrid") else None
    bt = None
    if algorithm != "beatgrid" or not bg:
        try:
            bt = beat_this_grid(y)
        except ValueError:   # (no steady beat for Beat This!: beatgrid's grid, if it found one)
            if not bg:
                raise
    if bg and (bt is None or agreement(bt["beats"], bg["beats"]) >= AGREE_SHARE):
        g = {**bg, "phaseShare": (bt or {}).get("phaseShare"), "barsClean": (bt or {}).get("barsClean")}
        picked, model = "beatgrid", f"beatgrid-{importlib.metadata.version('beatgrid')}"
    else:
        g, picked, model = bt, "beat_this", f"beat_this-{MODEL} fluid"
    g["bpm"] = round(60 / steady_step(g["beats"]), 2)
    key, margin = pg.detect_key_learned(y, pg.audio.SR)
    return {**{k: g.get(k) for k in FIELDS}, "key": key, "keyMargin": margin, "model": model, "algorithm": algorithm,
            "picked": picked, "review": g.get("review") or []}


def main():
    os.nice(10)   # (the decks come first)
    out = os.fdopen(os.dup(1), "w")   # (only the answers go down the pipe, whatever a library prints)
    os.dup2(2, 1)
    for line in sys.stdin:
        q = json.loads(line)
        try:
            a = {"uuid": q["uuid"], "grid": estimate(q["path"], q.get("algorithm") or "hybrid")}
        except subprocess.CalledProcessError:   # (ffmpeg couldn't decode it: its command line is no use to anyone)
            a = {"uuid": q["uuid"], "error": "the file can't be read: it's damaged, or isn't audio"}
        except Exception as e:  # noqa: BLE001 - one song's failure doesn't stop the rest
            a = {"uuid": q["uuid"], "error": str(e).strip().splitlines()[-1][:300] if str(e).strip() else type(e).__name__}
        out.write(json.dumps(a) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
