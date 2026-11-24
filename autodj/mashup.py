"""MASHUP planner: one playlist gives the music (each song's drums + other/bass), another the vocals (each song's
vocal stem); no song plays all four of its stems (only a song carried in from another mode, until the first
acapella takes over from its own vocals).

Decks: 0 / 1 the instrumentals (the engine's master and its partner, as in the Auto-DJ), 2 / 3 the acapellas (in
sync with the master). The acapella leads: the set's tempo is the playing acapella's own (its vocals play at their
own speed, in their own key); the instrumental is stretched to it and its music retuned to fit.

Changes alternate, each planned once the one before is done ("staggered"), so something familiar always carries a
change:
  vocal  the acapella leaves at the end of one of its vocal phrases (echo out); the next comes in on a phrase line of
         the instrumental, right there or 2 / 4 / 8 bars later (the instrumental alone meanwhile, and the tempo glides
         to the new acapella's then, so no vocal is heard stretched off its own tempo)
  beat   under the acapella, the instrumental changes: drums swap on a phrase line, other + bass 4 or 8 bars later
         (or both on one line)
An acapella plays its vocal phrases: from where it comes in, through gaps of up to `maxGap` bars without singing,
about playTime of its singing; a longer gap ends it (the next one comes in instead of the silence).

Bars: a plan is in bars of the playing instrumental ("O bars", the engine's clock). An acapella playing is at
O bar + dA (whole bars: everything starts on bar lines). Phrase lines matter most: the new song's Verse / Chorus
phrase lines should meet the ones already playing (instrumental and acapella), scored as in the Auto-DJ planner.
"""
import bisect
import json
import os
import random
import re

import choose
import config
import planner
from planner import FX_IN, FX_OUT, GROUP_NAME, FX_NAME, K_CLASH, K_IN, K_OUT, key_score, key_shift

# the AUTO-MODE settings (Settings page) mean here: blendMin / blendMax: a beat change's bars between its drums swap
# and its other + bass swap; transitionMax: the longest beat change, and the longest gap of beat alone between two
# acapellas (0: every change an instant swap); bpmRange: the next acapella's tempo against the one singing; keyRange:
# how far an instrumental's music may be retuned; playTime: how much of each acapella's singing plays (and how far
# through it the beat changes). stretchMax (MASHUP's own): how far an instrumental may be stretched to the tempo.
# when nothing fits the rules, MASHUP asks again with looser ones (service.py), so there's always a next move:
#   1  an instrumental change needn't leave the acapella a way out (it plays on, or finds one later); an acapella may
#      come in until 2 bars before the instrumental's Outro
#   (no level chooses an Intro or an Outro; only the last resort swaps out of an Outro that's already playing)
#   2  stretch ×2 (bpm range ×2 for acapellas), shorter songs, any 4-bar line
#   3  (instrumentals) an instant swap on any bar line to any instrumental that can be stretched to the tempo
RELAX = [{}, {}, {"stretchMax": 2.0, "bpmRange": 2.0}, {"stretchMax": 3.0, "bpmRange": 3.0}]   # multipliers per level
DEFAULTS = {"keyRange": 2, "bpmRange": 0.05, "stretchMax": 0.08, "blendMin": 4, "blendMax": 16, "transitionMax": 32,
            "playTime": 0.6, "maxGap": 4, "minAfter": 24, "introBars": 8, "rampFrames": 220, "skipIntroOutro": True}
W_MATCH, W_MISS, W_STRONG, W_AVOID, W_TARGET = 10, 6, 3, 2, 0.3
GAP_COST = {0: 0.0, 2: 1.5, 4: 1.0, 8: 3.0}
HISTORY = os.path.join(config.META_ROOT, "mashup-history.json")


def load_history():
    try:
        return json.load(open(HISTORY))
    except (OSError, ValueError):
        return {"round": 1, "played": {}}


def save_history(h):
    config.require_drive()
    tmp = HISTORY + ".tmp"
    with open(tmp, "w") as f:
        json.dump(h, f, indent=1)
    os.replace(tmp, HISTORY)


