#!/usr/bin/env python3
"""How reliable and how accurate the beat grids learned by watching djay Pro 6 are (djay_seen: Settings ▸ Library ▸
Learn grids from djay), scored against djay 5's grid of the same songs (with your edits in djay applied, as djay draws it). Read-only for djay. Results: work/seen-check/
(never pushed).

A run:
  1. In djay: show one deck's scrolling waveform, open a playlist and select any song of it.
  2. PhraseDJ --no-controllers --silent --djay-learn <playlist id> <n> yardstick
     (yardstick: songs with djay 5's grid are learned too, which a real run skips)
  3. python gridbench/seen_check.py keep r1 --since 2026-12-16T10:41 --log-from <first line of the run in PhraseDJ.log>
     copies the run's readings and log lines into work/seen-check/r1, then takes the grids learned for songs with
     djay 5's grid out of the library's data again (they're never used: djay 5's comes first)
  4. python gridbench/seen_check.py score r1 [--retest r0] [--audio]
     a retest at another djay window width (another zoom) tells a reading error, which moves, from djay 6's own grid,
     which doesn't; --audio judges the two grids of each song that differs by the music: onset strength on each
     grid's beats over that between them

What it measures, per song (the learned grid L, worked out again from the readings by today's djay_seen; djay 5's R):
  - reliability: the songs the run reached, learned, couldn't read or took for another song, and seconds a song
  - tempo: L's beat against R's (the same, half, double or another)
  - timing: each of R's beats to L's nearest (ms): bias (median, signed), median, 95th percentile and worst |error|,
    the share within 10 and 20 ms, and drift (the error's change from the first third of the song to the last)
  - coverage: R's beats with one of L's within 35 ms, over the song
  - beat 1: L's beat 1 (one for the song, as the app plays it) on R's; beat1Drawn: djay's own bar lines on R's
  - why they differ: djay 6's own analysis (its BPM and Magic Cue bar points in its library, its rebuilt grid where
    djay_hints has one), or a second run (--retest)
    reading the same: then the difference is djay 6's, not the reading's
"""
import argparse
import bisect
import collections
import json
import os
import re
import statistics as stats
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [ROOT, os.path.join(ROOT, "phrasing")]

import djay_hints  # noqa: E402
import djay_seen  # noqa: E402
import phrase_grids  # noqa: E402
import track as tr  # noqa: E402

OUT = os.path.join(ROOT, "work", "seen-check")
LOG = os.path.expanduser("~/Library/Logs/PhraseDJ.log")
NEAR = 0.035   # s: a beat this close to one of the other grid's is the same beat
STYLES = [("dnb/jungle", r"drum|dnb|jungle|breakbeat"), ("house", r"house|garage"), ("techno", r"techno|electro"),
          ("disco/funk", r"disco|funk|boogie"), ("hip-hop", r"hip|rap|trap|grime|drill")]
BANDS = [(0, 90), (90, 110), (110, 135), (135, 160), (160, 999)]


# ---- keep a run

def keep(name, since, log_from):
    d = os.path.join(OUT, name)
    os.makedirs(os.path.join(d, "readings"), exist_ok=True)
    n = 0
    for r in djay_seen.all_readings():
        if (r.get("learned") or "") >= since:
            with open(os.path.join(d, "readings", r["uuid"] + ".json"), "w") as f:
                json.dump(r, f)
            n += 1
    if log_from:
        with open(LOG, errors="replace") as f, open(os.path.join(d, "log.txt"), "w") as out:
            for i, line in enumerate(f, 1):
                if i >= log_from and "djay learn" in line:
                    out.write(line)
    # the grids learned for songs with djay 5's grid: out of the library's data again (kept here)
    lib = {u: t for u, t in ((u, tr.load(u)) for u in _uuids(d)) if t}
    blocks, gone = {}, 0
    for u in _uuids(d):
        e = phrase_grids.read(u) or {}
        blocks[u] = {k: e.get(k) for k in ("title", "artist", "djaySeen", "djaySections")}
        if e.get("djaySeen") and _djay5(u) and lib.get(u):
            phrase_grids.set_seen(u, None)
            gone += 1
    json.dump(blocks, open(os.path.join(d, "blocks.json"), "w"))
    print(f"{name}: {n} songs' readings kept in {d}; {gone} learned grids of songs with djay 5's grid taken out of the "
          f"library's data")


def _uuids(d):
    return sorted(f[:-5] for f in os.listdir(os.path.join(d, "readings")) if f.endswith(".json"))


