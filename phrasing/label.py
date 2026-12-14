"""Name the sections: repeat groups (internal), section types, and in/out events."""
import re
from typing import TypedDict

import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage
from scipy.spatial.distance import squareform

from segment import cosine_ssm, zscore



def norm01(x):
    x = np.asarray(x, float)
    lo, hi = np.percentile(x, [5, 95])
    return np.clip((x - lo) / (hi - lo + 1e-9), 0, 1)


def bar_series(feats):
    """0-1 per-bar activity curves used for roles and events."""
    s = {}
    if "stem_drums" in feats:  # separated stems: the real thing, not frequency-band guesses
        s["drums"], s["bass"], s["vocals"] = norm01(feats["stem_drums"]), norm01(feats["stem_bass"]), norm01(feats["stem_vocals"])
        if "loudness" in feats:
            s["energy"] = norm01(feats["loudness"])
        return s
    drum_keys = [k for k in ("kick", "snare", "hats") if k in feats]
    if drum_keys:
        s["drums"] = np.mean([norm01(feats[k]) for k in drum_keys], 0)
    elif "flux" in feats:
        s["drums"] = norm01(feats["flux"])
    if "bass" in feats:
        s["bass"] = norm01(feats["bass"])
    if "vocal" in feats:
        s["vocals"] = norm01(feats["vocal"])
    if "loudness" in feats:
        s["energy"] = norm01(feats["loudness"])
    return s


def repetition_matrix(feats, K=4, chroma_weight=2.0):
    """Bar self-similarity (timbre + weighted harmony), smoothed along diagonals over ±K bars
    so that repeated sequences (same chords in the same order) stand out."""
    parts = []
    timbre = [zscore(feats[k]) for k in ("mfcc", "bands") if k in feats]
    if timbre:
        parts.append((cosine_ssm(np.hstack(timbre)), 1.0))
    if "chroma" in feats:
        parts.append((cosine_ssm(zscore(feats["chroma"])), chroma_weight))
    S = sum(m * w for m, w in parts) / sum(w for _, w in parts)
    n = len(S)
    E, C = np.zeros_like(S), np.zeros_like(S)
    for k in range(-K + 1, K):
        a, b = max(0, -k), n - max(0, k)
        E[a:b, a:b] += S[a + k:b + k, a + k:b + k]
        C[a:b, a:b] += 1
    return E / np.maximum(C, 1)


def silhouette(D, lab):
    lab = np.asarray(lab)
    s = []
    for i in range(len(D)):
        same = lab == lab[i]
        same[i] = False
        if not same.any():
            s.append(0.0)
            continue
        a = D[i, same].mean()
        b = min(D[i, lab == other].mean() for other in set(lab) if other != lab[i])
        s.append((b - a) / max(a, b, 1e-9))
    return float(np.mean(s))


def letters(feats, bounds, max_letters=7, E=None):
    """Repeat groups (internal; shown to you as section types): pieces compared bar-by-bar in order
    on the repetition matrix, clustered, with the number of groups chosen per song by silhouette.
    Pass E (repetition_matrix(feats)) to reuse it across calls."""
    n_sec = len(bounds) - 1
    if not any(k in feats for k in ("mfcc", "bands", "chroma")) or n_sec < 3:
        return [chr(ord("A") + i) for i in range(n_sec)]
    if E is None:
        E = repetition_matrix(feats)
    blocks = list(zip(bounds, bounds[1:]))
    D = np.zeros((n_sec, n_sec))
    for i, (a, x) in enumerate(blocks):
        for j in range(i + 1, n_sec):
            c, y = blocks[j]
            L = min(x - a, y - c)
            D[i, j] = D[j, i] = 1 - float(np.diagonal(E[a:a + L, c:c + L]).mean())
    D = np.maximum(D, 0)
    Z = linkage(squareform(D, checks=False), "average")
    if max_letters < 2:
        return ["A"] * n_sec
    best = fcluster(Z, 2, "maxclust")
    score = silhouette(D, best)
    for k in range(3, min(max_letters, n_sec - 1) + 1):
        lab = fcluster(Z, k, "maxclust")
        sc = silhouette(D, lab)
        if sc > score + 0.02:  # prefer fewer letters unless clearly better
            score, best = sc, lab
    names, out = {}, []
    for i in best:
        if i not in names:
            names[i] = chr(ord("A") + len(names))
        out.append(names[i])
    return out


