"""Auto-DJ transition planner: phrase-aware, stem-by-stem.

A transition is planned in BARS: bars of the outgoing track (O) are the clock; the incoming track (I) is
locked to it beat for beat (sync is always on) and plays straight through from where it comes in (no loops,
no jumps), so its phrase grid runs alongside O's. Stems move as three groups: vocals (V), drums (D) and
other + bass (B). The same group is never audible on both decks: swaps happen on one beat 1, the outgoing
group fading out just before it and the incoming one fading in from it (a few ms each, no overlap).

Priorities (Evan, 2026-10-16), in order:
  1. Phrase break points in Verse and Chorus line up: while both tracks play, every Verse/Chorus phrase line
     of O should meet one of I's (scored; the best-aligned plan wins).
  2. When I's vocals come in, they come in on a Verse/Chorus phrase line of I, on a Verse/Chorus phrase end
     of O (a rule, not a preference).
  3. No Intro or Outro by default: I never comes in at its start or in its Intro, O is gone before its Outro.
  4. Then: close to the play-time target, a blend length in the middle of the range.

Styles:
  A "drums first"   O drops D, I's D comes in on the same 1 → on a phrase B swaps → blend: O vocals over
                    I drums + other/bass → at a Verse/Chorus phrase end of O, O's vocals echo out and I's
                    come in (I has reached a vocal phrase of its own there). O is gone.
  B "vocals first"  at a Verse/Chorus phrase end of O, I's vocals come in alone → blend: I vocals over O drums
                    + other/bass → O's other/bass drops for a moment → on a phrase I's drums + other/bass come
                    in and O's drums leave.
  C "swap"          transition length 0: everything swaps on one beat 1, phrase line to phrase line.
Tempo glides from O's BPM to I's over the transition (I starts at O's tempo).

Effects on each move (Evan, 2026-10-17): a stem leaving goes with an echo out (most often), a high- or low-pass
sweep over the bar before the line, or a fade over that bar; drums and other + bass coming in fade or sweep in
over the bar before the line too, full on it (2026-10-17); vocals coming in just start. Stems leaving together (or coming in together) on one
line share an effect. The pick is random but fixed for a pair of tracks.

Keys (Evan, 2026-10-17): the planner may change a song's key by up to "keyRange" semitones (tempo and grid never
change). What has to agree is what sounds together: drums first, O's vocals over I's music; vocals first, I's vocals
over O's music. It prefers shifting the incoming song, from before it's heard, so nobody hears a change (its vocals
are shifted with it when they come in, to stay in key with its music); in a vocals-first blend it may instead
retune O's music on the line where O's vocals leave (heard, so it costs more). O's vocals are never retuned.

plan(o, i, params, avoid) -> dict (steps for the engine + a readable timeline), or None if no musical plan
exists. `avoid`: I's bars it has come in at before (a small penalty, so repeat plays vary).
"""
import bisect
import math
import random

DEFAULTS = {"keyRange": 2, "blendMin": 4, "blendMax": 16, "transitionMax": 32, "playTime": 0.6, "bpmRange": 0.05, "minBar": 0,
            "minAfter": 32,  # bars the incoming track must still have once it has taken over
            "rampFrames": 220, "echoBeats": 1, "echoFeedback": 0.55,
            "skipIntroOutro": True}
GROUPS = ("V", "D", "B")
# effects for a stem leaving / coming in, with how often each is picked (params "fxOut" / "fxIn" override)
CAM = [8, 3, 10, 5, 12, 7, 2, 9, 4, 11, 6, 1]  # same table as the viewer (viz_template.html)


def camelot(key_index):
    """djay key index -> (Camelot number, 'A' minor / 'B' major). Index k = i >> 1 is a major key and its
    relative minor (C / Am, D♭ / B♭m ...), which share a Camelot number; the low bit says minor."""
    if key_index is None:
        return None
    return CAM[int(key_index) >> 1], "A" if int(key_index) & 1 else "B"


def key_score(a, b):
    """0 = same or neighbour on the Camelot wheel (mixes cleanly) ... 3 = clashing; 1.5 if unknown."""
    ca, cb = camelot(a), camelot(b)
    if not ca or not cb:
        return 1.5
    d = min((ca[0] - cb[0]) % 12, (cb[0] - ca[0]) % 12)
    if ca[1] == cb[1]:
        return 0 if d <= 1 else 1 if d == 2 else 3
    return 0.5 if d == 0 else 2 if d == 1 else 3


def key_shift(k, semitones):
    """A djay key index moved by semitones (k >> 1 runs chromatically for both majors and minors)."""
    if k is None:
        return None
    return ((((int(k) >> 1) + int(semitones)) % 12) << 1) | (int(k) & 1)


# key change costs, per semitone: the incoming song (unheard when it happens; its vocals end up shifted), or O's
# music on a line (heard). A clash costs more than any shift in range.
K_CLASH, K_IN, K_OUT = 3.0, 0.7, 1.0


