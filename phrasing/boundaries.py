"""Score every bar line as a possible section boundary, with weights learned from your edits.

Signals at bar line b (the line before bar b, b = 0..n):
  nov       how much the music changes there (segment.novelty: timbre, harmony, loudness, drum bands)
  grid      sits on the 8/16-bar phrase grid (segment.grid_bonus, scaled by phase confidence)
  cue       one of your hot cues sits on that downbeat
  event     drums / vocals / bass come in or go out there (label.events; ±1 bar counts half)
  stemstep  how sharply the separated stems' levels change there (0 without stems)

gain[b] = sum(weight * signal) - alpha feeds segment.segment's dynamic programme, which still prefers
musical section lengths. train.py fits the weights to the sections you've edited by hand and saves
them to META-DATA/phrasing-model.json; until then DEFAULT applies.
"""
import bisect
import json
import os

import numpy as np

import config
import label
import segment

SIGNALS = ("nov", "grid", "cue", "event", "stemstep")
# hand-set starting point: the old behaviour (novelty + grid, alpha 0.5) plus cue and stem signals
DEFAULT = {"nov": 1.0, "grid": 0.45, "cue": 0.6, "event": 0.35, "stemstep": 0.2, "alpha": 0.5, "keep": 1.2}
MODEL = os.path.join(config.META_ROOT, "phrasing-model.json")


def cue_bars(t):
    """Bars (0-based) whose downbeat carries a hot cue (within 8% of a beat), excluding bar 0."""
    beats, fd, bpb = t["beats"], t["firstDownBeatIndex"], t["beatsPerBar"]
    out = set()
    for c in t.get("cues") or []:
        j = bisect.bisect_left(beats, c)
        cand = [x for x in (j - 1, j) if 0 <= x < len(beats)]
        if not cand:
            continue
        i = min(cand, key=lambda x: abs(beats[x] - c))
        iv = beats[min(i + 1, len(beats) - 1)] - beats[max(i - 1, 0)]
        if abs(beats[i] - c) < 0.08 * iv and (i - fd) % bpb == 0 and i > fd:
            out.add((i - fd) // bpb)
    return out


def cue_labels(t, o=None):
    """{bar (0-based): (type, note, cue name)} for djay cues named with a section word ("Verse 2", "chorus"),
    each snapped to the nearest bar line. These are your own section marks: they win over the analysis.
    A cue off the downbeat (often a grid whose "1" is off) goes to the nearer bar line, or, given the phrase
    grid's phase `o`, to whichever of the two bar lines around it is a 4-bar phrase line."""
    beats, fd, bpb = t["beats"], t["firstDownBeatIndex"], t["beatsPerBar"]
    nbars = len(t["barStarts"])
    out = {}
    for time, name in sorted(t.get("namedCues") or []):
        sec = label.cue_section(name)
        if not sec or not beats:
            continue
        j = bisect.bisect_left(beats, time)
        i = min((x for x in (j - 1, j) if 0 <= x < len(beats)), key=lambda x: abs(beats[x] - time))
        lo, k = divmod(i - fd, bpb)
        b = lo + 1 if 2 * k >= bpb else lo                     # nearest bar line; mid-bar goes to the next
        if k and o is not None:
            on = [x for x in (lo, lo + 1) if (x - o) % 4 == 0]
            if on:
                b = on[0]
        b = min(max(0, b), nbars - 1)
        out.setdefault(b, (*sec, " ".join(name.split())))
    return out


def signals(t, feats, nov, o, conf, series):
    """{signal: array of n + 1} for one track."""
    n = len(nov) - 1
    S = {k: np.zeros(n + 1) for k in SIGNALS}
    S["nov"] = np.asarray(nov, float)
    S["grid"] = np.array([segment.grid_bonus(b, o) * (0.35 + 0.65 * conf) for b in range(n + 1)])
    for b in cue_bars(t):
        if 0 < b < n:
            S["cue"][b] = 1.0
    for e in label.events(series):
        for d, v in ((0, 1.0), (-1, 0.5), (1, 0.5)):
            b = e["bar"] + d
            if 0 < b < n:
                S["event"][b] = max(S["event"][b], v)
    steps = [segment.step_change(segment.zscore(feats[k])[:, 0], 2) for k in ("stem_drums", "stem_vocals", "stem_bass") if k in feats]
    if steps:
        S["stemstep"] = np.max(steps, axis=0)
    for k in SIGNALS:
        S[k][0] = S[k][n] = 0
    return S


def gain(S, w):
    return sum(w.get(k, 0) * S[k] for k in SIGNALS) - w.get("alpha", 0.5)


def protected(S, w):
    """Bar lines with enough evidence (all signals, weighted) to survive the merging of same-sounding
    neighbours: a cue inside one long instrumental, the drums coming in, a strong 16-bar line."""
    strength = gain(S, w) + w.get("alpha", 0.5)
    return {int(b) for b in np.nonzero(strength >= w.get("keep", 0.6))[0]}


def load_model():
    try:
        with open(MODEL) as f:
            m = json.load(f)
        w = {k: float(m["weights"][k]) for k in DEFAULT}
        return w, m
    except (OSError, ValueError, KeyError, TypeError):
        return dict(DEFAULT), None


def save_model(w, info):
    config.require_drive()
    os.makedirs(os.path.dirname(MODEL), exist_ok=True)
    tmp = MODEL + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"weights": w, **info}, f, indent=1)
    os.replace(tmp, MODEL)
