"""djay Pro 6's beat grid, worked out from what djay 6 still keeps readable. Standard library only: it reads nothing
itself (the server hands it djay's decoded library records) and writes nothing.

djay Pro 6 encrypts each song's analysis (its grid, waveform and sections), but its library database stays plain, and
some of what's in it sits on djay 6's grid:

  magicStartCueTime       (mediaItemLocalAnalyzedData) the Magic start cue: beat 1 of a bar
  Magic Cue Points        hot cues named for a section (Intro, Verse, Chorus...): beat 1 of a bar
  your djay 6 grid fixes  beatGridEdits firstDownbeatPosition and downbeatMarkers: beat 1, as times
  a hot cue named "1"     one you set in djay with Quantize on, to tell Phrase DJ where beat 1 is
  other hot cues          on djay's grid when Quantize was on: votes only
  the BPM                 mediaItemAnalyzedData (manualBPM first)

On steady songs the start cue and the Magic Cues are whole bars apart at djay 6's BPM to the millisecond, so the grid
is rebuilt from them ("rebuilt"). Where djay's tempo moves they pin Phrase DJ's own estimate instead ("pinned"): the
estimate's beats, moved so each point is beat 1, and each stretch between two points evened out to whole bars. With
only votes, they choose the estimate's downbeat ("voted"); djay's BPM alone fixes a half- or double-time estimate
("octave"). Only djay 6's data counts: a song djay 6 hasn't analysed gets nothing here. A song with a grid djay 5 or
earlier made keeps that one: djay 6's is worked out only where there's none (the server decides).
"""
import hashlib
import json
import math

import djay_grid

ALGO = 1   # (bump when a rule changes: every song is worked out again)
SECTIONS = {"intro", "verse", "pre-chorus", "chorus", "bridge", "break", "breakdown", "buildup", "build-up", "drop",
            "instrumental", "outro"}   # djay 6's names for its sections (a cue you named, e.g. "Verse 2", is a vote)
ON_GRID = 0.010   # s: a point this close to djay's grid at its BPM is on it
AGREE = 0.030     # s: an estimated beat this close to djay's point already agrees with it, and stays where it is
SNAP = 0.060      # s: a vote this close to a beat counts for that beat
WEIGHT = {"edit": 4.0, "marker": 4.0, "hint": 3.0, "start": 2.0, "magic": 1.0, "first": 0.5, "earliest": 0.5, "cue": 0.5,
          "loop": 0.0}
NAMES = {"start": "start cue", "magic": "Magic Cue", "edit": "djay downbeat", "marker": "djay marker", "hint": "cue \"1\"",
         "cue": "hot cue", "first": "first Magic Cue", "earliest": "earliest Magic Cue", "loop": "loop"}


def _time(v):
    """A time from djay's record (a number, or a cue's time), or None for an empty slot."""
    if isinstance(v, dict):
        v = v.get("time")
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0:
        return None
    return float(v)


def collect(local, analyzed, user, duration=None):
    """The djay 6 evidence for one song from its decoded records (local: mediaItemLocalAnalyzedData, analyzed:
    mediaItemAnalyzedData, user: mediaItemUserData), or None when djay 6 hasn't analysed it."""
    if not isinstance(local, dict):
        return None
    analyzed = analyzed if isinstance(analyzed, dict) else {}
    user = user if isinstance(user, dict) else {}
    bpm = user.get("manualBPM") or analyzed.get("manualBPM") or analyzed.get("bpm")
    pts, review = [], []

    def add(v, kind, src, exact, label=None, length=None):
        t = _time(v)
        if t is None or (duration and t > duration):
            return
        p = {"t": round(t, 5), "kind": kind, "src": src, "exact": exact}
        if label:
            p["label"] = label
        if length:
            p["len"] = round(length, 5)
        pts.append(p)

    add(local.get("magicStartCueTime"), "bar", "start", True)
    add(local.get("magicFirstCuePointTime"), "bar", "first", False)
    add(local.get("magicEarliestCuePointTime"), "bar", "earliest", False)
    magic = bool(user.get("magicCuePointsSuperseded") or local.get("magicCuePointsRevision"))
    for c in user.get("cuePoints") or []:
        if not isinstance(c, dict) or _time(c) is None:
            continue
        name, end = str(c.get("comment") or "").strip(), c.get("endTime")
        if isinstance(end, (int, float)) and end > c["time"]:
            add(c, "beat", "loop", False, name or None, end - c["time"])
        elif name == "1":
            add(c, "bar", "hint", True, name)
        elif magic and name.lower() in SECTIONS:   # (djay 6.0.2 colours them; earlier ones have no colour)
            add(c, "bar", "magic", True, name)
        else:
            add(c, "bar", "cue", False, name or None)
    for lp in user.get("loopRegions") or []:
        if isinstance(lp, dict) and isinstance(lp.get("endTime"), (int, float)) and _time(lp.get("startTime")) is not None \
                and lp["endTime"] > lp["startTime"]:
            add(lp["startTime"], "beat", "loop", False, None, lp["endTime"] - lp["startTime"])
    e = user.get("beatGridEdits")
    if isinstance(e, dict):
        add(e.get("firstDownbeatPosition"), "bar", "edit", True)
        for m in e.get("downbeatMarkers") or []:
            if isinstance(m, dict):
                add(m.get("position"), "bar", "marker", True)
        if e.get("nrOfBeatShift") or e.get("fractionalBeatShift"):
            review.append("a grid edit in djay that moves beats, which can't be read")
    return {"bpm": float(bpm) if bpm else None, "straight": analyzed.get("isStraightGrid"), "duration": duration,
            "points": _one_per_time(pts), "review": review}