def key_plan(style, p):
    """{"in": semitones for all of I, "outMusic": O's music's new shift (or None), "score": key_score after, "base":
    before} — what sounds together decides: A: O's vocals over I's music; B: I's vocals over O's music; C: nothing."""
    ok, ik, R = p.get("oKey"), p.get("iKey"), max(0, int(p.get("keyRange") or 0))
    cur = p.get("oShift") or {}
    om, ov = int(cur.get("music") or 0), int(cur.get("vocals") or 0)
    if ok is None or ik is None or style == "C":
        return {"in": 0, "outMusic": None, "score": None if ok is None or ik is None else key_score(key_shift(ok, ov), ik), "base": None}
    against = key_shift(ok, ov if style == "A" else om)       # the part of O that sounds with I
    base = key_score(against, ik)
    best = (K_CLASH * base, 0, 0, None, base)                  # (cost, |shift|, in, outMusic, score)
    for s in range(-R, R + 1):                                 # shift the incoming song
        sc = key_score(against, key_shift(ik, s))
        if s and base - sc < 1:                                # only for a real gain (a relative major/minor is fine as it is)
            continue
        best = min(best, (K_CLASH * sc + K_IN * abs(s), abs(s), s, None, sc), key=lambda x: (x[0], x[1]))
    if style == "B":                                           # or retune O's music where its vocals leave
        for t in range(-R, R + 1):
            if t == om:
                continue
            sc = key_score(key_shift(ok, t), ik)
            if base - sc < 1:
                continue
            best = min(best, (K_CLASH * sc + K_OUT * abs(t - om), abs(t - om), 0, t, sc), key=lambda x: (x[0], x[1]))
    return {"in": best[2], "outMusic": best[3], "score": best[4], "base": base}


FX_OUT = {"echo": 0.55, "hpf": 0.15, "lpf": 0.15, "fade": 0.15}
FX_IN = {"fade": 1 / 3, "hpf": 1 / 3, "lpf": 1 / 3}
GROUP_NAME = {"V": "vocals", "D": "drums", "B": "other + bass"}
FX_NAME = {"echo": "echo out", "hpf": "high-pass sweep", "lpf": "low-pass sweep", "fade": "fade", "cut": "straight in"}
VOCAL_ON = 0.3
# a vocal comes in only where it really sings: over the 16 bars from where it comes in, at least SUNG_MIN of its vocal
# stem's waveform shows (not a few words in a part labelled Verse / Chorus). "Shows": the stem's envelope at least
# SUNG_LEVEL of full scale (~ -30 dBFS: what's visible in the lanes; below it is breath, reverb and bleed)
SUNG_MIN, SUNG_BARS, SUNG_LEVEL = 0.5, 16, 8 / 255
VC = ("Verse", "Chorus")
EDGE = ("Intro", "Outro")
# plan cost weights (lower cost wins): phrase alignment outweighs everything else
W_MATCH, W_MISS, W_TARGET, W_BLEND, W_START, W_AVOID, W_STRONG, W_RELAXED = 10, 6, 0.3, 0.1, 8, 2, 3, 40
W_HURRY = 4   # params.hurry (the Auto-DJ's NEXT): cost per bar the transition starts after the earliest it could
# silence: a transition bar whose whole mix is this far below the tracks' loud bars costs more than any phrase
# match can win back; a quiet one costs some; bringing in a stem where it has nothing to play costs a little
SILENT_DB, QUIET_DB, W_SILENT, W_QUIET, W_EMPTY_IN = -24, -12, 100, 6, 5
# a moment of silence inside a bar (a stop, a choppy break) that bar loudness averages away: the song's stems all below
# GAP_LEVEL of full scale for GAP_SECS or more. Before its transition the outgoing song plays alone: a bar like that
# there counts as silent, so the transition comes before it (AUTO-MODE is never silent)
GAP_LEVEL, GAP_SECS = 0.03, 0.2
# in a transition bar: the stems playing on both decks can't all be quiet together for longer than the shortest of
# their own silent moments; when even that is GAP_BLEND_SECS or more, the bar counts as silent (a drum-only bar's
# gaps between hits don't)
GAP_BLEND_SECS = 0.6


