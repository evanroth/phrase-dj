#!/usr/bin/env python3
"""The stems benchmark (stembench/run_bench.py, in work/stem-bench/) as one web page: stembench/report.html.
Run with the stems venv: stems/.venv/bin/python stembench/stem_report.py
Each chart is also saved as work/stem-bench/<name>.png, for sharing.
"""
import base64
import glob
import html
import io
import json
import os
import sys

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path[:0] = [HERE, os.path.join(ROOT, "tools")]
import run_bench as rb  # noqa: E402

OUT = rb.OUT
SR = 44100
ORDER = ("vocals", "drums", "bass", "other")
ENGINES = {"best": "Best (saved)", "htdemucs_ft": "Demucs ft", "htdemucs_6s": "Demucs 6s (Cipher)",
           "roformer": "BS-RoFormer (live)", "stemgen": "StemgenRT (live)"}
SHORT = {"best": "Best", "htdemucs_ft": "Demucs ft", "htdemucs_6s": "Demucs 6s", "roformer": "BS-RoFormer", "stemgen": "StemgenRT"}
ALL = tuple(ENGINES)                       # (best first: the reference on our music)
OTHERS = ALL[1:]                           # every engine that isn't the reference
LIVE = ("roformer", "stemgen")
COLORS = {"best": "#2ca02c", "htdemucs_ft": "#8c564b", "htdemucs_6s": "#9467bd", "roformer": "#1f77b4", "stemgen": "#ff7f0e"}
STEM_COLORS = {"vocals": "#d62728", "drums": "#1f77b4", "bass": "#9467bd", "other": "#7f7f7f"}
KINDS = ["Rock", "Pop", "Hip hop", "Dance", "Drum & bass", "Soul, funk & older", "Instrumental"]
# PR #7's live measurements (stems/LIVE.md, 2026-11-26: before → after its fixes; renders over budget: of how many runs,
# the longest ms), for a run with no live timings of its own (they need a quiet Mac)
PR7_WAIT_BEFORE = {"load": 3.8, "jump to 60": 2.7}
PR7_WAIT = {"roformer": {"load": 0.7, "jump to 60": 1.9}, "stemgen": {"load": 0.7, "jump to 60": 1.1}}
PR7_OVERS_BEFORE = (2, 15, 18.0)
PR7_OVERS = {"roformer": (0, 11, 4.1), "stemgen": (0, 10, 3.7)}
plt.rcParams.update({"font.size": 10, "axes.spines.top": False, "axes.spines.right": False})


def png(fig, name=None):
    """The figure as an inline <img>; with a name, also saved as work/stem-bench/<name>.png."""
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=110, facecolor="white", bbox_inches="tight")
    plt.close(fig)
    if name:
        with open(os.path.join(OUT, f"{name}.png"), "wb") as f:
            f.write(buf.getvalue())
    return f'<img src="data:image/png;base64,{base64.b64encode(buf.getvalue()).decode()}">'


def table(headers, rows):
    th = "".join(f"<th>{html.escape(h)}</th>" for h in headers)
    trs = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table class="sortable"><thead><tr>{th}</tr></thead><tbody>{trs}</tbody></table>'


def load_json(pattern):
    out = {}
    for p in sorted(glob.glob(os.path.join(OUT, pattern))):
        try:
            out[os.path.basename(p)[:-5]] = json.load(open(p))
        except ValueError:
            pass
    return out


def med(xs):
    xs = [x for x in xs if x is not None and not np.isnan(x)]
    return float(np.median(xs)) if xs else float("nan")


def legend(ax, engines, **kw):
    ax.legend(handles=[plt.Rectangle((0, 0), 1, 1, color=COLORS[e]) for e in engines], labels=[ENGINES[e] for e in engines],
              frameon=False, **kw)


# --- the data -------------------------------------------------------------------------------------------------------

def load_quality():
    """Each clip: the live engines' and Demucs's stems against Best's, and each stem's level. Kind from CLIPS."""
    q = {k: v for k, v in load_json("quality/*.json").items() if k in rb.KIND and "stemgen" in v and "roformer" in v}
    for k, v in load_json("offline/*.json").items():
        if k in q:
            q[k].update({m: v[m] for m in rb.DEMUCS if m in v})
    for k, v in q.items():
        v["kind"] = rb.KIND[k]
        if v["kind"] == "Instrumental":   # (no voice: Best's vocal stem is near silence, so an SDR against it means nothing)
            for e in OTHERS:
                if e in v:
                    v[e]["sdr_vs_offline"]["vocals"] = None
    return q


def live_runs(sub=""):
    """Every livecheck run, flattened: (scenario, file, run dict). `sub`: a later set of runs (after: the fixes)."""
    rows = []
    for d, scen in (("live", "one deck"), ("repeat", "repeat"), ("two", "two decks")):
        for name, j in load_json(os.path.join(sub, d, "*.json")).items():
            for r in j.get("runs", []):
                rows.append((scen, name, r))
    return rows


def seg(r, what):
    return next((s for s in r["segments"] if s["what"].startswith(what)), None)


def kinds_in(quality):
    return [k for k in KINDS if any(q["kind"] == k for q in quality.values())]


def musdb_groups(m):
    """MUSDB's genres, merged where there are only a few: rock (Pop/Rock, Rock), metal, electronic, rap, reggae."""
    g = {}
    for n, gen in m["genre"].items():
        g.setdefault({"Rock": "Pop/Rock"}.get(gen, gen), []).append(n)
    return sorted(g.items(), key=lambda kv: -len(kv[1]))


def musdb_med(m, e, stem, names=None):
    s = m["scores"].get(e, {})
    return med([v[stem] for n, v in s.items() if stem in v and (names is None or n in names)])


def musdb_avg(m, e, names=None):
    """Per excerpt, the mean of its stems' SDRs; then the median over excerpts."""
    s = m["scores"].get(e, {})
    return med([np.mean(list(v.values())) for n, v in s.items() if v and (names is None or n in names)])


# --- the charts -----------------------------------------------------------------------------------------------------

def scorecard(rows, cols):
    """What matters, engine by engine: each cell's value, coloured good / so-so / poor."""
    tone = {"good": "#b7e1a1", "ok": "#fde59a", "poor": "#f4a6a0", "na": "#eeeeee"}
    w = .78
    fig, ax = plt.subplots(figsize=(14, .5 * len(rows) + 1.3))
    ax.set_xlim(0, 1.1 + w * len(cols)); ax.set_ylim(len(rows), -1); ax.axis("off")
    for j, c in enumerate(cols):
        ax.text(1.1 + j * w + w / 2, -.5, ENGINES[c].replace(" (", "\n("), ha="center", va="center", fontsize=10.5, fontweight="bold", color=COLORS[c])
    for i, (label, cells) in enumerate(rows):
        ax.text(0, i + .5, label, va="center", fontsize=10)
        for j, c in enumerate(cols):
            text, t = cells.get(c, ("", "na"))
            ax.add_patch(plt.Rectangle((1.1 + j * w + .02, i + .06), w - .04, .88, color=tone[t], lw=0))
            ax.text(1.1 + j * w + w / 2, i + .5, text, ha="center", va="center", fontsize=9.5)
    ax.set_title("The scorecard: green good, yellow so-so, red a problem", loc="left", fontsize=13)
    return png(fig, "scorecard")


