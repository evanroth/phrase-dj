#!/usr/bin/env python3
"""The beat-grid benchmark as one web page: every method in work/grid-bench/results_*.jsonl scored against djay Pro's
grids (eval_grid.py), broken down by genre, tempo, how much djay's tempo moves, and decade, with example songs.

Usage (the benchmark Python): python gridbench/grid_report.py [--skip essentia,final0] [--export DIR]
  -> work/grid-bench/report.html, and its charts as PNGs beside it
(--skip: leave methods out, e.g. one still running, so the rest are compared on more songs; --export: also copy the page
and charts to DIR, with the numbers for machines: data/summary.json, per method and song group, and data/songs.csv, one
row per song and method. research/beat-grids-2026-11 was made this way)
"""
import argparse
import base64
import csv
import glob
import html
import io
import json
import os
import re
import shutil
import sys
import warnings

warnings.filterwarnings("ignore")
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(os.path.dirname(HERE), "phrasing"), os.path.dirname(HERE)]

import matplotlib  # noqa: E402

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from scipy.signal import savgol_filter  # noqa: E402

import eval_grid as eg  # noqa: E402
import estimate_worker as ew  # noqa: E402

OUT = eg.OUT
# (label, how it's made, has a downbeat detector)
METHODS = {
    "phrase": ("Phrase today", "Beat This! final0 + our bar fitting and tempo folding (estimate_worker.py)", True),
    "final0": ("Beat This! raw", "Beat This! final0, its beats as they come, no folding", True),
    "beatgrid": ("beatgrid", "tha23rd/beatgrid, one tempo per song", True),
    "beatgrid-auto": ("beatgrid auto", "tha23rd/beatgrid, splits where the tempo clearly changes", True),
    "beatgrid-variable": ("beatgrid variable", "tha23rd/beatgrid, splits harder (also phase jumps)", True),
    "beatgrid-folded": ("beatgrid variable, folded", "beatgrid variable, tempo folded into 72-180 BPM like Phrase", True),
    "fluid": ("Phrase fluid", "Phrase's beats moved 7.6 ms earlier and smoothed over 9 beats: every beat placed on its own", True),
    "hybrid": ("Hybrid", "beatgrid variable (folded) where it agrees with Phrase fluid (85% of beats within 25 ms), else Phrase fluid", True),
    "mixxx": ("Mixxx constant", "Mixxx 2.5's analyzer: Queen Mary beats, then BeatUtils constant regions", False),
    "mixxx-variable": ("Mixxx beat map", "Mixxx's Queen Mary beats as a beat map (Assume constant tempo off)", False),
    "essentia": ("essentia multifeature", "Essentia RhythmExtractor2013, multifeature (AGPL, reference only)", False),
    "essentia-degara": ("essentia degara", "Essentia RhythmExtractor2013, degara (AGPL, reference only)", False),
    "librosa": ("librosa", "librosa beat_track, a simple baseline", True),
}
COLORS = {"phrase": "#1f77b4", "final0": "#aec7e8", "beatgrid": "#ff7f0e", "beatgrid-auto": "#ffbb78", "beatgrid-variable": "#e6a04c",
          "beatgrid-folded": "#d95f02", "fluid": "#17becf", "hybrid": "#d62728", "mixxx": "#2ca02c", "mixxx-variable": "#98df8a",
          "essentia": "#9467bd", "essentia-degara": "#c5b0d5", "librosa": "#8c564b"}
# Beat This!'s beats sit this much after djay's: the median song offset, measured on half the library (a fixed calibration,
# like a latency setting; the other half, held out, gets the same benefit). gridbench work/fluid.py, 2026-11-26.
FLUID_SHIFT = 0.0076

GENRES = [   # first match wins; a song in the Rock playlist with no other match counts as rock & live
    ("A cappella / spoken", r"acapella|a cappella|spoken|podcast|comedy"),
    ("Drum & bass / jungle", r"drum|jungle|dnb|d&b|neurofunk|liquid"),
    ("Hip hop", r"hip ?hop|rap|trap|boom bap|grime|drill"),
    ("Soul, funk, jazz, disco", r"soul|funk|jazz|disco|motown|gospel|blues|swing|bossa|latin|afrobeat"),
    ("Dance / electronic", r"house|techno|trance|edm|electro|dance|dubstep|bass music|garage|breakbeat|club|chillwave|synth"),
    ("Rock & live", r"rock|punk|metal|surf|folk|country|grunge|indie|new wave|americana|bluegrass|ska|reggae"),
]
TEMPO_BANDS = [(0, 90, "< 90"), (90, 110, "90-110"), (110, 120, "110-120"), (120, 140, "120-140"), (140, 160, "140-160"), (160, 999, "160+")]
DRIFT_BANDS = [(0, 1.01, "steady (< 1%)"), (1.01, 1.03, "1-3%"), (1.03, 1.08, "3-8%"), (1.08, 99, "> 8%")]