class Track:
    """What the planner needs about one track (from phrasing/analyze.analyze output)."""

    vact: list[float] | None = None
    gap: dict[str, list[float]] | None = None

    def __init__(self, r):
        self.uuid, self.title, self.artist = r["uuid"], r.get("title"), r.get("artist")
        self.bpm, self.bars, self.bpb = float(r["bpm"] or 120), int(r["bars"]), int(r.get("beatsPerBar") or 4)
        self.sections = r["sections"]
        self.lines = sorted({b - 1 for b in r.get("phrases") or [] if b >= 1} | {s["startBar"] - 1 for s in self.sections if s.get("startBeat", 1) == 1 and s["startBar"] >= 1})
        voc = r.get("barVocals") or [s.get("vocals") or 0 for s in self.sections for _ in range(int(s["bars"]))]
        voc = (voc + [0] * self.bars)[:self.bars]
        sm = [max(voc[b], (voc[b - 1] + voc[b + 1]) / 2 if 0 < b < self.bars - 1 else 0) for b in range(self.bars)]
        self.vocal = [x >= VOCAL_ON for x in sm]
        self.phrases = self._vocal_phrases()
        # section type of every bar, and where the body (no Intro / Outro) starts and ends
        self.type = [None] * self.bars
        starts = [(int(s["startBar"]) - 1, s["type"]) for s in self.sections]
        for k, (a, ty) in enumerate(starts):
            b = starts[k + 1][0] if k + 1 < len(starts) else self.bars
            for x in range(max(0, a), min(self.bars, b)):
                self.type[x] = ty
        self.body_start = next((b for b in range(self.bars) if self.type[b] != "Intro"), 0)
        self.body_end = next((b for b in range(self.bars - 1, -1, -1) if self.type[b] != "Outro"), self.bars - 1) + 1
        # the sections whose phrase lines must line up: Verse and Chorus; a track without any (an instrumental)
        # uses its other sections that aren't Intro / Outro
        self.main = VC if any(t in VC for t in self.type) else tuple({t for t in self.type if t and t not in EDGE})
        self.points = self._vc_points(starts)
        self.vc = sorted(self.points)
        # what each stem group really plays, per bar, as power relative to the track's loud bars (1 = a full,
        # loud bar of the whole track): the planner never leaves the mix near silent in a transition
        lv = r.get("barLevels")
        self.lev = None
        if lv and all(len(lv.get(g) or []) >= self.bars for g in GROUPS):
            pw = {g: [float(x) ** 2 for x in lv[g][:self.bars]] for g in GROUPS}
            tot = sorted(sum(pw[g][b] for g in GROUPS) for b in range(self.body_start, max(self.body_start + 1, self.body_end)))
            ref = tot[int(0.9 * (len(tot) - 1))] or 1.0
            self.lev = {g: [x / ref for x in pw[g]] for g in GROUPS}

    def level(self, g, b):
        """Power of group g in bar b (relative to the track's loud bars); None when unknown."""
        if self.lev is None:
            return None
        return self.lev[g][b] if 0 <= b < self.bars else 0.0

    def _vocal_phrases(self):
        """Runs of vocal bars (gaps of 1 bar bridged), as (start, end) in bars, end exclusive, snapped to lines."""
        runs, b = [], 0
        while b < self.bars:
            if self.vocal[b]:
                s = b
                while b < self.bars and (self.vocal[b] or (b + 1 < self.bars and self.vocal[b + 1])):
                    b += 1
                if b - s >= 2:
                    runs.append((self.snap(s), self.snap(b)))
            b += 1
        return [(s, e) for s, e in runs if e > s]

    def _vc_points(self, starts):
        """Phrase break points in Verse / Chorus: {bar: weight}. A line counts when the bar it starts or the bar
        it ends is Verse / Chorus; a section start you named with a djay cue ("Verse 2") weighs 2, another section
        boundary 1.5, a line inside a section 1, and a 4-bar step filling a long gap between lines inside a
        Verse / Chorus 0.5 (phrases the analysis didn't mark)."""
        bounds = {a for a, _ in starts} | {self.bars}
        named = {int(s["startBar"]) - 1 for s in self.sections if s.get("cue")}
        pts = {}
        for L in self.lines + [self.bars]:
            if self.vc_at(L) or self.vc_at(L - 1):
                pts[L] = 2.0 if L in named else 1.5 if L in bounds else 1.0
        for k, (a, ty) in enumerate(starts):
            if ty not in self.main:
                continue
            b = starts[k + 1][0] if k + 1 < len(starts) else self.bars
            ls = sorted({a, b} | {L for L in self.lines if a < L < b})
            for x, y in zip(ls, ls[1:]):
                if y - x >= 8 and (y - x) % 4 == 0:
                    for z in range(x + 4, y, 4):
                        pts.setdefault(z, 0.5)
        return pts

    def vc_at(self, bar):
        return 0 <= bar < self.bars and self.type[bar] in self.main

    def edge_in(self, a, b):
        """Any Intro / Outro bar in [a, b)?"""
        return any(self.type[x] in EDGE for x in range(max(0, a), min(self.bars, b)))

    def vocal_entry(self, bar):
        """Can I's vocals come in on this bar: a Verse / Chorus phrase line with vocals right after it, and singing
        most of the time from there (see SUNG_MIN)."""
        return bar in self.points and self.vc_at(bar) and any(self.vocal[bar:bar + 2]) and self.sung(bar, bar + SUNG_BARS) >= SUNG_MIN

    def sung(self, a, b):
        """The share of bars a..b (end exclusive) where the vocal stem's waveform shows; 1 when it isn't known."""
        v = getattr(self, "vact", None)
        if not v:
            return 1.0
        part = v[max(0, a):min(len(v), b)]
        return sum(part) / len(part) if part else 0.0

    def snap(self, bar, within=1):
        near = min(self.lines, key=lambda l: abs(l - bar)) if self.lines else bar
        return near if abs(near - bar) <= within else bar

    def line_at_or_after(self, bar, within=2):
        """The first phrase line at or after `bar` (at most `within` bars later), else None."""
        return next((l for l in self.lines if bar <= l <= bar + within), None)

    def first_vocal_start(self, after=0):
        return next((s for s, e in self.phrases if s >= after), None)

    def entry_bar(self, skip=True):
        """Where a set opens with this track: its first Verse / Chorus (else the first bar after the Intro)."""
        if not skip:
            return 0
        return next((b for b in self.vc if b >= self.body_start and self.vc_at(b)), self.body_start)

    def section_name(self, bar):
        return (self.type[bar] if 0 <= bar < self.bars else None) or "?"


