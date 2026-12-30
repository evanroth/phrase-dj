#!/usr/bin/env python3
"""Separate one track into vocals / drums / bass / other.

Run with the native ARM venv (the terminal runs under Rosetta):
  arch -arm64 stems/.venv/bin/python stems/separate.py <uuid> [--src FILE] [--dest DIR]

1. Vocals: Mel-Band RoFormer (Kimberley Jensen's vocal model), then once more on what's left (mix - vocals so far),
   adding the vocals it finds there (quiet backing vocals, ad-libs, reverb tails), which would otherwise stay in OTHER
   (about a minute each). Plus the vocals the drums/bass model finds in step 3. Measured: stems/QUALITY.md (a third
   pass, Best until 2026-11-26, changed nothing measurable on MUSDB18's 50 test songs: stembench/report.html)
2. Instrumental = mix - vocals.
3. Drums + bass: BS-RoFormer (ZFTurbo's 4-stem model; pipeline 3, 2026-11-24, replacing Demucs htdemucs, whose
   weights and diffq are non-commercial: NOTES/licence-audit-2026-11-23.md) on the instrumental; the vocals it finds
   there join the vocal stem. Its bass is averaged with SCNet small's (stems/scnet; pipeline 4, 2026-11-26): closer to
   the real bass on 42 of MUSDB18's 50 test songs, ~0.1× the song's length more.
4. Other = instrumental - drums - bass - those vocals, so the four stems sum to the original.

--quality small (experimental) does all of that in one go instead, with Stem Fission's small model (stems/fission,
downloaded the first time): vocals, drums and bass from the mix, and other = what's left.

Memory: the Mac's GPU (MPS) shares its memory with everything else, and a model that takes too much of it can freeze
the Mac (SCNet did, 2026-11-24). So PyTorch's MPS allocations are capped (PYTORCH_MPS_HIGH_WATERMARK_RATIO 0.5:
about 5.9 GB on a 16 GB Mac); a model that runs out under the cap is run again on the CPU (slower).

Writes one NI STEM file (.stem.mp4: mix + drums, bass, other, vocals; AAC 256 kbps) to DEST
(default: mirrored under MUSIC-LIBRARY-STEMS; see paths.py) and small analysis files to
META-DATA/stems/<uuid>/. The source file is only read.
Prints "PROGRESS <0-100> <message>" lines for the viewer.
"""
import argparse
import base64
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time

import numpy as np
import soundfile as sf
from scipy.signal import resample_poly

# Disable Microsoft diagnostics before audio-separator loads ONNX Runtime.
os.environ.setdefault("ORT_DISABLE_TELEMETRY", "1")

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.dirname(HERE))  # project root (config.py)
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "phrasing"))

import config  # noqa: E402
import fission  # noqa: E402
import paths  # noqa: E402
import scnet  # noqa: E402
import stemfile  # noqa: E402

VOCAL_MODEL = "vocals_mel_band_roformer.ckpt"
# what comes after the first Mel-Band RoFormer run (small: Stem Fission, which has no such steps)
QUALITIES: dict[str, list[str]] = {"best": ["pass"], "small": []}
# drums + bass (+ the vocals the first step missed): ZFTurbo's Music-Source-Separation-Training, release v1.0.12,
# with its config_bs_roformer_384_8_2_485100.yaml saved under the model's name (audio-separator looks for it there)
DRUMS_BASS_MODEL = "model_bs_roformer_ep_17_sdr_9.6568.ckpt"
SR = 44100
MODELS = config.STEM_MODELS   # (the app's own, packaged; stems/models in the project)
PIPELINE = 4   # 4: bass averaged with SCNet's; 3: BS-RoFormer for drums + bass, inputs never scaled down; 2: Demucs
# before torch is imported (audio_separator imports it in run_model): an MPS allocation over the cap raises an
# out-of-memory error instead of taking the Mac's memory (the low mark must be under the high one)
os.environ.setdefault("PYTORCH_MPS_HIGH_WATERMARK_RATIO", "0.5")
os.environ.setdefault("PYTORCH_MPS_LOW_WATERMARK_RATIO", "0.4")


def progress(pct, msg, span=None):
    """A step for the queue's bar; `span` (start, end %): a model pass, whose own progress fills that part of it."""
    if span:
        print(f"SPAN {span[0]:.0f} {span[1]:.0f}", flush=True)
    print(f"PROGRESS {pct:.0f} {msg}", flush=True)


def decode(src, out_wav):
    subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, "-vn", "-ac", "2", "-ar", str(SR),
                    "-c:a", "pcm_f32le", out_wav], check=True)


# Each separation has its own worker. After a GPU allocation failure keep that song on CPU.
_cpu_only = False