def djay_bpm(t):
    """djay's BPM, or its grid's median beat gap when the stored value is missing."""
    return t.get("bpm") or 60 / float(np.median(np.diff(t["beats"])))


def drift(beats):
    """How much djay's tempo moves: its 16-beat average, 95th percentile over 5th."""
    ibi = np.diff(beats)
    avg = np.convolve(ibi, np.ones(16) / 16, "valid") if len(ibi) > 16 else ibi
    return float(np.percentile(avg, 95) / np.percentile(avg, 5))


def genre_of(t):
    folder = os.path.basename(os.path.dirname(t.get("file") or "")).lower()
    lists = " ".join(t.get("playlists") or []).lower()   # a "jungle" playlist or folder counts as drum & bass
    text = " ".join(g or "" for g in t.get("genres") or []).lower() + " " + " ".join(
        s for s in (folder, lists) if re.search(r"jungle|drum", s))
    if re.search(r"r&b|rhythm and blues", text) and (year(t) or 9999) < 1985:
        return "Soul, funk, jazz, disco"   # old R&B is soul; today's R&B is programmed
    for name, rx in GENRES:
        if re.search(rx, text):
            return name
    return "Rock & live" if "Rock" in (t.get("playlists") or []) else "Pop & other"


def year(t):
    try:
        y = int(str(t.get("year"))[:4])
    except (TypeError, ValueError):
        return None
    return y if 1900 <= y <= 2100 else None


def decade(t):
    y = year(t)
    return None if y is None else "before 1970" if y < 1970 else f"{y // 10 * 10}s"


def load_results(skip=()):
    truth = eg.truth_all()
    res = {}
    for m in (m for m in METHODS if m not in skip):
        p = os.path.join(OUT, f"results_{m}.jsonl")
        if os.path.exists(p):
            res[m] = {r["uuid"]: r for r in map(json.loads, open(p)) if r["uuid"] in truth}
    if "beatgrid-variable" in res:
        res["beatgrid-folded"] = {u: ({**r, **ew.fold_tempo(r)} if len(r.get("beats") or []) >= 36 else r)
                                  for u, r in res["beatgrid-variable"].items()}
    if "phrase" in res:
        res["fluid"] = {u: r if "error" in r or len(r["beats"]) < 9 else
                        {**r, "beats": [float(b) for b in savgol_filter(np.array(r["beats"]) - FLUID_SHIFT, 9, 2)]}
                        for u, r in res["phrase"].items()}
    if "beatgrid-folded" in res and "fluid" in res:
        res["hybrid"] = {}
        for u, f in res["fluid"].items():
            g = res["beatgrid-folded"].get(u)
            ok = g and "error" not in g and "error" not in f and len(g["beats"]) >= 8 and \
                eg.fmeasure(np.array(f["beats"]), np.array(g["beats"]), .025) >= .85
            res["hybrid"][u] = {**g, "picked": "beatgrid"} if ok else {**f, "picked": "fluid"}
    return truth, {m: res[m] for m in METHODS if m in res}


def score_all(truth, res):
    """{method: {uuid: score}}, on the songs every method has a result for (an error counts as a failed grid)."""
    common = set(truth).intersection(*map(set, res.values()))
    out = {}
    for m, rs in res.items():
        out[m] = {}
        for u in common:
            r = rs[u]
            s = {"fail": True} if "error" in r or len(r.get("beats") or []) < 8 else eg.score(truth[u], r)
            s["secs"] = r.get("secs")
            out[m][u] = s
    return common, out


def stat(xs, key):
    if not xs:
        return float("nan")
    if key in ("beatF", "beat30", "beat15"):
        return float(np.median([0.0 if x.get("fail") else x[key] for x in xs])) * (1 if key == "beatF" else 100)
    if key == "tempoSame":
        return 100 * float(np.mean([not x.get("fail") and x["tempo"] == "same" for x in xs]))
    if key == "phaseOK":
        return 100 * float(np.mean([bool(not x.get("fail") and x["phaseOK"]) for x in xs]))
    raise KeyError(key)


def png(fig, name=None):
    """The figure as an inline <img>; with a name, also saved as work/grid-bench/<name>.png (for sharing)."""
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, facecolor="white", bbox_inches="tight")
    plt.close(fig)
    if name:
        with open(os.path.join(OUT, f"{name}.png"), "wb") as f:
            f.write(buf.getvalue())
    return f'<img src="data:image/png;base64,{base64.b64encode(buf.getvalue()).decode()}">'