def align(o, i, s, e, d):
    """Verse / Chorus phrase points of O in [s, e] against I's at the same moments (I bar = O bar + d):
    (matched weight, unmatched weight, matched count, count)."""
    lo, hi = bisect.bisect_left(o.vc, s), bisect.bisect_right(o.vc, e)
    ob = o.vc[lo:hi]
    ib = i.vc[bisect.bisect_left(i.vc, s + d):bisect.bisect_right(i.vc, e + d)]
    both = set(ob) & {b - d for b in ib}
    hit = sum(min(o.points[b], i.points[b + d]) for b in both)
    miss = sum(o.points[b] for b in ob if b not in both) + sum(i.points[b] for b in ib if b - d not in both)
    return hit, miss, len(both), len(set(ob) | {b - d for b in ib})


def align_q(o, i, s, e, E, q=1.0):
    """align() with I moving q of its bars per bar of O (half / double tempo: ½ or 2), I's bar E at O's bar s."""
    if q == 1:
        return align(o, i, s, e, E - s)
    to_i, to_o = (lambda b: E + (b - s) * q), (lambda b: s + (b - E) / q)
    ob = o.vc[bisect.bisect_left(o.vc, s):bisect.bisect_right(o.vc, e)]
    ib = i.vc[bisect.bisect_left(i.vc, to_i(s)):bisect.bisect_right(i.vc, to_i(e))]
    whole = lambda x: abs(x - round(x)) < 1e-6
    both = {b for b in ob if whole(to_i(b)) and round(to_i(b)) in i.points}
    hit = sum(min(o.points[b], i.points[round(to_i(b))]) for b in both)
    miss = sum(o.points[b] for b in ob if b not in both) + sum(i.points[b] for b in ib if not (whole(to_o(b)) and round(to_o(b)) in both))
    return hit, miss, len(both), len(set(ob) | {to_o(b) for b in ib})


def tempo_mul(i_bpm, o_bpm, rng):
    """Half / double tempo: I's beats per O beat (½, 1 or 2) that needs the smallest speed change, if it's within
    rng; else None. (A 70 BPM song after a 140 BPM one: ½, at its own speed.)"""
    best = min((0.5, 1.0, 2.0), key=lambda m: abs(i_bpm / (m * o_bpm) - 1))
    return best if abs(i_bpm / (best * o_bpm) - 1) <= rng else None


def plan(o, i, params=None, avoid=()):
    p = {**DEFAULTS, **(params or {})}
    pl = _plan(o, i, p, avoid)
    if p["transitionMax"] > 0 and (pl is None or pl["audible"]["silentBars"]):
        # no stem blend fits these two, or every one leaves a gap: a clean swap on phrase lines
        sw = _plan(o, i, {**p, "transitionMax": 0}, avoid)
        if sw and (pl is None or sw["cost"] < pl["cost"]):
            pl = sw
    if pl is None and p.get("skipIntroOutro", True):  # nothing outside Intro / Outro: allow them, at a cost
        pl = plan(o, i, {**p, "skipIntroOutro": False}, avoid)
        if pl:
            pl["cost"] += W_RELAXED; pl["relaxed"] = True
    return pl


W_FALLBACK = 1000   # a fallback plan loses to any musical one


def fallback(o, i, params=None):
    """The last resort when no musical plan exists from here (the set must never stop): a clean swap of every stem on
    O's next phrase line at or after minBar (else the next 4-bar line), into I at its first Verse / Chorus (else just
    after its Intro). Marked "fallback"; None only when O has no bar left."""
    p = {**DEFAULTS, **(params or {})}
    mb = max(0, int(p.get("minBar") or 0))
    if mb >= o.bars:
        return None
    lines = [b for b in sorted(set(o.lines) | set(o.vc)) if mb <= b < o.bars]
    s = lines[0] if lines and lines[0] - mb <= 16 else min(o.bars - 1, mb + (-mb) % 4)
    E = i.entry_bar(bool(p.get("skipIntroOutro", True)))
    if i.bars - E < 8:   # (a very short song: from its start)
        E = 0
    pl = _build(o, i, {"style": "C", "s": s, "end": s, "E": E, "aligned": 0, "points": 0}, p)
    pl = _finish(o, i, p, pl, W_FALLBACK, audibility(o, i, pl, mb))
    pl["fallback"] = True
    pl["timeline"].insert(0, f"{o.title} bar {s + 1}: no musical plan from here: a clean swap (fallback)")
    return pl