def _readings(d):
    out = {}
    for u in _uuids(d):
        with open(os.path.join(d, "readings", u + ".json")) as f:
            out[u] = json.load(f)
    return out


def solve_run(d):
    """Every song of a kept run worked out by today's djay_seen, with each session's zoom from the run's own readings."""
    rs = _readings(d)
    setattr(djay_seen, "all_readings", lambda: list(rs.values()))   # (session_zoom: this run's songs only)
    return {u: djay_seen.solve(r, djay_seen.session_zoom(r.get("session"))) for u, r in rs.items()}, rs


# ---- the references

def _djay5(u):
    """djay 5's grid as djay plays it: its analysis with your edits in djay (djay 6 draws those too)."""
    g = tr.dx.effective_beat_grid(tr.db(), u) or {}
    if len(g.get("beats") or []) < 8:
        return None
    return {"beats": g["beats"], "fd": g.get("firstDownBeatIndex") or 0, "bpb": g.get("beatsPerBar") or 4,
            "bpm": g.get("bpm"), "straight": g.get("isStraightGrid")}


def _rec(coll, u):
    try:
        return tr.dx.get(tr.db(), coll, u)
    except Exception:  # noqa: BLE001
        return None


_GENRES = {}


def _style(u):
    if not _GENRES:
        for k, data in tr.db().execute("select key, data from database2 where collection='mediaGenres'"):
            _GENRES[k] = (tr.dx.decode(data) or {}).get("name") or ""
    item = _rec("mediaItems", u) or {}
    g = " ".join(_GENRES.get(x, "") for x in item.get("genreUUIDs") or []).lower()
    for name, pat in STYLES:
        if re.search(pat, g):
            return name
    return "other tag" if g.strip() else "no tag"


def _band(bpm):
    for a, b in BANDS:
        if a <= (bpm or 0) < b:
            return f"{a}-{b} BPM" if b < 999 else f"{a}+ BPM"
    return "?"


# ---- comparing two grids

def _nearest(xs, t):
    j = bisect.bisect_left(xs, t)
    return min((k for k in (j - 1, j) if 0 <= k < len(xs)), key=lambda k: abs(xs[k] - t))


def _step(beats):
    return stats.median(b - a for a, b in zip(beats, beats[1:]))


def _pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * (len(xs) - 1) + 0.5))] if xs else None


def compare(L, R, bars=None):
    """L (learned: beats, fd, bpb, bars) against R (reference: beats, fd, bpb). Times in ms."""
    lb, rb = L["beats"], R["beats"]
    lo, hi = max(lb[0], rb[0]) - 0.1, min(lb[-1], rb[-1]) + 0.1
    ratio = _step(rb) / _step(lb)   # (2: L has twice R's beats)
    tempo = ("same" if abs(ratio - 1) < 0.03 else "double" if abs(ratio - 2) < 0.06 else "half" if abs(ratio - 0.5) < 0.03
             else f"x{ratio:.2f}")
    inside = [t for t in rb if lo <= t <= hi]
    errs = [(t, lb[_nearest(lb, t)] - t) for t in inside]
    hit = [(t, e) for t, e in errs if abs(e) <= NEAR]
    a = [abs(e) * 1000 for _, e in hit]
    out = {"tempo": tempo, "ratio": round(ratio, 4), "coverage": round(len(hit) / max(1, len(inside)), 3),
           "extra": round(sum(1 for t in lb if lo <= t <= hi and abs(rb[_nearest(rb, t)] - t) > NEAR) / max(1, len(inside)), 3)}
    if hit:
        third = (hi - lo) / 3
        first = [e for t, e in hit if t < lo + third]
        last = [e for t, e in hit if t > hi - third]
        out.update({"biasMs": round(stats.median(e for _, e in hit) * 1000, 2), "medMs": round(stats.median(a), 2),
                    "p95Ms": round(_pct(a, 0.95), 2), "maxMs": round(max(a), 1),
                    "in10": round(sum(x <= 10 for x in a) / len(a), 3), "in20": round(sum(x <= 20 for x in a) / len(a), 3),
                    "driftMs": round((stats.median(last) - stats.median(first)) * 1000, 2) if first and last else None})
    # beat 1 as the app plays it (L's one beat 1 for the song); beat1Drawn: djay's own bar lines, which may move it
    def phases(downs):
        return [(_nearest(rb, t) - R["fd"]) % R["bpb"] for t in downs if lo <= t <= hi and abs(rb[_nearest(rb, t)] - t) <= NEAR]
    ph = phases(lb[L["fd"]::L["bpb"]])
    drawn = phases(bars) if bars else []
    out["beat1Drawn"] = round(drawn.count(0) / len(drawn), 3) if drawn else None
    # the whole grid moved (every beat the same distance off, beyond NEAR): how far, and how well it fits then
    if errs:
        shift = stats.median(e for _, e in errs)
        after = [abs(e - shift) * 1000 for _, e in errs]
        out["shiftMs"] = round(shift * 1000, 1)
        out["p95AfterShiftMs"] = round(_pct(after, 0.95), 2)
    out["beat1"] = round(ph.count(0) / len(ph), 3) if ph else None
    out["beat1Shift"] = collections.Counter(ph).most_common(1)[0][0] if ph else None
    return out