def song_name(t):
    """A title with versions taken off ("For Heaven's Sake (Acapella)" = "For Heaven's Sake"): the same song's beat and
    its own vocals together would just be the song."""
    n = re.sub(r"[\(\[].*?[\)\]]", " ", (t.title or "").lower())
    n = re.sub(r"\b(acapella|a cappella|acappella|instrumental|inst|vocals?|clean|dirty|explicit|remix|edit|version|mix)\b", " ", n)
    return re.sub(r"[^a-z0-9]+", " ", n).strip()


def same_song(a, b):
    """The same song (its beat and its own vocals together would just be the song), however the files are named:
    equal names (versions taken off); or one name whole inside the other: at 3+ words by itself, a shorter one only
    with a shared artist too (anywhere in the other's artist or title: "03-Rick Ross Feat. ... - The Boss_(89 Bpm)"
    and Rick Ross – "The Boss")."""
    na, nb = song_name(a), song_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    short, long_ = sorted((na, nb), key=len)
    if f" {short} " not in f" {long_} ":
        return False
    if len(short.split()) >= 3:
        return True
    # one title is a whole part of the other's ("08 - So Natural-WARPED", "… - The Boss_(89 Bpm)": parts split at dashes,
    # underscores and brackets)
    parts = lambda t: {re.sub(r"[^a-z0-9]+", " ", x).strip() for x in re.split(r"\s[-–—]\s|[-–—_\(\)\[\]]", (t.title or "").lower())}
    if short in parts(b if long_ == nb else a):   # (the longer title's parts)
        return True
    ka = choose.artist_keys(a.artist) | choose.artist_keys(a.title)
    kb = choose.artist_keys(b.artist) | choose.artist_keys(b.title)
    flat = lambda t: re.sub(r"[^a-z0-9]", "", f"{t.artist or ''} {t.title or ''}".lower())
    return choose.same_artist(choose.artist_keys(a.artist), kb) or choose.same_artist(choose.artist_keys(b.artist), ka) \
        or any(len(k) >= 5 and k in flat(b) for k in choose.artist_keys(a.artist)) or any(len(k) >= 5 and k in flat(a) for k in choose.artist_keys(b.artist))


def sings(t):
    """Has real vocals to lend: its vocal stem is loud enough (relative to the whole song's loud bars) in a quarter of
    its body, and it isn't called an instrumental (an instrumental's vocal stem holds only bleed)."""
    if re.search(r"instrumental", t.title or "", re.I) or not t.phrases:
        return False
    if t.lev is None:
        return True
    v = sorted(t.lev["V"][t.body_start:t.body_end] or t.lev["V"])
    return bool(v) and v[int(0.75 * (len(v) - 1))] >= 0.01


def _grid(t):
    """A track's phrase lines (any section) and its Verse / Chorus phrase points, as one set of bars."""
    return set(t.lines) | set(t.points)


def _o_end(t, p):
    return t.body_end if p.get("skipIntroOutro", True) else t.bars


def vocal_exits(a, start, p):
    """Where an acapella that came in at its bar `start` can leave: the end of one of its vocal runs (from there on,
    until a gap without singing longer than maxGap), or a Verse / Chorus phrase line inside a run (a long verse
    can't hold the set: it costs a little more). Returns ([(bar, cost)], natural end): the natural one is the first
    run end once playTime of its singing (from the start) has played; in one long run, the first phrase line that far in."""
    ends, inner, prev = [], [], None
    for s, e in a.phrases:
        if e <= start + 1:
            continue
        if prev is not None and s - prev > p["maxGap"]:
            break
        ends.append(e)
        inner += [b for b in a.vc if max(s, start + 8) <= b < e - 2]
        prev = e
    if not ends:
        return [], None
    # the natural end: playTime of its singing from here; a run end, or in one long run a phrase line
    span = ends[-1] - start   # (at least 16 bars, or all of it when it sings less: a few lines aren't a mashup)
    want = start + max(min(16, span), p["playTime"] * span)
    nat = next((e for e in ends if e >= want), ends[-1])
    if nat - want > 16:
        nat = next((b for b in inner if b >= want), nat)
    out = [(e, 0.0) for e in ends] + [(b, 2.0 * (1 if a.points.get(b, 0) >= 1.5 else 1.5)) for b in inner if b not in ends]
    return sorted(out), nat