def _plan(o, i, p, avoid):
    skip = bool(p.get("skipIntroOutro", True))
    # half / double tempo: I moves q of its bars per bar of O (its beats per O beat, for bars of the same length)
    q = float(p.get("mul") or 1) * o.bpb / i.bpb
    whole = lambda x: abs(x - round(x)) < 1e-6
    bmin, bmax, tmax = int(p["blendMin"]), int(p["blendMax"]), int(p["transitionMax"])
    # Without measured stem levels or vocal phrases, use real phrase lines for a whole-song swap.
    # Frequency-band activity from the original is not evidence for an isolated vocal blend.
    phrase_swap = o.lev is None or i.lev is None or not o.phrases or not i.phrases
    if phrase_swap:
        tmax = 0
    mb = int(p.get("minBar") or 0)
    o_end = o.body_end if skip else o.bars           # O is gone by here (its Outro)
    target = mb + p["playTime"] * (max(mb, o_end) - mb)
    tb = p.get("targetBar")   # Extend / Shorten: as near this bar as the phrases allow (it outweighs the play time)
    if tb is not None:
        target = float(tb)
    min_after = int(p.get("minAfter") or 0)
    avoid = set(avoid or ())
    mid = (bmin + bmax) / 2
    i_ok = lambda a, b: a >= (0 if phrase_swap else 1) and b <= i.bars and not (skip and i.edge_in(a, b))
    o_ok = lambda a, b: a >= mb and b <= o_end and not (skip and o.edge_in(a, b))
    entries = ([b for b in i.vc if i.vc_at(b) and b >= 0] if phrase_swap else
               [b for b in i.vc if i.vocal_entry(b) and b >= 1])
    cands = []

    def add(style, s, end, E, cost, **kw):
        if not whole(E) or i.bars - (E + (end - s) * q) < min_after:
            return
        E = round(E)
        hit, miss, n, tot = align_q(o, i, s, end, E, q)
        off = abs(s - target)   # play time: mild within 16 bars of the target, steep beyond (a song isn't cut short)
        cost += -W_MATCH * hit + W_MISS * miss + W_TARGET * off + 2 * max(0, off - 16) + (W_AVOID if E in avoid else 0)
        if tb is not None:
            cost += 4 * off
        if p.get("hurry"):   # NEXT pressed: out as soon as a phrase allows, and quickly (a later start or a long blend costs)
            cost += W_HURRY * max(0, s - mb) + 0.5 * (end - s)
        cands.append((cost, {"style": style, "s": s, "end": end, "E": E, "aligned": n, "points": tot, **kw}))

    if tmax <= 0:  # C: swap on phrase lines; prefer vocal entries when measured stems support them
        for s in o.vc:
            if not (o.vc_at(s - 1) and o_ok(s, s + 1)):
                continue
            for E in entries:
                if i_ok(E, E + 1):
                    strong = o.points[s] >= 1.5 and i.points[E] >= 1.5
                    add("C", s, s, E, 6 - (W_STRONG if strong else 0))
    else:
        # A: the vocal moment t2 is a Verse/Chorus phrase end of O, where I reaches a vocal entry of its own
        for t2 in o.vc:
            if not o.vc_at(t2 - 1):
                continue
            for s in o.vc[:bisect.bisect_left(o.vc, t2)]:
                if t2 - s > tmax or t2 - s < bmin + 1 or not o_ok(s, t2):
                    continue
                # the other + bass swap: on a phrase line, leaving a blend in range (prefer one near the middle)
                t1s = [t for t in o.lines + o.vc if s < t < t2 and bmin <= t2 - t <= bmax] or \
                      [s + q for q in (8, 4, 2) if bmin <= t2 - s - q <= bmax]
                if not t1s:
                    continue
                t1 = min(set(t1s), key=lambda t: (abs((t2 - t) - mid), t))
                ov = sum(o.vocal[t1:t2]) / max(1, t2 - t1)   # O's vocals carry the blend: they should be there
                strong = o.points[t2] >= 1.5
                for Vi in entries:
                    E = Vi - (t2 - s) * q
                    if not whole(E) or not i_ok(round(E), Vi + 1):
                        continue
                    add("A", s, t2, E, W_BLEND * abs((t2 - t1) - mid) + 4 * (1 - ov)
                        - (W_STRONG if strong and i.points[Vi] >= 1.5 else 0), t1=t1, vi=Vi)
        # B: at a Verse/Chorus phrase end of O, I's vocals come in on one of its vocal entries
        for s in o.vc:
            if not o.vc_at(s - 1):
                continue
            strong = o.points[s] >= 1.5
            for blend in range(max(2, bmin), min(bmax, tmax) + 1):
                t1 = s + blend
                if t1 not in o.points and blend % 4:
                    continue
                if not o_ok(s, t1):
                    continue
                for E in entries:
                    if not i_ok(E, E + int(round(blend * q))):
                        continue
                    add("B", s, t1, E, 0.5 + W_BLEND * abs(blend - mid) + (0 if t1 in o.points else 2)
                        - (W_STRONG if strong and i.points[E] >= 1.5 else 0), t1=t1, vi=E)
    if not cands:
        return None
    if p.get("styleBias") in ("A", "B", "C"):
        cands = [c for c in cands if c[1]["style"] == p["styleBias"]] or cands
    # the best few on phrasing, each played through bar by bar for what the stems really have there
    best = None
    for cost, c in sorted(cands, key=lambda x: x[0])[:SILENCE_POOL]:
        b = _build(o, i, c, p)
        sil = audibility(o, i, b, p.get("minBar"))
        total = cost + sil["penalty"]
        if best is None or total < best[0]:
            best = (total, b, sil)
        if sil["penalty"] == 0:
            break   # sorted by cost: nothing after a clean one can beat the best so far
    assert best is not None  # at least one candidate above
    cost, pl, sil = best
    return _finish(o, i, p, pl, cost, sil)


