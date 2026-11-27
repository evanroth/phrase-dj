"""Shared setup for the calibration experiments. Run them from the repository root with the benchmark Python, after the
benchmark runs (gridbench/eval_grid.py run --method ...) have written work/grid-bench/results_*.jsonl.

Songs split in two by a hash of their djay id: anything calibrated (like the shift below) is measured on `train` and
reported on `test`, so a number here is never fitted to the songs it's scored on."""
import hashlib
import json
import os
import sys
import warnings

warnings.filterwarnings("ignore")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path[:0] = [os.path.join(ROOT, "gridbench"), os.path.join(ROOT, "phrasing"), ROOT]

import numpy as np  # noqa: E402
from scipy.signal import savgol_filter  # noqa: E402

import estimate_worker as ew  # noqa: E402
import eval_grid as e  # noqa: E402
import grid_report as gr  # noqa: E402

truth = e.truth_all()


def load(method):
    """{djay id: result} for a benchmark method, songs with a usable grid only."""
    path = os.path.join(ROOT, "work", "grid-bench", f"results_{method}.jsonl")
    return {r["uuid"]: r for r in map(json.loads, open(path)) if r["uuid"] in truth and "error" not in r and len(r["beats"]) >= 36}


def offsets(u, beats, within=.035):
    """Each of djay's beats: the signed distance to the method's nearest beat (s), where that's under `within`."""
    rb, eb = np.array(truth[u]["beats"]), np.array(beats)
    j = np.clip(np.searchsorted(eb, rb), 1, len(eb) - 1)
    o = np.where(np.abs(eb[j] - rb) < np.abs(eb[j - 1] - rb), eb[j] - rb, eb[j - 1] - rb)
    return o[np.abs(o) < within]


def in_train(u):
    return int(hashlib.md5(u.encode()).hexdigest(), 16) % 2 == 0


def shifted(r, shift, window=9):
    """A grid's beats moved `shift` s earlier and smoothed with a `window`-beat quadratic fit (0: not smoothed)."""
    b = np.array(r["beats"]) - shift
    if window:
        b = savgol_filter(b, window, 2)
    return {**r, "beats": [float(x) for x in b]}


P = load("phrase")   # the estimate the app made before (Beat This! final0, bars, folded tempo)
G = {u: {**r, **ew.fold_tempo(r)} for u, r in load("beatgrid-variable").items()}   # beatgrid, tempo folded like Phrase
common = sorted(u for u in set(P) & set(G) if gr.genre_of(truth[u]) != "A cappella / spoken")
train = [u for u in common if in_train(u)]
test = [u for u in common if not in_train(u)]
moves = {u for u in test if gr.drift(truth[u]["beats"]) > 1.03}
SHIFT = float(np.nanmedian([np.median(o) for o in (offsets(u, P[u]["beats"]) for u in train) if len(o) > 20]))


def table(variants, groups=None):
    """One line per variant: the median share of djay's beats within 15 and 30 ms, and downbeats right, per group."""
    groups = groups or {"all": test, "steady": [u for u in test if u not in moves], "tempo moves >3%": sorted(moves)}
    print("variant | " + " | ".join(f"{g} ({len(us)}): ±15 / ±30 / downbeats" for g, us in groups.items()))
    for name, f in variants.items():
        cells = []
        for us in groups.values():
            xs = [e.score(truth[u], f(u)) for u in us]
            cells.append(f"{np.median([x['beat15'] for x in xs]):.1%} / {np.median([x['beat30'] for x in xs]):.1%} / "
                         f"{np.mean([bool(x['phaseOK']) for x in xs]):.1%}")
        print(f"{name} | " + " | ".join(cells))