def _run_model(model, wav, outdir, names, **kw):
    from audio_separator.separator import Separator

    class LocalSeparator(Separator):
        def list_supported_model_files(self):
            models = super().list_supported_model_files()
            models.setdefault("MDXC", {})["BS-RoFormer 4 stems (ZFTurbo, ep 17)"] = {
                "filename": DRUMS_BASS_MODEL, "scores": {}, "stems": ["drums", "bass", "other", "vocals"], "target_stem": None,
                "download_files": [DRUMS_BASS_MODEL, DRUMS_BASS_MODEL.replace(".ckpt", ".yaml")]}
            return models

    sep = LocalSeparator(model_file_dir=MODELS, output_dir=outdir, output_format="WAV", sample_rate=SR,
                         amplification_threshold=0.0, use_soundfile=True, log_level=30, **kw)
    # The constructor caps this at 1. Float WAVs can exceed 1, and scaling stems leaks audio into OTHER.
    sep.normalization_threshold = float("inf")
    if _cpu_only:
        sep.torch_device = sep.torch_device_cpu
        sep.torch_device_mps = None
        sep.onnx_execution_provider = ["CPUExecutionProvider"]
    sep.load_model(model_filename=model)
    files = sep.separate(wav, custom_output_names=names)
    return {os.path.splitext(os.path.basename(f))[0]: (f if os.path.isabs(f) else os.path.join(outdir, f)) for f in files}


def run_model(model, wav, outdir, names, **kw):
    """One model on the GPU (MPS); if it runs out of memory under the cap, again on the CPU (and the CPU from then on)."""
    global _cpu_only
    try:
        return _run_model(model, wav, outdir, names, **kw)
    except RuntimeError as e:
        import torch
        if _cpu_only or "out of memory" not in str(e) or not torch.backends.mps.is_available():
            raise
        print(f"Not enough GPU memory for {model}; running it on the CPU (slower)", file=sys.stderr, flush=True)
        _cpu_only = True
    # Release the failed model's traceback before reclaiming GPU memory.
    torch.mps.empty_cache()
    return _run_model(model, wav, outdir, names, **kw)


def scnet_bass(x):
    """SCNet's bass in `x` (stems/scnet) on the GPU; if it runs out of memory under the cap, on the CPU (slower)."""
    import torch
    dev = "mps" if not _cpu_only and torch.backends.mps.is_available() else "cpu"
    try:
        return scnet.bass(x, MODELS, dev)
    except RuntimeError as e:
        if dev == "cpu" or "out of memory" not in str(e):
            raise
        print("Not enough GPU memory for SCNet; running it on the CPU (slower)", file=sys.stderr, flush=True)
        torch.mps.empty_cache()
        return scnet.bass(x, MODELS, "cpu")


def fission_stems(mix, timings):
    """Vocals, drums and bass by Stem Fission's small model (downloaded first if it isn't here), on the GPU; if it runs
    out of memory under the cap, on the CPU (much slower)."""
    t0 = time.time()
    gb = fission.BYTES / 1e9
    if fission.missing(config.MORE_MODELS):
        fission.download(config.MORE_MODELS, lambda done: progress(
            2 + 5 * done / fission.BYTES, f"Downloading Stem Fission, once ({done / 1e9:.1f} of {gb:.1f} GB)"))
        timings["download"] = round(time.time() - t0, 1)
    import torch
    progress(8, "Separating all stems (Stem Fission Small)", (8, 88))
    t0 = time.time()
    said = lambda done: print(f"{100 * done:.0f}%|", flush=True)   # (as the other models' bars: the queue reads it)
    dev = "mps" if torch.backends.mps.is_available() else "cpu"
    try:
        stems = fission.separate(mix, config.MORE_MODELS, dev, said)
    except RuntimeError as e:
        if dev == "cpu" or "out of memory" not in str(e):
            raise
        stems = None
    if stems is None:   # (out here, the failed run's traceback no longer holds its memory)
        print("Not enough GPU memory for Stem Fission; running it on the CPU (much slower)", file=sys.stderr, flush=True)
        torch.mps.empty_cache()
        stems = fission.separate(mix, config.MORE_MODELS, "cpu", said)
    timings["stems"] = round(time.time() - t0, 1)
    return stems


def better_bass(bass, inst):
    """BS-RoFormer's bass averaged with SCNet's, both on the instrumental (stembench/best_variant.py turns it off to
    compare)."""
    return (bass + fit(scnet_bass(inst), len(bass))) / 2


def read(path):
    x, sr = sf.read(path, dtype="float32", always_2d=True)
    assert sr == SR, f"unexpected sample rate {sr}"
    return x


def fit(x, n):
    """Pad/trim to n frames (models can return a few samples more or less)."""
    return x[:n] if len(x) >= n else np.vstack([x, np.zeros((n - len(x), x.shape[1]), x.dtype)])