def _gap_after(a, e):
    """Bars without singing after a vocal run that ends at e (to the next run, or the song's end)."""
    nxt = next((s for s, _ in a.phrases if s >= e), a.bars)
    return nxt - e


def _rng(p, *tracks):
    """The key shift allowed (semitones): none when one of these songs' keys is Phrase DJ's estimate (p["estKeys"]):
    an estimate picks songs that fit, but shifting a song to fit a wrong key would detune it."""
    est = p.get("estKeys") or ()
    return 0 if any(t is not None and t.uuid in est for t in tracks) else int(p["keyRange"])


def _key_fit(against, k, rng, cur, cost_per):
    """Best shift t (semitones, -rng..rng) of key k against key `against`: (cost, t, score, base). A shift only for a
    real gain (a step on the Camelot score); `cur` is the shift k has now (changing it costs `cost_per` a semitone)."""
    if against is None or k is None:
        return (0.0, cur, None, None)   # a key unknown: nothing to fit
    base = key_score(against, key_shift(k, cur))
    best = (K_CLASH * base, cur, base, base)
    for t in range(-rng, rng + 1):
        if t == cur:
            continue
        sc = key_score(against, key_shift(k, t))
        if base - sc < 1:
            continue
        c = K_CLASH * sc + cost_per * abs(t - cur)
        if c < best[0]:
            best = (c, t, sc, base)
    return best


def _amap(o, a, st):
    """The singing acapella a against instrumental o: its bar = aq · O bar + dA (st: dA, and aq, a's beats per beat of
    o: ½, 1 or 2 at half / double tempo) -> (dA, aq in bars)."""
    return float(st.get("dA") or 0), float(st.get("aq") or 1) * o.bpb / a.bpb


