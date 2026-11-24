"""Auto-DJ: choose the next song from the playlist, and remember what's been played.

choose_next: among the playlist's tracks with stems ready that haven't played this round, within the BPM
range of the current track, rank by key compatibility (Camelot), how well the phrases line up in the planned
transition, BPM closeness, then fewest plays. When everything has played, a new round starts: songs come back entering somewhere
they haven't entered at before (history in META-DATA/autodj-history.json).
"""
import datetime
import random
import json
import os
import re
import unicodedata

import config
import planner

HISTORY = os.path.join(config.META_ROOT, "autodj-history.json")


from planner import CAM, camelot, key_score  # noqa: E402,F401 - the key helpers live with the planner


def load_history():
    try:
        return json.load(open(HISTORY))
    except (OSError, ValueError):
        return {"round": 1, "played": {}}


def save_history(h):
    config.require_drive()
    tmp = HISTORY + ".tmp"
    with open(tmp, "w") as f:
        json.dump(h, f, indent=1)
    os.replace(tmp, HISTORY)


def record_play(h, uuid, entry_bar, exit_bar, artist=None, at=None):
    """A song played: when (wall clock; `at`: an export's own seconds), where it came in, and its artists (loose keys,
    for ARTIST_GAP). h["seq"] counts plays (MASHUP's rounds, per playlist, count by it)."""
    rec = h["played"].setdefault(uuid, {"plays": 0, "entries": [], "lastRound": 0})
    rec["plays"] += 1
    rec["entries"].append(entry_bar)
    rec["lastRound"] = h.get("round", 1)
    rec["last"] = datetime.datetime.now().isoformat(timespec="seconds")
    h["seq"] = h.get("seq", 0) + 1
    rec["lastSeq"] = h["seq"]
    if artist:
        rec["artists"] = sorted(artist_keys(artist))
    if at is not None:
        rec["at"] = float(at)
    rec.setdefault("exits", []).append(exit_bar)


# ---- artists: no song by an artist heard in the last ARTIST_GAP seconds. Names match loosely: case, accents and
# punctuation don't count, nor a leading "The" / "A" / "An" ("A Tribe Called Quest" = "Tribe Called Quest" =
# "tribe called quest", "Jay Z" = "JAY-Z"); collaborations count each artist ("Jay Z feat. Kanye West", "A & B",
# "A x B", "A vs B", "A, B"); and a name inside a longer one matches (5 letters or more: "Tribe Called Quest" in
# "A Tribe Called Quest & De La Soul")
ARTIST_GAP = 60 * 60
_SPLIT = re.compile(r"\s*(?:,|;|&|\+|/|\bfeat\b\.?|\bft\b\.?|\bfeaturing\b|\bwith\b|\bvs\b\.?|\bversus\b|\bx\b|\band\b|\bmeets\b)\s*")


def artist_keys(name):
    s = unicodedata.normalize("NFKD", str(name or "")).encode("ascii", "ignore").decode().lower()
    s = re.sub(r"[\(\[].*?[\)\]]", lambda m: " " + m.group(0)[1:-1] + " ", s)   # "(feat. X)" → feat. X
    keys = set()
    for part in _SPLIT.split(s):
        part = re.sub(r"^\s*(the|a|an)\s+", "", part.strip())
        k = re.sub(r"[^a-z0-9]", "", part)
        if len(k) >= 2:
            keys.add(k)
    return keys


def same_artist(a, b):
    """Any shared artist between two sets of keys (equal, or one inside the other at 5+ letters)."""
    return any(x == y or (min(len(x), len(y)) >= 5 and (x in y or y in x)) for x in a for y in b)


def blocked_artists(h, params, now_at=None):
    """The artists not to play now, by the setting params["artistGap"] (seconds; None: ARTIST_GAP): 0 off; below 0
    "never": every artist heard since the playlist started over (AUTO-MODE's round; MASHUP's, the older of its two
    playlists' rounds), so none comes back before the others have had their turn."""
    g = params.get("artistGap")
    g = ARTIST_GAP if g is None else float(g)
    if g == 0:
        return set()
    if g > 0:
        return recent_artists(h, now_at, g)
    since = min(h["since"].values()) if h.get("since") else None
    out = set()
    for rec in h["played"].values():
        if rec.get("artists") and (rec.get("lastSeq", 0) > since if since is not None else rec.get("lastRound", 0) >= h.get("round", 1)):
            out |= set(rec["artists"])
    return out