def musdb_bars(m):
    """Real stems: each engine's median SDR per stem over MUSDB18's test excerpts, with the middle half as a bar."""
    engines = [e for e in ALL if e in m["scores"]]
    fig, ax = plt.subplots(figsize=(13, 4.4))
    w = .8 / len(engines)
    for i, e in enumerate(engines):
        xs, lo, hi = [], [], []
        for stem in ORDER + ("all",):
            v = [np.mean(list(s.values())) if stem == "all" else s[stem] for s in m["scores"][e].values() if (s if stem == "all" else stem in s)]
            xs.append(np.median(v)); lo.append(np.median(v) - np.percentile(v, 25)); hi.append(np.percentile(v, 75) - np.median(v))
        pos = np.arange(5) + (i - (len(engines) - 1) / 2) * w
        b = ax.bar(pos, xs, w * .92, color=COLORS[e], label=ENGINES[e], yerr=[lo, hi], error_kw=dict(ecolor="#555", lw=.8, capsize=2))
        ax.bar_label(b, fmt="%.1f", fontsize=7.5, padding=2, label_type="edge")
    ax.set_xticks(range(5), ["Vocals", "Drums", "Bass", "Other", "All four\n(per excerpt, averaged)"])
    ax.set_ylabel("SDR against the real stems, dB")
    ax.set_title(f"Against the real stems: MUSDB18's {len(m['genre'])} test songs (7 s each). Higher is cleaner", loc="left", fontsize=12)
    ax.grid(axis="y", alpha=.3)
    ax.legend(frameon=False, ncol=5, loc="upper center", bbox_to_anchor=(.5, -.12))
    return png(fig, "musdb")


def quality_vs_speed(m):
    """The trade-off in one picture: clean (MUSDB SDR) against fast (× real time)."""
    fig, ax = plt.subplots(figsize=(10, 4.6))
    ax.axvspan(1, 100, color="#2ca02c", alpha=.06)
    ax.text(1.08, .03, "fast enough to run while it plays →", transform=ax.get_xaxis_transform(), fontsize=9, color="#2ca02c", va="bottom")
    for e in ALL:
        if e in m["scores"] and e in m["speed"]:
            x, y = m["speed"][e], musdb_avg(m, e)
            ax.scatter([x], [y], s=180, color=COLORS[e], zorder=3)
            ax.annotate(f"{ENGINES[e]}\n{y:.1f} dB, {x:.1f}× real time", (x, y), xytext=(10, -4), textcoords="offset points", fontsize=9)
    ax.set_xscale("log"); ax.set_xlim(.2, 40)
    ax.axvline(1, color="#2ca02c", lw=1)
    ax.set_xlabel("speed, × real time (log scale; right is faster)")
    ax.set_ylabel("SDR against the real stems, dB\n(all four stems, median excerpt)")
    ax.set_title("Clean vs fast (M3 Max): up and right is better", loc="left", fontsize=12)
    ax.grid(alpha=.3)
    return png(fig, "clean-vs-fast")


def heat(ax, data, rows, cols, vmin, vmax, fmt="{:.0f}", col_colors=None):
    ax.imshow(data, cmap="RdYlGn", vmin=vmin, vmax=vmax, aspect="auto")
    ax.set_xticks(range(len(cols)), cols, fontsize=9); ax.xaxis.tick_top()
    ax.set_yticks(range(len(rows)), rows, fontsize=9.5)
    if col_colors:
        for t, c in zip(ax.get_xticklabels(), col_colors):
            t.set_color(c); t.set_fontweight("bold")
    for i in range(len(rows)):
        for j in range(len(cols)):
            if not np.isnan(data[i, j]):
                ax.text(j, i, fmt.format(data[i, j]), ha="center", va="center", fontsize=9.5)
    ax.spines[:].set_visible(False)


def musdb_by_genre(m):
    engines = [e for e in ALL if e in m["scores"]]
    groups = musdb_groups(m)
    fig, axes = plt.subplots(1, 4, figsize=(15, .45 * len(groups) + 1.8), sharey=True)
    for ax, stem in zip(axes, ORDER):
        data = np.array([[musdb_med(m, e, stem, set(ns)) for e in engines] for _, ns in groups])
        heat(ax, data, [f"{g} ({len(ns)})" for g, ns in groups], [SHORT[e] for e in engines], 0, 14, "{:.1f}", [COLORS[e] for e in engines])
        ax.set_title(stem.capitalize(), loc="left", fontsize=11, pad=28)
        ax.tick_params(axis="x", rotation=40)
    fig.suptitle("Against the real stems, by MUSDB's genre (median SDR, dB; few songs outside rock, so read those as hints)", x=.02, ha="left", fontsize=12)
    fig.tight_layout()
    return png(fig, "musdb-genre")


def library_by_kind(quality):
    """On our music: how close each engine gets to Best, per stem, per kind of music."""
    kinds = kinds_in(quality)
    engines = [e for e in OTHERS if any(e in q for q in quality.values())]
    fig, axes = plt.subplots(1, 4, figsize=(15, .45 * len(kinds) + 1.8), sharey=True)
    for ax, stem in zip(axes, ORDER):
        data = np.array([[med([q[e]["sdr_vs_offline"][stem] for q in quality.values() if q["kind"] == k and e in q]) for e in engines] for k in kinds])
        n = {k: sum(q["kind"] == k for q in quality.values()) for k in kinds}
        heat(ax, data, [f"{k} ({n[k]})" for k in kinds], [SHORT[e] for e in engines], -2, 20, col_colors=[COLORS[e] for e in engines])
        ax.set_title(stem.capitalize() + {"vocals": " (fair)", "drums": " (favours BS-RoFormer)", "bass": " (half BS-RoFormer's)"}.get(stem, ""),
                     loc="left", fontsize=11, pad=28)
        ax.tick_params(axis="x", rotation=40)
    fig.suptitle("Our music: how close each engine gets to Best, by kind of music (median SDR, dB)", x=.02, ha="left", fontsize=12)
    fig.tight_layout()
    return png(fig, "library-by-kind")


def kind_lines(quality, stem="vocals"):
    """One stem's closeness to Best, kind by kind: the engines as lines across the kinds of music."""
    kinds = [k for k in kinds_in(quality) if any(q["kind"] == k and q[e]["sdr_vs_offline"][stem] is not None for q in quality.values() for e in LIVE)]
    engines = [e for e in OTHERS if any(e in q for q in quality.values())]
    fig, ax = plt.subplots(figsize=(12, 3.8))
    for e in engines:
        ys = [med([q[e]["sdr_vs_offline"][stem] for q in quality.values() if q["kind"] == k and e in q]) for k in kinds]
        ax.plot(range(len(kinds)), ys, "-o", color=COLORS[e], lw=2.2, ms=7, label=ENGINES[e])
    ax.set_xticks(range(len(kinds)), kinds)
    ax.set_ylabel(f"{stem} SDR against Best, dB")
    ax.grid(axis="y", alpha=.3)
    ax.legend(frameon=False, ncol=4, loc="upper center", bbox_to_anchor=(.5, -.12))
    ax.set_title(f"{stem.capitalize()} by kind of music (median song): which music is hard for which engine", loc="left", fontsize=12)
    return png(fig, f"by-kind-{stem}")


def quality_boxes(quality):
    """SDR against Best, per stem: one dot per song (its median second), boxes over the songs."""
    engines = [e for e in OTHERS if any(e in q for q in quality.values())]
    fig, ax = plt.subplots(figsize=(13, 4.4))
    w = .8 / len(engines)
    for k, stem in enumerate(ORDER):
        for i, e in enumerate(engines):
            xs = [q[e]["sdr_vs_offline"][stem] for q in quality.values() if e in q and q[e]["sdr_vs_offline"].get(stem) is not None]
            x = k + (i - (len(engines) - 1) / 2) * w
            if xs:
                ax.boxplot([xs], positions=[x], widths=w * .8, patch_artist=True, showfliers=False,
                           boxprops=dict(facecolor=COLORS[e], alpha=.3, lw=0), medianprops=dict(color=COLORS[e], lw=2.5),
                           whiskerprops=dict(color="#999"), capprops=dict(color="#999"))
                ax.scatter(x + np.random.default_rng(k * 7 + i).uniform(-w / 5, w / 5, len(xs)), xs, color=COLORS[e], s=10, zorder=3)
    for y, t in ((20, "near identical"), (10, "clearly close"), (0, "as much difference as music")):
        ax.axhline(y, color="#ccc", lw=.8, zorder=0); ax.text(3.6, y + .4, t, fontsize=8, color="#888", ha="right")
    ax.set_xticks(range(4), ["Vocals\n(fair)", "Drums\n(favours BS-RoFormer)", "Bass\n(half BS-RoFormer's)", "Other\n(the rest)"])
    ax.set_ylabel("SDR against Best, dB (higher = closer)")
    legend(ax, engines, loc="lower left", ncol=4)
    ax.set_title(f"Our music: how close each stem gets to Best ({len(quality)} songs, 60 s each; dots: songs)", loc="left", fontsize=12)
    return png(fig, "quality")