def plan_vocal(o, a, n, st, p, avoid=()):
    """The next acapella n comes in over instrumental o (a: the acapella playing, or None; when st["carried"], a is o
    itself: its own vocals, carried in from another mode). st: minBar (O bar), dA, segStart (a's bar it came in at),
    tempo (BPM now), oShift (o's music shift now), oKey / aKey / nKey, target (O bar to aim for when nothing sings yet).
    Returns the plan, or None."""
    mb, R = int(st.get("minBar") or 0), _rng(p, o, a, n)
    rx = int(p.get("relax") or 0)
    o_end = _o_end(o, p)
    og = _grid(o) if rx < 2 else set(range(0, o.bars, 4)) | _grid(o)
    room = 8 if rx < 1 else 2      # bars the instrumental must still play after the new vocals come in
    # half / double tempo: n counts q of its beats per beat of o (qb of its bars per O bar); the set's tempo becomes n's / q
    q = planner.tempo_mul(n.bpm, o.bpm, p["stretchMax"])
    if q is None:
        return None
    qb = q * o.bpb / n.bpb
    skip = p.get("skipIntroOutro", True)   # never into its Intro or Outro, at any fallback level
    body = (lambda b: n.body_start <= b and not n.edge_in(b, b + 1)) if skip else (lambda b: True)
    entries = [b for b in n.vc if n.vocal_entry(b) and body(b)] or \
              [s for s, _ in n.phrases if body(s) and n.sung(s, s + planner.SUNG_BARS) >= planner.SUNG_MIN]
    entries = entries[:8]
    if not entries:
        return None
    # the outgoing acapella's ways out (O bars), with what each costs
    exits = []
    if a is not None:
        dA, aq = _amap(o, a, st)
        to_o = lambda e: (e - dA) / aq   # the acapella's bar → O bar
        ends, nat = vocal_exits(a, int(st.get("segStart") or 0), p)
        if st.get("carried"):   # the carried song's own vocals: out at the first phrase end that allows (MASHUP starts)
            nat = next((e for e, _ in ends if to_o(e) >= mb), None)
        for e, ec in ends:
            x = to_o(e)
            if abs(x - round(x)) > 1e-6:   # (half / double: a phrase end in the middle of an O bar)
                continue
            x = int(round(x))
            if x < mb or x > o_end - room:
                continue
            # cut short costs more than playing on a bit
            exits.append((x, ec + (3.0 * (nat - e) if e < nat else W_TARGET * (e - nat)) + (0 if _gap_after(a, e) >= 4 else 1.5)))
        # not singing now (between its phrases, or done with them): it can go on any line from here, before it
        # sings again, so the next one comes in now instead of after a silence
        if not st.get("carried") and a.lev is not None:
            for x in range(mb, min(o_end - room, mb + 16) + 1):
                b = int(x * aq + dA)
                if b >= a.bars or a.sung(b - 2, b + 1) < 0.2:
                    exits.append((x, 0.5 + 0.2 * (x - mb)))
                else:
                    break
        if not exits:
            return None
    T = float(st.get("tempo") or o.bpm)
    T1 = n.bpm / q   # the set's tempo once n sings (the master instrumental's beats)
    tempo_jump = abs(T1 / T - 1) > 0.02
    # o's music fits the new acapella's key (it's retuned where the old acapella leaves, or where n comes in)
    kc, kt, ksc, kbase = _key_fit(st.get("nKey"), st.get("oKey"), R, int(st.get("oShift") or 0), K_OUT)
    best = None
    for x, xcost in (exits or [(None, 0.0)]):
        # bars of the instrumental alone between two acapellas: up to 4 (8 only when nothing else fits)
        for G in ((0,) + tuple(g for g in ((2, 4) if rx < 1 else (2, 4, 8)) if g <= p["transitionMax"]) if x is not None else (None,)):
            Ls = [x + G] if x is not None else [b for b in sorted(og) if mb <= b <= o_end - room]
            for L in Ls:
                if L not in og or L > o_end - room:
                    continue
                for k, E in enumerate(entries):
                    if E < 1 and p.get("skipIntroOutro", True):
                        continue
                    nends, nnat = vocal_exits(n, E, p)
                    if not nends or nnat - E < (8 if rx < 2 else 4) or n.sung(E, nnat) < planner.SUNG_MIN:   # it must sing most of what it plays
                        continue
                    span = min((nnat - E) / qb, o_end - L)
                    hit, miss, cnt, tot = planner.align_q(o, n, L, L + span, E, qb)
                    cost = xcost + kc - W_MATCH * hit + W_MISS * miss + 0.4 * k + (W_AVOID if E in avoid else 0)
                    if o.points.get(L, 0) >= 1.5 and n.points.get(E, 0) >= 1.5:
                        cost -= W_STRONG
                    if x is None:
                        off = abs(L - int(st.get("target") or mb))   # the beat alone a few bars, not minutes
                        cost += W_TARGET * off + 3 * max(0, off - 4)
                    else:
                        cost += GAP_COST[G] + (3 if G == 0 and tempo_jump else 0)
                    if best is None or cost < best[0]:
                        best = (cost, x, G, L, E, nnat, (hit, cnt, tot))
    if best is None:
        return None
    cost, x, G, L, E, nnat, (hit, cnt, tot) = best
    steps, tl = [], []
    if a is not None:   # the outgoing vocals leave with an effect, as in AUTO-MODE (most often an echo); incoming vocals just start
        rng = random.Random(f"{a.uuid}>{n.uuid}")
        names = list(FX_OUT)
        fx = rng.choices(names, [FX_OUT[k] for k in names])[0]
        steps.append({"oBar": x, "deck": "vout", "kind": "gain", "group": "V", "value": 0.0, "rampFrames": p["rampFrames"],
                      "endsOnBeat": True, "fx": fx, "fxBars": 1, "echoBeats": 8})
        if not st.get("carried"):
            steps.append({"oBar": x, "deck": "vout", "kind": "stop", "afterBeats": 9})
        tl.append((x, f"{a.title}'s vocals go, {FX_NAME[fx]} (its bar {int(x * aq + dA) + 1})"))
    key_at = x if x is not None else L
    if kt != int(st.get("oShift") or 0):
        steps.append({"oBar": key_at, "deck": "inst", "kind": "key", "part": "music", "semitones": kt})
        tl.append((key_at, f"{o.title}'s music retuned to {kt:+d} semitones for {n.title}"))
    steps.append({"oBar": L, "deck": "vin", "kind": "start", "iBar": E})
    steps.append({"oBar": L, "deck": "vin", "kind": "gain", "group": "V", "value": 1.0, "rampFrames": p["rampFrames"], "fx": "cut", "fxBars": 1})
    tl.append((L, f"{n.title}'s vocals come in at its bar {E + 1}, {n.section_name(E)}" + (f", after {G} bars of the beat alone" if G else "")
               + ("" if q == 1 else f", at {'half' if q < 1 else 'double'} tempo")))
    steps.sort(key=lambda s: (s["oBar"], s["deck"] != "vout"))
    r0 = x if (x is not None and G >= 2) else max(mb, L - 2)
    return {"kind": "vocal", "out": a.uuid if a is not None else None, "in": n.uuid, "carried": bool(st.get("carried")),
            "exitOBar": x, "inOBar": L, "inEntryBar": E, "gap": G or 0, "segStart": E, "segEnd": nnat,
            "tempo": {"fromBPM": T, "toBPM": T1, "fromOBar": r0, "toOBar": L}, "mul": q,
            "key": {"instMusic": kt, "atOBar": key_at, "score": ksc, "base": kbase},
            "steps": steps, "timeline": [f"bar {b + 1}: {t}" for b, t in sorted(tl, key=lambda z: z[0])],
            "align": {"matched": cnt, "points": tot}, "cost": round(cost, 2)}