def verdict(c):
    if c["tempo"] != "same":
        return f"tempo {c['tempo']}"
    if c["coverage"] < 0.9:
        if abs(c.get("shiftMs") or 0) > NEAR * 1000 and c.get("p95AfterShiftMs") is not None and c["p95AfterShiftMs"] <= 20:
            return f"shifted {c['shiftMs']:+.0f} ms"
        return "different grid"
    if (c.get("beat1") or 0) < 0.9:
        return "beat 1 differs"
    if c.get("p95Ms") is None or c["p95Ms"] > 20:
        return "loose (95% > 20 ms)"
    return "match"


def djay6_view(u, L, R, dur):
    """What djay 6's own library says where L and R differ: its BPM, its Magic Cue bar points (on L's bars or R's),
    its rebuilt grid where djay_hints has one; and whether you edited the grid in djay."""
    user = _rec("mediaItemUserData", u) or {}
    ev = djay_hints.collect(_rec("mediaItemLocalAnalyzedData", u), _rec("mediaItemAnalyzedData", u), user, dur)
    out = {"editedInDjay": bool(user.get("beatGridEdits"))}
    if not ev:
        return out
    out["djay6Bpm"] = ev.get("bpm")
    pts = [p for p in ev.get("points") or [] if p.get("kind") == "bar"]
    lbars = L.get("bars") or L["beats"][L["fd"]::L["bpb"]]
    rbars = R["beats"][R["fd"]::R["bpb"]]
    on = lambda xs, t: bool(xs) and abs(xs[_nearest(xs, t)] - t) <= NEAR
    if pts:
        out["barPoints"] = len(pts)
        out["pointsOnL"] = sum(on(lbars, p["t"]) for p in pts)
        out["pointsOnR"] = sum(on(rbars, p["t"]) for p in pts)
    six = djay_hints.solve(ev)
    if six and six.get("how") == "rebuilt" and len(six.get("beats") or []) > 8:
        out["vsRebuilt"] = compare(L, {"beats": six["beats"], "fd": six["firstDownBeatIndex"], "bpb": six["beatsPerBar"]},
                                   L.get("bars"))
    return out


def why(c, v, six, retest):
    """Whose difference it is, when L and R differ."""
    if v == "match":
        return ""
    tells = []
    r = six.get("vsRebuilt")
    if r and verdict(r) == "match":
        tells.append("matches djay 6's rebuilt grid")
    if six.get("barPoints") and six.get("pointsOnL", 0) > six.get("pointsOnR", 0):
        tells.append(f"djay 6's cue points on its bars ({six['pointsOnL']}/{six['barPoints']})")
    b6, bL = six.get("djay6Bpm"), c.get("lBpm")
    if b6 and bL and c["tempo"] != "same" and abs(b6 / bL - 1) < 0.02:
        tells.append(f"djay 6's BPM {b6:g}")
    if retest and verdict(retest) == "match" and retest["p95Ms"] < 10:
        tells.append("read the same twice")
    return ("djay 6's own: " + ", ".join(tells) if tells else "unexplained") + (" (edited in djay)" if six.get("editedInDjay") else "")


# ---- the audio as judge: which grid sits on the music's beats

def onsets(u):
    """The song's onset strength (spectral flux, 10 ms steps) and the step, or None (no audio file)."""
    import audio
    import numpy as np
    t = tr.load(u) or {}
    f = audio.find_file(t.get("paths") or [])
    if not f:
        return None
    x = audio.load(f)
    n, hop = 1024, 220
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::hop] * np.hanning(n)
    mag = np.log1p(np.abs(np.fft.rfft(frames, axis=1)))
    flux = np.maximum(0, np.diff(mag, axis=0)).sum(axis=1)
    return np.concatenate([[0], flux]), hop / audio.SR


