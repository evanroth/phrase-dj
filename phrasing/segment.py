"""Find section boundaries on the bar grid.

1. Novelty: how much the music changes at each bar line, from self-similarity
   (timbre + harmony, Foote checkerboard kernels at 4/8/16 bars) and from
   step changes in loudness and drum activity.
2. Phrase phase: which bar offset (0-7) the 8-bar phrase grid starts on.
3. Dynamic programming: choose boundaries that follow strong novelty while
   preferring section lengths of 4/8/16/32 bars on the phrase grid.
"""
import numpy as np

# section length -> cost. Musical lengths are free; odd lengths cost more.
LEN_COST = {4: 0.0, 8: 0.0, 16: 0.0, 32: 0.0, 12: 0.12, 24: 0.12, 48: 0.15, 64: 0.15, 2: 0.45, 6: 0.35}
EDGE_COST, IRREGULAR_COST, MAX_LEN = 0.25, 0.8, 64


def zscore(a):
    a = np.asarray(a, float)
    a = a[:, None] if a.ndim == 1 else a
    s = a.std(0)
    s[s < 1e-9] = 1.0
    return (a - a.mean(0)) / s


def cosine_ssm(X):
    Xn = X / (np.linalg.norm(X, axis=1, keepdims=True) + 1e-9)
    return Xn @ Xn.T


def foote(S, L):
    """Checkerboard novelty; value b = change at the bar line before bar b (b = 0..n)."""
    n = len(S)
    L = max(1, min(L, n // 2))
    i = np.arange(-L, L) + 0.5
    w = np.exp(-0.5 * (i / (0.5 * L)) ** 2)
    sign = np.where(i < 0, -1.0, 1.0)
    K = np.outer(w * sign, w * sign)
    Sp = np.pad(S, L, mode="reflect")
    nov = np.array([np.sum(K * Sp[b:b + 2 * L, b:b + 2 * L]) for b in range(n + 1)])
    nov = np.maximum(nov, 0)
    return nov / (nov.max() + 1e-9)


def step_change(x, L):
    """|mean of next L bars - mean of previous L bars| at each bar line."""
    x = np.asarray(x, float)
    n = len(x)
    c = np.zeros(n + 1)
    cs = np.concatenate([[0], np.cumsum(x)])
    for b in range(1, n):
        a0, b1 = max(0, b - L), min(n, b + L)
        c[b] = abs((cs[b1] - cs[b]) / (b1 - b) - (cs[b] - cs[a0]) / (b - a0))
    return c / (c.max() + 1e-9)


STEM_NOVELTY = False  # stem step-changes in boundary detection: enable only if evaluate.py shows a gain


def novelty(feats, use_stems=None):
    n = len(next(iter(feats.values())))
    groups = []
    timbre = [feats[k] for k in ("mfcc", "bands") if k in feats]
    if timbre:
        groups.append((cosine_ssm(zscore(np.hstack([zscore(t) for t in timbre]))), 1.0))
    if "chroma" in feats:
        groups.append((cosine_ssm(zscore(feats["chroma"])), 1.0))
    ssm_nov = np.zeros(n + 1)
    for S, w in groups:
        ssm_nov += w * np.mean([foote(S, L) for L in (4, 8, 16) if L <= n // 2] or [np.zeros(n + 1)], axis=0)
    if groups:
        ssm_nov /= sum(w for _, w in groups)

    steps = []
    keys = ["loudness", "kick", "snare", "hats", "bass", "vocal", "flux", "hits"]
    if (STEM_NOVELTY if use_stems is None else use_stems):
        keys += ["stem_vocals", "stem_drums", "stem_bass", "stem_other"]
    for k in keys:
        if k in feats:
            x = zscore(feats[k])[:, 0]
            steps.append(0.5 * step_change(x, 2) + 0.5 * step_change(x, 4))
    step_nov = np.mean(steps, axis=0) if steps else np.zeros(n + 1)
    step_nov /= step_nov.max() + 1e-9

    nov = 0.55 * ssm_nov + 0.45 * step_nov if groups else step_nov
    nov[0] = nov[n] = 0
    return nov / (nov.max() + 1e-9)


def phrase_phase(nov):
    """Offset o (0-7) whose bar lines o, o+8, o+16... carry the most novelty, and a 0-1 confidence."""
    n = len(nov) - 1
    inner = np.arange(1, n)
    if n < 16:
        return 0, 0.0
    scores = np.array([nov[inner[(inner - o) % 8 == 0]].mean() if np.any((inner - o) % 8 == 0) else 0 for o in range(8)])
    o = int(np.argmax(scores))
    others = np.delete(scores, o)
    conf = float(np.clip((scores[o] - others.mean()) / (others.std() + 1e-9) / 3, 0, 1))
    return o, conf


def grid_bonus(b, o):
    d = (b - o) % 16
    return 1.0 if d == 0 else 0.7 if d == 8 else 0.35 if d % 4 == 0 else 0.0


def segment(nov, o, conf, alpha=0.5, phase_weight=0.45, gain=None):  # tuned with evaluate.py --sweep
    """Best boundary set (bar indices incl. 0 and n) under novelty + grid prior, or under a
    precomputed per-bar-line `gain` (boundaries.gain: novelty, grid, cues, stem events)."""
    n = len(nov) - 1
    if n < 4:
        return [0, n]
    if gain is None:
        pw = phase_weight * (0.35 + 0.65 * conf)
        gain = np.array([nov[b] + pw * grid_bonus(b, o) - alpha for b in range(n + 1)])
    best = np.full(n + 1, -np.inf)
    prev = np.zeros(n + 1, int)
    best[0] = 0.0
    for e in range(1, n + 1):
        for L in range(1, min(MAX_LEN, e) + 1):
            s = e - L
            if best[s] == -np.inf:
                continue
            if L in LEN_COST:
                cost = LEN_COST[L]
            elif s == 0 or e == n:
                cost = EDGE_COST
            else:
                cost = IRREGULAR_COST
            v = best[s] - cost + (gain[e] if e < n else 0.0)
            if v > best[e]:
                best[e], prev[e] = v, s
    bounds, e = [n], n
    while e > 0:
        e = prev[e]
        bounds.append(e)
    return [int(b) for b in bounds[::-1]]


def phrases(bounds, o):
    """4-bar phrase lines inside each section, aligned to the section start."""
    out = []
    for s, e in zip(bounds, bounds[1:]):
        b = s
        while b < e:
            out.append(b)
            b += 4
    return out