def plan_beat(o, n, a, st, p, avoid=()):
    """The next instrumental n takes over from o, under acapella a (or None). st: minBar, dA, aEnd (a's bar where it
    should leave: the change is over 4 bars before), tempo, oShift, oKey / aKey / nKey. Returns the plan, or None."""
    mb, R = int(st.get("minBar") or 0), _rng(p, o, n, a)
    T = float(st.get("tempo") or o.bpm)
    rx = int(p.get("relax") or 0)   # see RELAX: 0 the rules, 1–3 looser, so MASHUP always has a next move
    # half / double tempo: n counts qn of its beats per beat of o (qn_ of its bars per O bar); the acapella goes on at its
    # speed, counting aq / qn beats per beat of n (only ½, 1 or 2)
    qn = planner.tempo_mul(n.bpm, T, p["stretchMax"])
    if qn is None:
        return None
    if a is not None and float(st.get("aq") or 1) / qn not in (0.5, 1.0, 2.0):
        return None
    qn_ = qn * o.bpb / n.bpb
    nb = lambda E, ob: int(round(E + ob * qn_))   # n's bar, ob O bars after its bar E
    o_end = _o_end(o, p)   # never into the Outro (that is: unless it's playing already, and only for the last resort)
    if rx >= 1 and st.get("now") is not None and mb > o_end - 2:   # a wait that would push it past the Outro: from now
        mb = int(st["now"]) + 4
    if rx >= 3 and mb >= o_end:
        o_end = o.bars - 2
    dA, aq = _amap(o, a, st) if a is not None else (0, 1.0)
    hi = o_end
    if a is not None and st.get("aEnd") is not None and rx < 1:
        hi = min(hi, int((int(st["aEnd"]) - dA) / aq) - 4)
    if hi - mb < 1:
        return None
    tgt = mb if p.get("hurry") else mb + p["playTime"] * (hi - mb) - 4 if a is not None else mb + p["playTime"] * (o_end - mb)
    bmin, bmax, tmax = int(p["blendMin"]), int(p["blendMax"]), int(p["transitionMax"])
    blends = sorted({b for b in (2, 4, 8, 12, 16, 24, 32, bmin, bmax) if max(1, bmin) <= b <= min(bmax, tmax)}) if tmax > 0 and rx < 3 else []
    mid = (bmin + bmax) / 2
    # the acapella's ways out, in O bars (the new instrumental must still be playing, 8 bars on, at one of them)
    a_exits = [(int(round((e - dA) / aq)), c) for e, c in vocal_exits(a, int(st.get("segStart") or 0), p)[0] if abs((e - dA) / aq - round((e - dA) / aq)) < 1e-6] if a is not None else []
    n_end = _o_end(n, p)
    og, ng = _grid(o), _grid(n)
    skip = p.get("skipIntroOutro", True)
    min_after = p["minAfter"] if rx < 2 else 8
    min_after = int(round(min_after * max(1.0, qn_)))   # (its bars, which go by twice as fast at double tempo)
    n_in = sorted(b for b in ng if b >= (n.body_start if skip else 0) and b >= 1 and n.bars - b >= min_after)[:24]
    if rx >= 2 and not n_in:   # no phrase line fits: every 4 bars of its body
        n_in = [b for b in range(max(1, n.body_start), n.bars - min_after, 4)][:24]
    # n's music fits what sings (the acapella, as it is), else o's music as it sounds now; shifted before it's heard
    against = st.get("aKey") if a is not None else key_shift(st.get("oKey"), int(st.get("oShift") or 0))
    kc, ku, ksc, kbase = _key_fit(against, st.get("nKey"), R, 0, K_IN)
    cands = []
    starts = sorted(b for b in og if mb <= b < hi) if rx < 3 else list(range(mb, hi))   # (last resort: any bar line)
    for s in starts:
        for style, blend in [("D", b) for b in blends] + [("C", 0)]:
            end = s + blend
            if end > hi or (blend and end not in og and blend % 4 and rx < 2):
                continue
            for k, E in enumerate(n_in):
                if skip and n.edge_in(E, max(E + 1, nb(E, blend))):
                    continue
                if a_exits:   # the soonest way out the acapella has once this is over, with n still playing 8 bars on
                    ok = [c for x, c in a_exits if x >= end + 4 and nb(E, x - s) + 8 <= n_end]
                    if not ok and rx < 1:
                        continue
                    xc = min(ok) if ok else 20   # (relaxed: the acapella finds its way out later, or plays on)
                else:
                    xc = 0
                hit, miss, cnt, tot = planner.align_q(o, n, s, end, E, qn_)
                cost = xc + kc - W_MATCH * hit + W_MISS * miss + W_TARGET * abs(s - tgt) + (1 if style == "C" and blends else 0) + 0.1 * abs(blend - mid) * (style == "D") + 0.05 * k + (W_AVOID if E in avoid else 0)
                if a is not None:   # the acapella's phrase lines against the new instrumental's, for the rest of its run
                    aS = s * aq + dA
                    aE = int(st.get("aEnd") or (aS + 16))
                    h2, m2, c2, t2 = planner.align_q(a, n, aS, aE, E, qn_ / aq)
                    cost += -1.5 * W_MATCH * h2 + 1.5 * W_MISS * m2
                    cnt, tot = cnt + c2, tot + t2
                if o.points.get(s, 0) >= 1.5 and n.points.get(E, 0) >= 1.5:
                    cost -= W_STRONG
                if n.lev is not None:   # n's drums and other + bass should have something to play where they come in
                    if max(n.level("D", E), n.level("D", E + 1)) < 0.02:
                        cost += 5
                    if max(n.level("B", nb(E, blend)), n.level("B", nb(E, blend) + 1)) < 0.02:
                        cost += 5
                cands.append((cost, style, s, end, E, cnt, tot))
    if not cands:
        return None
    cost, style, s, end, E, cnt, tot = min(cands, key=lambda c: c[0])
    rng = random.Random(f"{o.uuid}>{n.uuid}")
    fx_at = {}

    def fx_for(deck, bar, value):
        if (deck, bar) not in fx_at:
            table = FX_IN if value else FX_OUT
            names = list(table)
            fx_at[(deck, bar)] = rng.choices(names, [table[x] for x in names])[0]
        return fx_at[(deck, bar)]

    steps, tl = [{"oBar": s, "deck": "in", "kind": "start", "iBar": E, "groups": ""}], []
    if ku:
        steps.append({"oBar": s, "deck": "in", "kind": "key", "part": "music", "semitones": ku})

    def move(bar, deck, g, value):
        steps.append({"oBar": bar, "deck": deck, "kind": "gain", "group": g, "value": 1.0 if value else 0.0, "rampFrames": p["rampFrames"],
                      "endsOnBeat": not value, "fx": fx_for(deck, bar, value), "fxBars": 1})
    t1 = end if style == "D" else s
    move(s, "out", "D", False); move(s, "in", "D", True)
    move(t1, "out", "B", False); move(t1, "in", "B", True)
    tl.append((s, (f"drums swap: {n.title} comes in at its bar {E + 1}, {n.section_name(E)}" if style == "D" else f"swap: {n.title} comes in at its bar {E + 1}")
               + ("" if qn == 1 else f", at {'half' if qn < 1 else 'double'} tempo")))
    if style == "D":
        tl.append((t1, f"other + bass swap: {o.title} is gone"))
    steps.append({"oBar": t1, "deck": "out", "kind": "stop", "afterBeats": 8})
    steps.sort(key=lambda x: (x["oBar"], x["deck"] != "out"))
    fxl = {}
    for x in steps:
        if x["kind"] == "gain":
            fxl.setdefault(x["oBar"], []).append(f"{x['deck']} {GROUP_NAME[x['group']]} {FX_NAME[x['fx']]}")
    return {"kind": "beat", "style": style, "out": o.uuid, "in": n.uuid, "startOBar": s, "endOBar": end, "inEntryBar": E,
            "lock": {"oBar": s, "iBar": E}, "lengthBars": end - s, "blendBars": end - s, "inBarAtEnd": nb(E, end - s),
            "mul": qn, "tempo": {"fromBPM": T, "toBPM": T * qn},
            "key": {"in": ku, "score": ksc, "base": kbase}, "steps": steps,
            "timeline": [f"bar {b + 1}: {t} [{'; '.join(fxl.get(b, []))}]" for b, t in sorted(tl, key=lambda z: z[0])],
            "align": {"matched": cnt, "points": tot}, "cost": round(cost, 2)}