def _finish(o, i, p, pl, cost, sil):
    """A chosen plan's cost, audibility and key changes."""
    pl["cost"] = round(cost, 2)
    pl["audible"] = sil
    k = pl["key"] = key_plan(pl["style"], p)
    if k["in"]:            # set on I before it's heard (the page does it when the plan arrives)
        pl["steps"].insert(0, {"oBar": pl["startOBar"], "deck": "in", "kind": "key", "part": "all", "semitones": k["in"]})
    if k["outMusic"] is not None:   # O's music, on the line where its vocals leave
        pl["steps"].append({"oBar": pl["startOBar"], "deck": "out", "kind": "key", "part": "music", "semitones": k["outMusic"]})
        pl["steps"].sort(key=lambda x: (x["oBar"], x["deck"] != "out"))
    if k["in"] or k["outMusic"] is not None:
        what = f"{i.title} shifted {k['in']:+d} semitones" if k["in"] else f"{o.title}'s music retuned to {k['outMusic']:+d} semitones"
        pl["timeline"].append(f"{o.title} bar {pl['startOBar'] + 1}: key: {what} (match {k['base']} → {k['score']})")
    return pl


SILENCE_POOL = 80
FADING = ("fade", "hpf", "lpf")


def audibility(o, i, pl, min_bar=None):
    """Play a plan through bar by bar with what each stem really has in those bars: the whole mix's level in every
    bar from just before the transition to just after it. A stem that's on but empty there adds nothing.
    Returns {penalty, silentBars, quietBars, emptyIns, minDb, bars: [dB...]}; no penalty when levels are unknown."""
    out = {"penalty": 0.0, "silentBars": 0, "quietBars": 0, "emptyIns": 0, "gapBars": 0, "minDb": None, "bars": []}
    s, end, E = pl["startOBar"], pl["endOBar"], pl["inEntryBar"]
    # before the transition: the outgoing song alone, whole (its silent moments are the mix's)
    gaps = (getattr(o, "gap", None) or {}).get("all") if isinstance(getattr(o, "gap", None), dict) else getattr(o, "gap", None)
    if gaps and min_bar is not None:
        out["gapBars"] = sum(1 for b in range(max(0, int(min_bar)), min(s - 1, len(gaps))) if gaps[b] >= GAP_SECS)
        out["silentBars"] += out["gapBars"]
    if o.lev is None or i.lev is None:
        out["penalty"] = W_SILENT * out["silentBars"]
        return out
    q = pl.get("mul", 1) * o.bpb / i.bpb
    ib = lambda b: int(E + (b - s) * q)
    on = {"out": {g: True for g in GROUPS}, "in": {g: False for g in GROUPS}}
    gains = [x for x in pl["steps"] if x["kind"] == "gain"]
    worst = math.inf

    def gap_of(t, g, bar):   # a stem group's longest silent moment in a bar (seconds; 0 unknown)
        gp = getattr(t, "gap", None)
        row = gp.get(g) if isinstance(gp, dict) else None
        return row[bar] if row and 0 <= bar < len(row) else 0.0
    for b in range(s - 1, end + 2):
        for x in gains:
            if x["oBar"] == b:
                on[x["deck"]][x["group"]] = x["value"] > 0
        tot = 0.0
        for g in GROUPS:
            ol, il = o.level(g, b), i.level(g, ib(b))
            if on["out"][g]:
                # a fade / filter out sweeps over the bar before its line: count that bar part-way
                leaving = any(x["deck"] == "out" and x["group"] == g and x["value"] == 0 and x["oBar"] == b + 1 and x["fx"] in FADING for x in gains)
                tot += ol * (0.3 if leaving else 1.0)
            elif any(x["deck"] == "out" and x["group"] == g and x["value"] == 0 and x["oBar"] == b and x["fx"] == "echo" for x in gains):
                tot += 0.1 * o.level(g, b - 1)   # the echo tail of the bar before
            if on["in"][g]:
                tot += il
            elif any(x["deck"] == "in" and x["group"] == g and x["value"] > 0 and x["oBar"] == b + 1 and x["fx"] in FADING for x in gains):
                tot += il * 0.3   # a fade / filter in runs over the bar before its line: count that bar part-way
        db = 10 * math.log10(max(tot, 1e-6))
        # a silent moment inside the bar (sub-bar, so the bar's loudness misses it): the shortest silent moment of the
        # stems playing on either deck bounds how long they can all be quiet together
        playing = [gap_of(o, g, b) for g in GROUPS if on["out"][g]] + [gap_of(i, g, ib(b)) for g in GROUPS if on["in"][g]]
        if db >= SILENT_DB and playing and min(playing) >= GAP_BLEND_SECS:
            out["gapBars"] += 1; out["silentBars"] += 1
        out["bars"].append(round(db, 1))
        worst = min(worst, db)
        if db < SILENT_DB:
            out["silentBars"] += 1
        elif db < QUIET_DB:
            out["quietBars"] += 1
    quiet = 10 ** (SILENT_DB / 10)
    for x in gains:   # a stem brought in where it has nothing to play for its first 2 bars (but does elsewhere:
        if x["deck"] == "in" and x["value"] > 0:   # an instrumental's empty vocal stem is no one's fault)
            b, g = ib(x["oBar"]), x["group"]
            if max(i.level(g, b), i.level(g, b + 1)) < quiet and max(i.lev[g]) >= quiet:
                out["emptyIns"] += 1
    out["minDb"] = round(worst, 1)
    out["penalty"] = W_SILENT * out["silentBars"] + W_QUIET * out["quietBars"] + W_EMPTY_IN * out["emptyIns"]
    return out


