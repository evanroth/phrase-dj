#!/usr/bin/env python3
"""How well our beat grid matches djay's, measured with your hot cues (read-only).

A hot cue placed on a downbeat in djay should land on beat 1 of a bar in our grid too. For every track
with grid edits in djay, count cues within 30 ms of a beat 1: with djay's automatic grid (what we used to
draw) vs djay_grid.effective_grid, grouped by the kinds of edit. Tracks without edits must come out
unchanged. Also tries the ×2 / ÷2 tempo-exponent readings, so they're adopted only with evidence.

Usage:  python3 phrasing/check_grid.py
"""
import collections
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import djay_export as dx  # noqa: E402
import djay_grid  # noqa: E402

TOL = 0.03


def on_one(grid, cues):
    b, fd, bpb = grid["beats"], grid["firstDownBeatIndex"], grid.get("beatsPerBar") or 4
    hit = 0
    for t in cues:
        i = djay_grid._nearest(b, t)
        hit += abs(b[i] - t) < TOL and (i - fd) % bpb == 0
    return hit


def tempo_variant(g, exp):
    """exp -1: every other beat (÷2); +1: a beat added halfway between each pair (×2). Downbeat phase kept."""
    b, fd, bpb = g["beats"], g["firstDownBeatIndex"], g.get("beatsPerBar") or 4
    if exp == -1:
        start = fd % 2
        return {**g, "beats": b[start::2], "firstDownBeatIndex": ((fd - start) // 2) % bpb}
    if exp == 1:
        out = []
        for x, y in zip(b, b[1:]):
            out += [x, (x + y) / 2]
        return {**g, "beats": out + b[-1:], "firstDownBeatIndex": (2 * fd) % bpb}
    return g


def main():
    db, tmp = dx.open_db()
    groups = collections.defaultdict(collections.Counter)
    unchanged = changed_without_edits = 0
    exp_test = collections.defaultdict(collections.Counter)
    for key, data in db.execute("select key, data from database2 where collection='mediaItemUserData'"):
        ud = dx.decode(data)
        a = dx.analysis(key, full=False)
        if not a or not (a.get("beatGrid") or {}).get("beats"):
            continue
        auto, edits = a["beatGrid"], ud.get("beatGridEdits")
        eff = djay_grid.effective_grid(auto, edits)
        if not edits or not (eff["djayEdits"]["applied"] or eff["djayEdits"]["ignored"]):
            same = eff["beats"] == auto["beats"] and eff["firstDownBeatIndex"] == auto["firstDownBeatIndex"]
            unchanged += same; changed_without_edits += not same
            continue
        cues = [c["time"] for c in ud.get("cuePoints", []) if c.get("time", -1) >= 0]
        kinds = " + ".join(eff["djayEdits"]["applied"] + [f"({k})" for k in eff["djayEdits"]["ignored"]]) or "(empty edit record)"
        r = groups[kinds]
        r["tracks"] += 1; r["cues"] += len(cues); r["auto"] += on_one(auto, cues); r["effective"] += on_one(eff, cues)
        for f in ("firstGridSegmentTempoExponent", "lastGridSegmentTempoExponent"):
            v = (edits or {}).get(f)
            if v and f.startswith("first"):
                e = -1 if v == 255 else v
                t = exp_test[f"tempo exponent {v}"]
                t["tracks"] += 1; t["cues"] += len(cues); t["effective"] += on_one(eff, cues)
                t["÷2 (every other beat)"] += on_one(tempo_variant(eff, -1), cues)
                t["×2 (midpoints added)"] += on_one(tempo_variant(eff, 1), cues)
                t[f"as the exponent says ({'÷2' if e < 0 else '×2'})"] += on_one(tempo_variant(eff, e), cues)
    print(f"Tracks without djay grid edits: {unchanged} unchanged, {changed_without_edits} changed (must be 0)\n")
    print(f"  {'Edits in djay (ignored ones in brackets)':<92}{'tracks':>7}{'cues':>6}   on a 1: automatic → ours")
    tot = collections.Counter()
    for k, r in sorted(groups.items(), key=lambda kv: -kv[1]["tracks"]):
        tot.update(r)
        pc = lambda n: f"{n / r['cues']:.0%}" if r["cues"] else "–"
        print(f"  {k[:91]:<92}{r['tracks']:>7}{r['cues']:>6}   {pc(r['auto']):>4} → {pc(r['effective'])}")
    print(f"  {'All tracks with edits':<92}{tot['tracks']:>7}{tot['cues']:>6}   {tot['auto'] / tot['cues']:.0%} → {tot['effective'] / tot['cues']:.0%}")
    print("\nTempo exponents (on top of the effective grid), cues on a 1:")
    for k, t in exp_test.items():
        print(f"  {k}: {t['tracks']} tracks, {t['cues']} cues · " + " · ".join(f"{n} {t[n]}" for n in t if n not in ("tracks", "cues")))


if __name__ == "__main__":
    main()