def per_song_vocals(quality):
    """Per song: each engine's vocals against Best's, one row per song, grouped by kind."""
    engines = [e for e in OTHERS if any(e in q for q in quality.values())]
    songs = sorted(quality, key=lambda s: (KINDS.index(quality[s]["kind"]) if quality[s]["kind"] in KINDS else 99, s))
    songs = [s for s in songs if quality[s]["kind"] != "Instrumental"]   # (no vocals to compare)
    fig, ax = plt.subplots(figsize=(12, .3 * len(songs) + 1.4))
    for i, s in enumerate(songs):
        vals = [quality[s][e]["sdr_vs_offline"]["vocals"] for e in engines if e in quality[s]]
        ax.plot([min(vals), max(vals)], [i, i], color="#ddd", lw=2, zorder=1)
        for e in engines:
            if e in quality[s]:
                ax.scatter([quality[s][e]["sdr_vs_offline"]["vocals"]], [i], color=COLORS[e], s=28, zorder=2)
        if i and quality[songs[i - 1]]["kind"] != quality[s]["kind"]:
            ax.axhline(i - .5, color="#bbb", lw=.8)
    ax.set_yticks(range(len(songs)), [f"{s[:44]}  · {quality[s]['kind']}" for s in songs], fontsize=8.5)
    ax.invert_yaxis(); ax.grid(axis="x", alpha=.3); ax.axvline(0, color="#999", lw=.8)
    ax.set_xlabel("vocals SDR against Best, dB")
    legend(ax, engines, loc="upper center", bbox_to_anchor=(.5, -.06), ncol=4)
    ax.set_title("Vocals, song by song (the fair comparison on our music)", loc="left", fontsize=12)
    return png(fig, "per-song-vocals")


def shares(x_db):
    lin = {k: 10 ** (v / 10) for k, v in x_db.items()}
    t = sum(lin.values())
    return {k: 100 * v / t for k, v in lin.items()}


def where_sound_goes(quality):
    """Each stem's share of the energy, by kind of music: where each engine puts the sound."""
    kinds = kinds_in(quality)
    engines = [e for e in ALL if all(e in q for q in quality.values())]
    fig, axes = plt.subplots(1, len(kinds), figsize=(2.3 * len(kinds) + 1, 4.4), sharey=True)
    for ax, k in zip(np.atleast_1d(axes), kinds):
        qs = [q for q in quality.values() if q["kind"] == k]
        bottom = np.zeros(len(engines))
        for stem in ("drums", "bass", "other", "vocals"):
            vals = np.array([np.mean([shares(q[e]["level_db"])[stem] for q in qs]) for e in engines])
            ax.bar(range(len(engines)), vals, .75, bottom=bottom, color=STEM_COLORS[stem], label=stem)
            for j, v in enumerate(vals):
                if v > 8:
                    ax.text(j, bottom[j] + v / 2, f"{v:.0f}", ha="center", va="center", color="white", fontsize=7.5)
            bottom += vals
        ax.set_xticks(range(len(engines)), [SHORT[e] for e in engines], fontsize=8, rotation=60)
        for t, e in zip(ax.get_xticklabels(), engines):
            t.set_color(COLORS[e])
        ax.set_title(k, fontsize=10)
    np.atleast_1d(axes)[0].set_ylabel("% of the song's energy")
    np.atleast_1d(axes)[-1].legend(frameon=False, bbox_to_anchor=(1, 1), loc="upper left")
    fig.suptitle("Where the sound goes: each stem's share of the energy (bars that match Best's put sounds where Best does)", x=.02, ha="left", fontsize=12)
    fig.tight_layout()
    return png(fig, "where-sound-goes")


def leak_groups(quality, musdb):
    """Music with no voice at all: our instrumentals one by one, and MUSDB's excerpts with silent vocals (median).
    {group label: {engine: vocal stem level, dB under the song}}."""
    out = {s.replace(" - ", "\n", 1): {e: q[e]["level_db"]["vocals"] for e in ALL if e in q} for s, q in quality.items() if q["kind"] == "Instrumental"}
    vl = musdb.get("vocal_leak", {})
    n = len(next(iter(vl.values()), {}))
    if n:
        out[f"MUSDB excerpts with\nno singing ({n}, median)"] = {e: med(list(v.values())) for e, v in vl.items()}
    return out


def vocal_leak(groups):
    """With no voice in the music: how loud the vocal stem is anyway, against the song (lower is better)."""
    engines = [e for e in ALL if all(e in g for g in groups.values())]
    fig, ax = plt.subplots(figsize=(12, 3.6))
    w = .8 / len(engines)
    for i, e in enumerate(engines):
        b = ax.bar(np.arange(len(groups)) + (i - (len(engines) - 1) / 2) * w, [g[e] for g in groups.values()], w * .92, color=COLORS[e], label=ENGINES[e])
        ax.bar_label(b, fmt="%.0f", fontsize=8)
    ax.set_xticks(range(len(groups)), list(groups), fontsize=9)
    ax.set_ylabel("vocal stem level,\ndB under the song")
    ax.axhline(-20, color="#999", lw=.8, ls="--"); ax.text(len(groups) - .5, -19, "−20 dB: hard to hear in a mix", fontsize=8, color="#888", ha="right")
    ax.set_title("Vocals found where nobody sings (lower is better: a quieter leak)", loc="left", fontsize=12)
    ax.legend(frameon=False, ncol=5, loc="upper center", bbox_to_anchor=(.5, -.2))
    return png(fig, "vocal-leak")


def example_stems(label, start, dur):
    """One clip's stems from every engine that kept its WAVs: {engine: {stem: mono}}."""
    import soundfile as sf
    import check_live_stems as clc
    a, n = int(start * SR), int(dur * SR)
    out = {"best": {s: clc.decode(rb.best_path(label), t)[a:a + n].mean(1) for t, s in zip((1, 2, 3, 4), ("drums", "bass", "other", "vocals"))}}
    for m in rb.DEMUCS:
        if os.path.exists(os.path.join(OUT, "demucs", m, label, "vocals.wav")):
            out[m] = {s: x[a:a + n].mean(1) for s, x in rb.demucs_stems(m, os.path.join(OUT, "demucs"), label).items()}
    for e in LIVE:
        p = os.path.join(OUT, "wav", f"{label}.{e}.vocals.wav")
        if os.path.exists(p):
            out[e] = {s: sf.read(p.replace(".vocals.", f".{s}."), dtype="float32", start=a, frames=n)[0].mean(1) for s in ORDER}
    return {e: out[e] for e in ALL if e in out}


def spectrograms(label, start, dur, stems, name, title):
    """Spectrograms of the stems, every engine side by side."""
    from scipy.signal import spectrogram
    src = example_stems(label, start, dur)
    fig, axes = plt.subplots(len(stems), len(src), figsize=(15, 1.8 * len(stems) + .7), sharex=True, sharey=True, squeeze=False)
    for i, s in enumerate(stems):
        for j, e in enumerate(src):
            f, t, S = spectrogram(src[e][s], SR, nperseg=2048, noverlap=1536)
            keep = f <= 8000
            axes[i, j].pcolormesh(t, f[keep] / 1000, 10 * np.log10(S[keep] + 1e-12), vmin=-110, vmax=-40, cmap="magma", shading="auto")
            if i == 0:
                axes[i, j].set_title(ENGINES[e], color=COLORS[e], fontweight="bold", fontsize=10)
            if j == 0:
                axes[i, j].set_ylabel(f"{s}\nkHz")
    for ax in axes[-1]:
        ax.set_xlabel("seconds")
    fig.suptitle(title, x=.02, ha="left", fontsize=12)
    fig.tight_layout()
    return png(fig, name)


