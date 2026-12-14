"""SCNet (starrytong, MIT: LICENSE here; scnet.py and separation.py adapted from ZFTurbo's Music-Source-Separation-Training,
MIT), small, trained on MUSDB18's training songs only (that repo's release v.1.0.6). Best averages its bass with
BS-RoFormer's: half a dB to a dB closer to the real bass on MUSDB18's test songs, 42 of 50 better (stembench/report.html).
"""
import os

import numpy as np

# its weights and settings (config_musdb18_scnet.yaml, saved under the model's name) in stems/models, from
# https://github.com/ZFTurbo/Music-Source-Separation-Training/releases/tag/v.1.0.6
MODEL = "scnet_checkpoint_musdb18.ckpt"


def load(models_dir, device):
    """The model on `device`, and its settings (cfg["model"]["sources"]: drums, bass, other, vocals). Best's bass
    (below) and real-time stems (live.py: SCNet) both load it so."""
    import torch   # (only now: separate.py and live.py cap the GPU's memory before torch is first imported)
    import yaml
    from .scnet import SCNet
    class Loader(yaml.SafeLoader):   # (the config writes its optimiser's betas as a Python tuple)
        pass
    Loader.add_constructor("tag:yaml.org,2002:python/tuple", lambda ld, node: tuple(ld.construct_sequence(node)))
    with open(os.path.join(models_dir, MODEL.replace(".ckpt", ".yaml"))) as f:
        cfg = yaml.load(f, Loader=Loader)
    model = SCNet(**cfg["model"])
    model.load_state_dict(torch.load(os.path.join(models_dir, MODEL), map_location="cpu", weights_only=True))
    return model.to(device).eval(), cfg


def bass(x, models_dir, device):
    """The bass in `x` (frames × 2, 44.1 kHz). 11 s pieces, 4 overlapping each spot, faded into each other (as the
    repo's own inference does it), one piece at a time on `device`."""
    import torch
    model, cfg = load(models_dir, device)
    k = cfg["model"]["sources"].index("bass")
    size = cfg["audio"]["chunk_size"]
    step = size // cfg["inference"]["num_overlap"]
    fade, border = size // 10, size - step
    window = np.ones(size, np.float32)
    window[:fade] = np.linspace(0, 1, fade)
    window[-fade:] = np.linspace(1, 0, fade)
    mix = np.ascontiguousarray(x.T, np.float32)
    n = mix.shape[1]
    if n > 2 * border:
        mix = np.pad(mix, ((0, 0), (border, border)), mode="reflect")
    out = np.zeros_like(mix)
    count = np.zeros(mix.shape[1], np.float32)
    with torch.inference_mode():
        for i in range(0, mix.shape[1], step):
            part = mix[:, i:i + size]
            m = part.shape[1]
            part = np.pad(part, ((0, 0), (0, size - m)), mode="reflect" if m > size // 2 else "constant")
            y = model(torch.from_numpy(part[None]).to(device))[0, k].float().cpu().numpy()
            w = window.copy()
            if i == 0:
                w[:fade] = 1
            if i + step >= mix.shape[1]:
                w[-fade:] = 1
            out[:, i:i + m] += y[:, :m] * w[:m]
            count[i:i + m] += w[:m]
    out /= np.maximum(count, 1e-8)
    if n > 2 * border:
        out = out[:, border:-border]
    return out.T
