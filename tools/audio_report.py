#!/usr/bin/env python3
"""Pictures and numbers of audio files, for checking what something sounds like without listening: a waveform, a
spectrogram and a level line per file, stacked on one time axis, and the clicks found in each.
Run with the stems venv (numpy, soundfile, matplotlib): stems/.venv/bin/python tools/audio_report.py FILE... [options]

  --out PNG            where the picture goes (default: the first file's name .png)
  --at S [--span S]    zoom in: from S - span/2 to S + span/2 seconds (default span 0.2 s)
  --from S --to S      or any stretch of time
  --mark S,S,...       draw lines at these times (say livecheck's swaps: report.json)
  --json FILE          the numbers as JSON

The numbers, per file: length, peak and RMS (dBFS), and clicks: 64-frame windows whose high-frequency energy (second
difference) is 10x the loudest of the 0.1 s either side. An agent can read the PNG; a person can too.
"""
import argparse
import json
import os

import numpy as np
import soundfile as sf


def clicks(x, sr, w=64, side=0.1):
    """Times (s) of bursts: a window's second-difference energy 10x the loudest window in `side` s either side."""
    d = np.diff(x, 2) ** 2
    n = len(d) // w
    e = d[:n * w].reshape(n, w).sum(1)
    k = max(3, int(side * sr / w))
    if n <= 2 * k:
        return []
    win = np.lib.stride_tricks.sliding_window_view
    i = np.arange(k, n - k)
    # the loudest of e[i - k:i - 1] and of e[i + 2:i + k] (a window's neighbours aren't its surroundings)
    around = np.maximum(win(e, k - 1).max(1)[i - k], win(e, k - 2).max(1)[i + 2])
    return [round(int(j) * w / sr, 4) for j in i[(e[i] > 1e-6) & (e[i] > 10 * around)]]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--out"); ap.add_argument("--json")
    ap.add_argument("--at", type=float); ap.add_argument("--span", type=float, default=0.2)
    ap.add_argument("--from", dest="t0", type=float); ap.add_argument("--to", dest="t1", type=float)
    ap.add_argument("--mark", default="")
    a = ap.parse_args()
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    marks = [float(m) for m in a.mark.split(",") if m]
    stats, rows = [], []
    for f in a.files:
        x, sr = sf.read(f, dtype="float32", always_2d=True)
        x = x.mean(1)
        t0, t1 = (a.at - a.span / 2, a.at + a.span / 2) if a.at is not None else (a.t0 or 0, a.t1 or len(x) / sr)
        i0, i1 = max(0, int(t0 * sr)), min(len(x), int(t1 * sr))
        seg = x[i0:i1]
        s = {"file": os.path.basename(f), "seconds": round(len(x) / sr, 3),
             "peak_db": round(20 * np.log10(max(1e-9, float(np.abs(x).max()))), 1),
             "rms_db": round(20 * np.log10(max(1e-9, float(np.sqrt((x.astype(np.float64) ** 2).mean())))), 1),
             "clicks": [c for c in clicks(x, sr) if t0 <= c <= t1]}
        stats.append(s)
        rows.append((f, sr, seg, i0))
        print(f"{s['file']}: {s['seconds']} s, peak {s['peak_db']} dBFS, RMS {s['rms_db']} dBFS, "
              f"{len(s['clicks'])} clicks" + (f" at {s['clicks'][:12]}" + (" …" if len(s['clicks']) > 12 else "") if s["clicks"] else ""))

    fig, axes = plt.subplots(len(rows) * 2, 1, figsize=(12, 2.6 * len(rows) * 2), sharex=True, squeeze=False)
    for k, (f, sr, seg, i0) in enumerate(rows):
        t = (np.arange(len(seg)) + i0) / sr
        ax = axes[2 * k][0]
        ax.plot(t, seg, lw=0.5, color="#1f5fa8")
        w = max(1, int(0.01 * sr))   # 10 ms RMS
        if len(seg) > w:
            r = np.sqrt(np.convolve(seg.astype(np.float64) ** 2, np.ones(w) / w, "same"))
            ax.plot(t, r, lw=1, color="#d1495b", label="10 ms RMS")
        ax.set_title(os.path.basename(f), fontsize=9, loc="left"); ax.set_ylim(-1.05, 1.05)
        for c in stats[k]["clicks"]:
            ax.axvline(c, color="#ff8800", lw=0.8)
        ax2 = axes[2 * k + 1][0]
        nfft = 1024 if len(seg) > 4096 else 256
        if len(seg) > nfft:
            ax2.specgram(seg, NFFT=nfft, Fs=sr, noverlap=nfft * 3 // 4, xextent=(t[0], t[-1]), cmap="magma", vmin=-120)
            ax2.set_ylim(0, 16000)
        ax2.set_ylabel("Hz", fontsize=8)
        for m in marks:
            ax.axvline(m, color="#2a9d8f", lw=0.8, ls="--"); ax2.axvline(m, color="#2a9d8f", lw=0.8, ls="--")
    axes[-1][0].set_xlabel("seconds")
    fig.tight_layout()
    out = a.out or os.path.splitext(a.files[0])[0] + ".png"
    fig.savefig(out, dpi=90, facecolor="white")
    print(f"picture: {out}")
    if a.json:
        with open(a.json, "w") as f:
            json.dump(stats, f, indent=1)


if __name__ == "__main__":
    main()