def envelopes(stems, mix):
    """~200 Hz max/RMS per stem, scaled 0-255 against the mix peak (so quiet stems look quiet)."""
    hop = SR // 200
    g = float(np.abs(mix).max()) or 1.0
    out = {"rate": SR / hop, "stems": {}}
    for name, x in stems.items():
        m = x.mean(1)
        n = len(m) // hop
        b = m[:n * hop].reshape(n, hop)
        enc = lambda a: base64.b64encode(np.clip(np.round(a / g * 255), 0, 255).astype(np.uint8).tobytes()).decode()
        out["stems"][name] = {"max": enc(np.abs(b).max(1)), "rms": enc(np.sqrt((b.astype(np.float64) ** 2).mean(1)))}
    return out


def bar_features(stems, uuid):
    """Per-bar RMS and onset strength for each stem, on djay's bar grid (skipped without a grid)."""
    try:
        import features
        import track as tr
    except Exception:
        return None
    t = tr.load(uuid)
    if not t:
        return None
    starts, ends = np.asarray(t["barStarts"]), np.asarray(t["barEnds"])
    out = {"barStarts": starts}
    for name, x in stems.items():
        y = resample_poly(x.mean(1), 1, 2).astype(np.float32)  # 44.1 -> 22.05 kHz, same as phrasing
        out[f"{name}_rms"], out[f"{name}_flux"] = features.stem_bars(y, SR / 2, starts, ends)
    return out


def best_stems(mix, mix_wav, work, steps, timings, bass_fn):
    """Best's four stems of `mix` (mix_wav: the same, as a file), by the steps at the top of this file."""
    n = len(mix)
    # the model steps share 8–88 %: a vocal pass ~0.4× the song's length, drums + bass ~0.8× (M2 Pro), so it counts 2
    mid = 8 + 80 * len(steps) / (len(steps) + 2)
    span = lambda i: (8 + (mid - 8) * i / len(steps), 8 + (mid - 8) * (i + 1) / len(steps))
    t0 = time.time()
    for i, step in enumerate(steps):
        of = f", {i + 1} of {len(steps)}" if len(steps) > 1 else ""
        if step == "first":
            progress(span(i)[0], f"Separating vocals (Mel-Band RoFormer{of})", span(i))
            out = run_model(VOCAL_MODEL, mix_wav, work, {"Vocals": "vocals0", "Other": "rest0"})
            vocals = fit(read(out["vocals0"]), n)
        else:                  # again, on what's left: the vocals missed so far
            progress(span(i)[0], f"Separating vocals (again, on what's left{of})", span(i))
            rest_wav = os.path.join(work, f"rest_pass{i}.wav")
            sf.write(rest_wav, mix - vocals, SR, subtype="FLOAT")
            out = run_model(VOCAL_MODEL, rest_wav, work, {"Vocals": f"vocals{i}", "Other": f"rest{i}"})
            vocals = vocals + fit(read(out[f"vocals{i}"]), n)
    timings["vocals"] = round(time.time() - t0, 1)

    inst = mix - vocals
    inst_wav = os.path.join(work, "instrumental.wav")
    sf.write(inst_wav, inst, SR, subtype="FLOAT")

    progress(mid, "Separating drums and bass (BS-RoFormer)", (mid, 88))
    t0 = time.time()
    # the model's own settings: 11 s pieces (dim_t 1101 × hop 441), overlap 2, one piece at a time
    out = run_model(DRUMS_BASS_MODEL, inst_wav, work,
                    {"Vocals": "d_vocals", "Drums": "d_drums", "Bass": "d_bass", "Other": "d_other"},
                    mdxc_params={"segment_size": 256, "override_model_segment_size": False, "batch_size": 1, "overlap": 2, "pitch_shift": 0})
    drums = fit(read(out["d_drums"]), n)
    bass = fit(read(out["d_bass"]), n)
    timings["drums_bass"] = round(time.time() - t0, 1)
    progress(84, "Separating the bass again (SCNet)")
    t0 = time.time()
    bass = bass_fn(bass, inst)
    timings["bass"] = round(time.time() - t0, 1)
    # the drums/bass model finds vocals too, in what the vocal model left: they go to the vocal stem, not into OTHER
    # (OTHER is the remainder, so before pipeline 2 they ended up there: on "Lucifer", with Demucs, this took the
    # voice left in OTHER from -21 to -52 dB; stems/QUALITY.md). The four stems still add up to the original.
    missed = fit(read(out["d_vocals"]), n)
    vocals = vocals + missed
    other = inst - drums - bass - missed
    return {"vocals": vocals, "drums": drums, "bass": bass, "other": other}