def best_for_what(rows, methods, scores, breaks=()):
    """Which method to use for which music: beats within 15 ms per song group, the best in each row boxed and named."""
    data = np.array([[stat([scores[m][u] for u in us], "beat15") for m in methods] for _, us in rows])
    fig, ax = plt.subplots(figsize=(1.2 * len(methods) + 5.2, .5 * len(rows) + 1.6))
    ax.imshow(data, cmap="RdYlGn", vmin=0, vmax=100, aspect="auto")
    ax.set_xticks(range(len(methods)), [METHODS[m][0].replace(", ", ",\n").replace(" beat", "\nbeat") for m in methods], fontsize=9)
    ax.xaxis.tick_top()
    ax.set_yticks(range(len(rows)), [f"{g} ({len(us)})" for g, us in rows], fontsize=10)
    for i, (g, us) in enumerate(rows):
        j = int(np.nanargmax(data[i]))
        for k in range(len(methods)):
            ax.text(k, i, f"{data[i, k]:.0f}", ha="center", va="center", fontsize=10, fontweight="bold" if k == j else "normal")
        ax.add_patch(plt.Rectangle((j - .5, i - .5), 1, 1, fill=False, lw=2.5, color="black"))
        ax.text(len(methods) - .3, i, f"→ {METHODS[methods[j]][0]}", va="center", fontsize=10)
    for i in breaks:   # a white line between blocks of rows (genre, how much the tempo moves, all songs)
        ax.axhline(i - .5, color="white", lw=5)
    ax.set_title("Which grid is best for what: beats within 15 ms of djay's (median %), best in each row boxed",
                 loc="left", fontsize=12, pad=46)
    return png(fig, "best-for-what")


def bars(groups, methods, scores, key, title, ylabel, ylim=(0, 100), name=None):
    """Grouped bars: one group per song group, one bar per method."""
    fig, ax = plt.subplots(figsize=(12, 4.2))
    w = .8 / len(methods)
    for i, m in enumerate(methods):
        vals = [stat([scores[m][u] for u in us], key) for _, us in groups]
        ax.bar(np.arange(len(groups)) + (i - (len(methods) - 1) / 2) * w, vals, w, label=METHODS[m][0], color=COLORS[m])
    ax.set_xticks(range(len(groups)), [f"{g}\n({len(us)} songs)" for g, us in groups])
    ax.set_ylim(*ylim)
    ax.set_ylabel(ylabel)
    ax.set_title(title, loc="left", fontsize=12)
    ax.grid(axis="y", alpha=.3)
    ax.legend(fontsize=8, ncol=min(6, len(methods)), loc="upper center", bbox_to_anchor=(.5, -.18), frameon=False)
    return png(fig, name)


def heatmap(groups, methods, scores, key, title):
    data = np.array([[stat([scores[m][u] for u in us], key) for _, us in groups] for m in methods])
    fig, ax = plt.subplots(figsize=(1.6 + 1.25 * len(groups), .45 * len(methods) + 1.4))
    ax.imshow(data, cmap="RdYlGn", vmin=0, vmax=100, aspect="auto")
    ax.set_xticks(range(len(groups)), [f"{g}\n{len(us)}" for g, us in groups], fontsize=8)
    ax.set_yticks(range(len(methods)), [METHODS[m][0] for m in methods], fontsize=9)
    for i in range(len(methods)):
        for j in range(len(groups)):
            if not np.isnan(data[i, j]):
                ax.text(j, i, f"{data[i, j]:.0f}", ha="center", va="center", fontsize=9)
    ax.set_title(title, loc="left", fontsize=12)
    return png(fig, f"heatmap-{key}" if "genre" in title else None)


def tempo_outcomes(methods, scores, us):
    fig, ax = plt.subplots(figsize=(12, 3.6))
    kinds = [("same", "#4caf50"), ("half", "#ffb300"), ("double", "#fb8c00"), ("other", "#e53935"), ("fail", "#9e9e9e")]
    left = np.zeros(len(methods))
    for k, c in kinds:
        v = np.array([100 * np.mean([(scores[m][u].get("tempo") if not scores[m][u].get("fail") else "fail") == k for u in us]) for m in methods])
        ax.barh(range(len(methods)), v, left=left, color=c, label={"same": "same as djay", "half": "half djay's", "double": "double djay's",
                                                                     "other": "something else", "fail": "no grid"}[k])
        left += v
    ax.set_yticks(range(len(methods)), [METHODS[m][0] for m in methods])
    ax.invert_yaxis()
    ax.set_xlim(0, 100)
    ax.set_xlabel("% of songs")
    ax.set_title("Tempo compared with djay's, all songs", loc="left", fontsize=12)
    ax.legend(ncol=5, fontsize=8, loc="upper center", bbox_to_anchor=(.5, -.2), frameon=False)
    return png(fig, "tempo-octave")


