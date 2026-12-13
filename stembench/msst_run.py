#!/usr/bin/env python3
"""A model from ZFTurbo's Music-Source-Separation-Training (MIT), on WAV files: candidates for Best's bass.
Needs its code (git clone into work/msst) and a venv with torch, omegaconf, ml_collections (work/msst-venv):

  work/msst-venv/bin/python stembench/msst_run.py MODEL_TYPE CONFIG CKPT OUT_DIR WAV...

Writes OUT_DIR/<wav name>/<stem>.wav (float) and OUT_DIR/run.json: seconds taken and the GPU memory it peaked at.
"""
from importlib import import_module
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
MSST = os.path.join(os.path.dirname(HERE), "work", "msst")
sys.path.insert(0, MSST)
os.environ.setdefault("PYTORCH_MPS_HIGH_WATERMARK_RATIO", "0.5")   # (as separate.py: a 16 GB Mac's cap is ~5.9 GB)
os.environ.setdefault("PYTORCH_MPS_LOW_WATERMARK_RATIO", "0.4")    # (under the high one, or torch refuses)

import numpy as np  # noqa: E402
import soundfile as sf  # noqa: E402
import torch  # noqa: E402

if not os.path.isdir(MSST):
    raise ImportError(f"Clone Music-Source-Separation-Training into {MSST} to run the MSST benchmark.")
demix = import_module("utils.model_utils").demix
get_model_from_config = import_module("utils.settings").get_model_from_config


def main():
    model_type, cfg_path, ckpt, out_dir, *wavs = sys.argv[1:]
    model, config = get_model_from_config(model_type, cfg_path)
    state = torch.load(ckpt, map_location="cpu", weights_only=False)
    model.load_state_dict(state.get("state_dict", state.get("state", state)) if isinstance(state, dict) and ("state_dict" in state or "state" in state) else state)
    device = torch.device("mps" if torch.backends.mps.is_available() else "cpu")
    model = model.to(device).eval()
    if "inference" in config:
        config.inference.batch_size = 1   # (one piece at a time: the least memory)
    stems = config.training.instruments
    took, peak = 0.0, 0
    for w in wavs:
        x, sr = sf.read(w, dtype="float32", always_2d=True)
        t0 = time.time()
        with torch.inference_mode():
            out = demix(config, model, x.T, device, model_type)
        if device.type == "mps":
            torch.mps.synchronize()
            peak = max(peak, torch.mps.driver_allocated_memory())
        took += time.time() - t0
        d = os.path.join(out_dir, os.path.splitext(os.path.basename(w))[0])
        os.makedirs(d, exist_ok=True)
        for s in stems:
            sf.write(os.path.join(d, s + ".wav"), np.asarray(out[s]).T, sr, subtype="FLOAT")
        print(f"{os.path.basename(w)}: {time.time() - t0:.1f} s", flush=True)
    with open(os.path.join(out_dir, "run.json"), "w") as f:
        json.dump({"seconds": round(took, 1), "gpu_peak_gb": round(peak / 1e9, 2), "model": os.path.basename(ckpt)}, f)


if __name__ == "__main__":
    main()
