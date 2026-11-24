"""Decode a track's audio with ffmpeg (read-only) into mono float32."""
import os
import subprocess

import numpy as np

SR = 22050


def find_file(paths):
    for p in paths:
        if p and os.path.isfile(p):
            return p
    return None


def load(path, sr=SR):
    cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"]
    out = subprocess.run(cmd, capture_output=True, check=True).stdout
    return np.frombuffer(out, dtype=np.float32)
