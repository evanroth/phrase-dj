#!/usr/bin/env python3
"""Phrase DJ's own beat grid and key, from the audio file alone (no djay analysis needed). Read-only.

Beats and downbeats come from Beat This! (CPJKU, MIT: code and weights); the key from a chroma template match.
The result has the shape of djay's grid (beats, firstDownBeatIndex, beatsPerBar, bpm) plus djay's key index.
Needs its own Python with torch, torchaudio, soxr, librosa and beat_this; see gridbench/eval_grid.py for the checks.
"""
import os
import sys

# (not in phrasing/: the Auto-DJ helper re-analyses every song when a file there changes)
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "phrasing"), os.path.dirname(HERE)]

import numpy as np  # noqa: E402

import audio  # noqa: E402

# Krumhansl-Schmuckler key profiles, from the tonic up
MAJOR = np.array([6.35, 2.23, 3.48, 2.33, 4.38, 4.09, 2.52, 5.19, 2.39, 3.66, 2.29, 2.88])
MINOR = np.array([6.33, 2.68, 3.52, 5.38, 2.60, 3.53, 2.54, 4.75, 3.98, 2.69, 3.34, 3.17])


def to_grid(beats, downbeats):
    """Beats and downbeats (seconds) -> djay's grid shape. A grid has one meter and one phase: the bar length is
    the commonest (3 or 4 beats), and the phase is the one most of the model's downbeats agree with."""
    beats = [round(float(b), 4) for b in beats]
    if len(beats) < 2:
        return {"beats": beats, "firstDownBeatIndex": 0, "beatsPerBar": 4, "bpm": None, "phaseShare": 0.0}
    arr = np.array(beats)
    idx = [int(np.argmin(np.abs(arr - d))) for d in downbeats]
    gaps = [b - a for a, b in zip(idx, idx[1:]) if b - a in (3, 4)]
    bpb = 3 if gaps and gaps.count(3) > gaps.count(4) else 4
    votes = np.bincount([i % bpb for i in idx], minlength=bpb) if idx else np.ones(bpb)
    return {"beats": beats, "firstDownBeatIndex": int(np.argmax(votes)), "beatsPerBar": bpb,
            "bpm": round(60.0 / float(np.median(np.diff(arr))), 2), "phaseShare": round(float(votes.max() / max(1, votes.sum())), 3)}


def to_grid_bars(beats, downbeats):
    """Build the grid from the model's downbeats rather than counting its beats, so one missed or extra beat can't
    shift every later bar. The best chain of downbeats is chosen (each gap about a whole number of bars at the
    local tempo; a stray downbeat is skipped), and each bar takes the model's beats if it has the right number,
    or even spacing if not. `barsClean` is the share of bars that needed no repair: a confidence."""
    g = to_grid(beats, downbeats)
    arr, bpb = np.array(g["beats"]), g["beatsPerBar"]
    d = np.array(sorted(float(x) for x in downbeats))
    if len(arr) < 8 or len(d) < 4:
        return {**g, "barsClean": 0.0}
    ibi = np.diff(arr)

    # Each candidate starts up to nine possible jumps. Measure its local tempo once.
    lengths = [bpb * float(np.median(ibi[max(0, i - 8):i + 8])) for i in np.searchsorted(arr, d)]

    n = len(d)
    best, prev = np.ones(n), np.full(n, -1)
    for j in range(1, n):
        for i in range(max(0, j - 9), j):
            L = lengths[i]
            k = max(1, round((d[j] - d[i]) / L))
            err = abs((d[j] - d[i]) / k - L) / L
            gain = (1.0 if err < .12 else -1.5) - .25 * (k - 1)
            if best[i] + gain > best[j]:
                best[j], prev[j] = best[i] + gain, i
    chain, j = [], int(np.argmax(best))
    while j >= 0:
        chain.append(j)
        j = int(prev[j])
    chain.reverse()
    if len(chain) < 4:
        return {**g, "barsClean": 0.0}
    lead = [float(b) for b in arr[arr < d[chain[0]] - .03]]
    out, clean, total = list(lead), 0, 0
    fd = len(lead) % bpb
    cuts = np.searchsorted(arr, d - .03)
    for i, j in zip(chain, chain[1:]):
        a_, b_ = float(d[i]), float(d[j])
        k = max(1, round((b_ - a_) / lengths[i]))
        inner = arr[cuts[i]:cuts[j]]
        total += k
        if len(inner) == k * bpb:
            clean += k
            out += [a_] + [float(x) for x in inner[1:]]
        else:
            out += [a_ + i * (b_ - a_) / (k * bpb) for i in range(k * bpb)]
    last = float(d[chain[-1]])
    out.append(last)
    out += [float(b) for b in arr[arr > last + .03]]
    return {**g, "beats": [round(b, 4) for b in out], "firstDownBeatIndex": fd,
            "bpm": round(60.0 / float(np.median(np.diff(out))), 2), "barsClean": round(clean / max(1, total), 3)}