def merge_repeats(bounds, lets, keep=()):
    """Join neighbouring pieces with the same letter, except across bar lines in `keep` (cut points
    backed by a cue or a stem coming in/out); returns section bounds, letters, inner phrase lines."""
    sb, sl, inner = [bounds[0]], [], []
    for i, L in enumerate(lets):
        if sl and sl[-1] == L and bounds[i] not in keep:
            inner.append(bounds[i])
        else:
            if sl:
                sb.append(bounds[i])
            sl.append(L)
    sb.append(bounds[-1])
    return sb, sl, inner


class _SectionStats(TypedDict):
    energy: float
    drums: float
    slope: float
    vocals: float | None
    letter: str


def roles(bounds, lets, series):
    n_sec = len(lets)
    energy = series.get("energy", np.zeros(bounds[-1]))
    drums = series.get("drums", np.zeros(bounds[-1]))
    vocals = series.get("vocals")
    sec: list[_SectionStats] = []
    for (s, e), L in zip(zip(bounds, bounds[1:]), lets):
        en = float(energy[s:e].mean())
        slope = float(np.polyfit(np.arange(e - s), energy[s:e], 1)[0] * (e - s)) if e - s >= 3 else 0.0
        sec.append({"energy": en, "drums": float(drums[s:e].mean()), "slope": slope,
                    "vocals": float(vocals[s:e].mean()) if vocals is not None else None, "letter": L})
    med_e = float(np.median([x["energy"] for x in sec]))
    max_d = max([x["drums"] for x in sec] + [1e-9])
    med_d = float(np.median([x["drums"] for x in sec]))
    counts = {L: lets.count(L) for L in set(lets)}

    out: list[tuple[str, float]] = []
    rep = {}
    for i, x in enumerate(sec):
        # sparse = drums well below both the loudest and the typical section (songs with light drums
        # throughout, like a lot of country or folk, shouldn't read as one long breakdown)
        sparse = x["drums"] < 0.45 * max_d and x["drums"] < 0.6 * med_d
        if i == 0 and (sparse or x["energy"] < med_e or counts[x["letter"]] == 1) and n_sec > 2:
            out.append(("intro", 0.7 if sparse else 0.5))
        elif i == n_sec - 1 and (sparse or x["energy"] < med_e or counts[x["letter"]] == 1) and n_sec > 2:
            out.append(("outro", 0.7 if sparse else 0.5))
        elif sparse and 0 < i < n_sec - 1:
            out.append(("breakdown", 0.6))
        elif x["slope"] > 0.25 and i + 1 < n_sec and sec[i + 1]["energy"] > x["energy"]:
            out.append(("build", 0.5))
        else:
            pos = bounds[i] / max(1, bounds[-1])
            if counts[lets[i]] > 1:
                rep.setdefault(lets[i], []).append(i)
            out.append(("bridge", 0.35) if 0.4 < pos < 0.9 and counts[lets[i]] == 1 else ("section", 0.3))

    # repeated clusters among the remaining sections: loudest = chorus, others = verse
    if rep:
        bars = lambda L: sum(bounds[i + 1] - bounds[i] for i in rep[L])
        loud = max(rep, key=lambda L: np.mean([sec[i]["energy"] for i in rep[L]]))
        if len(rep) == 1:
            for i in rep[loud]:
                out[i] = ("main", 0.4)
        else:
            for i in rep[loud]:
                out[i] = ("chorus", 0.5)
            rest = [L for L in rep if L != loud]
            pre = [L for L in rest
                   if sum(1 for i in rep[L] if i + 1 < n_sec and lets[i + 1] == loud) >= max(2, 2 * len(rep[L]) / 3)]
            for L in pre:
                for i in rep[L]:
                    out[i] = ("pre-chorus", 0.4)
            others = [L for L in rest if L not in pre]
            if others:
                verse = max(others, key=bars)
                for i in rep[verse]:
                    out[i] = ("verse", 0.4)
    return out, sec


# Old free-text roles (from the automatic guesses and from the A/B/C era) -> (type, note).
ROLE_TYPES = {
    "intro": ("Intro", ""), "outro": ("Outro", ""), "verse": ("Verse", ""), "chorus": ("Chorus", ""),
    "bridge": ("Bridge", ""), "break": ("Break", ""), "breakdown": ("Break", ""), "instrumental": ("Instrumental", ""),
    "hook": ("Chorus", "Hook"), "pre-chorus": ("Verse", "Pre-chorus"), "post-chorus": ("Chorus", "Post-chorus"),
    "build": ("Break", "Build"), "drop": ("Chorus", "Drop"), "solo": ("Instrumental", "Solo"),
    "interlude": ("Instrumental", "Interlude"),
}
VOCAL_ON = 0.3  # mean vocal activity above which an unnamed section counts as a Verse rather than Instrumental


