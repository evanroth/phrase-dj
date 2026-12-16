#!/usr/bin/env python3
"""Phrasing analysis for djay tracks.

Usage (from the project folder):
  phrasing/.venv/bin/python phrasing/analyze.py "Watermelon Man"
  phrasing/.venv/bin/python phrasing/analyze.py --uuid <id> --json      # JSON to stdout
  phrasing/.venv/bin/python phrasing/analyze.py --all                   # every analyzed track
Options: --no-audio (use djay's coarse analysis only)

Reads djay's data read-only; writes results only to phrasing/out/.
"""
import argparse
import json
import os
import sys

import numpy as np

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import features  # noqa: E402
import label  # noqa: E402
import segment  # noqa: E402
import track as tr  # noqa: E402
import boundaries  # noqa: E402  (after track: it puts the project root, with config.py, on the path)

import config  # noqa: E402  (project root is on sys.path via track.py)
OUT = config.PHRASING_OUT   # (phrasing/out in the project; the app's bundle is read-only: in ~/Library/Caches)

EDITS = config.EDITS_DIR  # your hand fixes from the track viewer, one JSON file per track (in the data folder)


def load_edits(uuid, t):
    """Sections saved from the viewer (start bar + beat, type, note) plus an optional trimmed end,
    as (sections, end_gb), or None if absent or no longer valid (e.g. the beat grid was re-edited
    in djay and the bar count changed). The first section may start after bar 1 (trimmed start), or before it (pickup
    beats before the first downbeat, down to the first beat)."""
    path = os.path.join(EDITS, f"{uuid}.json")
    if not os.path.exists(path):
        return None
    try:
        with open(path) as f:
            e = json.load(f)
        bpb, fd, nbars = t["beatsPerBar"], t["firstDownBeatIndex"], len(t["barStarts"])
        e = remap_by_time(e, t)
        secs = []
        for z in e["sections"]:
            bar, beat = int(z["startBar"]), int(z.get("startBeat") or 1)
            if not (1 <= beat <= bpb):
                return None
            secs.append({**z, "startBar": bar, "startBeat": beat, "gb": fd + (bar - 1) * bpb + (beat - 1)})
        gbs = [z["gb"] for z in secs]
        full_end = fd + nbars * bpb
        end_gb = None
        if e.get("end"):
            eb, ebt = int(e["end"]["bar"]), int(e["end"].get("beat") or 1)
            end_gb = fd + (eb - 1) * bpb + (ebt - 1)
            if not (1 <= ebt <= bpb) or end_gb <= gbs[-1] or end_gb > len(t["beats"]):
                return None
            if end_gb >= full_end:   # (at or past the last whole bar: the end of the track, not a trim)
                end_gb = None
        if (e.get("bars") != nbars or not secs or gbs[0] < 0
                or any(b <= a for a, b in zip(gbs, gbs[1:])) or gbs[-1] >= len(t["beats"])):
            return None
        return secs, end_gb
    except (ValueError, KeyError, TypeError, IndexError):   # (IndexError: an end with no sections)
        return None


