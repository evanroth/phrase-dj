"""djay Pro's effective beat grid: its automatic grid (from the .djayMetadata analysis file) with the grid
edits you made in djay applied (mediaItemUserData.beatGridEdits). Standard library only; read-only.

djay stores grid edits apart from the analysis, so reading the analysis alone gives the wrong downbeat on
any track whose grid you fixed in djay. Rules here are the ones checked against your hot cues (cues set on
a downbeat should land on beat 1 of a bar), see phrasing/check_grid.py:

  firstDownbeatPosition   "the 1" set in djay: the downbeat is the detected beat nearest that time.
  downbeatMarkers         manual markers, each a downbeat: djay's detected beats are kept, and from each
                          marker on they're re-phased so the marker's beat lands exactly on the marker.
                          Beats within half a beat before the next marker are absorbed; a stretch that still
                          isn't whole bars is spaced evenly over the nearest whole number of bars, so every
                          bar has beatsPerBar beats.
  fractionalBeatShift     every beat moved later by that fraction of its beat (applied first).
  before the first beat   the 1 (or a marker) set more than half a beat before djay's first detected beat: the
                          grid is extended back to it at the first beat's spacing (djay's grid reaches there too).
  nrOfBeatShift           not understood yet; on tracks that have it, applying the other edits scored worse
                          than djay's automatic grid, so those tracks keep the automatic grid.
Tempo exponents (×2/÷2), startBarPosition and useStraightBeats aren't reproduced (no clear evidence); all
unreproduced fields are reported in grid["djayEdits"]["ignored"].
"""
import bisect

KNOWN_IGNORED = ("firstGridSegmentTempoExponent", "lastGridSegmentTempoExponent", "startBarPosition", "useStraightBeats")


def _nearest(beats, t):
    j = bisect.bisect_left(beats, t)
    cand = [i for i in (j - 1, j) if 0 <= i < len(beats)]
    return min(cand, key=lambda i: abs(beats[i] - t))


def _median_interval(beats):
    d = sorted(b - a for a, b in zip(beats, beats[1:]))
    return d[len(d) // 2] if d else 0.5


def _with_markers(beats, bpb, markers):
    med = _median_interval(beats)
    M = sorted(m for m in markers if beats[0] - med <= m <= beats[-1] + med)
    idx, keep = [], []
    for m in M:  # one marker per detected beat
        i = _nearest(beats, m)
        if idx and i <= idx[-1]:
            continue
        idx.append(i); keep.append(m)
    if not keep:
        return None
    M = keep
    out = [b for b in beats[:idx[0]] if b < M[0] - 0.5 * med]  # before the first marker, as detected
    fd = len(out) % bpb
    for j, i0 in enumerate(idx):
        shift = M[j] - beats[i0]
        if j + 1 < len(idx):
            seg = [b + shift for b in beats[i0:idx[j + 1]]]
            seg = [b for b in seg if b < M[j + 1] - 0.5 * med]
            if len(seg) % bpb:  # not whole bars: even spacing over the nearest whole number of bars
                n = bpb * max(1, round(len(seg) / bpb))
                seg = [M[j] + k * (M[j + 1] - M[j]) / n for k in range(n)]
        else:
            seg = [b + shift for b in beats[i0:]]
        out += seg
    return out, fd


def signature(beats, fd, edited_bpb=None):
    """Identifies a grid (beat times + downbeat), so saved sections can tell when djay's grid changed. A bar length
    you changed in the grid editor (edited_bpb) counts too: the beats are the same, but the bar numbers aren't."""
    if not beats:
        return ""
    return f"{len(beats)}|{fd}|{beats[0]:.3f}|{beats[-1]:.3f}|{sum(beats):.2f}" + (f"|{edited_bpb}" if edited_bpb else "")


def _extend_back(beats, t):
    """The beats with more prepended, at the first beat's spacing, back to time `t` (the 1 set before djay's first
    detected beat, as djay extends its grid there); none before half a beat ahead of the song's start, and one a
    hair before the start is put at 0. Unchanged when `t` isn't more than half a beat before the first beat."""
    if len(beats) < 2:
        return beats
    d = beats[1] - beats[0]
    if d <= 0:
        return beats
    lo = max(t, 0) - d / 2
    add = []
    b = beats[0] - d
    while b >= lo:
        add.append(max(0.0, round(b, 5)))
        b -= d
    return add[::-1] + beats if add else beats


def effective_grid(grid, edits):
    """`grid`: djay_export's beatGrid (beats, firstDownBeatIndex, beatsPerBar, ...). `edits`: the track's
    beatGridEdits (or None). Returns a new grid dict of the same shape, plus djayEdits and the automatic
    downbeat as djayAutoFirstDownBeatIndex."""
    g = dict(grid or {})
    beats, bpb = list(g.get("beats") or []), g.get("beatsPerBar") or 4
    g["djayAutoFirstDownBeatIndex"] = g.get("firstDownBeatIndex") or 0
    applied, ignored = [], [k for k in KNOWN_IGNORED if (edits or {}).get(k) not in (None, 0, 0.0, False)]
    if not beats or not edits:
        g["djayEdits"] = {"applied": applied, "ignored": ignored}
        return g
    if edits.get("nrOfBeatShift"):  # can't reproduce this one: keep djay's automatic grid as it is
        g["djayEdits"] = {"applied": [], "ignored": ["nrOfBeatShift"] + [k for k in ("downbeatMarkers", "firstDownbeatPosition", "fractionalBeatShift")
                                                                        if edits.get(k) not in (None, 0, 0.0, [])] + ignored}
        return g
    fr = edits.get("fractionalBeatShift") or 0
    if fr and len(beats) > 1:
        iv = [y - x for x, y in zip(beats, beats[1:])] + [beats[-1] - beats[-2]]
        beats = [b + fr * d for b, d in zip(beats, iv)]
        g["beats"] = [round(b, 5) for b in beats]
        applied.append("fractionalBeatShift")
    markers = [m.get("position") for m in edits.get("downbeatMarkers") or [] if isinstance(m, dict) and m.get("position") is not None]
    # the 1 (or the first marker) set before djay's first detected beat: the grid reaches back to it, as djay's does
    # (else the 1 was taken to the first detected beat, and every bar came a beat or more late)
    fdp = edits.get("firstDownbeatPosition")
    first = min(markers) if markers else fdp if fdp is not None and fdp >= 0 else None
    if first is not None:
        longer = _extend_back(beats, first)
        if len(longer) != len(beats):
            beats = longer
            g["beats"] = [round(b, 5) for b in beats]
            applied.append("grid extended back to the 1")
    done = _with_markers(beats, bpb, markers) if markers else None
    if done:
        g["beats"], g["firstDownBeatIndex"] = [round(b, 5) for b in done[0]], done[1]
        applied.append("downbeatMarkers")
    elif fdp is not None and fdp >= 0:
        g["firstDownBeatIndex"] = _nearest(beats, fdp) % bpb
        applied.append("firstDownbeatPosition")
    if done and fdp is not None:
        applied.append("firstDownbeatPosition (markers decide)")
    if applied and "downbeats" in g:   # (djay's downbeats, of the grid before its edits: of this one now)
        g["downbeats"] = g["beats"][(g.get("firstDownBeatIndex") or 0)::bpb]
    g["djayEdits"] = {"applied": applied, "ignored": ignored}
    return g
