#!/usr/bin/env python3
"""Stem Fission (Meta, MIT: github.com/facebookresearch/stem-fission) on WAV files, for the bench (run_bench.py fission,
which makes its venv in work/fission-venv and calls this):

  work/fission-venv/bin/python stembench/fission_run.py MODEL QUALITY OUT_DIR STEMS WAV...

MODEL: v1-Small or v1-Large. QUALITY: medium, high or highest. STEMS: of vocals,drums,bass (OTHER is the mix less those,
as in the app). Large has a network per stem, so it runs them one at a time: less memory, and a stopped run carries on
from the stems it has. Small makes all its stems in one go.
Writes OUT_DIR/<wav name>/<stem>.wav (float) and run.json there: the seconds each network took (without loading it) and
the GPU memory it peaked at. Weights are downloaded once to work/fission-weights (Small 1.8 GB, Large 4.1 GB).
"""
from importlib import import_module
import json
import os
import sys
import time

# The GPU memory it may take: separate.py's 0.5 on a small Mac (more could freeze it), more on others, for Large.
# Over the cap it stops with an error.
SMALL_MAC = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") < 24 * 1024 ** 3
os.environ.setdefault("PYTORCH_MPS_HIGH_WATERMARK_RATIO", "0.5" if SMALL_MAC else "0.8")
os.environ.setdefault("PYTORCH_MPS_LOW_WATERMARK_RATIO", "0.4" if SMALL_MAC else "0.7")

import soundfile as sf  # noqa: E402
import torch  # noqa: E402

StemSeparator = import_module("stem_fission").StemSeparator   # (only in work/fission-venv)
separator = import_module("stem_fission.separator")
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEIGHTS = os.path.join(ROOT, "work", "fission-weights")
# at a time: spectrogram frames in the attention over frequencies, tokens in the transformer (fewer on a small Mac)
FRAMES, TOKENS = (25, 6400) if SMALL_MAC else (100, 25600)


def slice_attention():
    """The separator's attention a slice at a time: over frequencies, frames don't see each other; in the transformer,
    bands don't (along time) nor frames (along bands). So the stems are the same, and it takes far less memory (all at
    once, Small runs out on a 16 GB Mac)."""
    spectral, block = separator.SpectralAttention.forward, separator.TransformerBlock.forward
    separator.SpectralAttention.forward = lambda self, x: torch.cat([spectral(self, p) for p in x.split(FRAMES, dim=1)], dim=1)
    separator.TransformerBlock.forward = lambda self, x, rotary: torch.cat(
        [block(self, p, rotary) for p in x.split(max(1, TOKENS // x.shape[1]))])


def watch(sep, device):
    """Follows each 8 s chunk: the GPU memory in use after it, and a line now and then with how long is left."""
    state = {"peak": 0, "done": 0, "total": 0, "t0": 0.0, "said": 0.0}
    chunk = sep._separate_chunk

    def separate_chunk(x):
        out = chunk(x)
        if device.type == "mps":
            torch.mps.synchronize()
            state["peak"] = max(state["peak"], torch.mps.driver_allocated_memory())
        state["done"] += 1
        now = time.time()
        if now - state["said"] > 60 or state["done"] == 2:
            state["said"] = now
            left = (now - state["t0"]) / state["done"] * max(0, state["total"] - state["done"])
            print(f"    chunk {state['done']} of ~{state['total']}, ~{left / 60:.0f} min left", flush=True)
        return out

    def free(*_):   # (what the encoder used, before the separator needs it)
        if device.type == "mps":
            torch.mps.empty_cache()

    sep.encoder.register_forward_hook(free)
    sep._separate_chunk = separate_chunk
    return state


def main():
    model, quality, out_dir, stems, *wavs = sys.argv[1:]
    stems = stems.split(",")
    slice_attention()
    device = torch.device("mps" if torch.backends.mps.is_available() else "cpu")
    dtype = torch.bfloat16 if device.type == "mps" else torch.float32   # (bfloat16: what Meta runs it in on a GPU)
    for group in ([stems] if model == "v1-Small" else [[s] for s in stems]):
        folder = {w: os.path.join(out_dir, os.path.splitext(os.path.basename(w))[0]) for w in wavs}
        key = "+".join(group)

        def record(w):
            p = os.path.join(folder[w], "run.json")
            return json.load(open(p)) if os.path.exists(p) else {}

        todo = [w for w in wavs if key not in record(w)]
        if not todo:
            continue
        os.makedirs(WEIGHTS, exist_ok=True)
        sep = StemSeparator.from_pretrained(model, stems=group, quality=quality, device=device, dtype=dtype, weights_dir=WEIGHTS)
        state = watch(sep, device)
        for w in todo:
            x, sr = sf.read(w, dtype="float32", always_2d=True)
            state.update(peak=0, done=0, total=len(x) * sep.overlap // (8 * sr) + sep.overlap, t0=time.time(), said=time.time())
            print(f"  {model} {quality} {key}: {os.path.basename(w)}, {len(x) / sr:.0f} s", flush=True)
            out = sep.separate(torch.from_numpy(x.T.copy()), sr)
            took = time.time() - state["t0"]
            if not all(torch.isfinite(v).all() for v in out.values()):
                raise RuntimeError(f"{model} {key}: the stems have NaN or infinity in them")
            os.makedirs(folder[w], exist_ok=True)
            for s, v in out.items():
                sf.write(os.path.join(folder[w], s + ".wav"), v.numpy().T, sr, subtype="FLOAT")
            run = record(w)   # (last, so a record means the stems are whole)
            run[key] = {"seconds": round(took, 1), "audio_s": round(len(x) / sr, 1), "gpu_peak_gb": round(state["peak"] / 1e9, 2)}
            with open(os.path.join(folder[w], "run.json"), "w") as f:
                json.dump(run, f, indent=1)
        del sep, state
        if device.type == "mps":
            torch.mps.empty_cache()


if __name__ == "__main__":
    main()
