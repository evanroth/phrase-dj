#!/usr/bin/env python3
"""Auto-DJ helper process for phrasedj_server.py (runs in the phrasing venv: numpy/scipy).

Reads one JSON request per line on stdin, answers one JSON line on stdout. Keeps analysed tracks in memory
(re-analysed when their sections, grid or stems change).
  {"cmd": "next", "tracks": {uuid: {title, artist, bpm, key, paths}}, "current": uuid|null, "params": {...}}
      params.force: a uuid: plan the transition into that song (picked by hand) instead of choosing one
      params.hurry: true (NEXT pressed): the transition starts as soon as a phrase allows after minBar, and is short
      params.session: an export's id: its own in-memory history (params.plays: [{uuid, entry, exit}] since last time)
      -> {"next": uuid, "plan": {...}} | {"error": ...}     (current null: picks an opener)
  {"cmd": "track", "uuid": uuid} -> beats, downbeat, bars, sections, vocal phrases, phrase lines for the page
  {"cmd": "played", "uuid": uuid, "entry": bar, "exit": bar} -> {"ok": true}   (META-DATA/autodj-history.json)
  {"cmd": "mashup", "what": "open"|"vocal"|"beat", "insts": [uuid...], "vocs": [uuid...], "keys": {...}, "state": {...},
   "params": {...}, "skip": [uuid...], "force": uuid|null}   (MASHUP: see mashup.py)
      open  -> {"inst", "voc", "instShift", "instEntry", "tempo"}
      vocal / beat -> {"next": uuid, "plan": {...}} | {"error": ...}
  {"cmd": "mashplayed", "uuid", "entry", "exit"} -> {"ok": true}   (META-DATA/mashup-history.json)
"""
import base64
import bisect
import glob
import json
import os
import pickle
import random
import sys
import time
import traceback
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "phrasing"))
sys.path.insert(0, HERE)
import analyze  # noqa: E402
import choose  # noqa: E402
import config  # noqa: E402
import mashup  # noqa: E402
import planner  # noqa: E402
import phrase_grids  # noqa: E402
import track as tr  # noqa: E402

CACHE = {}
SESSIONS = {}  # an export's own play history (in memory): it mustn't change what the live Auto-DJ has played


_DJAY_DB = [None]


def _djay_changed():
    """djay's library was saved since we copied it (a cue renamed, a grid edited): read a fresh copy."""
    st = max((os.path.getmtime(p) for p in glob.glob(os.path.join(tr.dx.LIB, "MediaLibrary.db*"))), default=0)
    if _DJAY_DB[0] is not None and st != _DJAY_DB[0]:
        tr.reset_db()
    _DJAY_DB[0] = st
    return st


def _stamp(uuid):
    # (your edits, colours and stems; Phrase DJ's estimate, and whether it or djay's grid wins: Settings ▸ Library)
    paths = [os.path.join(config.EDITS_DIR, f"{uuid}.json"), os.path.join(config.COLORS_DIR, f"{uuid}.json"), os.path.join(config.GRID_DIR, f"{uuid}.json"),
             os.path.join(config.STEMS_META, uuid, "meta.json"), os.path.join(phrase_grids.DIR, f"{uuid}.json")]
    _djay_changed()
    try:   # your cues (named ones are section starts) and djay grid edits
        ud = tr.dx.get(tr.db(), "mediaItemUserData", uuid) or {}
        mine = json.dumps([ud.get("cuePoints"), ud.get("beatGridEdits")], sort_keys=True, default=str)
    except Exception:  # noqa: BLE001
        mine = ""
    # djay's own analysis (its beat grid, BPM, key): a song djay analysed again is analysed again here
    paths += glob.glob(os.path.join(tr.dx.META, "*", uuid + ".djayMetadata"))[:1]
    return tuple(os.path.getmtime(p) if os.path.exists(p) else 0 for p in paths) + (mine, config.grids().get("useDjay", True))