def _build(o, i, c, p):
    st, s, end, E = c["style"], c["s"], c["end"], c["E"]
    steps, tl = [], []
    ramp = p["rampFrames"]
    q = float(p.get("mul") or 1) * o.bpb / i.bpb
    ib = lambda ob: E + (ob - s) * q   # I's bar at an O bar (I plays straight through; half / double: q bars per bar)
    where = lambda b: f"its bar {int(b) + 1}, {i.section_name(int(b))}"
    rng = random.Random(f"{o.uuid}>{i.uuid}")
    fx_at = {}

    def fx_for(deck, bar, group, value):
        if value and group == "V":
            return "cut"   # incoming vocals just start
        if (deck, bar) not in fx_at:   # stems moving together on one line share the effect
            table = p.get("fxOut" if not value else "fxIn") or (FX_IN if value else FX_OUT)
            names = [k for k, w in table.items() if w > 0]
            fx_at[(deck, bar)] = rng.choices(names, [table[k] for k in names])[0] if names else ("cut" if value else "echo")
        return fx_at[(deck, bar)]

    def move(at_o_bar, deck, group, value, note=None):
        fx = fx_for(deck, at_o_bar, group, value)
        steps.append({"oBar": at_o_bar, "deck": deck, "kind": "gain", "group": group, "value": 1.0 if value else 0.0,
                      "rampFrames": ramp, "endsOnBeat": not value, "fx": fx, "fxBars": 1})
        if note:
            tl.append((at_o_bar, note))

    if st == "C":
        steps.append({"oBar": s, "deck": "in", "kind": "start", "iBar": E, "groups": "VDB"})
        for g in GROUPS:
            move(s, "out", g, False)
            move(s, "in", g, True)
        tl.append((s, f"swap: {i.title} comes in at {where(E)} (whole song), {o.title} stops"))
        steps.append({"oBar": s, "deck": "out", "kind": "stop", "afterBeats": 8})
    elif st == "A":
        t1, t2 = c["t1"], end
        steps.append({"oBar": s, "deck": "in", "kind": "start", "iBar": E, "groups": ""})
        move(s, "out", "D", False); move(s, "in", "D", True, f"drums swap: {i.title} comes in at {where(E)} (drums only)")
        move(t1, "out", "B", False); move(t1, "in", "B", True, f"other + bass swap ({i.title} at {where(ib(t1))}) → blend: outgoing vocals over the incoming track")
        move(t2, "in", "V", True, f"{o.title}'s vocals go; {i.title}'s vocals come in at {where(ib(t2))}")
        move(t2, "out", "V", False)
        steps.append({"oBar": t2, "deck": "out", "kind": "stop", "afterBeats": 8})
        # (no jump back to I's first verse any more: AUTO-MODE never jumps backwards in a song, it didn't reliably sound good)
    else:  # B
        t1 = c["t1"]
        steps.append({"oBar": s, "deck": "in", "kind": "start", "iBar": E, "groups": "V"})
        move(s, "out", "V", False); move(s, "in", "V", True, f"vocal swap: {i.title}'s vocals come in alone at {where(E)} → blend over {o.title}'s music")
        drop = t1 - 2 if t1 - 2 > s and ((t1 - 2 - s) % 2 == 0 or t1 - 2 in o.points) else t1
        if drop < t1:
            move(drop, "out", "B", False, f"{o.title}'s other + bass drop out: its drums under {i.title}'s vocals")
        move(t1, "out", "D", False)
        if drop == t1:
            move(t1, "out", "B", False)
        move(t1, "in", "D", True); move(t1, "in", "B", True, f"{i.title}'s drums + other/bass come in ({where(ib(t1))}), {o.title} is gone")
        steps.append({"oBar": t1, "deck": "out", "kind": "stop", "afterBeats": 8})
    steps.sort(key=lambda x: (x["oBar"], x["deck"] != "out"))
    # the effects, in words: "bar 59: out drums echo out, in drums low-pass sweep"
    fxl = {}
    for x in steps:
        if x["kind"] == "gain":
            fxl.setdefault(x["oBar"], []).append(f"{x['deck']} {GROUP_NAME[x['group']]} {FX_NAME[x['fx']]}")
    tl = [(b, f"{t} [{'; '.join(fxl.get(b, []))}]") for b, t in tl]
    return {
        "style": st, "out": o.uuid, "in": i.uuid, "startOBar": s, "endOBar": end, "inEntryBar": E,
        "lock": {"oBar": s, "iBar": E},
        "tempo": {"fromBPM": o.bpm, "toBPM": i.bpm / float(p.get("mul") or 1), "fromOBar": s, "toOBar": max(end, s + 1)},   # (in O's beats)
        "mul": float(p.get("mul") or 1),
        "steps": steps,
        "timeline": [f"{o.title} bar {b + 1}: {t}" for b, t in sorted(tl, key=lambda x: x[0])],
        "inBarAtEnd": int(round(ib(end))) - c.get("jumped", 0),
        "lengthBars": end - s, "blendBars": (end - c["t1"]) if st == "A" else (c["t1"] - s) if st == "B" else 0,
        "align": {"matched": c["aligned"], "points": c["points"]},
    }


