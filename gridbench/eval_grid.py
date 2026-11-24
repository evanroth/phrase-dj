#!/usr/bin/env python3
"""How well Phrase's own grid (phrase_grid.py) matches djay's and the user's hot cues. Read-only for djay.

  run:    detect every analysed song with an audio file; one JSON line per song, resumable
  report: the agreement tables

Usage (the benchmark Python, arm64):
  python gridbench/eval_grid.py run --method final0 [--limit 30] [--device cpu]
  python gridbench/eval_grid.py report --method final0 [--uuids-from small0]
Methods: a Beat This! checkpoint (final0, small0), or librosa (a simple baseline).
Results: work/grid-bench/ (never pushed).
"""
import argparse
import bisect
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "phrasing")]

import numpy as np  # noqa: E402

import audio  # noqa: E402
import phrase_grid  # noqa: E402
import track as tr  # noqa: E402

OUT = os.path.join(os.path.dirname(HERE), "work", "grid-bench")


def truth_all():
    """djay's grid as used here (its edits, and the fixes made in this app), hot cues, key and file, per song."""
    path = os.path.join(OUT, "truth.json")
    if os.path.exists(path):
        return json.load(open(path))
    out = {}
    dx = tr.dx
    for u in sorted(tr.all_uuids()):
        try:
            t = tr.load(u)
        except Exception as e:  # noqa: BLE001
            print(f"{u}: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        if not t:
            continue
        f = audio.find_file(t["paths"])
        if not f:
            continue
        item = dx.get(tr.db(), "mediaItems", u) or {}
        ad = dx.get(tr.db(), "mediaItemAnalyzedData", u) or {}
        key = item.get("musicalKeySignatureIndex")
        out[u] = {"name": f"{t['artist']} - {t['title']}", "file": f, "beats": t["beats"], "fd": t["firstDownBeatIndex"],
                  "bpb": t["beatsPerBar"], "cues": t["cues"], "key": key if key is not None else ad.get("keySignatureIndex"),
                  "edited": bool((dx.get(tr.db(), "mediaItemUserData", u) or {}).get("beatGridEdits")) or t["firstDownBeatIndex"] != t["djayFirstDownBeatIndex"]}
    os.makedirs(OUT, exist_ok=True)
    json.dump(out, open(path, "w"))
    return out


def librosa_baseline(path):
    import librosa
    y = audio.load(path)
    env = librosa.onset.onset_strength(y=y, sr=audio.SR)
    _, frames = librosa.beat.beat_track(onset_envelope=env, sr=audio.SR)
    beats = librosa.frames_to_time(frames, sr=audio.SR)
    strength = [env[frames[i::4]].mean() if len(frames[i::4]) else 0 for i in range(4)]
    down = beats[int(np.argmax(strength))::4]
    return {**phrase_grid.to_grid(beats, down), "rawDownbeats": [round(float(d), 4) for d in down]}


def sample_order(ids):
    return sorted(ids, key=lambda u: hashlib.md5(u.encode()).hexdigest())   # a fixed random order


def run(a):
    truth = truth_all()
    res = os.path.join(OUT, f"results_{a.method}{'_' + a.device if a.device else ''}.jsonl")
    done = {json.loads(line)["uuid"] for line in open(res)} if os.path.exists(res) else set()
    ids = sample_order(truth)[:a.limit or None]
    print(f"{len(truth)} songs usable; {len(ids)} in this run; {len(done & set(ids))} done already", flush=True)
    with open(res, "a") as f:
        for n, u in enumerate(ids):
            if u in done:
                continue
            t0 = time.time()
            try:
                r = librosa_baseline(truth[u]["file"]) if a.method == "librosa" else \
                    phrase_grid.detect(truth[u]["file"], a.method, a.device)
            except Exception as e:  # noqa: BLE001
                r = {"error": f"{type(e).__name__}: {e}"[:300]}
            f.write(json.dumps({"uuid": u, "secs": round(time.time() - t0, 2), **r}) + "\n")
            f.flush()
            if n % 25 == 0:
                print(n, round(time.time() - t0, 1), flush=True)


def within(ref, x, tol):
    """Share of x with an element of (sorted) ref within tol."""
    if not len(x):
        return 0.0
    j = np.clip(np.searchsorted(ref, x), 1, len(ref) - 1)
    return float((np.minimum(np.abs(ref[j] - x), np.abs(ref[j - 1] - x)) <= tol).mean())


def fmeasure(ref, est, tol=0.07):
    lo, hi = max(ref[0], est[0]) - tol, min(ref[-1], est[-1]) + tol
    r, e = ref[(ref >= lo) & (ref <= hi)], est[(est >= lo) & (est <= hi)]
    if len(r) < 2 or len(e) < 2:
        return 0.0
    p, q = within(r, e, tol), within(e, r, tol)
    return 2 * p * q / (p + q) if p + q else 0.0


def on_one(beats, fd, bpb, cues, tol):
    hit = 0
    for c in cues:
        j = bisect.bisect_left(beats, c)
        cand = [i for i in (j - 1, j) if 0 <= i < len(beats)]
        if cand:
            i = min(cand, key=lambda i: abs(beats[i] - c))
            hit += abs(beats[i] - c) <= tol and (i - fd) % bpb == 0
    return hit


def score(t, r):
    rb, eb = np.array(t["beats"]), np.array(r["beats"])
    if len(eb) < 8:
        return {"fail": True}
    ratio = float(np.median(np.diff(eb)) / np.median(np.diff(rb)))
    tempo = "same" if abs(ratio - 1) < .03 else "half" if abs(ratio - 2) < .06 else "double" if abs(ratio - .5) < .02 else "other"
    rd = rb[t["fd"]::t["bpb"]]
    ed = eb[r["firstDownBeatIndex"]::r["beatsPerBar"]]
    lo, hi = max(rd[0], ed[0]) - .07, min(rd[-1], ed[-1]) + .07
    inside = ed[(ed >= lo) & (ed <= hi)]
    share = within(rd, inside, .07) if len(rd) > 1 else 0.0
    # how much djay's tempo moves: its 16-beat average, 95th percentile over 5th
    ibi = np.diff(rb)
    avg = np.convolve(ibi, np.ones(16) / 16, "valid") if len(ibi) > 16 else ibi
    varying = float(np.percentile(avg, 95) / np.percentile(avg, 5)) > 1.03
    cues = t["cues"]
    # cues that sit on one of djay's downbeats: places the user chose, so the likeliest real downbeats
    on = [c for c in cues if on_one(t["beats"], t["fd"], t["bpb"], [c], .03)]
    return {"beatF": fmeasure(rb, eb), "beat30": within(eb, rb[(rb >= eb[0]) & (rb <= eb[-1])], .03), "tempo": tempo,
            "dbShare": share, "phaseOK": tempo == "same" and share >= .8, "dbMost": tempo == "same" and share >= .5,
            "bpbSame": r["beatsPerBar"] == t["bpb"], "varying": varying, "edited": t["edited"], "ncues": len(cues),
            "djayOn1": len(on), "phraseOn1_70": on_one(r["beats"], r["firstDownBeatIndex"], r["beatsPerBar"], on, .07),
            "phraseOn1_30": on_one(r["beats"], r["firstDownBeatIndex"], r["beatsPerBar"], on, .03),
            "secs": r.get("secs"), "keyOK": None if t["key"] is None or r.get("key") is None else r["key"] == t["key"],
            "keyClose": None if t["key"] is None or r.get("key") is None else close_key(r["key"], t["key"]),
            "name": t["name"]}


CAM = [8, 3, 10, 5, 12, 7, 2, 9, 4, 11, 6, 1]   # as autodj/planner.py


def close_key(a, b):
    """The same key, its relative, or a neighbour on the Camelot wheel (what a mix accepts)."""
    ca, cb = CAM[a >> 1], CAM[b >> 1]
    return ca == cb or (a & 1 == b & 1 and (ca - cb) % 12 in (1, 11))


def table(rows, label):
    if not rows:
        return
    n = len(rows)
    m = lambda k: np.mean([bool(x[k]) for x in rows])
    keyed = [x for x in rows if x["keyOK"] is not None]
    on = sum(x["djayOn1"] for x in rows)
    print(f"\n{label}: {n} songs")
    print(f"  beats agree (F, ±70 ms): median {np.median([x['beatF'] for x in rows]):.3f}; songs at F>=0.9: {np.mean([x['beatF'] >= .9 for x in rows]):.1%}")
    print(f"  djay's beats within 30 ms: median {np.median([x['beat30'] for x in rows]):.1%}")
    print("  tempo: " + ", ".join(f"{k} {np.mean([x['tempo'] == k for x in rows]):.1%}" for k in ("same", "half", "double", "other")))
    print(f"  downbeat phase correct (>=80% of bars): {m('phaseOK'):.1%}; most bars (>=50%): {m('dbMost'):.1%}; same bar length: {m('bpbSame'):.1%}")
    if on:
        print(f"  {on} hot cues on djay's beat 1: on Phrase's beat 1 within 70 ms {sum(x['phraseOn1_70'] for x in rows) / on:.1%}, within 30 ms {sum(x['phraseOn1_30'] for x in rows) / on:.1%}")
    if keyed:
        print(f"  key: same {np.mean([x['keyOK'] for x in keyed]):.1%}; same / relative / a fifth away {np.mean([x['keyClose'] for x in keyed]):.1%} ({len(keyed)} songs)")
    secs = [x["secs"] for x in rows if x["secs"]]
    if secs:
        print(f"  seconds per song: median {np.median(secs):.1f}, 95th percentile {np.percentile(secs, 95):.1f}")


def report(a):
    truth = truth_all()
    res = os.path.join(OUT, f"results_{a.method}.jsonl")
    rs = [json.loads(line) for line in open(res)]
    errs = [r for r in rs if "error" in r]
    rows = [{**score(truth[r["uuid"]], r), "uuid": r["uuid"]} for r in rs if "error" not in r and r["uuid"] in truth]
    fails = [x for x in rows if x.get("fail")]
    rows = [x for x in rows if not x.get("fail")]
    print(f"{a.method}: {len(rs)} songs run, {len(errs)} errors, {len(fails)} with no usable grid" + (f"; e.g. {errs[0]['error']}" if errs else ""))
    table(rows, "All")
    table([x for x in rows if x["edited"]], "Grid fixed by hand")
    table([x for x in rows if x["varying"]], "Tempo moves (djay's grid varies over 3%)")
    table([x for x in rows if not x["varying"]], "Steady tempo")
    if a.worst:
        for x in sorted(rows, key=lambda x: (x["phaseOK"], x["dbShare"]))[:a.worst]:
            print(f"  {x['dbShare']:.0%} {x['tempo']:6} F{x['beatF']:.2f} {x['name'][:70]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["run", "report"])
    ap.add_argument("--method", default="final0")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--device")
    ap.add_argument("--worst", type=int, default=0)
    a = ap.parse_args()
    run(a) if a.cmd == "run" else report(a)