def load_djay_sections(uuid, t):
    """djay Pro 6's sections as djay draws them (learned by watching djay: djay_seen.sections, kept in phrase-grids), in
    load_edits' form: a song's sections wherever you haven't made your own. Each start on its nearest beat; djay's Trim
    (silence at either end) becomes a trimmed start or end. None: none, or none that fit the grid."""
    import bisect
    import phrase_grids
    block = phrase_grids.sections(uuid)
    beats, bpb, fd, nbars = t["beats"], t["beatsPerBar"], t["firstDownBeatIndex"], len(t["barStarts"])
    if not block or not block.get("sections") or len(beats) < 2:
        return None
    zs = block["sections"]

    def gb_at(x):
        j = bisect.bisect_left(beats, x)
        return min((k for k in (j - 1, j) if 0 <= k < len(beats)), key=lambda k: abs(beats[k] - x))
    secs, end_gb = [], None
    for i, z in enumerate(zs):
        if z.get("name") == "Trim":
            if i == len(zs) - 1 and secs:
                end_gb = gb_at(z["start"])
            continue
        gb = 0 if not secs and z["start"] <= beats[0] else gb_at(z["start"])
        if secs and gb <= secs[-1]["gb"]:
            continue
        named = label.cue_section(z.get("name") or "")
        kind = {"type": named[0], "note": named[1]} if named else {"role": z.get("name") or ""}
        secs.append({**kind, "startBar": (gb - fd) // bpb + 1, "startBeat": (gb - fd) % bpb + 1, "gb": gb})
    if not secs:
        return None
    if end_gb is not None and (end_gb <= secs[-1]["gb"] or end_gb >= fd + nbars * bpb):
        end_gb = None
    return secs, end_gb


def section_label(z, vocals=None):
    """Type and note of a saved section. Files from before types (letter + free-text role) are mapped."""
    if z.get("type") in config.SECTION_TYPES:
        return {"type": z["type"], "note": " ".join(str(z.get("note") or "").split())[:config.NOTE_MAX]}
    t, note = label.to_type(z.get("role"), vocals)
    return {"type": t, "note": note[:config.NOTE_MAX]}


def upgrade_colors(colors, edits, sections):
    """Colors used to be per letter; now they're per type. Each type takes the color of the letter
    most of its sections had."""
    colors = {k: v for k, v in (colors or {}).items()}
    if all(k in config.SECTION_TYPES for k in colors):
        return colors
    out = {k: v for k, v in colors.items() if k in config.SECTION_TYPES}
    votes = {}
    for z, sec in zip(edits, sections):
        c = colors.get(str(z.get("letter") or ""))
        if c and sec["type"] not in out:
            votes.setdefault(sec["type"], {}).setdefault(c, 0)
            votes[sec["type"]][c] += 1
    for t, vs in votes.items():
        out[t] = max(vs, key=vs.get)
    return out


def remap_by_time(e, t):
    """If the grid changed since these sections were saved (e.g. you edited the beat grid in djay), move each
    cut to the beat nearest the time it was saved at, so it stays put in the music. Needs the saved times
    (sections saved since 2026-10-16); otherwise the bar numbers are used as they are."""
    if not e.get("gridSig") or e["gridSig"] == t.get("gridSig") or not all("t" in z for z in e.get("sections", [])):
        return e
    beats, bpb, fd = t["beats"], t["beatsPerBar"], t["firstDownBeatIndex"]
    def pos(time):
        gb = min(range(len(beats)), key=lambda i: abs(beats[i] - time))
        gb = max(fd, gb)
        return (gb - fd) // bpb + 1, (gb - fd) % bpb + 1
    secs, last = [], None
    for z in e["sections"]:
        bar, beat = pos(z["t"])
        if (bar, beat) == last:
            continue
        last = (bar, beat)
        secs.append({**z, "startBar": bar, "startBeat": beat})
    end = None
    if last is not None and e.get("end") and "t" in e["end"]:
        bar, beat = pos(e["end"]["t"])
        end = {**e["end"], "bar": bar, "beat": beat} if (bar, beat) > last else None
    return {**e, "sections": secs, "end": end, "bars": len(t["barStarts"])}


def range_stats(series, s, e):
    """Mean energy / drums / vocal-range activity over bars [s, e)."""
    mean = lambda x: float(np.mean(x[s:e])) if x is not None and e > s else 0.0
    vo = series.get("vocals")
    return {"energy": mean(series.get("energy")), "drums": mean(series.get("drums")),
            "vocals": None if vo is None else mean(vo)}


def mmss(t):
    return f"{int(t // 60)}:{t % 60:04.1f}"


def _structure_cues(sections, pieces, starts, series, duration, edited, vocal_stem=None):
    """Pick up to eight jumps. A repeated groove can hide a drop inside a merged section."""
    picks = {}
    seen = set()
    protected = set()
    builds = set()
    prev = None
    for z in sections:
        t = z["start"]
        if not 0 <= t < min(z["end"], duration):
            continue
        # A trailing bar of silence isn't a useful mix-out point.
        if not edited and not z.get("cue") and z["type"] == "Outro" and z["energy"] < .1 and z["drums"] < .1:
            continue
        name = z["note"] or z["type"]
        if name == "Build" and not edited:
            name = "Buildup"
            builds.add(z["end"])
        change = abs(z["energy"] - prev["energy"]) + abs(z["drums"] - prev["drums"]) if prev else 0
        score = change + (name not in seen) + (z["bars"] >= 8) * .5
        if name in ("Chorus", "Drop", "Buildup", "Break"):
            score += .5
        if prev and z["type"] == prev["type"] == "Break" and not (edited or z.get("cue") or z["note"]):
            prev = z
            continue
        if z.get("cue"):
            protected.add(t)
        picks[t] = (score, name)
        seen.add(name)
        prev = z

    bass = series.get("bass")
    if not edited and bass is not None:
        # Compare four bars on either side, not seconds: a jungle break runs much faster than a house break.
        for b in pieces:
            if b < 4 or b + 4 > len(bass):
                continue
            t = round(starts[b], 3)
            if not 0 <= t < duration or t in protected:
                continue
            # The mix's midrange also contains synths. Only trust isolated vocals for a new cue.
            if vocal_stem is not None and vocal_stem[b] >= .5 and vocal_stem[b - 1] < .3:
                if vocal_stem[b - 4:b].mean() < .2 and vocal_stem[b:b + 4].mean() >= .5:
                    name = picks[t][1] if t in picks else "Vocals"
                    if name == "Instrumental":
                        name = "Vocals"
                    picks[t] = (3, name)
                    continue
            before, after = bass[b - 4:b].mean(), bass[b:b + 4].mean()
            # A fill or a delayed return can lift the average without a drop on this downbeat.
            if after >= .6 and after - before >= .45 and bass[b] >= .5 and bass[b - 1] < .5:
                # Don't call every bass entrance under a verse a drop.
                name = picks[t][1] if t in picks else "Drop"
                if t in builds or (before < .3 and name not in ("Verse", "Intro")):
                    name = "Drop"
                picks[t] = (3 + float(after - before), name)
            elif before - after >= .35 and after <= .3 and b + 8 < len(starts):
                if t not in picks and bass[b] > .35:
                    continue
                if t not in picks and any(z["type"] == "Break" and z["start"] <= t < z["end"] for z in sections):
                    continue
                name = picks[t][1] if t in picks else "Breakdown"
                picks[t] = (2 + float(before - after), name)

    if not picks:
        return []
    first = min(picks)
    best = sorted(picks, key=lambda t: (t == first, t in protected, picks[t][0]), reverse=True)[:8]
    return [{"hotcue": i, "time": t, "name": picks[t][1]} for i, t in enumerate(sorted(best), 1)]


def analyze(uuid, use_audio=True, use_edits=True, use_cue_labels=True, **seg_kw):
    t = tr.load(uuid)
    if not t:
        return None
    feats, source, path = features.bar_features(t, use_audio)
    if not feats:
        return None
    nov = segment.novelty(feats)
    o, conf = segment.phrase_phase(nov)
    series = label.bar_series(feats)
    # every bar line scored on novelty, the phrase grid, your hot cues and the stems coming in or out,
    # weighted as learned from the tracks you've edited (train.py -> META-DATA/phrasing-model.json)
    S = boundaries.signals(t, feats, nov, o, conf, series)
    w, model = boundaries.load_model()
    # djay cues named "Verse", "chorus 2"... are section starts you set: forced in, and their names are the types
    marks = boundaries.cue_labels(t, o) if use_cue_labels else {}
    g = boundaries.gain(S, w)
    for b in marks:
        if 0 < b < len(g) - 1:
            g[b] += 100.0
    pieces = segment.segment(nov, o, conf, gain=g, **seg_kw)
    if marks:   # no 1- or 2-bar slivers beside a section you named
        pieces = sorted({p for p in pieces if p in (0, len(nov) - 1) or not any(0 < abs(p - b) <= 2 for b in marks)}
                        | {b for b in marks if 0 < b < len(nov) - 1})
    bounds, lets, inner = label.merge_repeats(pieces, label.letters(feats, pieces),
                                              keep=boundaries.protected(S, w) | set(marks))
    rl, stats = label.roles(bounds, lets, series)
    starts, ends = t["barStarts"], t["barEnds"]
    auto_types = [label.to_type(rl[i][0], stats[i]["vocals"]) for i in range(len(rl))]
    cue_of = [marks.get(b) for b in bounds[:-1]]
    # the pieces straight after a section you named that sound the same (same letter) carry its name on, up to
    # the next section that sounds different (an Intro / Outro the analysis found stays one)
    carried, cur = set(), None
    for i, m in enumerate(cue_of):
        if m:
            auto_types[i], cur = m[:2], (lets[i], m[:2])
        elif cur and lets[i] == cur[0] and auto_types[i][0] not in ("Intro", "Outro"):
            auto_types[i] = cur[1]; carried.add(i)
        else:
            cur = None
    auto_sections = [{"startBar": b + 1, "startBeat": 1, "type": auto_types[i][0], "note": auto_types[i][1]}
                     for i, b in enumerate(bounds[:-1])]
    nbars, bpb, fd, beats = len(starts), t["beatsPerBar"], t["firstDownBeatIndex"], t["beats"]

    def time_at(b):
        return starts[b] if b < nbars else ends[-1]

    sections = []
    loaded = load_edits(uuid, t) if use_edits else None
    djay6 = not loaded and use_edits and bool(loaded := load_djay_sections(uuid, t))   # (none of yours: djay 6's)
    edits, end_gb = loaded if loaded else (None, None)
    colors = {}
    try:   # your section edits hold their colors; a song without edits may have colors from the dice (other modes)
        path = os.path.join(EDITS, f"{uuid}.json") if edits and not djay6 else os.path.join(config.COLORS_DIR, f"{uuid}.json")
        with open(path) as f:
            colors = json.load(f).get("colors") or {}
    except (OSError, ValueError):
        colors = {}
    if edits:  # your sections win (else djay 6's); a cut may fall on any beat. Stats use the bars each section covers.
        # a trimmed end acts like one more cut after the last section
        if end_gb is not None:
            eb = (end_gb - fd) // bpb + 1
            tail = {"startBar": eb, "startBeat": (end_gb - fd) % bpb + 1, "gb": end_gb}
        for i, z in enumerate(edits):
            nx = edits[i + 1] if i + 1 < len(edits) else (tail if end_gb is not None else None)
            s0 = max(0, z["startBar"] - 1)   # (a pickup before bar 1: its stats from bar 1)
            e0 = (nx["startBar"] - 1 + (1 if nx["startBeat"] > 1 else 0)) if nx else nbars
            st = range_stats(series, s0, max(e0, s0 + 1))
            sections.append({
                "startBar": z["startBar"], "startBeat": z["startBeat"],
                "endBar": (nx["startBar"] - (1 if nx["startBeat"] == 1 else 0)) if nx else nbars,
                "bars": round(((nx["gb"] if nx else fd + nbars * bpb) - z["gb"]) / bpb, 2),
                "start": round(beats[z["gb"]], 3),
                "end": round(beats[nx["gb"]] if nx and nx["gb"] < len(beats) else ends[-1], 3),
                **section_label(z, st["vocals"]), "confidence": 1.0,
                "energy": round(st["energy"], 3), "drums": round(st["drums"], 3),
                "vocals": None if st["vocals"] is None else round(st["vocals"], 3),
                "onGrid": z["startBeat"] == 1 and (s0 - o) % 4 == 0,
            })
        colors = upgrade_colors(colors, edits, sections)
        pieces = sorted(set(pieces) | {max(0, z["startBar"] - 1) for z in edits if z["startBeat"] == 1} | {nbars})
    else:
        for i, (s0, e0) in enumerate(zip(bounds, bounds[1:])):
            cue = cue_of[i]
            sections.append({
                "startBar": s0 + 1, "startBeat": 1, "endBar": e0, "bars": e0 - s0,
                "start": round(time_at(s0), 3), "end": round(time_at(e0), 3),
                "type": auto_types[i][0], "note": auto_types[i][1],
                "confidence": 1.0 if cue else (0.8 if i in carried else rl[i][1]),
                **({"cue": cue[2]} if cue else {}),
                "energy": round(stats[i]["energy"], 3), "drums": round(stats[i]["drums"], 3),
                "vocals": None if stats[i]["vocals"] is None else round(stats[i]["vocals"], 3),
                "onGrid": (s0 - o) % 4 == 0,
            })
    evs = [{**e, "bar": e["bar"] + 1, "time": round(time_at(e["bar"]), 3)} for e in label.events(series)]
    return {
        "uuid": uuid, "title": t["title"], "artist": t["artist"], "bpm": t["bpm"],
        "source": source, "audioFile": path, "bars": len(starts),
        "edited": bool(edits) and not djay6, "sectionsFrom": "djay6" if djay6 else "edits" if edits else "auto",
        "autoSections": auto_sections,
        "cueLabels": [{"bar": b + 1, "type": m[0], "note": m[1], "cue": m[2]} for b, m in sorted(marks.items())], "beatsPerBar": bpb, "colors": colors,
        "end": None if end_gb is None else {"bar": (end_gb - fd) // bpb + 1, "beat": (end_gb - fd) % bpb + 1},
        "trackEnd": round(ends[-1], 3),
        "stems": "stem_drums" in feats,
        "model": {"tracks": model.get("tracks"), "updated": model.get("updated")} if model else None,
        "phaseOffset": o, "phaseConfidence": round(conf, 2),
        "sections": sections,
        "structureCues": _structure_cues(sections, pieces, starts, series, t["duration"], bool(edits),
                                         series.get("vocals") if "stem_vocals" in feats else None),
        "phrases": [b + 1 for b in pieces[:-1]],  # every boundary found, incl. inside merged sections
        "events": evs,
        "novelty": [round(float(x), 3) for x in nov],
        # per-bar stem activity (0-1), for the Auto-DJ planner: where vocals and drums actually play
        "barVocals": [round(float(x), 2) for x in series["vocals"]] if series.get("vocals") is not None else None,
        "barDrums": [round(float(x), 2) for x in series["drums"]] if series.get("drums") is not None else None,
        # per-bar level (RMS, same scale for every track) of each stem group the Auto-DJ moves: V vocals, D drums,
        # B other + bass. What actually sounds in a bar, so a transition never leaves the mix (near) silent.
        "barLevels": {g: [float(f"{float(x):.3g}") for x in v] for g, v in (
            ("V", feats["stem_vocals"]), ("D", feats["stem_drums"]),
            ("B", np.sqrt(np.asarray(feats["stem_bass"], float) ** 2 + np.asarray(feats["stem_other"], float) ** 2)))}
            if all(f"stem_{k}" in feats for k in ("vocals", "drums", "bass", "other")) else None,
    }


def print_report(r):
    print(f"\n{r['title']} — {r['artist']}   ({r['bars']} bars, {r['bpm']} BPM, from {r['source']}"
          f"{', with your edits' if r.get('edited') else ''}; "
          f"phrase grid starts at bar {r['phaseOffset'] + 1}, confidence {r['phaseConfidence']})")
    print(f"  {'Bars':<11}{'Time':<17}{'Len':>4}  {'Section':<26}{'Energy':>7}{'Drums':>7}{'Vocal*':>8}")
    for s in r["sections"]:
        v = "" if s["vocals"] is None else f"{s['vocals']:.2f}"
        start = f"{s['startBar']}" + (f".{s['startBeat']}" if s.get("startBeat", 1) > 1 else "")
        print(f"  {start:>5}–{s['endBar']:<4}{mmss(s['start']):>7} – {mmss(s['end']):<7}{s['bars']:>5g} "
              f"{(s['type'] + (' · ' + s['note'] if s['note'] else ''))[:25]:<26}{s['energy']:>7.2f}{s['drums']:>7.2f}{v:>8}")
    if r["events"]:
        print("  Events: " + ", ".join(f"bar {e['bar']} {e['what']} {e['change']}" for e in r["events"]))
    print("  *events and vocals come from the separated stems" if r.get("stems")
          else "  *vocal = mid-range tonal energy; also responds to lead instruments")


def save(r):
    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, f"{r['uuid']}.json"), "w") as f:
        json.dump(r, f, indent=1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query", nargs="?")
    ap.add_argument("--uuid")
    ap.add_argument("--all", action="store_true")
    ap.add_argument("--json", action="store_true", help="print JSON instead of the table")
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--ignore-edits", action="store_true", help="show the automatic result, not your fixes")
    a = ap.parse_args()

    if a.uuid:
        ids = [a.uuid]
    elif a.all:
        ids = tr.all_uuids()
    elif a.query:
        ids = [u for u, _ in tr.find(a.query)]
        if not ids:
            sys.exit(f"No track matching {a.query!r}")
    else:
        ap.error("give a title/artist, --uuid or --all")

    for i, uuid in enumerate(ids):
        try:
            r = analyze(uuid, not a.no_audio, not a.ignore_edits)
        except Exception as e:
            print(f"{uuid}: failed ({type(e).__name__}: {e})", file=sys.stderr)
            continue
        if not r:
            if not a.all:
                print(f"{uuid}: no beat grid yet (analyze it in djay first)", file=sys.stderr)
            continue
        save(r)
        if a.json:
            print(json.dumps(r))
        elif a.all:
            print(f"[{i + 1}/{len(ids)}] {r['artist']} - {r['title']}: {len(r['sections'])} sections ({r['source']})", flush=True)
        else:
            print_report(r)


if __name__ == "__main__":
    main()
