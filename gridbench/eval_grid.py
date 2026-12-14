#!/usr/bin/env python3
"""How well Phrase's own grid (phrase_grid.py) matches djay's and the user's hot cues. Read-only for djay.

  run:    detect every analysed song with an audio file; one JSON line per song, resumable
  report: the agreement tables

Usage (the benchmark Python, arm64):
  python gridbench/eval_grid.py run --method final0 [--limit 30] [--device cpu]
  python gridbench/eval_grid.py report --method final0
  python gridbench/eval_grid.py compare --methods phrase,beatgrid,librosa   (the same songs for each)
Methods: a Beat This! checkpoint (final0, small0) as its raw beats; phrase (the estimate the app made before 2026-11-26);
est-hybrid, est-beat_this, est-beatgrid (estimate_worker.py as the app ships it, with that Grid estimates setting);
beatgrid, beatgrid-auto, beatgrid-variable (github.com/tha23rd/beatgrid at that tempo setting); librosa (a baseline).
mixxx, mixxx-variable (Mixxx 2.5's Queen Mary analyser: its constant grid, or its beat map with constant tempo off).
Results: work/grid-bench/ (never pushed); a dated snapshot, with how it was measured: research/beat-grids-2026-11.
"""
import argparse
import bisect
import hashlib
from importlib import import_module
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
    """djay's grid as used here (its edits, and the fixes made in this app), hot cues, key, file, and what the song is
    (genres, year, djay playlists, djay's BPM) for grouping, per song."""
    path = os.path.join(OUT, "truth.json")
    if os.path.exists(path):
        return json.load(open(path))
    out = {}
    dx = tr.dx
    rows = lambda coll: {k: dx.decode(d) for k, d in tr.db().execute("select key, data from database2 where collection=?", (coll,))}
    entries, lists = rows("mediaItemPlaylistItems"), {}
    for p in rows("mediaItemPlaylists").values():
        for i in p.get("itemUUIDs") or []:
            lists.setdefault((entries.get(i) or {}).get("mediaItemUUID"), []).append(p.get("name") or "")
    for u in sorted(tr.all_uuids()):
        try:
            t = tr.load(u)
        except Exception as e:  # noqa: BLE001
            print(f"{u}: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        if not t:
            continue
        if not ((dx.analysis(u, full=False) or {}).get("beatGrid") or {}).get("beats"):
            continue   # no djay grid: the grid here is Phrase's own estimate, so it can't be the reference
        f = audio.find_file(t["paths"])
        if not f:
            continue
        item = dx.get(tr.db(), "mediaItems", u) or {}
        ad = dx.get(tr.db(), "mediaItemAnalyzedData", u) or {}
        key = item.get("musicalKeySignatureIndex")
        out[u] = {"name": f"{t['artist']} - {t['title']}", "file": f, "beats": t["beats"], "fd": t["firstDownBeatIndex"],
                  "bpb": t["beatsPerBar"], "cues": t["cues"], "key": key if key is not None else ad.get("keySignatureIndex"),
                  "edited": bool((dx.get(tr.db(), "mediaItemUserData", u) or {}).get("beatGridEdits")) or t["firstDownBeatIndex"] != t["djayFirstDownBeatIndex"],
                  "bpm": t["bpm"], "year": item.get("year"), "playlists": sorted(set(lists.get(u, []))),
                  "genres": [(dx.get(tr.db(), "mediaGenres", g) or {}).get("name") for g in item.get("genreUUIDs") or []]}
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


def beatgrid_tool(path, tempo):
    """github.com/tha23rd/beatgrid. Its grid is 4/4 and starts every segment on a downbeat."""
    import beatgrid
    g = beatgrid.analyze(path, tempo=tempo)["grid"]
    if not g:
        return {"beats": []}
    fd = g["is_downbeat"].index(True) if True in g["is_downbeat"] else 0
    return {"beats": [round(b, 4) for b in g["beats"]], "firstDownBeatIndex": fd, "beatsPerBar": 4, "bpm": g["bpm"],
            "segments": len(g.get("segments") or [1])}


def essentia_tool(path, method):
    """Essentia's RhythmExtractor2013 (AGPL: a reference point only, never shipped). It tracks beats, not bars, so beat 0
    is taken as the downbeat, as Mixxx does."""
    try:
        es = import_module("essentia.standard")
    except ModuleNotFoundError as exc:
        if exc.name not in ("essentia", "essentia.standard"):
            raise
        raise ImportError("Install Essentia in the benchmark environment to use the essentia methods.") from exc
    bpm, ticks, _, _, _ = es.RhythmExtractor2013(method=method)(audio.load(path, 44100))
    return {"beats": [round(float(b), 4) for b in ticks], "firstDownBeatIndex": 0, "beatsPerBar": 4, "bpm": round(float(bpm), 2)}


def detect(path, method, device):
    if method == "librosa":
        return librosa_baseline(path)
    if method.startswith("essentia"):
        return essentia_tool(path, method.partition("-")[2] or "multifeature")
    if method.startswith("beatgrid"):
        return beatgrid_tool(path, method.partition("-")[2] or "constant")
    if method in ("mixxx", "mixxx-variable"):
        import mixxx_beats
        return mixxx_beats.mixxx_grid(path, constant=method == "mixxx")
    if method == "phrase":   # (Beat This!'s bars, folded, carried to the ends: before the fluid grid and beatgrid)
        import estimate_worker as ew
        y = audio.load(path)
        b, d = phrase_grid.beat_model(os.path.join(ew.config.STEM_MODELS, f"beat_this-{ew.MODEL}.ckpt"))(y, audio.SR)
        g = ew.fold_tempo(phrase_grid.to_grid_bars(b, d))
        return ew.fill_ends(g, len(y) / audio.SR)
    if method.startswith("est-"):
        import estimate_worker
        return estimate_worker.estimate(path, method[4:])
    return phrase_grid.detect(path, method, device)


def sample_order(ids):
    return sorted(ids, key=lambda u: hashlib.md5(u.encode()).hexdigest())   # a fixed random order


def files_all():
    """Every library song's audio file. From djay's library database only, so a run needs no djay analysis."""
    out = {}
    for u in tr.all_uuids():
        loc = tr.dx.get(tr.db(), "localMediaItemLocations", u) or {}
        f = audio.find_file([tr.url_path(x) for x in loc.get("sourceURIs", []) if "/.file/" not in x])
        if f:
            out[u] = f
    return out


def run(a):
    files = files_all()
    if os.path.exists(os.path.join(OUT, "truth.json")):   # only songs a djay grid can score
        truth = truth_all()
        files = {u: f for u, f in files.items() if u in truth}
    res = os.path.join(OUT, f"results_{a.method}{'_' + a.device if a.device else ''}.jsonl")
    os.makedirs(OUT, exist_ok=True)
    done = {json.loads(line)["uuid"] for line in open(res)} if os.path.exists(res) else set()
    ids = sample_order(files)[:a.limit or None]
    print(f"{len(files)} songs with audio; {len(ids)} in this run; {len(done & set(ids))} done already", flush=True)
    with open(res, "a") as f:
        for n, u in enumerate(ids):
            if u in done:
                continue
            t0 = time.time()
            try:
                r = detect(files[u], a.method, a.device)
            except ImportError:
                raise  # Don't mark every song as done when the detector is missing.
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
    varying_ = varying(rb)
    cues = t["cues"]
    # cues that sit on one of djay's downbeats: places the user chose, so the likeliest real downbeats
    on = [c for c in cues if on_one(t["beats"], t["fd"], t["bpb"], [c], .03)]
    return {"beatF": fmeasure(rb, eb), "beat30": within(eb, rb[(rb >= eb[0]) & (rb <= eb[-1])], .03),
            "beat15": within(eb, rb[(rb >= eb[0]) & (rb <= eb[-1])], .015), "tempo": tempo,
            "dbShare": share, "phaseOK": tempo == "same" and share >= .8, "dbMost": tempo == "same" and share >= .5,
            "bpbSame": r["beatsPerBar"] == t["bpb"], "varying": varying_, "edited": t["edited"], "ncues": len(cues),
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


def varying(beats):
    """djay's tempo moves: its 16-beat average, 95th percentile over 5th, is over 3%."""
    ibi = np.diff(beats)
    avg = np.convolve(ibi, np.ones(16) / 16, "valid") if len(ibi) > 16 else ibi
    return float(np.percentile(avg, 95) / np.percentile(avg, 5)) > 1.03


def compare(a):
    """A Markdown table, one line per song group and method, on only the songs every method has run. A song with no
    usable grid counts as wrong."""
    truth = truth_all()
    by = {}
    for m in a.methods.split(","):
        rs = [json.loads(line) for line in open(os.path.join(OUT, f"results_{m}.jsonl"))]
        by[m] = {r["uuid"]: {"fail": True} if "error" in r else {**score(truth[r["uuid"]], r), "secs": r.get("secs")}
                 for r in rs if r["uuid"] in truth}
    common = set.intersection(*(set(v) for v in by.values()))
    moves = {u for u in common if varying(np.array(truth[u]["beats"]))}
    groups = {"all": common, "steady": common - moves, "tempo moves": moves,
              "fixed by hand": {u for u in common if truth[u]["edited"]}}
    groups = {g: us for g, us in groups.items() if us}
    print("group | method | songs | beat F ±70 ms | beats ±30 ms | beats ±15 ms | same tempo | downbeats right | s/song")
    print("---|---|---|---|---|---|---|---|---")
    for g, us in groups.items():
        for m, rows in by.items():
            xs = [rows[u] for u in us]
            med = lambda k: float(np.median([0.0 if x.get("fail") else x[k] for x in xs]))
            share = lambda f: sum(not x.get("fail") and f(x) for x in xs) / max(1, len(xs))
            secs = [x["secs"] for x in xs if x.get("secs")]
            print(f"{g} | {m} | {len(xs)} | {med('beatF'):.3f} | {med('beat30'):.1%} | {med('beat15'):.1%} | "
                  f"{share(lambda x: x['tempo'] == 'same'):.1%} | {share(lambda x: x['phaseOK']):.1%} | "
                  f"{np.median(secs) if secs else 0:.1f}")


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
    ap.add_argument("cmd", choices=["run", "report", "compare"])
    ap.add_argument("--method", default="final0")
    ap.add_argument("--methods", default="phrase,final0,beatgrid,beatgrid-auto,beatgrid-variable,librosa")
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--device")
    ap.add_argument("--worst", type=int, default=0)
    a = ap.parse_args()
    {"run": run, "report": report, "compare": compare}[a.cmd](a)