def _djay_extras(uuid):
    """Hot cues and key from djay's library (read-only copy), for the deck header."""
    try:
        item = tr.dx.get(tr.db(), "mediaItems", uuid) or {}
        ud = tr.dx.get(tr.db(), "mediaItemUserData", uuid) or {}
        cues = [c for c in map(tr.dx.clean_cue, ud.get("cuePoints", [])) if c and c.get("hotcue")]
        key = item.get("musicalKeySignatureIndex")
        if key is None:   # djay's analysis has it when the track record doesn't (as the server's library does)
            key = (tr.dx.get(tr.db(), "mediaItemAnalyzedData", uuid) or {}).get("keySignatureIndex")
        return {"cues": cues, "keyIndex": key}
    except Exception:  # noqa: BLE001 - the deck works without them
        return {"cues": [], "keyIndex": None}


def vocal_activity(uuid, t):
    """Per bar, the share of the vocal stem's waveform that shows (its envelope, META-DATA/stems/<uuid>/peaks.json, at
    least planner.SUNG_LEVEL of full scale), or None without one."""
    try:
        with open(os.path.join(config.STEMS_META, uuid, "peaks.json")) as f:
            pk = json.load(f)
        v, rate = base64.b64decode(pk["stems"]["vocals"]["max"]), float(pk["rate"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    on = planner.SUNG_LEVEL * 255
    out = []
    for a, b in zip(t["barStarts"], t["barEnds"]):
        seg = v[max(0, int(a * rate)):max(0, int(b * rate))]
        out.append(sum(1 for x in seg if x >= on) / len(seg) if seg else 0.0)
    return out


def bar_gaps(uuid, t):
    """Per bar, the longest moment (seconds) where the song is near silent (below planner.GAP_LEVEL of full scale): a
    stop or a choppy break that bar loudness averages away. {"all": the whole song, "V" / "D" / "B": each stem group
    alone (B: other + bass)}, or None without stems."""
    try:
        with open(os.path.join(config.STEMS_META, uuid, "peaks.json")) as f:
            pk = json.load(f)
        rate = float(pk["rate"])
        env = {n: base64.b64decode(pk["stems"][n]["rms"]) for n in pk["stems"]}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    n = min(len(e) for e in env.values())
    floor = (planner.GAP_LEVEL * 255) ** 2
    groups = {"all": list(env), "V": ["vocals"], "D": ["drums"], "B": [x for x in ("other", "bass") if x in env]}
    out = {}
    for g, names in groups.items():
        es = [env[x] for x in names if x in env]
        if not es:
            continue
        quiet = [sum(e[i] * e[i] for e in es) < floor for i in range(n)]
        row = []
        for a, b in zip(t["barStarts"], t["barEnds"]):
            run = best = 0
            for q in quiet[max(0, int(a * rate)):max(0, int(b * rate))]:
                run = run + 1 if q else 0
                best = max(best, run)
            row.append(best / rate)
        out[g] = row
    return out


# analyses are kept on disk too (the project's work folder), so a restart doesn't analyse every song again: one is
# used while its song's stamp (_stamp) and the analysis code and phrasing model are all unchanged
DISK = os.path.join(config.WORK_DIR, "autodj-cache")
_CODE = [os.path.join(HERE, "planner.py"), os.path.join(HERE, "service.py")] + glob.glob(os.path.join(os.path.dirname(HERE), "phrasing", "*.py")) + \
        [os.path.join(config.META_ROOT, "phrasing-model.json")]
CODE_STAMP = tuple(round(os.path.getmtime(f), 3) if os.path.exists(f) else 0 for f in sorted(_CODE))


def _disk(uuid, st):
    try:
        with open(os.path.join(DISK, f"{uuid}.pkl"), "rb") as f:
            code, c = pickle.load(f)
        return c if code == CODE_STAMP and c[0] == st else None
    except Exception:  # noqa: BLE001 - missing, old or broken: analyse again
        return None


def _save(uuid, c):
    try:
        os.makedirs(DISK, exist_ok=True)
        tmp = os.path.join(DISK, f"{uuid}.pkl.{os.getpid()}")
        with open(tmp, "wb") as f:
            pickle.dump((CODE_STAMP, c), f, protocol=pickle.HIGHEST_PROTOCOL)
        os.replace(tmp, os.path.join(DISK, f"{uuid}.pkl"))
    except OSError:
        pass


def get(uuid):
    st = _stamp(uuid)
    c = CACHE.get(uuid)
    if c and c[0] == st:
        return c[1], c[2]
    c = _disk(uuid, st)
    if c:
        CACHE[uuid] = c
        return c[1], c[2]
    t = tr.load(uuid)
    if not t:
        return None, None
    r = analyze.analyze(uuid)
    if not r:
        return None, None
    trk = planner.Track(r)
    trk.vact = vocal_activity(uuid, t)   # before anything asks it where its vocals can come in
    trk.gap = bar_gaps(uuid, t)          # (silent moments: the planner won't play through them alone)
    info = {"uuid": uuid, "title": t["title"], "artist": t["artist"], "bpm": t["bpm"], "beats": t["beats"],
            "firstDownBeatIndex": t["firstDownBeatIndex"], "beatsPerBar": t["beatsPerBar"], "bars": len(t["barStarts"]),
            "duration": t["duration"], "sections": r["sections"], "lines": trk.lines, "vocalPhrases": trk.phrases,
            "structureCues": r["structureCues"],
            "barVocals": r.get("barVocals"), "barDrums": r.get("barDrums"), "colors": r.get("colors") or {},
            "phrases": [b - 1 for b in r.get("phrases") or []], **_djay_extras(uuid)}
    CACHE[uuid] = (st, trk, info)
    _save(uuid, CACHE[uuid])
    return trk, info


def artist_of(uuid):
    _, info = get(uuid)
    return (info or {}).get("artist") or ""


def handle_mashup(q):
    params = q.get("params") or {}
    p = {**mashup.DEFAULTS, **params}
    keys = q.get("keys") or {}

    def key_of(t):
        if t is None:
            return None
        k = keys.get(t.uuid)
        return k if k is not None else ((get(t.uuid)[1] or {}).get("keyIndex"))

    # no song with itself (its own vocals over its own beat), whatever the versions are called (mashup.same_song)
    avoid = []

    def pool(ids, vocals):
        out = {}
        for u in ids:
            t, _ = get(u)
            if t and (mashup.sings(t) or not vocals) and not any(mashup.same_song(t, x) for x in avoid):
                out[u] = t
        return out
    sess = params.get("session")
    if sess:   # an export: its own history
        h = SESSIONS.setdefault("m:" + sess, {"round": 1, "played": {}})
        for e in params.get("plays") or []:
            choose.record_play(h, e["uuid"], int(e.get("entry") or 0), int(e.get("exit") or 0), artist_of(e["uuid"]), e.get("at"))
    else:
        h = mashup.load_history()
    st, what, skip = q.get("state") or {}, q.get("what"), set(q.get("skip") or [])
    force = get(q["force"])[0] if q.get("force") else None
    if q.get("force") and force is None:
        return {"error": "that song can't be analysed"}
    if what == "open":
        insts, vocs = pool(q.get("insts") or [], False), pool(q.get("vocs") or [], True)
        if force is None and not vocs:
            return {"error": "no acapella is ready (it needs stems and analysed vocals)"}
        if not insts:
            return {"error": "no instrumental is ready (it needs stems)"}
        got = mashup.open_pair(insts, vocs, h, p, key_of, force_voc=force,
                               blocked=choose.blocked_artists(h, p, p.get("setNow") if sess else None))
        if not got:
            return {"error": "no instrumental fits any acapella's tempo (within the stretch range)"}
        o, a, u = got
        return {"inst": o.uuid, "voc": a.uuid, "instShift": u, "instEntry": o.entry_bar(p.get("skipIntroOutro", True)), "tempo": a.bpm / (planner.tempo_mul(a.bpm, o.bpm, p["stretchMax"]) or 1)}
    o = get(st.get("inst") or "")[0]
    if o is None:
        return {"error": "the playing instrumental can't be analysed"}
    a = o if st.get("carried") else (get(st["voc"])[0] if st.get("voc") else None)
    skip |= {o.uuid} | ({a.uuid} if a else set())
    avoid += [t for t in (get(u)[0] for u in skip) if t]
    if what not in ("vocal", "beat"):
        return {"error": f"unknown mashup step {what}"}
    # a song already on any deck (the page's "loaded", playing or not) is never picked again: one song on two decks
    loaded = set(params.get("loaded") or [])
    if force is not None and force.uuid in skip | loaded:
        return {"error": "that song is already on a deck"}
    vocs = pool([u for u in q.get("vocs") or [] if u not in loaded], True) if what == "vocal" else None
    insts = pool([u for u in q.get("insts") or [] if u not in loaded], False) if what == "beat" else None
    full = vocs if what == "vocal" else insts
    # songs not played this round (each playlist its own), then: artists not heard in the last hour, nor playing now
    fresh = mashup.fresh_set(full, h, "voc" if what == "vocal" else "inst", skip)
    off = p.get("artistGap") is not None and float(p["artistGap"]) == 0   # (the setting at 0: artists don't count)
    now_keys = set().union(*[choose.artist_keys(artist_of(u)) for u in skip]) if skip and not off else set()
    recent = choose.blocked_artists(h, p, p.get("setNow") if sess else None) | now_keys
    stages = [(fresh, recent), (fresh, now_keys), (None, recent), (None, set())] if not force else [(None, set())]
    top = 3 if what == "beat" else 2
    got, level = None, 0
    for fr, blocked in stages:   # unplayed + other artists first; each with the rules, then looser ones (mashup.RELAX)
        level = int(p.get("relax") or 0)
        while got is None and level <= top:
            mul = mashup.RELAX[level]
            pl = {**p, "relax": level, "stretchMax": p["stretchMax"] * mul.get("stretchMax", 1), "bpmRange": p["bpmRange"] * mul.get("bpmRange", 1)}
            if what == "vocal":
                got = mashup.next_vocal(o, a, vocs, h, st, pl, key_of, skip, force, fr, blocked)
            else:
                got = mashup.next_beat(o, insts, a, h, st, pl, key_of, skip, force, fr, blocked)
            if got is None:
                level += 1
        if got:
            got[1]["repeat"] = fr is None
            got[1]["sameArtistSoon"] = not blocked
            break
    if got:
        got[1]["relaxed"] = level
    if not sess:
        mashup.save_history(h)   # a new round may have started
    if not got:
        return {"error": ("no acapella fits from here" if what == "vocal" else "no instrumental fits from here")}
    return {"next": got[0].uuid, "plan": got[1]}


def handle(q):
    if q["cmd"] == "warm":   # the server, at start: read (or make) these songs' analyses ahead of any request
        for u in q.get("tracks") or []:
            get(u)
        return {"ok": True, "cached": len(CACHE)}
    if q["cmd"] == "mashup":
        return handle_mashup(q)
    if q["cmd"] == "mashplayed":
        h = mashup.load_history()
        choose.record_play(h, q["uuid"], int(q.get("entry") or 0), int(q.get("exit") or 0), artist_of(q["uuid"]))
        mashup.save_history(h)
        return {"ok": True}
    if q["cmd"] == "track":
        _, info = get(q["uuid"])
        return info or {"error": "that track needs a usable beat grid and phrase analysis; check its grid in PHRASE EDITOR"}
    if q["cmd"] == "played":
        h = choose.load_history()
        choose.record_play(h, q["uuid"], int(q.get("entry") or 0), int(q.get("exit") or 0), artist_of(q["uuid"]))
        choose.save_history(h)
        return {"ok": True}
    if q["cmd"] == "next":
        started = time.monotonic()
        tracks, params = q["tracks"], q.get("params") or {}
        cands, resolved, unready, missing = {}, {}, set(), set()
        analysis = 0.0

        def key_of(t):
            return tracks[t.uuid]["key"] if t.uuid in tracks else _djay_extras(t.uuid).get("keyIndex")

        def available(u):
            paths = tracks[u]["paths"]   # None: a verified STEM file
            if paths is None or any(os.path.isfile(p) for p in paths):
                return True
            missing.add(u)
            return False

        for u, row in tracks.items():
            bpm = row["bpm"]
            if not bpm:   # A library entry without a tempo can still have an edited grid.
                before = time.monotonic()
                bpm = (tr.load(u) or {}).get("bpm") if available(u) else None
                analysis += time.monotonic() - before
                if u in missing:
                    continue
            if bpm and bpm > 0:
                cands[u] = SimpleNamespace(uuid=u, title=row["title"], artist=row["artist"], bpm=bpm)
            else:
                unready.add(u)

        def resolve(t):
            nonlocal analysis
            u = t.uuid
            if u not in resolved:
                before = time.monotonic()
                actual = get(u)[0] if u not in tracks or available(u) else None
                resolved[u] = actual if actual and actual.bars and actual.lines else None
                if resolved[u] is None and u not in missing:
                    unready.add(u)
                analysis += time.monotonic() - before
            return resolved[u]

        def result(**out):
            ready = sum(t is not None for u, t in resolved.items() if u in tracks)
            return {"ready": ready, "unready": [u for u in tracks if u in unready],
                    "missing": [u for u in tracks if u in missing],
                    "pending": len(tracks) - ready - len(unready) - len(missing),
                    "analysisMs": round(analysis * 1000), "selectionMs": round((time.monotonic() - started - analysis) * 1000), **out}
        if not cands and not params.get("force"):
            return result(error="no track in this playlist has a usable beat grid and phrase analysis; check the grids in PHRASE EDITOR")
        if params.get("open") and params["open"] not in cands:
            return result(error="the opening song needs a usable beat grid and phrase analysis")
        sess = params.get("session")
        if sess:   # an export: its own history, with the plays since its last question
            h = SESSIONS.setdefault(sess, {"round": 1, "played": {}})
            for e in params.get("plays") or []:
                choose.record_play(h, e["uuid"], int(e.get("entry") or 0), int(e.get("exit") or 0), artist_of(e["uuid"]), e.get("at"))
        else:
            h = choose.load_history()
            if choose.new_launch_round(h, params.get("launch")) or choose.new_set_round(h):   # (the app opened again, or a new set: every song is new again)
                choose.save_history(h)
        cur = get(q["current"])[0] if q.get("current") else None
        if cur:
            resolved[cur.uuid] = cur
        # songs already on a deck (the page's "loaded", playing or not) are never picked: one song on two decks
        loaded = set(params.get("loaded") or []) - {q.get("current")}
        cands = {u: t for u, t in cands.items() if u not in loaded}
        if cur is None:  # an opener: the track with the most others within the BPM range, least played
            if not cands:
                return result(error="every ready song in this playlist is already on a deck")
            rng = params.get("bpmRange", planner.DEFAULTS["bpmRange"])
            rnd = h.get("round", 1)
            # (not played this round, nor within the last hour: reopening AUTO-MODE mid-set mustn't bring one back)
            unplayed = [x for x in cands.values() if (h["played"].get(x.uuid) or {}).get("lastRound", 0) < rnd]
            rested = lambda x: (lambda a: a is None or a >= choose.SONG_GAP)(choose.heard_ago(h["played"].get(x.uuid), params.get("setNow") if sess else None))
            fresh = [x for x in unplayed if rested(x)] or unplayed or [x for x in cands.values() if rested(x)] or list(cands.values())
            # (params.open: the song the set starts with, chosen for an export; else one of the five that most others
            # fit after, least played, at random: sets don't all open the same)
            # Count nearby tempos without a quadratic scan of the Music library.
            opening = params.get("open")
            bpms = [] if opening else sorted(t.bpm for t in fresh)
            def neighbours(t):
                intervals = sorted((t.bpm * m * (1 - rng), t.bpm * m * (1 + rng)) for m in (.5, 1, 2))
                total, end = 0, float("-inf")
                for lo, hi in intervals:
                    left = bisect.bisect_left(bpms, lo) if lo > end else bisect.bisect_right(bpms, end)
                    total += max(0, bisect.bisect_right(bpms, hi) - left)
                    end = max(end, hi)
                return total - 1
            if opening:
                if opening not in cands:
                    return result(error="the opening song is already on a deck")
                ranked = [cands[opening]]
            else:
                ranked = sorted(fresh, key=lambda t: (-neighbours(t), (h["played"].get(t.uuid) or {}).get("plays", 0)))
            remaining = len(cands) > len(fresh) and not opening
            while ranked:
                pick = ranked[0] if opening else random.choices(ranked[:5], weights=[8, 4, 3, 2, 1][:len(ranked[:5])])[0]
                ranked.remove(pick)
                best = resolve(pick)
                if best:
                    return result(next=best.uuid, plan=None, entryBar=best.entry_bar(params.get("skipIntroOutro", True)))
                if opening == pick.uuid:
                    if opening in missing:
                        return result(error="the opening song has no available local audio or saved STEM file")
                    return result(error="the opening song needs a usable beat grid and phrase analysis")
                if not ranked and remaining:
                    # All fresh picks are offline or lack grids. Only now consider repeats.
                    tried = {x.uuid for x in fresh}
                    ranked = [t for u, t in cands.items() if u not in tried]
                    remaining = False
            return result(error="no track in this playlist has usable phrase analysis")
        if params.get("force"):   # the song picked for this deck: plan the way into it (any BPM, any playlist)
            if params["force"] == cur.uuid:
                return result(error="that song is already playing")
            if params["force"] in loaded:
                return result(error="that song is already on the other deck")
            t = resolve(SimpleNamespace(uuid=params["force"]))
            if t is None or not t.bars or not t.lines:
                return result(error="that song needs a usable beat grid and phrase analysis")
            p = {**planner.DEFAULTS, **params, "oKey": key_of(cur), "iKey": key_of(t), "mul": planner.tempo_mul(t.bpm, cur.bpm, 0.5) or 1}
            pl = planner.plan(cur, t, p, choose.used_entries(t, h)) or planner.plan(cur, t, {**p, "minAfter": 0}, choose.used_entries(t, h)) \
                or planner.fallback(cur, t, p)   # (no musical way in from here: a clean swap on the next line)
            if not pl:
                return result(error="no phrase line left to mix it in from here")
            return result(next=t.uuid, plan=pl)
        got = choose.choose_next(cur, cands, h, params, key_of=key_of,
                                 recent=choose.blocked_artists(h, params, params.get("setNow") if sess else None), resolve=resolve)
        if not sess:
            choose.save_history(h)  # a new round may have started
        if not got:
            return result(error="no track in the playlist fits the BPM range from here")
        nxt, pl = got
        return result(next=nxt.uuid, plan=pl)
    return {"error": f"unknown command {q.get('cmd')}"}


def main():
    for line in sys.stdin:
        try:
            out = handle(json.loads(line))
        except Exception as e:
            out = {"error": f"{type(e).__name__}: {e}", "trace": traceback.format_exc()[-600:]}
        sys.stdout.write(json.dumps(out) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":
    main()
