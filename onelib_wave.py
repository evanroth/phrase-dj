#!/usr/bin/env python3
"""Waveform columns for a OneLibrary export (onelibrary.py writes them into a song's analysis files): 150 a second, on
rekordbox's timeline (the encoder's lead-in, offset seconds, comes first as silence).

Usage (the phrasing venv, which has numpy):  onelib_wave.py <audio file> <offset seconds>
Prints JSON {"n", "amp", "low", "mid", "high", "rate", "bitrate", "bits", "album", "genre", "year"}: the file's sample rate, kb/s and bit depth
(ffmpeg's report; 44100 / 0 / 16 if it doesn't say), and per column the peak level and the low (< 200 Hz), mid and high (> 2.5
kHz) bands' levels, each 0-255 (base64 bytes). The audio is only read."""
import base64
import json
import os
import re
import subprocess
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "phrasing"))
import audio  # noqa: E402

RATE = 150


def info(src):
    """Sample rate, kb/s and bits as ffmpeg reports the first audio stream; album, genre and year from the tags."""
    err = subprocess.run(["ffmpeg", "-nostdin", "-hide_banner", "-i", src], capture_output=True, text=True).stderr
    line = next((ln for ln in err.splitlines() if "Audio:" in ln), "")
    rate = re.search(r"(\d+) Hz", line)
    kbs = re.search(r"(\d+) kb/s", line) or re.search(r"bitrate: (\d+) kb/s", err)
    bits = 24 if re.search(r"\b(s24|s32|flt|fltp|dbl)", line) and "flac" in line.lower() else 16
    tags = {}
    for ln in err.split("Stream #")[0].splitlines():   # (the file's own tags, before its streams)
        m = re.match(r"\s+(album|genre|date)\s*: (.*)", ln, re.I)
        if m and m.group(1).lower() not in tags:
            tags[m.group(1).lower()] = m.group(2).strip()
    year = re.match(r"(\d{4})", tags.get("date", ""))
    return {"rate": int(rate.group(1)) if rate else 44100, "bitrate": int(kbs.group(1)) if kbs else 0, "bits": bits,
            "album": tags.get("album"), "genre": tags.get("genre"), "year": int(year.group(1)) if year else None}


def main(src, offset):
    y = audio.load(src)
    sr = audio.SR
    y = np.concatenate([np.zeros(int(round(offset * sr)), dtype=y.dtype), y]).astype(np.float32)
    n = int(len(y) * RATE / sr)
    edges = (np.arange(n + 1) * sr / RATE).astype(int)
    amp = np.array([np.abs(y[a:b]).max() if b > a else 0.0 for a, b in zip(edges, edges[1:])])
    win = 1024
    pad = np.concatenate([np.zeros(win // 2, np.float32), y, np.zeros(win, np.float32)])
    frames = np.lib.stride_tricks.sliding_window_view(pad, win)[edges[:-1]] * np.hanning(win)
    spec = np.abs(np.fft.rfft(frames, axis=1)) ** 2
    f = np.fft.rfftfreq(win, 1 / sr)
    band = lambda lo, hi: np.sqrt(spec[:, (f >= lo) & (f < hi)].sum(1))
    low, mid, high = band(20, 200), band(200, 2500), band(2500, sr / 2)
    def enc(a, top=None):
        top = top or float(np.percentile(a, 99.5)) or 1.0
        return base64.b64encode(np.clip(np.round(a / top * 255), 0, 255).astype(np.uint8).tobytes()).decode()
    top = float(max(np.percentile(low, 99.5), np.percentile(mid, 99.5), np.percentile(high, 99.5))) or 1.0
    print(json.dumps({**info(src), "n": n, "amp": enc(amp, float(amp.max()) or 1.0), "low": enc(low, top), "mid": enc(mid, top), "high": enc(high, top)}))


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]))