def speed_bars(m, quality):
    """How fast each one separates, on the same 6 minutes of audio (MUSDB, one file); the live engines' clips as dots."""
    fig, ax = plt.subplots(figsize=(11, 3.4))
    engines = [e for e in ALL if e in m.get("speed", {})]
    for i, e in enumerate(engines):
        x = m["speed"][e]
        ax.barh(i, x, color=COLORS[e], height=.6)
        ax.text(x * 1.05, i, f"{x:.1f}×", va="center", fontsize=9.5)
        if e in LIVE:
            xs = [q[e]["x_realtime"] for q in quality.values()]
            ax.scatter(xs, i + np.random.default_rng(i).uniform(-.18, .18, len(xs)), color="black", s=6, alpha=.4, zorder=3)
    ax.axvline(1, color="#d62728", ls="--", lw=1)
    ax.text(1.04, -.55, "real time: as fast as it plays", color="#d62728", fontsize=8)
    ax.set_xscale("log")
    ax.set_yticks(range(len(engines)), [ENGINES[e] for e in engines]); ax.invert_yaxis()
    ax.set_xlabel("seconds of music separated per second of work (log scale; higher is faster)")
    ax.set_title("Speed on an M3 Max (bars: the same 6 min of audio; dots: the live engines' 60 s clips)", loc="left", fontsize=12)
    return png(fig, "speed")


def wait_strips(runs):
    """Seconds until stems play: after loading a song (the first of a session: the model loads too), after a jump into
    music not separated yet, and after a jump back (often already filled in). One dot per run."""
    fig, axes = plt.subplots(1, 3, figsize=(13, 3.4), sharex=True, sharey=True)
    panels = (("load", "After loading a song\n(the first one: the model loads too)"), ("jump to 60", "After a jump ahead\n(music not separated yet)"),
              ("jump to 25", "After a jump back\n(0 s when it's already filled in)"))
    for ax, (what, title) in zip(axes, panels):
        for i, e in enumerate(("stemgen", "roformer")):
            xs = [s["stemsAfter"] for scen, _, r in runs if r["engine"] == e and r["deck"] == 1 and scen != "two decks"
                  for s in r["segments"] if s["what"].startswith(what) and s["stemsAfter"] is not None]
            y = i + np.random.default_rng(i).uniform(-.18, .18, len(xs))
            ax.scatter(xs, y, s=22, color=COLORS[e], alpha=.7)
            if xs:
                m = np.median(xs)
                ax.plot([m, m], [i - .32, i + .32], color="black", lw=2)
                ax.text(m, i + .38, f"{m:.1f} s", ha="center", fontsize=9)
        ax.set_yticks([0, 1], ["StemgenRT", "BS-RoFormer"]); ax.set_ylim(-.6, 1.7)
        ax.set_xlabel("seconds of the mix playing before stems take over")
        ax.set_title(title, loc="left")
        ax.grid(axis="x", alpha=.3)
    fig.suptitle("How long you wait for stems (dots: runs; black line: median)", x=.06, ha="left", fontsize=13)
    fig.tight_layout()
    return png(fig, "wait")


def coverage_bars(runs):
    """The share of play time that had stems, in the 12 s after a load, and in the 8 s / 6 s after each jump."""
    groups = [("load", "first 12 s\nafter a load"), ("jump to 60", "8 s after a jump\n(to 60 %)"), ("jump to 25", "6 s after a jump\n(back to 25 %)")]
    fig, ax = plt.subplots(figsize=(9, 3.6))
    for i, e in enumerate(LIVE):
        vals = [100 * med([seg(r, g)["withStems"] for scen, _, r in runs if r["engine"] == e and r["deck"] == 1 and scen != "two decks" and seg(r, g)])
                for g, _ in groups]
        b = ax.bar(np.arange(3) + (i - .5) * .36, vals, .34, color=COLORS[e], label=ENGINES[e])
        ax.bar_label(b, fmt="%.0f%%", fontsize=9)
    ax.set_xticks(range(3), [l for _, l in groups]); ax.set_ylim(0, 110); ax.set_ylabel("% of play time with stems")
    ax.set_title("Share of play time with stems (median run)", loc="left", fontsize=12)
    ax.legend(frameon=False, loc="lower right")
    return png(fig, "coverage")


def two_decks(runs):
    rs = [(name, r) for scen, name, r in runs if scen == "two decks"]
    if not rs:
        return ""
    fig, ax = plt.subplots(figsize=(9, 3.2))
    for i, e in enumerate(LIVE):
        for d in (1, 2):
            xs = [seg(r, "load")["stemsAfter"] for _, r in rs if r["engine"] == e and r["deck"] == d and seg(r, "load")["stemsAfter"] is not None]
            y = i * 2.6 + d - 1
            if xs:
                ax.barh(y, np.median(xs), color=COLORS[e], alpha=1 if d == 1 else .55, height=.8)
                ax.text(np.median(xs) + .1, y, f"{np.median(xs):.1f} s", va="center", fontsize=9)
    ax.set_yticks([0, 1, 2.6, 3.6], ["BS-RoFormer deck 1", "BS-RoFormer deck 2", "StemgenRT deck 1", "StemgenRT deck 2"])
    ax.invert_yaxis(); ax.set_xlabel("seconds after both songs load until each deck has stems")
    ax.set_title("Two decks loaded at once", loc="left", fontsize=12)
    return png(fig, "two-decks")


def render_safety(runs):
    """The audio thread: each run's longest render and its 99th percentile, against the 5.8 ms it has."""
    pts = [(scen, r) for scen, _, r in runs if r["deck"] == 1 and "renderMaxMs" in r]
    groups = [(e, scen) for e in ("stemgen", "roformer") for scen in ("one deck", "repeat", "two decks")]
    groups = [g for g in groups if any(r["engine"] == g[0] and s == g[1] for s, r in pts)]
    fig, ax = plt.subplots(figsize=(12, 4))
    budget = next((r["budgetMs"] for _, r in pts), 5.8)
    for i, (e, scen) in enumerate(groups):
        rs = [r for s, r in pts if r["engine"] == e and s == scen]
        jit = np.random.default_rng(i).uniform(-.15, .15, len(rs))
        ax.scatter(i + jit, [r["renderMaxMs"] for r in rs], color=COLORS[e], s=34, label="longest render" if i == 0 else None, zorder=3)
        ax.scatter(i + jit, [r["renderP99Ms"] for r in rs], color=COLORS[e], marker="_", s=120, label="99th percentile" if i == 0 else None, zorder=3)
        over = sum(r["renderMaxMs"] > budget for r in rs)
        ax.text(i, -0.9, f"{over} of {len(rs)} over", ha="center", fontsize=9, color="#d62728" if over else "#2ca02c", fontweight="bold")
    ax.axhline(budget, color="#d62728", lw=1.5); ax.text(len(groups) - .5, budget + .2, f"{budget:.1f} ms: over this is a dropout (a click)", color="#d62728", ha="right", fontsize=9)
    ax.axhline(budget / 2, color="#999", lw=.8, ls="--"); ax.text(len(groups) - .5, budget / 2 + .2, "half of it: comfortable", color="#888", ha="right", fontsize=8)
    ax.set_xticks(range(len(groups)), [f"{SHORT[e]}\n{scen}" for e, scen in groups])
    ax.set_ylim(-1.4, max(budget * 1.6, max([r["renderMaxMs"] for _, r in pts] + [0]) * 1.1))
    ax.set_ylabel("ms to render 256 frames")
    ax.legend(frameon=False, loc="upper left")
    ax.set_title("Does the music keep playing smoothly? The audio thread's time per render (dots: runs)", loc="left", fontsize=12)
    return png(fig, "render")