def recent_artists(h, now_at=None, gap=ARTIST_GAP):
    """The artist keys of songs played within `gap` seconds: by the wall clock, or (an export) by its own seconds."""
    out = set()
    now = datetime.datetime.now()
    for rec in h["played"].values():
        if not rec.get("artists"):
            continue
        if now_at is not None:
            if rec.get("at") is None or now_at - rec["at"] >= gap:
                continue
        else:
            try:
                if (now - datetime.datetime.fromisoformat(rec["last"])).total_seconds() >= gap:
                    continue
            except (KeyError, ValueError):
                continue
        out |= set(rec["artists"])
    return out


def used_entries(track, h):
    """The bars a song has come in at before (the planner prefers somewhere new)."""
    return set((h["played"].get(track.uuid) or {}).get("entries", []))


def varied(ranked, close):
    """One of the best few, not always the very best (sets and exports would otherwise come out much the same): among
    the top four that `close(best_key, key)` calls about as good, weighted 8 : 4 : 2 : 1 toward the best. `ranked`:
    sorted (key, track, plan)."""
    best = ranked[0][0]
    pool = [r for r in ranked[:4] if close(best, r[0])]
    return random.choices(pool, weights=[8, 4, 2, 1][:len(pool)])[0]


def copy_of(a, b):
    """Two library entries of one recording: the same title (versions taken off), and the same artist (loosely) or
    one missing, or a tempo within 2% (a cover at another tempo is a song of its own)."""
    import mashup
    na = mashup.song_name(a)
    if not na or na != mashup.song_name(b):
        return False
    ka, kb = artist_keys(a.artist), artist_keys(b.artist)
    return not ka or not kb or same_artist(ka, kb) or (a.bpm and b.bpm and abs(a.bpm / b.bpm - 1) <= 0.02)