def fresh_set(pool, h, role, skip=()):
    """The songs of `pool` not played since this playlist's round began (h["since"][role]: the play count then; each
    role has its own, so the acapellas running out doesn't bring the instrumentals back). All played: a new round."""
    since = h.setdefault("since", {}).get(role, 0)
    out = {u for u in pool if u not in skip and (h["played"].get(u) or {}).get("lastSeq", 0) <= since}
    if not out:
        h["since"][role] = h.get("seq", 0)
        out = {u for u in pool if u not in skip}
    return out


def _pick(pool, h, skip, plan_one, rank_extra, fresh=None, blocked=frozenset()):
    """The best plan into a song of `pool`: among `fresh` (None: any, the one heard longest ago first), leaving out
    artists in `blocked` (choose.artist_keys)."""
    ranked = []
    for u, t in pool.items():
        if u in skip or (fresh is not None and u not in fresh) or choose.same_artist(choose.artist_keys(t.artist), blocked):
            continue
        pl = plan_one(t)
        if not pl:
            continue
        rec = h["played"].get(u) or {}
        ranked.append((((rec.get("last") or "") if fresh is None else "", pl["cost"] + rank_extra(t), rec.get("plays", 0)), t, pl))
    if ranked:
        ranked.sort(key=lambda r: r[0])
        # one of the best few (choose.varied), not always the very best: the same recency, a plan costing little more
        pick = choose.varied(ranked, lambda a, b: b[0] == a[0] and b[1] <= a[1] + 3)
        return pick[1], pick[2]
    return None