def check(plan_, o, i, params=None):
    """Rule checks for a plan: no group on both decks, moves on phrase lines (beat 1), ranges respected,
    vocals in on Verse/Chorus phrase lines, no Intro / Outro."""
    p = {**DEFAULTS, **(params or {})}
    errs = []
    state = {"out": dict(V=True, D=True, B=True), "in": dict(V=False, D=False, B=False)}
    s, end, E = plan_["startOBar"], plan_["endOBar"], plan_["lock"]["iBar"]
    grid = set(o.lines) | set(o.points)
    for b in sorted({x["oBar"] for x in plan_["steps"]}):
        for x in [x for x in plan_["steps"] if x["oBar"] == b and x["kind"] == "gain"]:
            state[x["deck"]][x["group"]] = x["value"] > 0
            if x["deck"] == "in" and x["group"] == "V" and x["value"] > 0:
                if not (o.vc_at(b - 1) and b in o.points):
                    errs.append(f"bar {b + 1}: I's vocals come in off a Verse/Chorus phrase end of O")
                if not i.vocal_entry(int(round(E + (b - s) * plan_.get("mul", 1) * o.bpb / i.bpb))):
                    errs.append(f"bar {b + 1}: I's vocals come in off one of its Verse/Chorus phrase lines")
        both = [g for g in GROUPS if state["out"][g] and state["in"][g]]
        if both:
            errs.append(f"bar {b + 1}: {','.join(both)} on both decks")
        if b == s and b not in grid:
            errs.append(f"bar {b + 1}: the transition doesn't start on a phrase line")
        elif b not in grid and (b - s) % 2:
            errs.append(f"bar {b + 1}: a move off the phrase grid")
    if p.get("skipIntroOutro", True) and not plan_.get("relaxed"):
        if E < 1:
            errs.append("I starts from its very beginning")
        if i.edge_in(E, E + max(1, int((end - s) * plan_.get("mul", 1) * o.bpb / i.bpb))):
            errs.append("I plays its Intro / Outro during the transition")
        if o.edge_in(s, max(s + 1, end)):
            errs.append("O plays its Intro / Outro during the transition")
    if plan_["style"] != "C" and plan_["lengthBars"] > p["transitionMax"]:
        errs.append("longer than the transition length")
    if plan_["style"] in "AB" and not (p["blendMin"] <= plan_["blendBars"] <= p["blendMax"]):
        errs.append(f"blend {plan_['blendBars']} bars outside {p['blendMin']}-{p['blendMax']}")
    return errs
