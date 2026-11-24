#!/usr/bin/env python3
"""High-resolution waveform peaks for the track viewer.

Usage (run with the phrasing venv, which has numpy):
  phrasing/.venv/bin/python peaks.py <audio file> <out.json>

Reads the audio file (ffmpeg, read-only) and writes ~200 Hz max/RMS envelopes,
scaled 0-255, as base64 in a small JSON file.
"""
import base64
import json
import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "phrasing"))
import audio  # noqa: E402

HOP = 110  # 22050 / 110 ≈ 200 envelope points per second


def main(src, out):
    y = audio.load(src)
    n = len(y) // HOP
    blocks = y[:n * HOP].reshape(n, HOP)
    mx = np.abs(blocks).max(1)
    rms = np.sqrt((blocks.astype(np.float64) ** 2).mean(1))
    g = float(mx.max()) or 1.0
    enc = lambda a: base64.b64encode(np.clip(np.round(a / g * 255), 0, 255).astype(np.uint8).tobytes()).decode()
    data = {"rate": audio.SR / HOP, "max": enc(mx), "rms": enc(rms)}
    tmp = f"{out}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, out)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