def djay_key(major, tonic):
    """A key -> djay's index: index >> 1 is the major key's pitch class (C = 0), shared with its relative minor;
    the low bit says minor (autodj/planner.py camelot)."""
    return (tonic if major else (tonic + 3) % 12) * 2 + (0 if major else 1)


def detect_key(y, sr):
    """Most likely key (djay's index) and how far ahead of the runner-up it is."""
    import librosa
    harm = librosa.effects.harmonic(y)
    ch = librosa.feature.chroma_cqt(y=harm, sr=sr).mean(axis=1)
    ch = (ch - ch.mean()) / (ch.std() + 1e-9)
    scores = []
    for major, prof in ((True, MAJOR), (False, MINOR)):
        p = (prof - prof.mean()) / prof.std()
        scores += [(float(np.dot(ch, np.roll(p, t))) / 12, major, t) for t in range(12)]
    scores.sort(reverse=True)
    return djay_key(scores[0][1], scores[0][2]), round(scores[0][0] - scores[1][0], 3)


# Average chroma of each key, from the tonic up, learned from djay's keys on 400 songs (gridbench/score_key.py, "full":
# the best of those tried, 50% exact and 71% mix-safe on songs it hadn't learned from). 82% of those songs are minor.
LEARNED_MAJOR = np.array([1.466, -0.632, 0.206, -0.667, 0.306, 0.356, -0.519, 1.11, -0.769, 0.013, -0.618, -0.253])
LEARNED_MINOR = np.array([1.248, -0.313, -0.058, 0.215, -0.42, -0.051, -0.433, 0.645, -0.078, -0.532, -0.056, -0.169])


def detect_key_learned(y, sr):
    """Most likely key (djay's index) by the learned templates, and how far ahead of the runner-up it is."""
    import librosa
    tune = float(librosa.estimate_tuning(y=y, sr=sr))
    c = librosa.feature.chroma_cqt(y=y, sr=sr, tuning=tune, hop_length=2048, n_octaves=6, fmin=librosa.note_to_hz("C2")).mean(axis=1)
    z = lambda v: (v - v.mean()) / (v.std() + 1e-9)  # noqa: E731
    c = z(c)
    scores = sorted(((float(np.dot(c, np.roll(z(p), t))) / 12, major, t) for major, p in ((True, LEARNED_MAJOR), (False, LEARNED_MINOR))
                     for t in range(12)), key=lambda x: x[0], reverse=True)
    return djay_key(scores[0][1], scores[0][2]), round(scores[0][0] - scores[1][0], 3)


_models = {}


def beat_model(name="final0", device=None):
    if (name, device) not in _models:
        import torch
        from beat_this.inference import Audio2Beats
        dev = device or ("mps" if torch.backends.mps.is_available() else "cpu")
        _models[(name, device)] = Audio2Beats(checkpoint_path=name, device=dev, dbn=False)
    return _models[(name, device)]


def detect(path, model="final0", device=None, key=True):
    """Everything from one audio file."""
    y = audio.load(path)
    beats, downbeats = beat_model(model, device)(y, audio.SR)
    out = to_grid(beats, downbeats)
    out["rawDownbeats"] = [round(float(d), 4) for d in downbeats]
    if key:
        out["key"], out["keyMargin"] = detect_key(y, audio.SR)
    return out