def _one_per_time(pts):
    """Points closer than 2 ms are one point: the strongest of them."""
    out = []
    for p in sorted(pts, key=lambda p: p["t"]):
        if out and p["t"] - out[-1]["t"] < 0.002:
            if (p["kind"] == "bar", p["exact"], WEIGHT.get(p["src"], 0)) > (out[-1]["kind"] == "bar", out[-1]["exact"], WEIGHT.get(out[-1]["src"], 0)):
                out[-1] = p
            continue
        out.append(p)
    return out


def sig(ev):
    """Identifies the evidence (and this module's rules): a song is worked out again only when it changes."""
    if not ev:
        return None
    s = json.dumps([ALGO, ev.get("bpm") and round(ev["bpm"], 4), ev.get("straight"),
                    [[p["t"], p["kind"], p["src"], p["exact"], p.get("len")] for p in ev["points"]]], separators=(",", ":"))
    return hashlib.sha1(s.encode()).hexdigest()[:12]


def raw_sig(raw):
    """Identifies an estimate a grid was worked out on (None: none was used)."""
    if not raw or not raw.get("beats"):
        return None
    return djay_grid.signature(raw["beats"], raw.get("firstDownBeatIndex") or 0)


def _median_step(beats):
    d = sorted(b - a for a, b in zip(beats, beats[1:]))
    return d[len(d) // 2] if d else 0.0


def _beats_apart(dt, step):
    """How far `dt` is from a whole number of beats, in seconds."""
    n = round(dt / step)
    return abs(dt - n * step)


def _mark(p, used, ms=None):
    out = {"t": p["t"], "src": p["src"], "used": used}
    if p.get("label"):
        out["label"] = p["label"]
    if ms is not None:
        out["ms"] = round(ms, 1)
    return out


def _vote(beats, bpb, pts):
    """{phase: weight}: the bar phases votes (points within SNAP of a beat) ask for."""
    out = {}
    for p in pts:
        w = WEIGHT.get(p["src"], 0)
        if not w or p["kind"] != "bar" or not beats:
            continue
        i = djay_grid._nearest(beats, p["t"])
        if abs(beats[i] - p["t"]) <= SNAP:
            out[i % bpb] = out.get(i % bpb, 0) + w
    return out


def _fit(exact, ref, step):
    """The beat length the exact points give, counting beats at `step`."""
    ns = [round((p["t"] - ref["t"]) / step) for p in exact]
    mn, mt = sum(ns) / len(ns), sum(p["t"] for p in exact) / len(exact)
    den = sum((n - mn) ** 2 for n in ns)
    return sum((n - mn) * (p["t"] - mt) for n, p in zip(ns, exact)) / den if den else step


def _rebuild(ev, exact, votes, step, bpb, raw_beats, force=False, fit=False):
    """A straight grid at djay's BPM through the exact points, or None: they don't all sit on one (a tempo that moves
    puts some off it, and then the estimate is pinned instead). fit: djay's BPM may be a hair off its own grid, so the
    tempo the points give may be used (only while there's no estimate to pin). force: one point is enough."""
    if not exact:
        return None
    ref = max(exact, key=lambda p: (WEIGHT[p["src"]], -p["t"]))
    span = (max(p["t"] for p in exact) - min(p["t"] for p in exact)) / step
    if len(exact) == 1 or span < 2 * bpb:   # (one point, or points a bar apart: they say nothing about the tempo)
        if not (force or ev.get("straight") is True):
            return None
    elif any(_beats_apart(p["t"] - ref["t"], step) > ON_GRID for p in exact):
        st = _fit(exact, ref, step) if fit else step
        if st == step or abs(60 / st - 60 / step) > 0.05 or any(_beats_apart(p["t"] - ref["t"], st) > ON_GRID for p in exact):
            return None
        step = st
    on = exact
    start = max(0.0, raw_beats[0] - step / 2) if raw_beats else 0.0
    end = raw_beats[-1] + step / 2 if raw_beats else (ev.get("duration") or max(p["t"] for p in exact) + bpb * step)
    k0 = int(math.floor((ref["t"] - start) / step + 1e-9))
    first = ref["t"] - k0 * step
    beats = [first + i * step for i in range(int((end - first) / step) + 1)]
    phases = {}
    for p in on:
        i = k0 + round((p["t"] - ref["t"]) / step)
        phases[i % bpb] = phases.get(i % bpb, 0) + WEIGHT[p["src"]]
    for ph, w in _vote(beats, bpb, votes).items():
        phases[ph] = phases.get(ph, 0) + w
    fd = max(phases, key=lambda ph: (phases[ph], ph == k0 % bpb))
    pts = [_mark(p, "grid" if (k0 + round((p["t"] - ref["t"]) / step)) % bpb == fd else "beat",
                 _beats_apart(p["t"] - ref["t"], step) * 1000) for p in on]
    worst = max((q["ms"] for q in pts), default=0.0)
    return {"how": "rebuilt", "beats": [round(b, 5) for b in beats], "firstDownBeatIndex": fd, "beatsPerBar": bpb,
            "bpm": round(60 / step, 3), "points": pts, "worstMs": worst}


def _fold(beats, fd, factor, pts):
    """An estimate at a multiple of djay's tempo brought to djay's: every other beat kept (the half the points sit
    on), or a beat put between every two."""
    while factor >= 2:
        def miss(par, beats=beats):
            kept = beats[par::2]
            return sum(min(abs(kept[djay_grid._nearest(kept, p["t"])] - p["t"]), 1.0) for p in pts) if kept else 0
        par = min((0, 1), key=lambda par: (miss(par), par != fd % 2))
        beats, fd, factor = beats[par::2], max(0, fd - par) // 2, factor / 2
    while factor <= .5:
        beats = [x for a, b in zip(beats, beats[1:]) for x in (a, (a + b) / 2)] + beats[-1:]
        fd, factor = fd * 2, factor * 2
    return beats, fd


def _chain(beats, bpb, exact):
    """The exact points as pins [(beat index, point)]: the heaviest run in which each stretch between two pins is whole
    bars of the estimate's beats. (A point a beat or two off whole bars isn't on djay's bar line, e.g. a Magic Cue
    where a section starts off the bar: forcing it squeezes or stretches every beat between.)"""
    pins = []
    for p in sorted(exact, key=lambda p: p["t"]):
        i = djay_grid._nearest(beats, p["t"])
        if pins and i == pins[-1][0]:
            if WEIGHT[p["src"]] > WEIGHT[pins[-1][1]["src"]]:
                pins[-1] = (i, p)
            continue
        pins.append((i, p))
    best = []
    for s in range(len(pins)):
        run = [pins[s]]
        for i, p in pins[s + 1:]:
            if (i - run[-1][0]) % bpb == 0:
                run.append((i, p))
        if sum(WEIGHT[p["src"]] for _, p in run) > sum(WEIGHT[p["src"]] for _, p in best):
            best = run
    return best


def _pin(beats, bpb, run):
    """The estimate's beats moved onto the pins: before the first and after the last by that pin's offset; between two,
    stretched evenly (the estimate's own spacing kept) so both pins land exactly."""
    i0, p0 = run[0]
    out = [b + p0["t"] - beats[i0] for b in beats[:i0]]
    for (ia, pa), (ib, pb) in zip(run, run[1:]):
        ba, bb = beats[ia], beats[ib]
        out += [pa["t"] + (b - ba) * (pb["t"] - pa["t"]) / (bb - ba) for b in beats[ia:ib]]
    il, pl = run[-1]
    out += [b + pl["t"] - beats[il] for b in beats[il:]]
    return out, i0 % bpb


def _on_estimate(ev, exact, votes, step, bpb, raw):
    """djay 6's points applied to Phrase DJ's estimate: pinned, voted, octave, or None (nothing to change)."""
    beats, fd = list(raw["beats"]), int(raw.get("firstDownBeatIndex") or 0)
    est_step = _median_step(beats)
    if est_step <= 0:
        return None
    ratio, octave = step / est_step, 1
    if not 0.94 <= ratio <= 1.06:
        f = 2.0 ** round(math.log2(ratio))
        if f == 1 or abs(ratio / f - 1) > 0.06:   # (3:2 or worse: the estimate's beats are no use with djay's tempo)
            out = _rebuild(ev, exact, votes, step, bpb, beats, force=True)
            if out:
                out["note"] = "the estimate's tempo didn't match djay's"
            return out
        beats, fd = _fold(beats, fd, f, exact or votes)
        octave = f
    run = _chain(beats, bpb, exact)
    pts = []
    if run:
        pinned = {id(p) for _, p in run}
        offs = {id(p): (p["t"] - beats[i]) * 1000 for i, p in run}
        # (a beat already within AGREE of djay's point stays: the pin then only says it's beat 1)
        beats, fd = _pin(beats, bpb, [(i, p if abs(offs[id(p)]) > AGREE * 1000 else {**p, "t": beats[i]}) for i, p in run])
        pts = [_mark(p, "pin", offs[id(p)]) if id(p) in pinned else _mark(p, "dropped") for p in exact]
        how = "pinned"
    else:
        ph = _vote(beats, bpb, votes)
        total = sum(ph.values())
        win = max(ph, key=ph.get) if ph else None
        if win is not None and win != fd % bpb and ph[win] >= 1.0 and ph[win] >= .6 * total:
            fd, how = win, "voted"
            pts = [_mark(p, "vote") for p in votes if WEIGHT.get(p["src"]) and p["kind"] == "bar"]
        elif octave != 1:
            how = "octave"
        else:
            return None
    return {"how": how, "beats": [round(b, 5) for b in beats], "firstDownBeatIndex": fd % bpb, "beatsPerBar": bpb,
            "bpm": round(ev["bpm"], 3), "octave": octave, "points": pts,
            "worstMs": max((abs(q["ms"]) for q in pts if "ms" in q), default=0.0)}


def solve(ev, raw=None):
    """The song's djay 6 grid ({how, beats, firstDownBeatIndex, beatsPerBar, bpm, points, ...}), or None: no djay 6
    evidence, or nothing it changes. raw: Phrase DJ's estimate (phrase_grids), if there is one."""
    if not ev or not ev.get("bpm") or not 30 <= ev["bpm"] <= 300:
        return None
    step = 60.0 / ev["bpm"]
    raw_beats = list((raw or {}).get("beats") or [])
    bpb = int((raw or {}).get("beatsPerBar") or 4)
    exact = [p for p in ev["points"] if p["exact"] and p["kind"] == "bar"]
    votes = [p for p in ev["points"] if not (p["exact"] and p["kind"] == "bar")]
    out = _rebuild(ev, exact, votes, step, bpb, raw_beats, fit=not raw_beats)
    used_raw = bool(raw_beats)
    if out is None and len(raw_beats) >= 2 * bpb:
        out = _on_estimate(ev, exact, votes, step, bpb, raw)
    if not out or len(out["beats"]) < 2 * bpb:
        return None
    out.update(version=ALGO, sig=sig(ev), rawSig=raw_sig(raw) if used_raw else None)
    if ev.get("review"):
        out["review"] = list(ev["review"])
    return out


def describe(block):
    """One line for the log and the page: how the grid was worked out."""
    if not block:
        return ""
    used = [q for q in block.get("points") or [] if q["used"] in ("grid", "beat", "pin", "vote")]
    counts = {}
    for q in used:
        counts[q["src"]] = counts.get(q["src"], 0) + 1
    what = ", ".join(f"{n} {NAMES.get(s, s)}{'s' if n > 1 else ''}" if n > 1 or s != "start" else NAMES[s]
                     for s, n in sorted(counts.items(), key=lambda kv: -WEIGHT.get(kv[0], 0)))
    bpm = f"{block['bpm']:.2f} BPM"
    how = block["how"]
    if how == "rebuilt":
        s = f"rebuilt at {bpm} from {what} (worst {block.get('worstMs', 0):.1f} ms)"
    elif how == "pinned":
        s = f"Phrase DJ's beats pinned to {what}"
    elif how == "voted":
        s = f"downbeat from {what}"
    else:
        s = f"tempo set to djay's {bpm}"
    oc = block.get("octave") or 1
    if oc != 1:
        s += f"; the estimate was {'double' if oc > 1 else 'half'} time"
    if block.get("note"):
        s += f"; {block['note']}"
    return s


def summary(block):
    """What the song lists need from a block (no beats)."""
    if not block:
        return None
    return {"how": block["how"], "bpm": block.get("bpm"), "worstMs": block.get("worstMs"),
            "points": sum(1 for q in block.get("points") or [] if q["used"] in ("grid", "pin")),
            "about": describe(block)}


def usable(block, raw=None):
    """A block that still fits: made by these rules, and on the estimate it was worked out on (if any)."""
    return bool(block) and block.get("version") == ALGO and len(block.get("beats") or []) >= 2 and \
        (block.get("rawSig") is None or block["rawSig"] == raw_sig(raw))



