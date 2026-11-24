#!/usr/bin/env python3
"""Checks for djson/djson.py and djson_phrase.py. Writes only to a temporary folder.
  python3 tools/check_djson.py                        the rules, on made-up grids and the spec's examples
  python3 tools/check_djson.py --library [--no-hash]  every song in the library (read-only): each document is sound, each
                                                      grid comes back within 1 ms of Phrase DJ's, nothing on disk changes
  --schema: also check against the JSON schema (needs the jsonschema package)
  --roundtrip: also read each document back (djson_phrase.import_preview): every claim the same as the song has, and a
               grid moved 20 ms comes back as a grid edit that gets within 1 ms of it
  --phrasing-out DIR: where the saved analysis is, when running from a git worktree without one
"""
import argparse
import collections
import json
import os
import random
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "djson"))

import djson  # noqa: E402

fails = 0


def check(name, ok):
    global fails
    print(("ok   " if ok else "FAIL ") + name)
    fails += not ok


def round_trip_error(beats, **kw):
    v = djson.grid_value(beats, **kw)
    back = djson.grid_beats(v, beats[-1] + 1e-3)
    if len(back) != len(beats):
        return v, float("inf")
    return v, max(abs(a - b) for a, b in zip(beats, back))


def rules():
    steady = [0.412 + i * 60 / 124 for i in range(500)]
    v, err = round_trip_error(steady, bpm=124, beats_per_bar=4)
    check("a steady song needs no markers", v["markers"] == [] and abs(v["last"]["bpm"] - 124) < 1e-6)
    check("a steady song comes back within 1 ms", err <= 0.001)

    rng = random.Random(3)
    t, drift = 0.1, []
    for i in range(800):
        drift.append(t)
        t += 0.5 + 0.03 * ((i // 100) % 3) + rng.uniform(-0.004, 0.004)
    v, err = round_trip_error(drift)
    check(f"a drifting grid comes back within 1 ms ({len(v['markers'])} markers, {err * 1000:.2f} ms)", err <= 0.001)
    check("a drifting grid has markers", len(v["markers"]) > 10)

    two = [1.0 + i * 0.5 for i in range(32)]
    two += [two[-1] + 0.25 * (i + 1) for i in range(64)]
    v, err = round_trip_error(two)
    check("a tempo change gets one marker", len(v["markers"]) == 1 and v["markers"][0]["beatsToNext"] == 31 and err <= 0.001)

    v, err = round_trip_error([1.0, 1.5])
    check("two beats are enough", v["last"]["bpm"] == 120 and err <= 0.001)
    check("one beat needs a tempo", djson.grid_value([2.0], bpm=90)["last"] == {"t": 2.0, "bpm": 90.0})
    for bad in ([], [1.0, 1.0], [2.0, 1.0]):
        try:
            djson.grid_value(bad, bpm=90)
            check(f"refuses {bad}", False)
        except ValueError:
            check(f"refuses {bad}", True)

    for name in ("submission", "consensus"):
        check(f"the {name} example is sound", djson.check(djson.load(os.path.join(ROOT, "djson", "examples", f"{name}.djson"))) == [])
    doc = djson.load(os.path.join(ROOT, "djson", "examples", "submission.djson"))
    doc["claims"].append({"type": "x-new", "value": {"a": 1}, "provenance": {"kind": "x-future"}})
    doc["future"] = {"b": 2}
    check("something unknown isn't a problem", djson.check(doc) == [])
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "a", "b.djson")
        djson.save(doc, p)
        check("unknown data survives saving", djson.load(p) == doc and os.listdir(os.path.dirname(p)) == ["b.djson"])
    bad = djson.load(os.path.join(ROOT, "djson", "examples", "submission.djson"))
    bad["claims"][0]["value"]["markers"] = [{"t": 9.0, "beatsToNext": 4}]
    bad["claims"][1]["value"]["key"] = "H minor"
    bad["claims"][2]["value"]["items"].reverse()
    check("three faults are all found", len(djson.check(bad)) == 3)
    check("a missing field is found", djson.check({"djson": "0.1"}) != [])


def snapshot(*folders):
    """Every file's size and modified time, to show nothing changed."""
    seen = {}
    for folder in folders:
        for root, _, names in os.walk(folder):
            for n in names:
                p = os.path.join(root, n)
                try:
                    st = os.stat(p)
                    seen[p] = (st.st_size, st.st_mtime_ns)
                except OSError:
                    pass
    return seen


def shifted(doc, by):
    import copy
    d = copy.deepcopy(doc)
    v = next(c for c in d["claims"] if c["type"] == "beatgrid")["value"]
    for m in v["markers"]:
        m["t"] = round(m["t"] + by, 5)
    v["last"]["t"] = round(v["last"]["t"] + by, 5)
    return d


def library(hash_audio, validate, phrasing_out, roundtrip=False):
    import config
    import djay_export as dx
    import djson_phrase as dp
    if phrasing_out:
        dp.PHRASING_OUT = phrasing_out
    db, _ = dx.open_db()
    uuids = list(dict.fromkeys([u for u, _ in dx.find_tracks(db, "")] + list(dx.own_songs.songs())))
    watched = (config.GRID_DIR, config.EDITS_DIR, os.path.join(config.META_ROOT, "phrase-grids"), dp.DIR)
    before = snapshot(*watched)
    kinds, stats, bad, worst, biggest, sizes = collections.Counter(), collections.Counter(), [], 0.0, 0, []
    stats_fit = []
    started = time.time()
    for n, u in enumerate(uuids):
        try:
            doc = dp.export(db, u, hash_audio)
            if doc is None:
                stats["no song"] += 1
                continue
            problems = djson.check(doc) + ([e.message for e in validate.iter_errors(doc)] if validate else [])
            text = djson.dumps(doc)
            sizes.append(len(text))
            if text.count(u) != 1:   # (only in ext; not, say, inside a path)
                problems.append("uuid outside ext")
            if "/Volumes/" in text or "/Users/" in text or "file://" in text:
                problems.append("a file path in the document")
            if any(c.get("visibility") == "public" for c in doc["claims"]):
                problems.append("a public claim")
            for c in doc["claims"]:
                kinds[f"{c['type']}: {c['provenance']['kind']}"] += 1
            stats["with hash"] += bool(doc["audio"].get("hashes"))
            stats[f"timeline {doc['timeline']['decoder']['name']}"] += 1
            _, _, g = dp.grid_of(db, u)
            beats = g.get("beats") or []
            grid = next((c for c in doc["claims"] if c["type"] == "beatgrid"), None)
            if beats and not grid:
                problems.append("a grid went missing")
            if grid:
                back = djson.grid_beats(grid["value"], beats[-1] + 1e-3)
                if len(back) != len(beats):
                    problems.append(f"{len(beats)} beats came back as {len(back)}")
                else:
                    e = max(abs(a - b) for a, b in zip(beats, back))
                    worst = max(worst, e)
                    if e > 0.001:
                        problems.append(f"a beat moved {e * 1000:.2f} ms")
                biggest = max(biggest, len(grid["value"]["markers"]))
                stats["steady grids"] += not grid["value"]["markers"]
                stats["grids"] += 1
            if roundtrip:
                r = dp.import_preview(db, u, doc, hash_audio=False)
                if "error" in r:
                    problems.append(f"read back: {r['error']}")
                for c in r.get("claims", []):
                    stats[f"read back {c['type']}"] += 1
                    if not c["same"]:
                        problems.append(f"read back, {c['type']} differs: {c['text']}")
                if grid and len(beats) > 8:
                    c = next(c for c in dp.import_preview(db, u, shifted(doc, 0.02), hash_audio=False)["claims"] if c["type"] == "beatgrid")
                    stats["moved grids"] += 1
                    if c["same"] or not c["canAccept"]:
                        problems.append(f"a grid moved 20 ms: same {c['same']}, can accept {c['canAccept']}")
                    elif c["fitMs"] > 1:
                        stats["moved grids not fitted within 1 ms"] += 1
                        stats_fit.append(c["fitMs"])
                    stats[f"moved grid edit: {'+'.join(sorted(k for k in c['edit'] if k != 'beatOne'))}"] += 1
            if problems:
                bad.append((u, problems))
        except Exception as e:
            bad.append((u, [f"{type(e).__name__}: {e}"]))
        if n and n % 200 == 0:
            print(f"  {n} songs, {time.time() - started:.0f} s", flush=True)
    print(f"{len(uuids)} songs in {time.time() - started:.0f} s; {dict(stats)}")
    for k, v in sorted(kinds.items()):
        print(f"  {k}: {v}")
    if sizes:
        sizes.sort()
        print(f"file size: median {sizes[len(sizes) // 2] / 1024:.1f} KB, largest {sizes[-1] / 1024:.1f} KB; "
              f"worst beat {worst * 1000:.3f} ms; most markers {biggest}")
    if stats_fit:
        stats_fit.sort()
        print(f"moved grids fitted worse than 1 ms: {len(stats_fit)}, median {stats_fit[len(stats_fit) // 2]:.1f} ms, worst {stats_fit[-1]:.1f} ms")
    for u, problems in bad[:15]:
        print(f"  {u}: {problems[:3]}")
    check(f"every song's document is sound ({len(bad)} aren't)", not bad)
    check("nothing on disk changed", snapshot(*watched) == before)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--library", action="store_true")
    ap.add_argument("--no-hash", action="store_true")
    ap.add_argument("--schema", action="store_true")
    ap.add_argument("--phrasing-out")
    ap.add_argument("--roundtrip", action="store_true")
    args = ap.parse_args()
    validate = None
    if args.schema:
        from jsonschema import Draft202012Validator
        validate = Draft202012Validator(json.load(open(os.path.join(ROOT, "djson", "djson-0.1.schema.json"))))
        for name in ("submission", "consensus"):
            check(f"the {name} example fits the schema", not list(validate.iter_errors(djson.load(os.path.join(ROOT, "djson", "examples", f"{name}.djson")))))
    rules()
    if args.library:
        library(not args.no_hash, validate, args.phrasing_out, args.roundtrip)
    print("all passed" if not fails else f"{fails} FAILED")
    sys.exit(1 if fails else 0)


if __name__ == "__main__":
    main()