# a djay cue named with a section word starts that section: "Verse", "verse 1", "2 verse", "Second verse",
# "Chorus / Drums", "Break down", "Instro"... Numbers and ordinals around the word don't matter; the earliest
# section word in the name wins. Names without one ("Drums", "Vocals", a rapper's name) are plain cues.
CUE_WORDS = [
    (r"pre[\s_-]*chorus", "pre-chorus"), (r"post[\s_-]*chorus", "post-chorus"), (r"break[\s_-]*down", "breakdown"),
    (r"build[\s_-]*up|build", "build"), (r"chorus|refrain", "chorus"), (r"hook", "hook"), (r"verse|vrs", "verse"),
    (r"bridge", "bridge"), (r"intro", "intro"), (r"outro", "outro"), (r"drop", "drop"), (r"solo", "solo"),
    (r"interlude", "interlude"), (r"instrumental|instro|inst", "instrumental"), (r"break", "break"),
]
CUE_RE = re.compile(r"(?<![a-z])(?:" + "|".join(f"({w})" for w, _ in CUE_WORDS) + r")(?:e?s)?(?![a-z])")


def cue_section(name):
    """(type, note) for a cue name holding a section word, else None. "Verse 2" -> ("Verse", ""),
    "Pre chorus" -> ("Verse", "Pre-chorus"), "Drums" -> None."""
    m = CUE_RE.search(" ".join(str(name or "").lower().split()))
    if not m:
        return None
    role = CUE_WORDS[next(k for k, g in enumerate(m.groups()) if g)][1]
    return ROLE_TYPES[role]


def to_type(role, vocals=None):
    """Map a free-text role to (type, note). Unnamed roles ("main", "section") become Verse when
    there are vocals, else Instrumental. Words that aren't a type are kept as the note."""
    r = " ".join(str(role or "").split())
    key = r.lower()
    if key in ROLE_TYPES:
        return ROLE_TYPES[key]
    guess = "Verse" if vocals is None or vocals >= VOCAL_ON else "Instrumental"
    if key in ("", "main", "section"):
        return guess, ""
    for word, (t, _) in ROLE_TYPES.items():  # "Piano solo" -> Instrumental, note "Piano solo"
        if re.search(rf"\b{re.escape(word)}\b", key):
            return t, r
    return guess, r


def events(series, on=0.55, off=0.35, min_run=4):
    """Bars where drums / bass / vocals switch on or off.

    Hysteresis on a 2-bar smoothed curve, then on/off runs shorter than
    min_run bars are absorbed into their neighbours so brief fills don't count.
    """
    out = []
    for name in ("drums", "bass", "vocals"):
        x = series.get(name)
        if x is None or len(x) < 2 * min_run:
            continue
        sm = np.convolve(x, np.ones(2) / 2, mode="same")
        state = np.zeros(len(sm), bool)
        cur = sm[0] > (on + off) / 2
        for b, v in enumerate(sm):
            if not cur and v > on:
                cur = True
            elif cur and v < off:
                cur = False
            state[b] = cur
        runs = []  # [value, start, length]
        for b, v in enumerate(state):
            if runs and runs[-1][0] == v:
                runs[-1][2] += 1
            else:
                runs.append([v, b, 1])
        changed = True
        while changed and len(runs) > 1:
            changed = False
            for i, r in enumerate(runs):
                if r[2] < min_run and 0 < i < len(runs) - 1:
                    runs[i - 1][2] += r[2] + runs[i + 1][2]
                    del runs[i:i + 2]
                    changed = True
                    break
        for r in runs[1:]:
            # the 2-bar smoothing reports a change up to a bar late: put it on the bar line (from 2 bars
            # before to 1 after) where the raw level actually steps up or down the most
            lo, hi = max(1, r[1] - 2), min(len(x) - 1, r[1] + 1)
            d = np.diff(x)[lo - 1:hi] * (1 if r[0] else -1)  # d[i] = step into bar lo + i
            bar = lo + int(np.argmax(d)) if len(d) else r[1]
            out.append({"bar": int(bar), "what": name, "change": "in" if r[0] else "out"})
    return sorted(out, key=lambda e: (e["bar"], e["what"]))