def main(*, bass_fn=better_bass):
    # a cancel from the viewer sends SIGTERM: exit normally so the finally-block removes scratch files
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    ap = argparse.ArgumentParser()
    ap.add_argument("uuid")
    ap.add_argument("--src", help="audio file (default: chosen from djay's known locations)")
    ap.add_argument("--dest", help="the .stem.mp4 to write (default: mirrored under MUSIC-LIBRARY-STEMS)")
    # (fast and high: jobs queued before 2026-11-26 (a re-render saved as High) run as Best, not fail)
    ap.add_argument("--quality", default="best", choices=[*QUALITIES, "fast", "high"], help="best, or small: Stem Fission Small (experimental)")
    ap.add_argument("--analysis-only", action="store_true",
                    help="keep only the small analysis files (for testing phrasing); write no FLACs")
    a = ap.parse_args()
    if a.quality not in QUALITIES:
        a.quality = "best"

    src = a.src
    if not src:
        import track as tr
        t = tr.load(a.uuid)
        src = paths.pick_source(t["paths"] if t else [])
    if not src or not os.path.isfile(src):
        sys.exit("no reachable audio file for this track")
    dest = None if a.analysis_only else (a.dest or paths.default_dest(src))
    if not a.analysis_only:
        if not dest:
            sys.exit("this file isn't under the music folder; choose a destination (--dest)")
        paths.check_dest(dest, a.uuid)
        free = paths.free_bytes(dest)
        if free is not None and free < 2 * 1024 ** 3:
            sys.exit(f"less than 2 GB free on the destination drive ({free / 1024 ** 3:.1f} GB)")

    timings = {}
    cache = os.path.join(paths.CACHE, a.uuid)
    config.makedirs_on_drive(cache)  # records live in META-DATA in the data folder; refuse if it isn't mounted
    os.makedirs(config.WORK_DIR, exist_ok=True)
    work = tempfile.mkdtemp(prefix="sep-", dir=config.WORK_DIR)
    try:
        progress(2, "Decoding audio")
        t0 = time.time()
        mix_wav = os.path.join(work, "mix.wav")
        decode(src, mix_wav)
        mix = read(mix_wav)
        n = len(mix)
        timings["decode"] = round(time.time() - t0, 1)

        steps = [] if a.quality == "small" else ["first"] + QUALITIES[a.quality]
        if a.quality == "small":
            got = fission_stems(mix, timings)
            stems = {k: got[k] for k in ("vocals", "drums", "bass")}
            stems["other"] = mix - stems["vocals"] - stems["drums"] - stems["bass"]
            models = {"all": fission.MODEL}
        else:
            stems = best_stems(mix, mix_wav, work, steps, timings, bass_fn)
            models = {"vocals": [VOCAL_MODEL], "vocalSteps": steps, "drumsBass": DRUMS_BASS_MODEL, "bass": scnet.MODEL}

        if dest:
            progress(88, "Writing the STEM file")
            t0 = time.time()
            stem_wavs = {}
            for name, x in stems.items():
                stem_wavs[name] = os.path.join(work, f"stem_{name}.wav")
                sf.write(stem_wavs[name], x, SR, subtype="FLOAT")
            config.makedirs_on_drive(os.path.dirname(dest))
            stemfile.write_stem(src, stem_wavs, dest, tag_src=src, work_dir=work)
            stemfile.verify(dest)
            timings["write"] = round(time.time() - t0, 1)

        progress(94, "Measuring stems")
        with open(os.path.join(cache, "peaks.json.part"), "w") as f:
            json.dump(envelopes(stems, mix), f)
        os.replace(os.path.join(cache, "peaks.json.part"), os.path.join(cache, "peaks.json"))
        bars = bar_features(stems, a.uuid)
        if bars:
            np.savez_compressed(os.path.join(cache, "bars.npz"), **bars)

        residual = float(np.abs(mix - sum(stems.values())).max())
        prev = paths.read_meta(a.uuid) or {}
        if not dest and prev.get("file"):  # analysis-only rerun: keep the record of a STEM file already saved
            dest = prev["file"]
        st = os.stat(src)
        meta = {
            "uuid": a.uuid, "file": dest, "source": src, "sourceMtime": st.st_mtime, "sourceSize": st.st_size,
            "models": models,
            "quality": a.quality,
            "pipeline": PIPELINE,
            "format": "NI STEM (.stem.mp4), AAC 256 kbps", "tracks": ["mix", *paths.STEM_ORDER],
            "bytes": os.path.getsize(dest) if dest and os.path.exists(dest) else 0,
            "analysisOnly": not dest,
            "seconds": timings, "duration": round(n / SR, 2), "sumResidual": residual,
            "created": time.strftime("%Y-%m-%dT%H:%M:%S"),
        }
        with open(paths.meta_path(a.uuid) + ".part", "w") as f:
            json.dump(meta, f, indent=1)
        os.replace(paths.meta_path(a.uuid) + ".part", paths.meta_path(a.uuid))
        progress(100, "Done")
        print(json.dumps({"ok": True, **meta}), flush=True)
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    main()