def before_after(before, fixed):
    """BS-RoFormer live before and after this PR's fixes: the waits, and each run's longest render."""
    b = [(s, r) for s, _, r in before if r["engine"] == "roformer" and r["deck"] == 1]
    a = [(s, r) for s, _, r in fixed if r["deck"] == 1]
    if not (a and b):
        return ""
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(14, 4.2), gridspec_kw=dict(width_ratios=[1.1, 1]))
    groups = [("load", "after a load"), ("jump to 60", "after a jump ahead"), ("jump to 25", "after a jump back")]
    for i, (runs, label, c) in enumerate(((b, "before", "#9ecae1"), (a, "after", COLORS["roformer"]))):
        vals = [med([seg(r, g)["stemsAfter"] for s, r in runs if s != "two decks" and seg(r, g)]) for g, _ in groups]
        vals.append(med([seg(r, "load")["stemsAfter"] for s, _, r in (before if i == 0 else fixed)
                         if s == "two decks" and r["engine"] == "roformer" and r["deck"] == 2]))
        bars = ax1.bar(np.arange(4) + (i - .5) * .38, vals, .36, color=c, label=label)
        ax1.bar_label(bars, fmt="%.1f s", fontsize=9)
    ax1.set_xticks(range(4), [l for _, l in groups] + ["second deck,\ntwo loaded at once"])
    ax1.set_ylabel("seconds until stems play (median run)")
    ax1.set_title("Waiting for stems", loc="left", fontsize=12)
    ax1.legend(frameon=False)
    for i, (runs, label, c) in enumerate(((b, "before", "#9ecae1"), (a, "after", COLORS["roformer"]))):
        xs = [r["renderMaxMs"] for _, r in runs]
        ax2.scatter(i + np.random.default_rng(i).uniform(-.2, .2, len(xs)), xs, color=c, s=30, zorder=3)
        over = sum(x > r["budgetMs"] for x, (_, r) in zip(xs, runs))
        ax2.text(i, -1.6, f"{over} of {len(xs)} runs over", ha="center", fontsize=10, fontweight="bold", color="#d62728" if over else "#2ca02c")
    budget = a[0][1]["budgetMs"]
    ax2.axhline(budget, color="#d62728", lw=1.5)
    ax2.text(1.45, budget + .3, f"{budget:.1f} ms: over it, a click", color="#d62728", ha="right", fontsize=9)
    ax2.set_xticks([0, 1], ["before", "after"]); ax2.set_xlim(-.6, 1.6)
    ax2.set_ylim(-2.4, max(budget * 1.5, max(r["renderMaxMs"] for _, r in b + a) * 1.1))
    ax2.set_ylabel("each run's slowest render, ms")
    ax2.set_title("The audio thread (dots: runs)", loc="left", fontsize=12)
    fig.suptitle("BS-RoFormer live, before and after this PR", x=.02, ha="left", fontsize=13)
    fig.tight_layout()
    return png(fig, "before-after")


VARIANT_NAMES = {"best_old": "Best before\n(3 passes, BS-Ro bass)", "best": "Best now\n(2 passes)",
                 "best_one": "1 pass", "scnet_small": "SCNet small\nbass", "scnet_small_avg": "SCNet small\n+ BS-Ro, averaged",
                 "scnet_large": "SCNet large\nbass", "scnet_large_avg": "SCNet large\n+ BS-Ro, averaged"}
VARIANT_COLORS = {"best_old": "#bbbbbb", "best": "#2ca02c"}


def best_times():
    """Best's time for each variant, × the song's length, from the steps of one run on the 6 min of MUSDB songs (the
    variants' own runs overlapped other work on the Mac): a vocal pass, drums + bass, SCNet's bass."""
    m = json.load(open(os.path.join(OUT, "musdb", "best.json")))
    t, d = m["seconds"], m["duration"]
    vp, db, sc = t["vocals"] / 2, t["drums_bass"], t.get("bass", 0)
    return {"best_old": (3 * vp + db) / d, "best": (2 * vp + db + sc) / d, "best_one": (vp + db + sc) / d}


def best_variants(v):
    """Ways to improve Best, against MUSDB's real stems: vocal passes (vocals, time), and other models' bass."""
    s, tm = v["scores"], best_times()
    fig, (ax1, ax2) = plt.subplots(1, 2, figsize=(15, 4.6))
    vp = [k for k in ("best_old", "best", "best_one") if k in s]
    vals = [med([x["vocals"] for x in s[k].values() if "vocals" in x]) for k in vp]
    bars = ax1.bar(range(len(vp)), vals, .6, color=[VARIANT_COLORS.get(k, "#a1d99b") for k in vp])
    ax1.bar_label(bars, labels=[f"{x:.2f} dB\n{tm[k]:.2f}× song length" for x, k in zip(vals, vp)], fontsize=9)
    ax1.set_xticks(range(len(vp)), [VARIANT_NAMES[k] for k in vp])
    ax1.set_ylim(min(vals) - 1.5, max(vals) + 1.2)
    ax1.set_ylabel("vocals SDR against the real stems, dB")
    ax1.set_title("Vocal passes: how clean, and how long Best takes", loc="left", fontsize=12)
    bp = [k for k in ("best_old", "scnet_small", "scnet_small_avg", "scnet_large", "scnet_large_avg", "best") if k in s]
    vals = [med([x["bass"] for x in s[k].values() if "bass" in x]) for k in bp]
    bars = ax2.bar(range(len(bp)), vals, .6, color=[VARIANT_COLORS.get(k, "#ff9896" if "avg" in k else "#d62728") for k in bp])
    ax2.bar_label(bars, fmt="%.2f dB", fontsize=9)
    ax2.set_xticks(range(len(bp)), [VARIANT_NAMES[k] for k in bp], fontsize=8.5)
    ax2.set_ylim(min(vals) - 1.5, max(vals) + 1)
    ax2.set_ylabel("bass SDR against the real stems, dB")
    ax2.set_title("Bass: BS-RoFormer's alone (before) or with another model's", loc="left", fontsize=12)
    fig.suptitle(f"Improving Best, on MUSDB18's {len(next(iter(s.values())))} test songs (median; higher is cleaner)", x=.02, ha="left", fontsize=13)
    fig.tight_layout()
    return png(fig, "best-variants")


# --- the page -------------------------------------------------------------------------------------------------------

def after(s):
    return "never" if s["stemsAfter"] is None else f"{s['stemsAfter']:.2f} s"