def beat_contrast(env, beats):
    """Onset strength on a grid's beats over that halfway between them (its off-beats): above 1, it's on the beat."""
    flux, dt = env
    w = max(1, round(0.02 / dt))

    def at(ts):
        ks = [round(t / dt) for t in ts if 0 <= round(t / dt) < len(flux)]
        return sum(flux[max(0, k - w):k + w + 1].max() for k in ks) / max(1, len(ks))
    off = [(a + b) / 2 for a, b in zip(beats, beats[1:])]
    return round(float(at(beats) / max(1e-9, at(off))), 3)


# ---- the log: how reliably a run gets through

def reliability(d):
    p = os.path.join(d, "log.txt")
    if not os.path.exists(p):
        return None
    lines = open(p, errors="replace").read().splitlines()
    tm = lambda s: sum(float(x) * k for x, k in zip(s[:12].split(":"), (3600, 60, 1)))
    learned = [ln for ln in lines if ": seen in djay:" in ln or "djay shows no beat grid" in ln]
    return {"learned": sum(": seen in djay:" in ln for ln in learned),
            "noGrid": sum("djay shows no beat grid" in ln for ln in learned),
            "notRecognised": sum("isn't a song of the playlist" in ln for ln in lines),
            "unreadable": sum("couldn't be read" in ln for ln in lines),
            "sectionsOnly": sum("djay 6's sections" in ln and "seen in djay" not in ln for ln in lines),
            "secsPerSong": round(stats.median(b - a for a, b in zip(map(tm, learned), map(tm, learned[1:]))), 1)
            if len(learned) > 2 else None,
            "end": next((ln[19:] for ln in reversed(lines) if "Done." in ln or "Stopped." in ln), None)}


# ---- scoring

def score(name, retest=None, audio=False):
    d = os.path.join(OUT, name)
    learned, rs = solve_run(d)
    again = solve_run(os.path.join(OUT, retest))[0] if retest else {}
    rows = []
    for u, L0 in learned.items():
        t = tr.load(u) or {}
        row = {"uuid": u, "name": f"{t.get('artist')} - {t.get('title')}", "lenDiff": None}
        R = _djay5(u)
        if not L0:
            rows.append({**row, "verdict": "no grid read" if R else "no grid read (no djay 5 grid)"})
            continue
        L = {"beats": L0["beats"], "fd": L0["firstDownBeatIndex"], "bpb": L0["beatsPerBar"], "bars": L0.get("bars")}
        row.update({"steady": L0["steady"], "zoomFrom": L0["zoomFrom"], "resMs": L0.get("resMs"), "worstMs": L0.get("worstMs"),
                    "lines": L0["lines"], "barShifts": L0["barShifts"], "session": L0.get("session"),
                    "lenDiff": round(L0["length"] - (t.get("duration") or L0["length"]), 2)})
        if not R:
            rows.append({**row, "verdict": "(no djay 5 grid)"})
            continue
        c = compare(L, R, L.get("bars"))
        c["lBpm"] = round(60 / _step(L["beats"]), 2)
        v = verdict(c)
        six = djay6_view(u, L, R, t.get("duration"))
        A = again.get(u)
        rt = compare(L, {"beats": A["beats"], "fd": A["firstDownBeatIndex"], "bpb": A["beatsPerBar"]}, L.get("bars")) if A else None
        heard = None
        if audio and v != "match":
            env = onsets(u)
            if env is not None:
                heard = {"L": beat_contrast(env, L["beats"]), "R": beat_contrast(env, R["beats"])}
        rows.append({**row, **c, "verdict": v, "why": why(c, v, six, rt), "djay6": six, "retest": rt, "audio": heard,
                     "djay5Bpm": R["bpm"], "djay5Straight": R["straight"], "style": _style(u), "band": _band(R["bpm"])})
    rel = reliability(d)
    json.dump({"run": name, "retest": retest, "reliability": rel, "songs": rows}, open(os.path.join(d, "score.json"), "w"), indent=1)
    report(name, rows, rel, retest)


def _summary(rows):
    m = [r for r in rows if r["verdict"] == "match"]
    med = [r["medMs"] for r in rows if r.get("medMs") is not None and r["tempo"] == "same"]
    p95 = [r["p95Ms"] for r in rows if r.get("p95Ms") is not None and r["tempo"] == "same"]
    return (f"{len(rows):4} songs  match {len(m):4} ({100 * len(m) / max(1, len(rows)):3.0f}%)"
            + (f"  |err| median {stats.median(med):4.1f} ms  95%: median {stats.median(p95):5.1f}, worst {max(p95):6.1f} ms" if med else ""))


