"""Stem Fission (Meta, MIT: LICENSE here; github.com/facebookresearch/stem-fission, commit 68b464e), its small model
v1-Small: vocals, drums and bass in one go, as an alternative to Best (separate.py --quality small). encoder.py,
separator.py and rotary.py are Meta's, with the attention run in slices (separator.FRAMES); the encoder is PupuM2D's
(MIT: LICENSE_PupuM2D). Larger models and how it compares: stembench/ (listen.py, run_bench.py fission).

Its weights (1.8 GB) aren't in the app: download() gets them the first time, to config.MORE_MODELS.
"""
import hashlib
import os

import numpy as np

MODEL = "stem-fission-v1-Small"
URL = "https://huggingface.co/facebook/stem-fission/resolve/main/"
FILES = {   # name: (bytes, SHA-256)
    "stem-fission-v1-Small-encoder-da2aaa09.pt":
        (1612655987, "da2aaa09c546e89a4cb7329797e0dc8c7430befb42652e62fe184f6b71b3ceee"),
    "stem-fission-v1-Small-separator-967e9642.pt":
        (161745483, "967e9642af28005e741453542be00846cccb0dbd58bff67c0164514f60ebcef3"),
}
BYTES = sum(size for size, _ in FILES.values())
STEMS = ("drums", "bass", "other", "vocals")   # the order the model gives them in
SR = 44100
SIZE, FADE = 8 * SR, 8 * SR // 10   # 8 s pieces, half over each other, faded into each other over 0.8 s (Meta's "medium")


def missing(models_dir):
    """The weights not here yet."""
    return [f for f, (size, _) in FILES.items()
            if not os.path.isfile(p := os.path.join(models_dir, f)) or os.path.getsize(p) != size]


def download(models_dir, said):
    """Gets the missing weights; said(bytes so far) about once per 1 %. A stopped download carries on where it was
    (.part), and a file only gets its name once its SHA-256 is right."""
    import ssl
    import urllib.error
    import urllib.request

    import certifi   # (the packaged Python has no certificates of its own)
    todo = missing(models_dir)
    os.makedirs(models_dir, exist_ok=True)
    before = sum(size for f, (size, _) in FILES.items() if f not in todo)
    st = os.statvfs(models_dir)
    if st.f_bavail * st.f_frsize < BYTES - before + 1024 ** 3:
        raise SystemExit(f"not enough free space for Stem Fission's model ({BYTES / 1e9:.1f} GB)")
    tls = ssl.create_default_context(cafile=certifi.where())
    for name in todo:
        size, sha = FILES[name]
        part = os.path.join(models_dir, name + ".part")
        have = os.path.getsize(part) if os.path.exists(part) else 0
        if have > size:
            os.remove(part)
            have = 0
        if have < size:
            req = urllib.request.Request(URL + name, headers={"User-Agent": "PhraseDJ", **({"Range": f"bytes={have}-"} if have else {})})
            try:
                with urllib.request.urlopen(req, timeout=60, context=tls) as r:
                    if r.status != 206:   # (the whole file, not the rest of it)
                        have = 0
                    with open(part, "ab" if have else "wb") as f:
                        step = 0
                        while data := r.read(1 << 20):
                            f.write(data)
                            have += len(data)
                            if have // (BYTES // 100) != step:
                                step = have // (BYTES // 100)
                                said(before + have)
            except (urllib.error.URLError, OSError) as e:
                raise SystemExit(f"couldn't download Stem Fission's model ({getattr(e, 'reason', e)}): try again and it carries on") from e
        if have != size:
            raise SystemExit("Stem Fission's model didn't download completely: try again and it carries on")
        with open(part, "rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() != sha:
                os.remove(part)
                raise SystemExit("Stem Fission's model was damaged on the way: try again")
        os.replace(part, os.path.join(models_dir, name))
        before += size


def load(models_dir, device):
    """The encoder and the separator, on `device`."""
    import torch   # (only now: separate.py caps the GPU's memory before torch is first imported)

    from . import separator
    from .encoder import AudioEncoder, EncoderConfig
    from .separator import Separator, SeparatorConfig
    if os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") >= 24 * 1024 ** 3:
        separator.FRAMES, separator.TOKENS = 100, 25600
    dtype = torch.float32 if device == "cpu" else torch.bfloat16   # (bfloat16: what Meta runs it in on a GPU)

    def one(make, name):
        state = torch.load(os.path.join(models_dir, name), map_location="cpu", weights_only=True, mmap=True)
        with torch.device("meta"):
            model = make()
        model.load_state_dict({k: v.to(device, dtype) for k, v in state.items()}, assign=True)
        return model.eval().requires_grad_(False)

    enc, sep = FILES
    return (one(lambda: AudioEncoder(EncoderConfig(dim=1024, depth=24)), enc),
            one(lambda: Separator(SeparatorConfig(
                stems=len(STEMS), dim=384, heads=6, bands=128, spectral_dim=128, spectral_heads=4, feature_layers=25,
                strides=(1, 2, 4, 8, 8, 4, 2, 1), conv_kernel=9, value_gain=True)), sep))


def separate(x, models_dir, device, said=lambda done: None):
    """{"vocals", "drums", "bass"} in `x` (frames × 2, 44.1 kHz), each like `x`; said(0-1) after each piece. The song is
    extended by its own reflection at both ends, so every sample is in two pieces."""
    import torch
    import torch.nn.functional as F
    encoder, separator = load(models_dir, device)
    keep = [s for s in STEMS if s != "other"]   # (OTHER is what's left of the mix, in separate.py)
    index = [STEMS.index(s) for s in keep]
    n, hop = len(x), SIZE // 2
    pad = hop if n > 2 * hop else 0
    mix = np.pad(np.ascontiguousarray(x.T, np.float32), ((0, 0), (pad, pad)), mode="reflect")
    total = mix.shape[1]
    out = np.zeros((len(keep), *mix.shape), np.float32)
    weight = np.zeros(total, np.float32)
    starts = range(0, pad + n, hop)
    with torch.inference_mode():
        for i, a in enumerate(starts):
            b = min(a + SIZE, total)
            m = b - a
            piece = torch.from_numpy(mix[None, :, a:b]).to(device)
            features = encoder(piece)
            if device == "mps":
                torch.mps.empty_cache()   # (what the encoder used, before the separator needs it)
            piece = F.pad(piece, (0, SIZE - m), mode="reflect" if m > SIZE // 2 else "constant")
            y = separator(piece, features)[0, index, :, :m].float().cpu().numpy()
            if not np.isfinite(y).all():
                raise RuntimeError("Stem Fission's stems have NaN or infinity in them")
            w = np.ones(m, np.float32)
            if a > 0:
                w[:FADE] = np.linspace(0, 1, FADE, dtype=np.float32)[:m]
            if b < total:
                w[m - FADE:] = np.linspace(1, 0, FADE, dtype=np.float32)
            out[..., a:b] += y * w
            weight[a:b] += w
            said((i + 1) / len(starts))
    if device == "mps":
        del encoder, separator
        torch.mps.empty_cache()
    out /= weight
    return {s: out[i, :, pad:pad + n].T for i, s in enumerate(keep)}