def local_bpm(beats, n=8):
    b = np.array(beats)
    if len(b) < n + 2:
        return b[:0], b[:0]
    ibi = np.diff(b)
    avg = np.convolve(ibi, np.ones(n) / n, "valid")
    return b[n // 2:n // 2 + len(avg)], 60 / avg


def example(u, t, res, methods, name=None):
    """A song's tempo over time (djay vs each method), and how far each method's beats sit from djay's."""
    fig, (a1, a2) = plt.subplots(2, 1, figsize=(12, 5.6), sharex=True, gridspec_kw={"height_ratios": [1.1, 1]})
    x, y = local_bpm(t["beats"])
    a1.plot(x, y, color="black", lw=2.2, label="djay Pro")
    rb = np.array(t["beats"])
    for m in methods:
        r = res[m].get(u) or {}
        if "error" in r or len(r.get("beats") or []) < 10:
            continue
        eb = np.array(r["beats"])
        xm, ym = local_bpm(eb)
        ratio = np.median(ym) / max(1e-6, np.median(y))
        fold = 2 if ratio > 1.5 else .5 if ratio < .7 else 1
        a1.plot(xm, ym / fold, color=COLORS[m], lw=1.1, alpha=.85, label=METHODS[m][0] + ("" if fold == 1 else f" (÷{fold:g})"))
        j = np.clip(np.searchsorted(eb, rb), 1, len(eb) - 1)
        off = np.where(np.abs(eb[j] - rb) < np.abs(eb[j - 1] - rb), eb[j] - rb, eb[j - 1] - rb) * 1000
        a2.plot(rb, np.clip(off, -120, 120), ".", ms=2.2, color=COLORS[m])
    lo, hi = np.percentile(y, 1), np.percentile(y, 99)
    a1.set_ylim(lo - 8, hi + 8)
    a1.set_ylabel("BPM (8-beat average)")
    a1.set_title(f"{t['name']}  ({genre_of(t)}, {t.get('year') or 'year ?'}, djay's tempo moves {100 * (drift(t['beats']) - 1):.1f}%)", loc="left", fontsize=11)
    a1.legend(fontsize=7, ncol=4, loc="upper right")
    a1.grid(alpha=.3)
    a2.axhspan(-15, 15, color="#4caf50", alpha=.12)
    a2.set_ylabel("beat offset from djay (ms)")
    a2.set_xlabel("seconds")
    a2.set_ylim(-125, 125)
    a2.grid(alpha=.3)
    return png(fig, name)


def table(headers, rows, cls="sortable"):
    th = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="{cls}"><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>'


def build(skip=(), export=None):
    for f in glob.glob(os.path.join(OUT, "*.png")):   # (only this run's charts get exported)
        os.remove(f)
    truth, res = load_results(skip)
    common, scores = score_all(truth, res)
    beatless = {u for u in common if genre_of(truth[u]) == "A cappella / spoken"}   # no beat to grid: left out
    common -= beatless
    methods = list(res)
    with_db = [m for m in methods if METHODS[m][2]]
    t = {u: truth[u] for u in common}
    dr = {u: drift(t[u]["beats"]) for u in common}

    def groups_by(fn, order):
        g = {}
        for u in common:
            k = fn(u)
            if k is not None:
                g.setdefault(k, set()).add(u)
        return [(k, g[k]) for k in order if k in g]

    by_genre = groups_by(lambda u: genre_of(t[u]), [n for n, _ in GENRES] + ["Pop & other"])
    by_tempo = groups_by(lambda u: next((n for lo, hi, n in TEMPO_BANDS if lo <= djay_bpm(t[u]) < hi), None), [n for _, _, n in TEMPO_BANDS])
    by_drift = groups_by(lambda u: next(n for lo, hi, n in DRIFT_BANDS if lo <= dr[u] < hi), [n for _, _, n in DRIFT_BANDS])
    decades = ["before 1970", "1970s", "1980s", "1990s", "2000s", "2010s", "2020s"]
    by_decade = groups_by(lambda u: decade(t[u]), decades)
    rock = [("Rock playlist", {u for u in common if "Rock" in (t[u].get("playlists") or [])}),
            ("rest of the library", {u for u in common if "Rock" not in (t[u].get("playlists") or [])})]
    rock = [g for g in rock if g[1]]
    focus = [m for m in ("phrase", "fluid", "hybrid", "beatgrid-folded", "mixxx", "mixxx-variable", "essentia", "librosa") if m in methods]

    # headline table
    head_rows = []
    for m in methods:
        xs = [scores[m][u] for u in common]
        secs = [x["secs"] for x in xs if x.get("secs")]
        head_rows.append([f"<b>{METHODS[m][0]}</b><br><small>{html.escape(METHODS[m][1])}</small>", f"{stat(xs, 'beatF'):.3f}",
                          f"{stat(xs, 'beat30'):.1f}%", f"{stat(xs, 'beat15'):.1f}%", f"{stat(xs, 'tempoSame'):.1f}%",
                          f"{stat(xs, 'phaseOK'):.1f}%" if METHODS[m][2] else "n/a (no downbeats)",
                          f"{100 * np.mean([bool(x.get('fail')) for x in xs]):.1f}%", f"{np.median(secs):.1f}" if secs else "-"])
    best = max(methods, key=lambda m: stat([scores[m][u] for u in common], "beat15"))

    # example songs: live drift, not djay switching tempo octave mid-song (that's most of the "> 8%" group). Real music
    # (some method found a decent grid) drifting 3-12%, oldest first, from soul/funk and rock most
    live = [u for u in common if 1.03 < dr[u] < 1.12 and max((scores[m][u].get("beatF") or 0) for m in methods) > .8]
    live.sort(key=lambda u: (year(t[u]) or 9999, -dr[u]))
    quota = {"Soul, funk, jazz, disco": 3, "Rock & live": 3, "Hip hop": 1, "Pop & other": 1}
    picks = []
    for u in live:
        g = genre_of(t[u])
        if quota.get(g):
            picks.append(u)
            quota[g] -= 1
    ex_methods = [m for m in ("phrase", "fluid", "beatgrid-variable", "hybrid", "mixxx", "essentia") if m in methods]
    examples = "<h3>Live and drifting: rock, soul, funk</h3>" + "".join(
        example(u, t[u], res, ex_methods, f"example-{i + 1}" if i < 4 else None) for i, u in enumerate(picks[:8]))
    # and a typical steady song from each DJ genre: Phrase today at about its genre's median, the hybrid on the beat
    for g, slug in (("Hip hop", "hiphop"), ("Dance / electronic", "dance"), ("Drum & bass / jungle", "jungle")):
        us = dict(by_genre).get(g) or set()
        mid = stat([scores["phrase"][u] for u in us], "beat15") / 100 if us else 0
        cands = sorted((u for u in us if dr[u] < 1.03 and not scores["hybrid"][u].get("fail") and scores["hybrid"][u]["beat15"] > .9
                        and scores["phrase"][u].get("tempo") == "same"), key=lambda u: (abs(scores["phrase"][u]["beat15"] - mid), t[u]["name"]))
        if cands:
            examples += f"<h3>{html.escape(g)}: {html.escape(t[cands[0]]['name'])}</h3>" + example(cands[0], t[cands[0]], res, ex_methods, f"example-{slug}")
    order = ["Drum & bass / jungle", "Dance / electronic", "Hip hop", "Pop & other", "Soul, funk, jazz, disco", "Rock & live"]
    rows = [(g, dict(by_genre)[g]) for g in order if g in dict(by_genre)] + [(f"tempo moves {g}", us) for g, us in by_drift]
    rows.append(("all songs", common))
    best_chart = best_for_what(rows, [m for m in ("phrase", "fluid", "beatgrid-folded", "hybrid", "mixxx", "mixxx-variable", "essentia-degara")
                                      if m in methods], scores, breaks=(len(rows) - len(by_drift) - 1, len(rows) - 1))

    # per-song table
    song_rows = []
    for u in sorted(common, key=lambda u: -dr[u]):
        song_rows.append([html.escape(t[u]["name"][:70]), html.escape(genre_of(t[u])), html.escape(str(t[u].get("year") or "")),
                          f"{djay_bpm(t[u]):.1f}", f"{100 * (dr[u] - 1):.1f}"] +
                         [("✗" if scores[m][u].get("fail") else f"{100 * scores[m][u]['beat15']:.0f}") for m in focus])

    hybrid_note = ""
    if "hybrid" in res:
        n_bg = sum(res["hybrid"][u].get("picked") == "beatgrid" for u in common)
        hybrid_note = f"The hybrid took beatgrid's grid on {n_bg} of {len(common)} songs and Phrase fluid's on the rest."
    notes_path = os.path.join(os.path.dirname(OUT), "mixxx-notes.md")
    mixxx_notes = html.escape(open(notes_path).read()) if os.path.exists(notes_path) else "(not written yet)"
    n_moving = sum(dr[u] > 1.03 for u in common)

    def winner(us, key, pool):
        vals = {m: stat([scores[m][u] for u in us], key) for m in pool}
        m = max(vals, key=vals.__getitem__)
        return f"{METHODS[m][0]} <small>{vals[m]:.0f}%</small>"

    wins = [[f"{kind}: {html.escape(g)}", str(len(us)), winner(us, "beat15", methods), winner(us, "beat15", [m for m in ("phrase", "fluid", "hybrid") if m in methods]),
             winner(us, "tempoSame", methods), winner(us, "phaseOK", with_db)]
            for kind, gs in (("genre", by_genre), ("djay BPM", by_tempo), ("tempo moves", by_drift), ("decade", by_decade))
            for g, us in gs if len(us) >= 5]

    def pct(m, us, key="beat15"):
        return f"{stat([scores[m][u] for u in us], key):.0f}%" if m in scores and us else "-"

    gset = dict(by_genre)
    programmed = set().union(*(gset.get(g, set()) for g in ("Dance / electronic", "Hip hop", "Drum & bass / jungle")))
    played = set().union(*(gset.get(g, set()) for g in ("Rock & live", "Soul, funk, jazz, disco")))
    drifting = {u for u in common if 1.01 <= dr[u] < 1.08}
    short = f"""<ul class="short">
<li><b>Steady, programmed music</b> (dance, hip hop, drum &amp; bass, {len(programmed)} songs): a fitted grid wins.
beatgrid (variable, folded) puts {pct("beatgrid-folded", programmed)} of beats within 15 ms of djay's; Phrase today
{pct("phrase", programmed)}, Mixxx {pct("mixxx", programmed)}.</li>
<li><b>Played music</b> (rock, live, soul, funk, jazz, {len(played)} songs) and anything that drifts 1-8%
({len(drifting)} songs): placing every beat on its own wins, which is what djay's Fluid Beatgrid does. Phrase fluid
{pct("fluid", drifting)} on drifting songs; beatgrid {pct("beatgrid-folded", drifting)}, Mixxx {pct("mixxx", drifting)},
Mixxx's beat map {pct("mixxx-variable", drifting)}.</li>
<li><b>Both at once</b>: the hybrid (beatgrid where it fits, Phrase fluid where it doesn't) gets {pct("hybrid", common)}
overall, against {pct("phrase", common)} for what Phrase ships today, without losing the drifting songs.</li>
<li><b>Downbeats are the open problem</b>: no method gets bar 1 where djay puts it on more than
{max(stat([scores[m][u] for u in common], "phaseOK") for m in with_db):.0f}% of songs. Mixxx and essentia don't try.</li>
<li><b>Tempo octave</b> (half or double time) is right on about {pct("hybrid", common, "tempoSame")} of songs. Most misses
are songs djay puts under 90 BPM that the methods count at double time, or fast songs (140+) counted at half. That's a
convention as much as an error: pick the octave per genre, as beatgrid's EDM profile does.</li>
</ul>"""

    body = f"""
<h1>Beat grids without djay Pro</h1>
<p class="lede">{len(common)} songs from the djay library, each scored against djay Pro's own grid (Fluid Beatgrid), for
{len(methods)} ways of making a grid from the audio alone. djay's tempo moves more than 3% in {n_moving} of them.
Closest beat for beat: <b>{METHODS[best][0]}</b>. {hybrid_note}</p>

<h2>The short version</h2>
{best_chart}
{short}

<h2>Headline</h2>
<p>djay's grid is the answer key, not the truth: where djay is wrong, a better grid scores lower. "Beats ±15 ms" is the
median share of djay's beats with one of the method's beats within 15 ms, about where a mix starts to flam. "Downbeats
right" means the same tempo as djay and at least 80% of bars starting on djay's "1". Mixxx and essentia don't detect
downbeats at all (Mixxx takes the first beat as the 1), so that column doesn't apply to them.</p>
{table(["method", "beat F ±70 ms", "beats ±30 ms", "beats ±15 ms", "same tempo", "downbeats right", "no grid", "s/song"], head_rows)}
{bars([("all songs", common)], methods, scores, "beat15", "Beats within 15 ms of djay's (median share)", "%", name="overall")}
{tempo_outcomes(methods, scores, common)}

<h2>Who wins where</h2>
<p>The best method in each group of at least 5 songs, and the best of the ones we'd build on (Phrase, Phrase fluid, the
hybrid). Percentages as in the headline.</p>
{table(["group", "songs", "beats ±15 ms: best", "best of ours", "same tempo: best", "downbeats right: best"], wins)}

<h2>By genre</h2>
<p>Genre from djay's genre tags; a song in the Rock playlist with no other match counts as rock &amp; live, and R&amp;B
from before 1985 counts as soul. {len(beatless)} a cappella or spoken tracks are left out of everything: they have no
beat to grid.</p>
{heatmap(by_genre, methods, scores, "beat15", "Beats within 15 ms of djay's (median %), by genre")}
{heatmap(by_genre, with_db, scores, "phaseOK", "Downbeats right (% of songs), by genre")}
{heatmap(by_genre, methods, scores, "tempoSame", "Same tempo as djay (% of songs), by genre")}
{bars(rock, focus, scores, "beat15", "The Rock playlist vs the rest: beats within 15 ms", "%")}

<h2>By tempo</h2>
<p>djay's BPM for the song.</p>
{bars(by_tempo, focus, scores, "beat15", "Beats within 15 ms of djay's, by djay's BPM", "%", name="by-tempo")}
{bars(by_tempo, focus, scores, "tempoSame", "Same tempo as djay, by djay's BPM", "% of songs")}

<h2>When the tempo moves (the Fluid Beatgrid question)</h2>
<p>How much djay's tempo moves across the song: its 16-beat average tempo, 95th percentile over 5th. A steady
programmed track is under 1%; a live band drifting a few BPM is 3-8%. Over 8% is a real tempo change (a half-time
section, a medley, a long intro), or often djay itself switching to double or half time partway through, which no
single-tempo method can match.</p>
{bars(by_drift, focus, scores, "beat15", "Beats within 15 ms of djay's, by how much djay's tempo moves", "%", name="by-drift")}
{bars(by_drift, focus, scores, "beat30", "Beats within 30 ms of djay's, by how much djay's tempo moves", "%")}
{bars(by_drift, [m for m in focus if METHODS[m][2]], scores, "phaseOK", "Downbeats right, by how much djay's tempo moves", "% of songs")}

<h2>By decade</h2>
<p>From the year tag. Older records are mostly played by people, not sequenced, so their tempo wanders.</p>
{bars(by_decade, focus, scores, "beat15", "Beats within 15 ms of djay's, by decade", "%", name="by-decade")}

<h2>Example songs</h2>
<p>Top: tempo over time, djay in black (a method counting at half or double speed is scaled to djay's, and the legend
says so). Bottom: how far each method's nearest beat is from each of djay's beats; the green band is ±15 ms. A flexible
grid follows the black line; a constant grid is a flat line through it.</p>
{examples}

<h2>How each one works</h2>
<ul>
<li><b>djay Pro (Fluid Beatgrid)</b>: Algoriddim hasn't published it. What it stores is a list of every beat's time
(plus the downbeat and edits), so the tempo can change beat by beat; the analysis is a neural beat tracker.</li>
<li><b>Beat This!</b> (CPJKU, MIT, ISMIR 2024): a transformer that marks beats and downbeats on 20 ms frames, no
tempo model at all. It follows drift naturally but each beat can be up to 10 ms off the attack.</li>
<li><b>beatgrid</b> (tha23rd, Apache/MIT): a small network distilled for DJ grids, then fits one exact tempo and
phase, snapping to whole or half BPM; optionally a few constant-tempo segments. Very tight on steady music, coarse on
drift.</li>
<li><b>Mixxx</b>: <pre class="notes">{mixxx_notes}</pre></li>
<li><b>essentia</b> (MTG, AGPL): RhythmExtractor2013, classic onset features with a tempo-aware tracker; beats only.</li>
<li><b>librosa</b>: onset strength plus dynamic-programming beat tracking at one global tempo; a baseline.</li>
<li><b>Phrase fluid</b> (new here): our Beat This! beats, moved {FLUID_SHIFT * 1000:.1f} ms earlier and smoothed with a
9-beat local fit. Beat This! marks beats on 20 ms frames and sits a steady ~8 ms after the attack; the fixed shift was
measured on half the songs, and the other half improved by the same amount. Every beat is still placed on its own, so it
follows a drifting band the way djay's Fluid Beatgrid does.</li>
<li><b>Hybrid</b>: a constant (or few-segment) grid is easier to mix on and tighter when it fits, so the hybrid uses
beatgrid's grid wherever it agrees with Phrase fluid (85% of beats within 25 ms) and Phrase fluid where it doesn't.</li>
</ul>

<h2>Every song</h2>
<p>Beats within 15 ms of djay's, %, sorted by how much djay's tempo moves; click a header to sort.</p>
{table(["song", "genre", "year", "djay BPM", "tempo moves %"] + [METHODS[m][0] for m in focus], song_rows)}
"""
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>Beat grids without djay Pro</title><style>
body{{font:15px/1.5 -apple-system,system-ui,sans-serif;max-width:1200px;margin:2em auto;padding:0 1em;color:#222;background:#fff}}
h1{{font-size:28px;margin-bottom:.2em}} h2{{margin-top:2em;border-bottom:1px solid #ddd;padding-bottom:.2em}}
.lede{{font-size:17px}} img{{max-width:100%;display:block;margin:1em 0}}
table{{border-collapse:collapse;font-size:13px;margin:1em 0;width:100%}} th,td{{border-bottom:1px solid #eee;padding:4px 8px;text-align:right}}
th:first-child,td:first-child{{text-align:left}} th{{cursor:pointer;background:#f6f6f6;position:sticky;top:0}}
pre.notes{{white-space:pre-wrap;font:13px/1.45 -apple-system,system-ui,sans-serif;background:#f8f8f8;padding:.8em;border-radius:6px}}
small{{color:#777}}
</style></head><body>{body}
<script>
document.querySelectorAll('table.sortable th').forEach((th,i)=>th.onclick=()=>{{
  const tb=th.closest('table').tBodies[0], rows=[...tb.rows], dir=th.dataset.dir=th.dataset.dir==='a'?'d':'a';
  const v=r=>{{const s=r.cells[i].innerText, n=parseFloat(s); return isNaN(n)?s:n}};
  rows.sort((a,b)=>{{const x=v(a),y=v(b);return (x>y?1:x<y?-1:0)*(dir==='a'?1:-1)}}); rows.forEach(r=>tb.appendChild(r))}});
</script></body></html>"""
    path = os.path.join(OUT, "report.html")
    with open(path, "w") as f:
        f.write(page)
    print(path, f"{len(common)} songs, {len(methods)} methods")
    if export:
        export_to(export, path, methods, scores, common, t, dr, {"genre": by_genre, "djay BPM": by_tempo, "tempo moves": by_drift,
                                                                  "decade": by_decade, "playlist": rock})


def export_to(d, page, methods, scores, common, t, dr, groupings):
    """The page, its charts, and the numbers behind them, for people and for machines."""
    os.makedirs(os.path.join(d, "charts"), exist_ok=True)
    os.makedirs(os.path.join(d, "data"), exist_ok=True)
    shutil.copy2(page, os.path.join(d, "report.html"))
    for f in glob.glob(os.path.join(OUT, "*.png")):
        shutil.copy2(f, os.path.join(d, "charts", os.path.basename(f)))
    keys = {"beatF": "beat_f70", "beat30": "beats_30ms_pct", "beat15": "beats_15ms_pct", "tempoSame": "same_tempo_pct", "phaseOK": "downbeats_right_pct"}

    def summary(us, m):
        xs = [scores[m][u] for u in us]
        out = {"songs": len(xs), **{v: round(stat(xs, k), 4) for k, v in keys.items() if k != "phaseOK" or METHODS[m][2]}}
        out["no_grid_pct"] = round(100 * float(np.mean([bool(x.get("fail")) for x in xs])), 2)
        return out
    js = {"songs": len(common), "metrics": {
        "beat_f70": "median F-measure of the method's beats against djay's, within 70 ms",
        "beats_30ms_pct": "median share of djay's beats with one of the method's within 30 ms",
        "beats_15ms_pct": "median share of djay's beats with one of the method's within 15 ms",
        "same_tempo_pct": "songs whose median beat gap is within 3% of djay's",
        "downbeats_right_pct": "songs with the same tempo as djay and at least 80% of bars starting on djay's downbeats (methods with no downbeat detector: left out)",
        "no_grid_pct": "songs where the method made fewer than 8 beats or failed"},
        "methods": {m: {"label": METHODS[m][0], "how": METHODS[m][1], "all": summary(common, m),
                        "groups": {kind: {g: summary(us, m) for g, us in gs} for kind, gs in groupings.items()}} for m in methods}}
    with open(os.path.join(d, "data", "summary.json"), "w") as f:
        json.dump(js, f, indent=1)
    with open(os.path.join(d, "data", "songs.csv"), "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["djay_id", "song", "genre", "year", "djay_bpm", "djay_tempo_moves_pct", "rock_playlist", "method", "beat_f70",
                    "beats_30ms", "beats_15ms", "tempo_vs_djay", "downbeats_right", "no_grid", "seconds"])
        for u in sorted(common, key=lambda u: t[u]["name"].lower()):
            meta = [u, t[u]["name"], genre_of(t[u]), year(t[u]) or "", round(djay_bpm(t[u]), 2), round(100 * (dr[u] - 1), 2),
                    int("Rock" in (t[u].get("playlists") or []))]
            for m in methods:
                x = scores[m][u]
                r = ["", "", "", "", ""] if x.get("fail") else [round(x["beatF"], 4), round(x["beat30"], 4), round(x["beat15"], 4), x["tempo"],
                                                                  int(bool(x["phaseOK"])) if METHODS[m][2] else ""]
                w.writerow(meta + [m] + r + [int(bool(x.get("fail"))), x.get("secs") or ""])
    print("exported to", d)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip", default="")
    ap.add_argument("--export")
    a = ap.parse_args()
    build([m for m in a.skip.split(",") if m], a.export)