def build():
    quality = load_quality()
    full = load_json("full/*.json")
    mpath = os.path.join(OUT, "musdb", "scores.json")
    musdb = json.load(open(mpath)) if os.path.exists(mpath) else {"scores": {}, "genre": {}, "speed": {}}
    before = live_runs()
    fixed = [x for x in live_runs("after") if x[2]["engine"] == "roformer"]
    runs = [x for x in before if not (fixed and x[2]["engine"] == "roformer")] + fixed   # (BS-RoFormer as it is now)
    one = [(s, n, r) for s, n, r in runs if r["deck"] == 1 and s != "two decks"]
    vpath = os.path.join(OUT, "musdb", "variants.json")
    variants = json.load(open(vpath)) if os.path.exists(vpath) else None
    fpath = os.path.join(OUT, "musdb", "fission.json")
    fission = json.load(open(fpath)) if os.path.exists(fpath) else None

    def sdr(e, stem):          # against Best, our music
        return med([q[e]["sdr_vs_offline"][stem] for q in quality.values() if e in q])

    def truth(e, stem=None):   # against the real stems, MUSDB
        return musdb_avg(musdb, e) if stem is None else musdb_med(musdb, e, stem)

    def wait(e, what):         # (what: "load", "jump to 60": the jump into music not separated yet)
        if not one:
            return PR7_WAIT[e][what]
        return med([s["stemsAfter"] for _, _, r in one if r["engine"] == e for s in r["segments"] if s["what"].startswith(what)])

    def cover(e):
        return 100 * med([seg(r, "load")["withStems"] for _, _, r in one if r["engine"] == e])

    def overs(e):
        if not runs:
            return PR7_OVERS[e][:2]
        rs = [r for s, _, r in runs if r["engine"] == e and r["deck"] == 1]
        return sum(r["renderMaxMs"] > r["budgetMs"] for r in rs), len(rs)

    def deck2(e):
        return med([seg(r, "load")["stemsAfter"] for s, _, r in runs if s == "two decks" and r["engine"] == e and r["deck"] == 2])

    speed = musdb.get("speed", {})
    lgroups = leak_groups(quality, musdb)
    leak = {e: med([g[e] for g in lgroups.values() if e in g]) for e in ALL}

    def g(v, good, ok, hi=True):   # a value's tone: good / ok / poor (hi: higher is better)
        if v is None or np.isnan(v):
            return "na"
        return ("good" if v >= good else "ok" if v >= ok else "poor") if hi else ("good" if v <= good else "ok" if v <= ok else "poor")

    def row(label, fn, fmt, good, ok, hi=True, engines=ALL, extra=None):
        cells = {e: (fmt.format(fn(e)), g(fn(e), good, ok, hi)) for e in engines if not np.isnan(fn(e))}
        cells.update(extra or {})
        return (label, cells)

    def click(e):
        o = overs(e)
        return (f"{o[0]} of {o[1]} runs", "good" if o[0] == 0 else "ok" if o[0] / max(1, o[1]) < .15 else "poor")

    offline_wait = {e: ("0 s, if saved first", "good") for e in ("best", "htdemucs_ft", "htdemucs_6s")}
    na = ("n/a", "na")
    card = [
        row("Vocals vs the real stems (MUSDB)", lambda e: truth(e, "vocals"), "{:.1f} dB", 9, 6),
        row("Drums vs the real stems", lambda e: truth(e, "drums"), "{:.1f} dB", 9, 6),
        row("Bass vs the real stems", lambda e: truth(e, "bass"), "{:.1f} dB", 9, 6),
        row("Other vs the real stems", lambda e: truth(e, "other"), "{:.1f} dB", 7, 4),
        row("Our music: vocals vs Best", lambda e: sdr(e, "vocals"), "{:.1f} dB", 12, 7, engines=OTHERS, extra={"best": ("the reference", "na")}),
        row("Vocals found where nobody sings", lambda e: leak[e], "{:.0f} dB", -25, -18, hi=False),
        row("Wait for stems after a load", lambda e: wait(e, "load"), "{:.1f} s", 1.5, 4, hi=False, engines=LIVE, extra=offline_wait),
        row("Wait after a jump ahead", lambda e: wait(e, "jump to 60"), "{:.1f} s", 1.5, 3, hi=False, engines=LIVE,
            extra={e: ("0 s", "good") for e in ("best", "htdemucs_ft", "htdemucs_6s")}),
        ("Renders over budget (a click)", {**{e: click(e) for e in LIVE}, **{e: na for e in ("best", "htdemucs_ft", "htdemucs_6s")}}),
        row("Speed", lambda e: speed.get(e, float("nan")), "{:.1f}× real time", 3, 1),
        ("Licence: can we ship it?", {"best": ("MIT: yes", "good"), "roformer": ("MIT: yes", "good"), "stemgen": ("CC BY-NC-SA: no", "poor"),
                                      "htdemucs_ft": ("weights not cleared", "poor"), "htdemucs_6s": ("weights not cleared", "poor")}),
    ]

    def waits(rs, what):
        return med([x["stemsAfter"] for s, _, r in rs if r["engine"] == "roformer" and r["deck"] == 1 and s != "two decks"
                    for x in r["segments"] if x["what"].startswith(what)])

    def overs_in(rs):
        d1 = [r for _, _, r in rs if r["engine"] == "roformer" and r["deck"] == 1]
        return sum(r["renderMaxMs"] > r["budgetMs"] for r in d1), len(d1), max([r["renderMaxMs"] for r in d1] + [0])

    busy = live_runs("after-busy")
    st = dict(sdr=sdr, truth=truth, wait=wait, cover=cover, overs=overs, deck2=deck2, speed=speed, leak=leak, variants=variants, fission=fission,
              before_wait=lambda w: waits(before, w) if before else PR7_WAIT_BEFORE[w],
              after_wait=lambda w: waits(fixed, w) if fixed else PR7_WAIT["roformer"][w],
              overs_before=overs_in(before) if before else PR7_OVERS_BEFORE,
              overs_after=overs_in(fixed) if fixed else PR7_OVERS["roformer"], overs_busy=overs_in(busy))

    # tables
    q_eng = [e for e in OTHERS if any(e in q for q in quality.values())]
    q_rows = [[html.escape(s), html.escape(q["kind"])] + [f"{q[e]['sdr_vs_offline'][stem]:.1f}" if e in q and q[e]["sdr_vs_offline"][stem] is not None else ""
                                                           for e in q_eng for stem in ("vocals", "drums")]
              for s, q in sorted(quality.items(), key=lambda kv: (KINDS.index(kv[1]["kind"]), kv[0]))]
    f_rows = [[html.escape(s)] + [f"{q[e]['sdr_vs_offline'][stem]:.1f}" for e in LIVE for stem in ORDER] for s, q in sorted(full.items())]
    m_eng = [e for e in ALL if e in musdb["scores"]]
    m_rows = [[html.escape(n), html.escape(musdb["genre"][n] or "")] + [f"{np.mean(list(musdb['scores'][e][n].values())):.1f}" for e in m_eng]
              for n in sorted(musdb["genre"])]
    l_rows = []
    for scen, name, r in sorted(runs, key=lambda x: (x[0], x[1], x[2]["engine"], x[2]["deck"])):
        segs = "; ".join(f"{s['what']}: {after(s)}, {100 * s['withStems']:.0f}%" for s in r["segments"])
        l_rows.append([scen, html.escape(r["song"].rsplit(".", 1)[0][:44]), SHORT[r["engine"]], str(r["deck"]), segs,
                       f"{r['renderMaxMs']:.2f}" if "renderMaxMs" in r else "", f"{r['renderP99Ms']:.2f}" if "renderP99Ms" in r else "",
                       f"{r['residualPeakDb']:.0f}" if "residualPeakDb" in r else ""])

    ex = rb.EXAMPLES
    have = lambda label: os.path.exists(os.path.join(OUT, "wav", f"{label}.roformer.vocals.wav"))
    charts = dict(
        scorecard=scorecard(card, ALL),
        musdb=musdb_bars(musdb) if musdb["scores"] else "", clean_fast=quality_vs_speed(musdb) if musdb["scores"] else "",
        musdb_genre=musdb_by_genre(musdb) if musdb["scores"] else "",
        quality=quality_boxes(quality), by_kind=library_by_kind(quality), vocals_line=kind_lines(quality, "vocals"),
        drums_line=kind_lines(quality, "drums"), per_song=per_song_vocals(quality), shares=where_sound_goes(quality),
        leak=vocal_leak(lgroups) if lgroups else "",
        spec1=spectrograms(ex[0], 20, 8, ORDER, "spectrogram-vocal", f"{ex[0]}: 8 s of each stem (brighter = louder; a clean stem has only its own sound)") if have(ex[0]) else "",
        spec2=spectrograms(ex[1], 20, 8, ("vocals", "other"), "spectrogram-instrumental", f"{ex[1]}: no singing, so the vocal row should be dark") if have(ex[1]) else "",
        speed=speed_bars(musdb, quality) if speed else "",
        wait=wait_strips(runs) if runs else "", coverage=coverage_bars(runs) if runs else "", two=two_decks(runs) if runs else "",
        render=render_safety(runs) if runs else "", before_after=before_after(before, fixed),
        variants=best_variants(variants) if variants else "",
        live_note="" if runs else ("<p class='box warn'>This run has no live timings of its own yet (they need a quiet Mac, and "
                                   "the one this ran on was busy): the waits and clicks here are PR #7's, from <code>stems/LIVE.md</code>. "
                                   "Charts of them come with the next run.</p>"))
    tables = dict(
        quality=table(["song", "kind"] + [f"{SHORT[e]} {stem}" for e in q_eng for stem in ("vocals", "drums")], q_rows),
        musdb=table(["MUSDB song", "genre"] + [SHORT[e] for e in m_eng], m_rows),
        full=table(["song"] + [f"{SHORT[e]} {stem}" for e in LIVE for stem in ORDER], f_rows),
        live=table(["scenario", "song", "engine", "deck", "stems after (load / jumps), % of play with stems", "longest render ms", "99th % ms", "swap residual dB"], l_rows))
    body = text(st, quality, full, musdb, runs, charts, tables)
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>Stem separation: live and saved, side by side</title><style>
body{{font:15px/1.55 -apple-system,system-ui,sans-serif;max-width:1200px;margin:2em auto;padding:0 1em;color:#222;background:#fff}}
h1{{font-size:28px;margin-bottom:.2em}} h2{{margin-top:2em;border-bottom:1px solid #ddd;padding-bottom:.2em}}
.lede{{font-size:17px}} img{{max-width:100%;display:block;margin:1em 0}}
table{{border-collapse:collapse;font-size:13px;margin:1em 0;width:100%}} th,td{{border-bottom:1px solid #eee;padding:4px 8px;text-align:right}}
th:first-child,td:first-child,td:nth-child(2){{text-align:left}} th{{cursor:pointer;background:#f6f6f6;position:sticky;top:0}}
.box{{background:#f6f8fa;border-left:4px solid #1f77b4;padding:.6em 1em;margin:1em 0}} .box.warn{{border-color:#d62728}}
ol.sugg li{{margin:.5em 0}} small{{color:#777}}
</style></head><body>{body}
<script>
document.querySelectorAll('table.sortable th').forEach((th,i)=>th.onclick=()=>{{
  const tb=th.closest('table').tBodies[0], rows=[...tb.rows], dir=th.dataset.dir=th.dataset.dir==='a'?'d':'a';
  const v=r=>{{const t=r.cells[i].innerText, n=parseFloat(t); return isNaN(n)?t:n}};
  rows.sort((a,b)=>(v(a)>v(b)?1:v(a)<v(b)?-1:0)*(dir==='a'?1:-1)).forEach(r=>tb.appendChild(r))}});
</script></body></html>"""
    path = os.path.join(HERE, "report.html")
    with open(path, "w") as f:
        f.write(page)
    print(path, f"{len(quality)} clips, {len(full)} whole songs, {len(musdb['genre'])} MUSDB excerpts, {len(runs)} livecheck decks")


def ba_text(st):
    b, a, busy = st["overs_before"], st["overs_after"], st["overs_busy"]
    out = (f"Before, {b[0]} of {b[1]} <code>livecheck</code> runs had a render over the 5.8 ms the audio thread has (up to "
           f"{b[2]:.0f} ms). After, {a[0]} of {a[1]} (the longest {a[2]:.1f} ms).")
    if busy[1]:
        out += (f" A further {busy[1]} runs, made while another app separated songs on the same GPU, are left out of the "
                f"chart: {busy[0]} of them went over once (up to {busy[2]:.0f} ms), never at a jump, but at play start or in "
                f"the first seconds after a load. That's still open.")
    return out


def variants_text(st):
    v = st["variants"]
    if not v:
        return ""
    s, lk = v["scores"], v.get("leak", {})
    m = lambda k, stem: med([x[stem] for x in s[k].values() if stem in x]) if k in s else float("nan")
    wins = lambda k, stem: sum(s[k][n][stem] > s["best_old"][n][stem] for n in s["best_old"] if stem in s["best_old"][n] and stem in s[k][n])
    n_bass = sum("bass" in x for x in s["best_old"].values())
    passes = " · ".join(f"{n}: {m(k, 'vocals'):.2f} dB" for k, n in (("best_old", "3 passes"), ("best", "2 (Best now)"), ("best_one", "1")) if k in s)
    horns = "; ".join(f"{k.split(' - ')[0]} " + " / ".join(f"{lk[q][k]:.0f}" for q in ("best_old", "best", "best_one") if k in lk.get(q, {}))
                      for k in lk.get("best", {}))
    bass = " · ".join(f"{VARIANT_NAMES[k].replace(chr(10), ' ')}: {m(k, 'bass'):.2f} dB" for k in
                      ("best_old", "scnet_small", "scnet_small_avg", "scnet_large", "scnet_large_avg") if k in s)
    gb = v.get("models", {})
    return f"""<p>Both tried on MUSDB18's real stems, so the answer isn't Best grading itself. <b>This PR changes Best to
two vocal passes, and averages its bass with SCNet small's.</b> Bass: {m('best_old', 'bass'):.2f} → {m('best', 'bass'):.2f} dB
(closer on {wins('best', 'bass')} of {n_bass} songs); vocals {m('best_old', 'vocals'):.2f} → {m('best', 'vocals'):.2f} dB;
time {best_times()['best_old']:.2f} → {best_times()['best']:.2f}× the song's length (M3 Max).</p>
<ul>
<li><b>Vocal passes</b> (vocals SDR, median): {passes}. A second pass finds the quiet vocals the first missed
(<code>stems/QUALITY.md</code>: "more than halves what's left"); a third finds almost nothing more. Vocals found on the
two songs where nobody sings, dB under the song (3 / 2 / 1 passes): {horns}: the passes don't change that.</li>
<li><b>Bass</b> (bass SDR, median): {bass}. SCNet (starrytong, MIT; ZFTurbo's Music-Source-Separation-Training,
trained on MUSDB's 100 training songs only) runs on Best's instrumental, as BS-RoFormer does. Averaging the two beats
either alone. SCNet large is close, but takes {gb.get('scnet_large', {}).get('gpu_peak_gb', '?')} GB of the GPU (over the
5.9 GB a 16 GB Mac allows it); small, {gb.get('scnet_small', {}).get('gpu_peak_gb', '?')} GB.</li>
</ul>"""


FISSION_NAMES = {"best": "Best now", "fission_small": "Fission Small", "fission_large_medium": "Fission Large, medium",
                 "fission_large_highest": "Fission Large, highest", "best_fission_bass": "Best, with Fission Large's bass"}


def fission_text(f):
    """Stem Fission against Best on MUSDB's real stems (run_bench.py fission): SDR, songs closer than Best, time, memory."""
    if not f:
        return ""
    rows = []
    for e in (e for e in FISSION_NAMES if e in f["scores"]):
        s, row = f["scores"][e], [FISSION_NAMES[e]]
        for stem in ORDER:
            won = f["closer"].get(e, {}).get(stem)
            row.append(f"{med([x[stem] for x in s.values() if stem in x]):.1f}" + (f" ({won[0]}/{won[1]})" if won else ""))
        gb = f["models"].get(e, {}).get("gpu_peak_gb")
        leak = "; ".join(f"{html.escape(k.split(' - ')[0])} {x:.0f}" for k, x in f["leak"].get(e, {}).items())
        rows.append(row + [f"{1 / f['speed'][e]:.2f}", f"{gb:.1f}" if gb else "", leak])
    return ("<h2>Stem Fission</h2><p>Meta's Stem Fission (MIT, December 2026) against Best, on MUSDB18's real stems: median SDR "
            "in dB, and in brackets on how many songs it was closer than Best. OTHER is the mix less the other three stems.</p>"
            + table(["", *ORDER, "time, × the song's length", "GPU memory, GB", "vocals where nobody sings, dB under the song"], rows))


def text(st, quality, full, musdb, runs, charts, tables):
    """The page's words around the charts. `st`: the numbers the scorecard uses."""
    truth = st["truth"]
    n_runs = len({(s, n, r["engine"]) for s, n, r in runs})
    kinds = kinds_in(quality)
    f1 = lambda v: "?" if v != v else f"{v:.1f}"
    runs_phrase = f"and in {n_runs} real-time runs of a real deck" if runs else "and (for the live waits and clicks) PR #7's runs"
    live_html = "" if not runs else f"""<h2>Live: waiting for stems</h2>
<p>A deck plays the mix until the stems for that spot are ready, then fades to them (5 ms). These are real-time runs of
the real deck (<code>livecheck</code>): load a song, play 12 s, jump to 60 %, play 8 s, jump back to 25 %.</p>
{charts['wait']}
{charts['coverage']}
{charts['two']}

<h2>Live: does it ever click?</h2>
<p>Each dot is a run's slowest render (the dash is its 99th percentile). The red line is the 5.8 ms the audio thread
has. "repeat" is one song again and again, to count how often a jump goes over.</p>
{charts['render']}"""
    live_table = f"<h3>Every real-time run</h3>\n{tables['live']}" if runs else ""
    return f"""
<h1>Stem separation: live and saved, side by side</h1>
<p class="lede">Phrase DJ now splits songs into vocals, drums, bass and other <i>while they play</i>
(<a href="https://github.com/evanroth/phrase-dj/pull/7">PR #7</a>). This compares its two live engines with the saved
"Best" stems and with Demucs, the separator in Cipher: on {len(musdb['genre'])} songs with real studio stems (MUSDB18),
on {len(quality)} songs of ours across {len(kinds)} kinds of music, {runs_phrase}.
M3 Max, 36 GB, 2026-11-26.</p>

<h2>The short version</h2>
{charts['scorecard']}
<ul>
<li><b>Against real studio stems, Best is cleanest</b> ({f1(truth('best'))} dB), and <b>BS-RoFormer live is right
behind</b> ({f1(truth('roformer'))} dB) while running {f1(st['speed'].get('roformer', float('nan')))}× faster than the
music. Demucs ft ({f1(truth('htdemucs_ft'))}) and Cipher's Demucs 6s ({f1(truth('htdemucs_6s'))}) come next. StemgenRT
trails far behind ({f1(truth('stemgen'))}). Every 3 dB is half the error.</li>
<li><b>Demucs wins on bass</b> ({f1(truth('htdemucs_ft', 'bass'))} dB against Best's {f1(truth('best', 'bass'))}),
most of all on electronic music's synth bass. <b>The RoFormers win on vocals</b> by about 2 dB.</li>
<li><b>Dance and drum &amp; bass are hardest</b> for every engine; soul, funk and older records are easiest.</li>
<li><b>Horns and organ end up in the vocals</b> with Best and BS-RoFormer (Miles Davis, the Meters: 13-21 dB under the
song). Demucs leaves them out.</li>
<li><b>Live, the risk was a click at a jump</b> with BS-RoFormer. This work fixed it: see below.</li>
</ul>

<h2>What changed (PR #7 and this PR)</h2>
{charts['live_note']}
{charts['before_after']}
<ol class="sugg">
<li><b>BS-RoFormer is the live engine.</b> It's 4-6 dB cleaner than StemgenRT on every stem against the real stems, and
StemgenRT's licence keeps it out of the app anyway. StemgenRT now shows in Settings only once its model is downloaded:
a yardstick for a development copy.</li>
<li><b>No more click at a jump.</b> A jump refilled the time-stretchers of all four stem lanes on the audio thread
(<code>Mixer.swift</code>). Right after a jump only one lane has sound (the stems aren't there yet), so now only lanes
with sound are refilled; the others are reset as silent. {ba_text(st)}</li>
<li><b>The model loads at launch</b> (Settings ▸ Stems ▸ Load at launch, on unless turned off), and runs once on a
little noise, since the GPU's first run is slow. The first song's stems now come after
{f1(st['after_wait']('load'))} s instead of {f1(st['before_wait']('load'))} s.</li>
<li><b>A jump waits less, but not as much as hoped.</b> While a deck is 20 s ahead, the separator now works in ~3 s
pieces instead of ~9 s, so a jump waits for less work already under way: {f1(st['before_wait']('jump to 60'))} s
→ {f1(st['after_wait']('jump to 60'))} s (median). Shorter pieces all the time didn't help more: each runs over 2 s
of context, so 3 s pieces made it ~30 % slower overall. A job can't be stopped once started; the next step is to
separate around hot cues first, so a jump to one finds stems waiting.</li>
</ol>

<h2>Improving Best</h2>
{charts['variants']}
{variants_text(st)}
{fission_text(st['fission'])}

<h2>How to read this</h2>
<ul>
<li><b>SDR</b> (signal-to-distortion ratio) says how close a stem is to a reference, in dB. 0 dB: the error is as loud as
the stem. 10 dB: a tenth as loud. 20 dB: a hundredth, near identical. Every 3 dB halves the error.</li>
<li><b>The real stems</b> come from MUSDB18, the standard test set: 50 songs recorded track by track, so we know what
each stem really is. Each is a 7 s excerpt. It's mostly rock and pop, made by small bands.</li>
<li><b>Our music</b> has no real stems, so there Best is the yardstick. Best's drums come from the same model as
BS-RoFormer live, and half its bass, which flatters it there. <b>The vocals are the fair comparison</b>: Best's come from
another model.</li>
<li><b>Real time</b>: 4× real time means a minute of music takes 15 s.</li>
<li><b>The render</b> is the audio thread's job: 256 samples at a time, every 5.8 ms. Late once and the sound card runs
dry for a moment: a click.</li>
</ul>

<h2>Against the real stems</h2>
<p>The fairest test: every engine on the same 50 songs whose real stems we have.</p>
{charts['musdb']}
{charts['clean_fast']}
{charts['musdb_genre']}

<h2>Our music, by kind</h2>
<p>60 s from 40 % into each song: {", ".join(f"{k.lower()} ({sum(q['kind'] == k for q in quality.values())})" for k in kinds)}.</p>
{charts['by_kind']}
{charts['vocals_line']}
{charts['drums_line']}
{charts['quality']}
{charts['per_song']}

<h2>Where the sound goes</h2>
<p>Each stem's share of the song's energy. OTHER is what the other three didn't take, so a model that misses the drums
or the vocals makes OTHER bigger.</p>
{charts['shares']}

<h2>Vocals that aren't there</h2>
<p>Two songs with no voice at all. Whatever lands in the vocal stem is a leak: mute the vocals and part of the band
goes with them. The RoFormers hear the trumpet and the organ as a voice; Demucs doesn't. (Pete Rock's and Gold Panda's
"instrumentals" have sung samples, so they count as hip hop and dance here.)</p>
{charts['leak']}

<h2>What the stems look like</h2>
<p>Spectrograms: time left to right, pitch bottom to top (up to 8 kHz), brightness is loudness.</p>
{charts['spec1']}
{charts['spec2']}

<h2>Speed</h2>
{charts['speed']}

{live_html}

<h2>Every song</h2>
<h3>Our music: SDR against Best (dB)</h3>
{tables['quality']}
<h3>MUSDB18: SDR against the real stems (dB, the four stems averaged)</h3>
{tables['musdb']}
<h3>Whole songs with saved Best stems in the library (live engines)</h3>
{tables['full']}
{live_table}

<h2>How it was measured</h2>
<ul>
<li><code>stembench/run_bench.py</code> runs it all into <code>work/stem-bench/</code>; <code>stembench/stem_report.py</code>
draws this page.</li>
<li>The live engines run as the app drives them (<code>tools/check_live_stems.py</code>'s jobs: a load, a jump to 70 %,
then filling the gap), so seams and cold starts count.</li>
<li>Demucs runs through Cipher's own wrapper and venv (demucs 4.1.0), on the GPU with float output. htdemucs_6s's guitar
and piano stems are added to OTHER.</li>
<li>MUSDB18: the 7 s test excerpts (MUSDB18-7), one after another with 3 s of silence, as one file per engine. SDR is per
excerpt, over the whole 7 s, skipping a stem that's silent there. Caveat: we couldn't confirm that every model's
training data leaves out MUSDB's test songs; one that saw them would score high here.</li>
<li>One StemgenRT repeat run overlapped a disk-wide file search and was rerun.</li>
<li>Waits, coverage and renders: <code>livecheck</code>, the real deck and scheduler in real time on a real-time thread,
no window and no sound card.</li>
</ul>
"""



if __name__ == "__main__":
    build()