def used_entries(t, h):
    return set((h["played"].get(t.uuid) or {}).get("entries", []))


def next_vocal(o, a, vocs, h, st, p, key_of, skip=(), force=None, fresh=None, blocked=frozenset()):
    def one(n):
        return plan_vocal(o, a, n, {**st, "nKey": key_of(n), "oKey": key_of(o)}, p, used_entries(n, h))
    T = float(st.get("tempo") or o.bpm)
    if force is not None:
        pl = one(force)
        return (force, pl) if pl else None
    def gap(t):   # how far its tempo is from the set's, at the half / double it would sing at (None: too far)
        q = planner.tempo_mul(t.bpm, o.bpm, p["stretchMax"])
        return None if q is None or abs(t.bpm / (q * T) - 1) > p["bpmRange"] else abs(t.bpm / (q * T) - 1) + (0.05 if q != 1 else 0)
    pool = {u: t for u, t in vocs.items() if gap(t) is not None}
    return _pick(pool, h, skip, one, lambda t: 20 * gap(t), fresh, blocked)


def next_beat(o, n_pool, a, h, st, p, key_of, skip=(), force=None, fresh=None, blocked=frozenset()):
    def one(n):
        return plan_beat(o, n, a, {**st, "nKey": key_of(n), "oKey": key_of(o), "aKey": key_of(a) if a else None}, p, used_entries(n, h))
    T = float(st.get("tempo") or o.bpm)
    if force is not None:
        pl = one(force)
        return (force, pl) if pl else None
    def gap(t):
        q = planner.tempo_mul(t.bpm, T, p["stretchMax"])
        return None if q is None else abs(t.bpm / (q * T) - 1) + (0.05 if q != 1 else 0)
    pool = {u: t for u, t in n_pool.items() if gap(t) is not None}
    return _pick(pool, h, skip, one, lambda t: 20 * gap(t), fresh, blocked)