def report(name, rows, rel, retest):
    scored = [r for r in rows if "tempo" in r]
    print(f"\n== {name}: learned grids against djay 5's ({len(scored)} songs with both)")
    if rel:
        print(f"run: {rel['learned']} learned, {rel['noGrid']} with no grid shown, {rel['unreadable']} unreadable, "
              f"{rel['notRecognised']} not recognised, {rel['secsPerSong']} s a song; {rel['end']}")
    wrong = [r for r in rows if r.get("lenDiff") is not None and abs(r["lenDiff"]) > 1.5]
    print(f"length against the library's (another song read?): {len(wrong)} off by more than 1.5 s"
          + "".join(f"\n    {r['name'][:60]} {r['lenDiff']:+.1f} s" for r in wrong))
    print("\nverdicts:", dict(collections.Counter(r["verdict"] for r in rows).most_common()))
    print("all          ", _summary(scored))
    for label, key in (("djay 5 grid", lambda r: "straight" if r.get("djay5Straight") else "bending"),
                       ("tempo", lambda r: r["band"]), ("style tag", lambda r: r["style"]),
                       ("zoom from", lambda r: r["zoomFrom"])):
        print(f"\nby {label}:")
        for k, g in sorted(collections.defaultdict(list, {k: [r for r in scored if key(r) == k] for k in {key(r) for r in scored}}).items()):
            print(f"  {k:12} ", _summary(g))
    ok = [r for r in scored if r["tempo"] == "same" and r.get("p95Ms") is not None]
    if ok:
        print("\ntiming on songs at djay 5's tempo: bias median {:+.1f} ms (worst {:+.1f}); within 10 ms {:.1%}, 20 ms {:.1%} "
              "of beats; drift median {:.1f} ms (worst {:.1f})".format(
                  stats.median(r["biasMs"] for r in ok), max((float(r["biasMs"]) for r in ok), key=lambda v: abs(v)),
                  stats.mean(r["in10"] for r in ok), stats.mean(r["in20"] for r in ok),
                  stats.median(abs(r["driftMs"] or 0) for r in ok), max(abs(r["driftMs"] or 0) for r in ok)))
    if retest:
        rt = [r["retest"] for r in scored if r.get("retest")]
        if rt:
            same = [x for x in rt if x["tempo"] == "same" and x.get("p95Ms") is not None]
            print(f"\nrepeatability ({name} against {retest}, {len(rt)} songs in both): same tempo {len(same)}, "
                  f"beat 1 the same {sum((x.get('beat1') or 0) >= 0.9 for x in rt)}, |difference| median "
                  f"{stats.median(x['medMs'] for x in same):.1f} ms, 95% median {stats.median(x['p95Ms'] for x in same):.1f} "
                  f"worst {max(x['p95Ms'] for x in same):.1f} ms")
    print("\nnot a match (why):")
    for r in sorted((r for r in scored if r["verdict"] != "match"), key=lambda r: (r["why"].startswith("djay 6"), r["name"])):
        print(f"  {r['name'][:44]:44} {r['verdict']:20} p95 {r.get('p95Ms') or 0:5.1f}  beat1 {r.get('beat1') or 0:.2f}  "
              f"cov {r['coverage']:.2f}  {'straight' if r['steady'] else 'bends':8}"
              + (f"  on the beat: learned {r['audio']['L']:.2f} djay 5 {r['audio']['R']:.2f}" if r.get("audio") else "")
              + (f"  retest: {verdict(r['retest'])}" if r.get("retest") else "") + f"  {r['why']}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    k = sub.add_parser("keep")
    k.add_argument("name")
    k.add_argument("--since", required=True, help="the run's start, e.g. 2026-12-16T10:41")
    k.add_argument("--log-from", type=int, help="the run's first line in PhraseDJ.log")
    s = sub.add_parser("score")
    s.add_argument("name")
    s.add_argument("--retest", help="another kept run of the same songs")
    s.add_argument("--audio", action="store_true", help="where they differ, judge both grids by the audio (onsets)")
    a = ap.parse_args()
    if a.cmd == "keep":
        keep(a.name, a.since, a.log_from)
    else:
        score(a.name, a.retest, a.audio)