def choose_next(current, candidates, h, params, key_of=lambda t: None, recent=frozenset()):
    """current: planner.Track; candidates: {uuid: planner.Track} (stems ready); recent: artist keys heard within
    ARTIST_GAP. Returns (track, plan) or None. In order, the first that fits:
      a song not played this round, by an artist not heard recently (the tempo range widened ×1.5, ×2 before giving up)
      not played this round, any artist but the one playing now
      played before (the one heard longest ago), by an artist not heard recently
      anything, the tempo range widened further (×3, ×4, ×6)
      last resort: the closest tempo, with a clean swap on the next line (planner.fallback): the set never stops
    A new round starts only once every song has played. The key is never a requirement (only a preference in the
    ranking), so the tempo is what gets relaxed. A slight, random pull toward faster songs grows as the songs near the
    current tempo run out, so a long set drifts up rather than stalling."""
    p = {**planner.DEFAULTS, **(params or {})}
    rnd = h.get("round", 1)
    import mashup   # (here, not at the top: mashup imports this module)
    # never the playing song again, in any version (its acapella, a remix named the same: mashup.same_song)
    others = {u: t for u, t in candidates.items() if u != current.uuid and not mashup.same_song(t, current)}
    # (a copy of a song played this round counts as played: the library holds some songs twice or more, under another
    # artist spelling or none ("God Lives Through" ×2, "Rap Ambush" by DOOM / MF DOOM): same name, same artist or tempo)
    done = {}
    for u, t in candidates.items():
        if (h["played"].get(u) or {}).get("lastRound", 0) >= rnd:
            done.setdefault(mashup.song_name(t), []).append(t)
    fresh = {u: t for u, t in others.items() if (h["played"].get(u) or {}).get("lastRound", 0) < rnd
             and not any(copy_of(t, d) for d in done.get(mashup.song_name(t), ()))}
    if not fresh:  # everything has played this round: start a new one
        h["round"] = rnd + 1
        fresh = dict(others)
    near = sum(planner.tempo_mul(t.bpm, current.bpm, p["bpmRange"]) is not None for t in fresh.values())
    p["bpmDrift"] = (0.005 + 0.025 * max(0.0, 1 - near / 12)) * random.random()
    off = p.get("artistGap") is not None and float(p["artistGap"]) == 0   # (the setting at 0: artists don't count)
    now_keys = set() if off else artist_keys(current.artist)
    ok = lambda keys: (lambda t: not same_artist(artist_keys(t.artist), keys))
    for pool, keep, widen in ((fresh, ok(set(recent) | now_keys), (1, 1.5, 2)), (fresh, ok(now_keys), (1, 1.5, 2)),
                              (others, ok(set(recent) | now_keys), (1,)), (others, lambda t: True, (1, 1.5, 2, 3, 4, 6))):
        cands = {u: t for u, t in pool.items() if keep(t)}
        for w in widen:
            ranked = _rank(current, cands, h, {**p, "bpmRange": p["bpmRange"] * w}, key_of)
            if pool is others:   # a song played before: the one heard longest ago, so two songs don't take turns
                ranked = [((((h["played"].get(t.uuid) or {}).get("last") or ""),) + k, t, pl) for k, t, pl in ranked]
            if ranked:
                ranked.sort(key=lambda x: x[0])
                # about as good: no more silent bars, a key match at most half a step worse, the phrases nearly as
                # well lined up (a song heard before: only the one heard longest ago)
                k = (lambda a, b: a == b) if pool is others else \
                    (lambda a, b: b[0] == a[0] and b[1] <= a[1] + 0.5 and b[2][0] <= a[2][0] + 2)
                pick = varied(ranked, k)
                return pick[1], pick[2]
    # nothing fits musically (no phrase line left from here, or every song too far in tempo): the closest tempo,
    # unplayed first, with a clean swap
    pool = fresh or others
    if not pool:
        return None
    def dist(t):
        mul = planner.tempo_mul(t.bpm, current.bpm, 10)
        return abs(t.bpm / (mul * current.bpm) - 1), (h["played"].get(t.uuid) or {}).get("plays", 0)
    for t in sorted(pool.values(), key=dist)[:5]:
        mul = planner.tempo_mul(t.bpm, current.bpm, 10)
        pl = planner.fallback(current, t, {**p, "mul": mul, "oKey": key_of(current), "iKey": key_of(t)})
        if pl:
            return t, pl
    return None


def _rank(current, pool, h, p, key_of):
    ranked = []
    for u, t in pool.items():
        mul = planner.tempo_mul(t.bpm, current.bpm, p["bpmRange"])   # half / double tempo too
        if mul is None:
            continue
        ratio = t.bpm / (mul * current.bpm)
        # keys: the planner may shift the incoming song (or the outgoing one's music) within the key range
        pl = planner.plan(current, t, {**p, "mul": mul, "oKey": key_of(current), "iKey": key_of(t)}, used_entries(t, h))
        if not pl:
            continue
        # how well the phrases line up (Verse/Chorus phrase lines missed, Intro/Outro needed), then a stem blend
        # over a plain swap
        a = pl["align"]
        fit = (a["points"] - a["matched"] + (8 if pl.get("relaxed") else 0), 0 if pl["style"] in "AB" else 1)
        plays = (h["played"].get(u) or {}).get("plays", 0)
        # key match after any shift, plus a little for each semitone shifted: a song already in key beats one
        # that needs shifting, which beats one that clashes
        k = pl.get("key") or {}
        moved = abs(k.get("in") or 0) + abs((k.get("outMusic") or 0) - int(((p.get("oShift") or {}).get("music")) or 0)) * (k.get("outMusic") is not None)
        ks = (k["score"] if k.get("score") is not None else key_score(key_of(current), key_of(t))) + 0.25 * moved
        # a transition that leaves the mix near silent loses to any that doesn't, whatever the key or phrasing;
        # quiet bars count against the fit
        au = pl.get("audible") or {}
        fit = (fit[0] + au.get("quietBars", 0), fit[1])
        drift = p.get("bpmDrift") or 0   # (a slight pull toward faster songs: see choose_next)
        ranked.append(((au.get("silentBars", 0), ks, fit, round(abs(ratio - 1 - drift) * 100) + (2 if mul != 1 else 0), plays), t, pl))   # (same tempo first, by a little)
    return ranked