def open_pair(insts, vocs, h, p, key_of, force_voc=None, force_inst=None, blocked=frozenset()):
    """The set's first acapella and instrumental: the acapella with the most instrumentals it can go over (least played
    first), and the instrumental that fits it best (key after its shift, tempo). -> (inst, voc, shift)."""
    def fits(a, o):   # (at half / double tempo too)
        return planner.tempo_mul(a.bpm, o.bpm, p["stretchMax"]) is not None
    if force_voc is not None:
        a = force_voc
    else:
        fv = fresh_set(vocs, h, "voc")
        ok = lambda t: not choose.same_artist(choose.artist_keys(t.artist), blocked)
        fresh = [x for x in vocs.values() if x.uuid in fv and ok(x)] or [x for x in vocs.values() if x.uuid in fv] or list(vocs.values())
        fresh = [x for x in fresh if any(fits(x, o) for o in insts.values())]
        if not fresh:
            return None
        a = max(fresh, key=lambda t: (sum(fits(t, o) for o in insts.values()) + sum(abs(x.bpm / t.bpm - 1) <= p["bpmRange"] for x in vocs.values()),
                                       -(h["played"].get(t.uuid) or {}).get("plays", 0), random.random()))
    best = None
    fi = fresh_set(insts, h, "inst")
    a_keys = choose.artist_keys(a.artist)
    for o in ([force_inst] if force_inst is not None else insts.values()):
        if o.uuid == a.uuid or same_song(o, a) or not fits(a, o):
            continue
        kc, ku, _, _ = _key_fit(key_of(a), key_of(o), _rng(p, a, o), 0, K_IN)
        plays = (h["played"].get(o.uuid) or {}).get("plays", 0)
        repeat = (o.uuid not in fi) + choose.same_artist(choose.artist_keys(o.artist), set(blocked) | a_keys)   # unplayed, other artists first
        q = planner.tempo_mul(a.bpm, o.bpm, p["stretchMax"])
        c = (repeat, kc + 20 * abs(a.bpm / (q * o.bpm) - 1) + (1 if q != 1 else 0), plays, random.random())
        if best is None or c < best[0]:
            best = (c, o, ku)
    if best is None:
        return None
    return best[1], a, best[2]
