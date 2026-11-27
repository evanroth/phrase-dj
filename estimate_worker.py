#!/usr/bin/env python3
"""Works out a song's beat grid and key from its audio, for djay_server's estimate queue. Reads one JSON line per song
on stdin ({"uuid", "path"}), answers one JSON line on stdout, one song at a time, at low priority. Saves nothing.
Runs in the stems Python (torch, librosa, beat_this): arch -arm64 stems/.venv/bin/python estimate_worker.py"""
import json
import os
import subprocess
import sys
import warnings

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "gridbench")]

import config  # noqa: E402
import phrase_grid as pg  # noqa: E402

MODEL = "final0"
FIELDS = ("beats", "firstDownBeatIndex", "beatsPerBar", "bpm", "phaseShare", "barsClean")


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


def estimate(path):
    y = pg.audio.load(path)
    beats, downbeats = pg.beat_model(os.path.join(config.STEM_MODELS, f"beat_this-{MODEL}.ckpt"))(y, pg.audio.SR)
    g = pg.to_grid_bars(beats, downbeats)
    if len(g["beats"]) >= 18:
        g = fold_tempo(g)
    if len(g["beats"]) < 18:   # (four bars and a little, as phrasing/track.py needs)
        raise ValueError("no steady beat found in this song")
    g = {**fill_ends(g, len(y) / pg.audio.SR), "bpm": round(60 / steady_step(g["beats"]), 2)}
    key, margin = pg.detect_key_learned(y, pg.audio.SR)
    return {**{k: g[k] for k in FIELDS}, "key": key, "keyMargin": margin, "model": f"beat_this-{MODEL}"}


def main():
    os.nice(10)   # (the decks come first)
    out = os.fdopen(os.dup(1), "w")   # (only the answers go down the pipe, whatever a library prints)
    os.dup2(2, 1)
    for line in sys.stdin:
        q = json.loads(line)
        try:
            a = {"uuid": q["uuid"], "grid": estimate(q["path"])}
        except subprocess.CalledProcessError:   # (ffmpeg couldn't decode it: its command line is no use to anyone)
            a = {"uuid": q["uuid"], "error": "the file can't be read: it's damaged, or isn't audio"}
        except Exception as e:  # noqa: BLE001 - one song's failure doesn't stop the rest
            a = {"uuid": q["uuid"], "error": str(e).strip().splitlines()[-1][:300] if str(e).strip() else type(e).__name__}
        out.write(json.dumps(a) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
