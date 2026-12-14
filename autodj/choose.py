"""Auto-DJ: choose the next song from the playlist, and remember what's been played.

choose_next: among the playlist's playable, analysed tracks that haven't played this round, within the BPM
range of the current track, rank by key compatibility (Camelot), how well the phrases line up in the planned
transition, BPM closeness, then fewest plays. When everything has played, a new round starts: songs come back entering somewhere
they haven't entered at before (history in META-DATA/autodj-history.json). Each launch of the app is a new round too, and
so is a new set (no play for SET_GAP); no song comes back within SONG_GAP while another fits.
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


def load_history(path=HISTORY):
    try:
        return json.load(open(path))
    except (OSError, ValueError):
        return {"round": 1, "played": {}}


def save_history(h, path=HISTORY):
    config.require_drive()
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(h, f, indent=1)
    os.replace(tmp, path)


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


def heard_ago(rec, now_at=None, now=None):
    """Seconds since a song was last heard (None: never, or not known): by the wall clock, or (an export) by its own
    seconds."""
    if not rec:
        return None
    if now_at is not None:
        return None if rec.get("at") is None else now_at - rec["at"]
    try:
        return ((now or datetime.datetime.now()) - datetime.datetime.fromisoformat(rec["last"])).total_seconds()
    except (KeyError, ValueError, TypeError):
        return None


def recent_artists(h, now_at=None, gap=ARTIST_GAP):
    """The artist keys of songs played within `gap` seconds: by the wall clock, or (an export) by its own seconds."""
    out = set()
    now = datetime.datetime.now()
    for rec in h["played"].values():
        ago = heard_ago(rec, now_at, now) if rec.get("artists") else None
        if ago is not None and ago < gap:
            out |= set(rec["artists"])
    return out


# ---- rounds and repeats. Each time the app is opened starts a new round, so every song is new again (the user's
# choice, 2026-11-27: new_launch_round); so does a new set without a relaunch: plays with no gap of more than SET_GAP
# (play_history.GAP). Either way, no song comes back within SONG_GAP while any other fits:
# not as itself, nor as another copy of it, and whether or not it has an artist (the artist gap never sees a song
# without one: one came back after 4 minutes)
SET_GAP = 2 * 3600
SONG_GAP = 60 * 60


def new_set_round(h, now=None):
    """A new round when the last play (or the last new round) is more than SET_GAP ago. Returns True when it started
    one (the history is then to be saved)."""
    now = now or datetime.datetime.now()
    marks = [r["last"] for r in h["played"].values() if r.get("last")] + ([h["roundAt"]] if h.get("roundAt") else [])
    try:
        if not marks or (now - datetime.datetime.fromisoformat(max(marks))).total_seconds() < SET_GAP:
            return False
    except ValueError:
        return False
    h["round"] = h.get("round", 1) + 1
    h["roundAt"] = now.isoformat(timespec="seconds")
    return True


def new_launch_round(h, launch):
    """A new round when the app was opened since the last pick (launch: the page's window.__LAUNCH, one per launch).
    Returns True when it started one (the history is then to be saved)."""
    if not launch or h.get("launch") == launch:
        return False
    h["launch"] = launch
    h["round"] = h.get("round", 1) + 1
    h["roundAt"] = datetime.datetime.now().isoformat(timespec="seconds")
    return True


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


def choose_next(current, candidates, h, params, key_of=lambda t: None, recent=frozenset(), resolve=None):
    """current: planner.Track; candidates: {uuid: track}; resolve optionally loads real analysis from track metadata.
    recent: artist keys heard within
    ARTIST_GAP. Returns (track, plan) or None. In order, the first that fits:
      a song not played this round nor within SONG_GAP, by an artist not heard recently (the tempo range widened ×1.5,
      ×2), then any artist but the one playing now; then the same with the tempo range widened further (×3, ×4, up to 20%):
      a bigger tempo change rather than a repeat
      played before, the one heard longest ago (a copy's plays count; the tempo range up to ×6): not within
      SONG_GAP, then any
      last resort: the closest tempo, with a clean swap on the next line (planner.fallback): the set never stops
    A new round starts once every song has played (or with a new set: new_set_round). The key is never a requirement
    (only a preference in the ranking), so the tempo is what gets relaxed. A slight, random pull toward faster songs
    grows as the songs near the current tempo run out, so a long set drifts up rather than stalling."""
    artists_recent = recent
    p = {**planner.DEFAULTS, **(params or {})}
    bpm_range = p["bpmRange"]
    rnd = h.get("round", 1)
    import mashup   # (here, not at the top: mashup imports this module)
    # never the playing song again, in any version (its acapella, a remix named the same: mashup.same_song)
    others = {u: t for u, t in candidates.items() if u != current.uuid and not mashup.same_song(t, current)}
    # (a copy of a song counts as that song: the library holds some songs twice or more, under another artist
    # spelling or none ("God Lives Through" ×2, "Rap Ambush" by DOOM / MF DOOM, "You're Just What I Need" ×2): same
    # name, same artist or tempo)
    by_name, names, cp = {}, {}, {}
    for t in candidates.values():
        names[t.uuid] = n = mashup.song_name(t)
        by_name.setdefault(n, []).append(t)

    def copies(t):   # (once per song: ago() and done() ask for every candidate, often more than once)
        if t.uuid not in cp:
            cp[t.uuid] = [c for c in by_name.get(names[t.uuid], ()) if c is t or copy_of(t, c)]
        return cp[t.uuid]
    done = lambda t: any((h["played"].get(c.uuid) or {}).get("lastRound", 0) >= rnd for c in copies(t))
    # how long ago the song (or a copy of it) was last heard; never: None
    now_at, now = (p.get("setNow") if p.get("session") else None), datetime.datetime.now()
    def ago(t):
        a = [x for x in (heard_ago(h["played"].get(c.uuid), now_at, now) for c in copies(t)) if x is not None]
        return min(a) if a else None
    ago_of = {u: ago(t) for u, t in others.items()}
    recent = {u for u, a in ago_of.items() if a is not None and a < SONG_GAP}
    unplayed = {u: t for u, t in others.items() if not done(t)}
    if not unplayed:  # everything has played this round: start a new one
        h["round"] = rnd + 1
        unplayed = dict(others)
    fresh = {u: t for u, t in unplayed.items() if u not in recent}   # (not heard within SONG_GAP either)
    rested = {u: t for u, t in others.items() if u not in recent}
    near = sum(planner.tempo_mul(t.bpm, current.bpm, bpm_range) is not None for t in fresh.values())
    p["bpmDrift"] = (0.005 + 0.025 * max(0.0, 1 - near / 12)) * random.random()
    artist_gap = p.get("artistGap")
    off = artist_gap is not None and float(artist_gap) == 0   # (the setting at 0: artists don't count)
    now_keys = set() if off else artist_keys(current.artist)
    ok = lambda keys: (lambda t: not same_artist(artist_keys(t.artist), keys))
    rest, near_t, far_t, any_t = ok(set(artists_recent) | now_keys), (1, 1.5, 2), (3, 4), (1, 1.5, 2, 3, 4, 6)
    # in order: a new song (an artist not heard lately, then any but the one playing), close in tempo, then further
    # (a bigger tempo change rather than a repeat); then a song heard before, the one heard longest ago: one not heard
    # within SONG_GAP, then any
    plans = {}   # uuid -> plan (or None): a plan doesn't depend on the tempo range, so each widening re-ranks, not re-plans
    for pool, keep, widen in ((fresh, rest, near_t), (fresh, ok(now_keys), near_t), (fresh, rest, far_t), (fresh, ok(now_keys), far_t),
                              (rested, rest, any_t), (rested, ok(now_keys), any_t), (others, lambda t: True, any_t)):
        cands = {u: t for u, t in pool.items() if keep(t)}
        if not cands:
            continue
        heard = pool is not fresh
        for w in widen:
            age_order = (lambda t: -(ago_of[t.uuid] if ago_of[t.uuid] is not None else float("inf"))) if heard else (lambda t: 0)
            ranked = _rank(current, cands, h, {**p, "bpmRange": bpm_range * w}, key_of, plans, resolve, age_order)
            if heard:   # a song played before: the one heard longest ago (or never), so two songs don't take turns
                ranked = [((-(ago_of[t.uuid] if ago_of[t.uuid] is not None else float("inf")),) + k, t, pl) for k, t, pl in ranked]
            if ranked:
                ranked.sort(key=lambda x: x[0])
                # about as good: no more silent bars, a key match at most half a step worse, the phrases nearly as
                # well lined up (a song heard before: only the one heard longest ago)
                k = (lambda a, b: a == b) if heard else \
                    (lambda a, b: b[0] == a[0] and b[1] <= a[1] + 0.5 and b[2][0] <= a[2][0] + 2)
                pick = varied(ranked, k)
                return pick[1], pick[2]
    # nothing fits musically (no phrase line left from here, or every song too far in tempo): the closest tempo,
    # unplayed first, with a clean swap
    pool = fresh or rested or others
    if not pool:
        return None
    def dist(t):
        mul = planner.tempo_mul(t.bpm, current.bpm, 10)
        return abs(t.bpm / (mul * current.bpm) - 1), (h["played"].get(t.uuid) or {}).get("plays", 0)
    for t in sorted(pool.values(), key=dist):
        t = resolve(t) if resolve else t
        if t is None:
            continue
        mul = planner.tempo_mul(t.bpm, current.bpm, 10)
        pl = planner.fallback(current, t, {**p, "mul": mul, "oKey": key_of(current), "iKey": key_of(t)})
        if pl:
            return t, pl
    return None


def _rank(current, pool, h, p, key_of, plans, resolve=None, age_order=lambda t: 0):
    ranked = []
    tracks = list(pool.values())
    if resolve:
        # Every song stays eligible. Try the best metadata matches first and stop after five usable plans;
        # failures keep searching, rather than making a cold Music library decode all its songs at once.
        random.shuffle(tracks)
        def priority(t):
            mul = planner.tempo_mul(t.bpm, current.bpm, 10)
            return (age_order(t), key_score(key_of(current), key_of(t)),
                    abs(t.bpm / (mul * current.bpm) - 1), (h["played"].get(t.uuid) or {}).get("plays", 0))
        tracks.sort(key=priority)
    for t in tracks:
        u = t.uuid
        mul = planner.tempo_mul(t.bpm, current.bpm, p["bpmRange"])   # half / double tempo too
        if mul is None:
            continue
        if resolve:
            t = resolve(t)
            if t is None:
                continue
            # The library tempo is a hint. Match the actual grid before scheduling a transition.
            mul = planner.tempo_mul(t.bpm, current.bpm, p["bpmRange"])
            if mul is None:
                continue
        ratio = t.bpm / (mul * current.bpm)
        # keys: the planner may shift the incoming song (or the outgoing one's music) within the key range
        if u not in plans:
            plans[u] = planner.plan(current, t, {**p, "mul": mul, "oKey": key_of(current), "iKey": key_of(t)}, used_entries(t, h))
        pl = plans[u]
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
        if resolve and len(ranked) >= 5 and any(not (pl.get("audible") or {}).get("silentBars") for _, _, pl in ranked):
            break
    return ranked
