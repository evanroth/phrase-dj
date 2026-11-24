"""Per-bar feature matrices, aligned to djay's downbeats.

Audio path (preferred): STFT -> 64 mel bands -> median-filter HPSS (harmonic vs
percussive) -> per-frame features -> averaged within each bar.
Fallback: djay's own coarse analysis (waveform, onset strength, transients).
Results are cached in phrasing/cache/ keyed by file, beat grid and version.
"""
import hashlib
import json
import os
import subprocess
import sys

import numpy as np
from scipy.fft import dct
from scipy.ndimage import median_filter

import audio

VERSION = 2
N_FFT, HOP = 2048, 512
N_MELS, FMIN, FMAX = 64, 30.0, 10000.0
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402
CACHE = config.FEATURE_CACHE   # (phrasing/cache in the project; the app's: in ~/Library/Caches)


# ---------- DSP helpers ----------
def stft_mag(y):
    win = np.hanning(N_FFT).astype(np.float32)
    y = np.pad(y, (N_FFT // 2, N_FFT // 2))
    n = 1 + (len(y) - N_FFT) // HOP
    view = np.lib.stride_tricks.sliding_window_view(y, N_FFT)
    out = np.empty((n, N_FFT // 2 + 1), np.float32)
    for s in range(0, n, 1024):
        e = min(n, s + 1024)
        out[s:e] = np.abs(np.fft.rfft(view[s * HOP:(e - 1) * HOP + 1:HOP] * win, axis=1))
    return out


def _hz2mel(f):
    return 2595.0 * np.log10(1.0 + f / 700.0)


def _mel2hz(m):
    return 700.0 * (10 ** (m / 2595.0) - 1.0)


def mel_filterbank(sr):
    freqs = np.fft.rfftfreq(N_FFT, 1.0 / sr)
    pts = _mel2hz(np.linspace(_hz2mel(FMIN), _hz2mel(FMAX), N_MELS + 2))
    fb = np.zeros((N_MELS, len(freqs)), np.float32)
    for i in range(N_MELS):
        lo, c, hi = pts[i:i + 3]
        fb[i] = np.clip(np.minimum((freqs - lo) / (c - lo), (hi - freqs) / (hi - c)), 0, None)
    return fb, pts[1:-1]


def chroma_map(sr):
    freqs = np.fft.rfftfreq(N_FFT, 1.0 / sr)
    m = np.zeros((len(freqs), 12), np.float32)
    ok = (freqs >= 65) & (freqs <= 2100)
    pc = (np.round(12 * np.log2(freqs[ok] / 440.0) + 69).astype(int)) % 12
    m[np.where(ok)[0], pc] = 1.0
    return m


def bar_mean(frame_vals, frame_bar, nbars):
    """Average per-frame rows into bars (frame_bar = bar index or -1)."""
    v = np.atleast_2d(frame_vals.T).T if frame_vals.ndim == 1 else frame_vals
    keep = frame_bar >= 0
    out = np.zeros((nbars, v.shape[1]))
    cnt = np.bincount(frame_bar[keep], minlength=nbars).astype(float)
    np.add.at(out, frame_bar[keep], v[keep])
    out /= np.maximum(cnt, 1)[:, None]
    return out[:, 0] if frame_vals.ndim == 1 else out


def frame_to_bar(times, starts, ends):
    starts, ends = np.asarray(starts), np.asarray(ends)
    idx = np.searchsorted(starts, times, side="right") - 1
    idx[(idx < 0) | (times >= ends[np.clip(idx, 0, len(ends) - 1)])] = -1
    return idx


def norm01(x, lo=5, hi=95):
    a, b = np.percentile(x, [lo, hi])
    return np.clip((x - a) / (b - a + 1e-9), 0, 1.5)


# ---------- audio features ----------
def from_audio(y, sr, starts, ends):
    mag = stft_mag(y)
    times = np.arange(len(mag)) * HOP / sr
    fb, centers = mel_filterbank(sr)
    M = mag @ fb.T                                     # frames x 64 mel magnitudes
    H = median_filter(M, size=(17, 1))                 # sustained along time = harmonic
    P = median_filter(M, size=(1, 9))                  # broadband in frequency = percussive
    mask_p = P ** 2 / (H ** 2 + P ** 2 + 1e-12)
    Pm, Hm = M * mask_p, M * (1 - mask_p)

    def band(X, lo, hi):
        sel = (centers >= lo) & (centers < hi)
        return X[:, sel].sum(1)

    logM = np.log1p(100 * M / (M.max() + 1e-9))
    flux = np.maximum(0, np.diff(logM, axis=0, prepend=logM[:1]))
    energy_db = 10 * np.log10(np.sum(M ** 2, 1) + 1e-10)
    mfcc = dct(logM, type=2, norm="ortho", axis=1)[:, 1:14]
    chroma = mag @ chroma_map(sr)

    fbar = frame_to_bar(times, starts, ends)
    n = len(starts)
    feats = {
        "loudness": bar_mean(energy_db, fbar, n),
        "bands": np.log1p(np.stack([bar_mean(band(M, lo, hi), fbar, n) for lo, hi in
                                    [(30, 120), (120, 300), (300, 2000), (2000, 6000), (6000, 10001)]], 1)),
        "mfcc": bar_mean(mfcc, fbar, n),
        "chroma": bar_mean(chroma, fbar, n),
        "kick": bar_mean(band(Pm, 30, 150), fbar, n),
        "snare": bar_mean(band(Pm, 1000, 4000), fbar, n),
        "hats": bar_mean(band(Pm, 5000, 10001), fbar, n),
        "bass": bar_mean(band(Hm, 30, 250), fbar, n),
        "vocal": bar_mean(band(Hm, 300, 3500), fbar, n),
        "flux": bar_mean(flux.sum(1), fbar, n),
    }
    c = feats["chroma"]
    feats["chroma"] = c / (np.linalg.norm(c, axis=1, keepdims=True) + 1e-9)
    return feats


# ---------- djay-only fallback ----------
def from_djay(dj, starts, ends):
    n = len(starts)
    feats = {}
    w = dj.get("wave") or {}
    if w.get("rms"):
        rate = w["sampleRate"]
        t = np.arange(len(w["rms"])) / rate
        fb = frame_to_bar(t, starts, ends)
        feats["loudness"] = 20 * np.log10(bar_mean(np.asarray(w["rms"], float), fb, n) + 1)
        feats["peak"] = bar_mean(np.asarray(w["max"], float), fb, n)
    act = dj.get("activation") or {}
    if act.get("values"):
        v = np.asarray(act["values"], float)
        t = np.arange(len(v)) / act["fps"]
        fb = frame_to_bar(t, starts, ends)
        feats["flux"] = bar_mean(v, fb, n)
        feats["fluxvar"] = np.sqrt(np.maximum(0, bar_mean(v ** 2, fb, n) - feats["flux"] ** 2))
    tr = dj.get("transients") or []
    if tr:
        tt = np.asarray([x[0] for x in tr]); te = np.asarray([x[1] for x in tr])
        fb = frame_to_bar(tt, starts, ends)
        keep = fb >= 0
        feats["kick"] = np.bincount(fb[keep], weights=te[keep], minlength=n)   # transient energy per bar
        feats["hits"] = np.bincount(fb[keep], minlength=n).astype(float)
    sp = (dj.get("spectral") or {}).get("channels")
    if sp:
        rate = dj["spectral"]["sampleRate"]
        t = np.arange(len(sp[0])) / rate
        fb = frame_to_bar(t, starts, ends)
        feats["mfcc"] = np.stack([bar_mean(np.asarray(ch, float), fb, n) for ch in sp], 1)
    return feats


# ---------- stems (from stems/separate.py) ----------
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config  # noqa: E402

STEMS_CACHE = config.STEMS_META  # per-track stem analysis written by stems/separate.py (in the data folder)


STEM_TRACKS = {"drums": 1, "bass": 2, "other": 3, "vocals": 4}  # audio track order in the .stem.mp4 (0 = mix)


def stem_bars(y, sr, starts, ends):
    """Per-bar RMS and onset strength of one stem (mono float32 at `sr`)."""
    mag = stft_mag(y)
    fb = frame_to_bar(np.arange(len(mag)) * HOP / sr, starts, ends)
    logm = np.log1p(100 * mag / (mag.max() + 1e-9))
    flux = np.maximum(0, np.diff(logm, axis=0, prepend=logm[:1])).sum(1)
    rms = np.sqrt((mag ** 2).mean(1))
    return bar_mean(rms, fb, len(starts)), bar_mean(flux, fb, len(starts))


def _stems_from_file(track):
    """Re-bin the stems from the .stem.mp4 when bars.npz was made on another grid (e.g. you moved
    the downbeat). Cached locally in phrasing/cache/, keyed by file and grid."""
    try:
        meta = json.load(open(os.path.join(STEMS_CACHE, track["uuid"], "meta.json")))
        path = meta.get("file")
        st = os.stat(path)
    except (OSError, ValueError, TypeError):
        return {}
    starts, ends = np.asarray(track["barStarts"]), np.asarray(track["barEnds"])
    grid = hashlib.md5(np.round(starts, 3).tobytes()).hexdigest()[:10]
    key = hashlib.md5(f"{VERSION}|{path}|{st.st_mtime}|{st.st_size}|{grid}".encode()).hexdigest()[:12]
    cpath = os.path.join(CACHE, f"{track['uuid']}-stems-{key}.npz")
    if os.path.exists(cpath):
        z = np.load(cpath)
        return {k: z[k] for k in z.files}
    out = {}
    for name, n in STEM_TRACKS.items():
        cmd = ["ffmpeg", "-nostdin", "-v", "error", "-i", path, "-map", f"0:a:{n}", "-ac", "1",
               "-ar", str(audio.SR), "-f", "f32le", "-"]
        try:
            y = np.frombuffer(subprocess.run(cmd, capture_output=True, check=True).stdout, np.float32)
        except (OSError, subprocess.CalledProcessError):
            return {}
        out[f"stem_{name}"] = stem_bars(y, audio.SR, starts, ends)[0]
    os.makedirs(CACHE, exist_ok=True)
    np.savez_compressed(cpath, **out)
    return out


def stem_features(track):
    """Per-bar RMS of each separated stem, if this track has stems."""
    p = os.path.join(STEMS_CACHE, track["uuid"], "bars.npz")
    if not os.path.exists(p):
        return {}
    z = np.load(p)
    if len(z["barStarts"]) != len(track["barStarts"]) or not np.allclose(z["barStarts"], track["barStarts"], atol=1e-3):
        return _stems_from_file(track)  # beat grid changed since separation
    return {f"stem_{k}": z[f"{k}_rms"] for k in ("vocals", "drums", "bass", "other") if f"{k}_rms" in z.files}


# ---------- entry point ----------
def bar_features(track, use_audio=True, use_stems=True):
    feats, source, path = _bar_features(track, use_audio)
    if use_stems and feats:
        feats = {**feats, **stem_features(track)}
    return feats, source, path


def _bar_features(track, use_audio=True):
    starts, ends = np.asarray(track["barStarts"]), np.asarray(track["barEnds"])
    path = audio.find_file(track["paths"]) if use_audio else None
    grid = hashlib.md5(np.round(starts, 3).tobytes()).hexdigest()[:10]
    if path:
        st = os.stat(path)
        key = hashlib.md5(f"{VERSION}|{path}|{st.st_mtime}|{st.st_size}|{grid}".encode()).hexdigest()[:12]
        cpath = os.path.join(CACHE, f"{track['uuid']}-{key}.npz")
        if os.path.exists(cpath):
            z = np.load(cpath)
            return {k: z[k] for k in z.files}, "audio", path
        try:
            y = audio.load(path)
        except Exception:
            y = None
        if y is not None and len(y) > audio.SR * 5:
            feats = from_audio(y, audio.SR, starts, ends)
            os.makedirs(CACHE, exist_ok=True)
            np.savez_compressed(cpath, **feats)
            return feats, "audio", path
    return from_djay(track["djay"], starts, ends), "djay", None
