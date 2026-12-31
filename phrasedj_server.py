#!/usr/bin/env python3
"""Local drop-a-track viewer for djay Pro.

Usage:  python3 phrasedj_server.py [--port 8777] [--no-open]
Then drag a track from djay Pro (or its audio file from Finder) onto the page.

Only listens on 127.0.0.1. Reads a copy of djay's library and re-copies it when
djay writes changes, so cues and grids you edit show up on the next drop.
"""
from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
import select
import shutil
import signal
import queue
import sqlite3
import subprocess
import sys
import threading
import time
import unicodedata
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from _thread import LockType
from typing import TypedDict
from urllib.parse import parse_qs, unquote, urlparse

import config  # (where things are: the settings, the packaged app's paths)
from config import url_path
import datafile
import djay_export as dx
import sidebar
from build_viz import render, render_empty
from tsaf import decode
import djay_grid  # noqa: E402
import djay_hints
import djay_seen
import grid_edits
import song_edits
import own_songs
import phrase_grids
import server_log

HERE = os.path.dirname(os.path.abspath(__file__))


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", " ", s).strip()


class Library:
    def __init__(self):
        self.db = None
        self.tmp = None
        self.stamp = None
        self.tracks = []
        self.by_id = {}      # uuid -> its row in tracks
        self.playlists = []  # djay's playlists in sidebar order: {id, name, path (folder names), tracks (uuids)}
        self.folders, self.order = {}, []   # folders by id (all their playlists' tracks); folders and playlists in sidebar order
        self.history = []    # djay's History sessions, newest first: {id, name, date, tracks (uuids, in play order)}
        self.djay6_seen = False   # (djay 6 or later has analysed songs in this library: djay6_in_use)
        self.djay6_ev = {}        # uuid -> what djay 6 keeps readable that sits on its grid (djay_hints.collect)
        self.djay5_known = False  # (djay's analysis files could be read: which songs have a djay 5 grid is known)
        self.dirty = False        # (read the library again at the next refresh: a djay 6 grid was worked out)

    def _source_stamp(self):
        if not dx.available():
            return ("none", dx.ENABLED, dx.LIB, own_songs.stamp())
        return (dx.LIB, own_songs.stamp()) + tuple(os.path.getmtime(f) for f in sorted(glob.glob(os.path.join(dx.LIB, "MediaLibrary.db*"))))

    def refresh(self):
        stamp = self._source_stamp()
        if stamp == self.stamp and not self.dirty:
            return
        self.dirty = False

        # The launch screen reads only these lines, never paths, song titles or other log output.
        starting = self.stamp is None and __name__ == "__main__"
        def progress(message: str):
            if starting:
                print(f"boot[{os.getpid()}] {message}", file=sys.stderr, flush=True)

        progress(f"Python {sys.version.split()[0]} ready")
        progress("Opening music library")
        if self.db:
            self.db.close()
            if self.tmp:
                shutil.rmtree(self.tmp, ignore_errors=True)
        self.db, self.tmp = dx.open_db()
        self.stamp = stamp
        locs = {}
        progress("Reading song locations, tempos and keys")
        for key, data in self.db.execute("select key, data from database2 where collection='localMediaItemLocations'"):
            try:
                locs[key] = [url_path(u) for u in decode(data).get("sourceURIs", [])]
            except Exception:
                pass
        analyzed, an_rec = {}, {}  # BPM and key from djay's analysis (often missing from the track record itself)
        for key, data in self.db.execute("select key, data from database2 where collection='mediaItemAnalyzedData'"):
            try:
                a = an_rec[key] = decode(data)
                analyzed[key] = (a.get("manualBPM") or a.get("bpm"), a.get("keySignatureIndex"))
            except Exception:
                pass
        ratings, plays, shifted, ud_rec = {}, {}, set(), {}   # (shifted: a grid edit made in djay that Phrase DJ can't reproduce)
        for key, data in self.db.execute("select key, data from database2 where collection='mediaItemUserData'"):
            try:
                ud = ud_rec[key] = decode(data)
                ratings[key], plays[key] = ud.get("rating"), ud.get("playCount")
                if (ud.get("beatGridEdits") or {}).get("nrOfBeatShift"):
                    shifted.add(key)
            except Exception:
                pass
        # songs djay Pro 6 or later has analysed: djay 6 keeps that analysis in a form other apps can't read (only the
        # analysis files djay 5 and earlier made can be), but lists the songs it has worked on here, in its library. What
        # it keeps readable that sits on its grid (the Magic start cue, Magic Cues, its BPM...) gives its grid back
        # (djay_hints; worked out by djay6_sync, after)
        local = {}
        for key, data in self.db.execute("select key, data from database2 where collection='mediaItemLocalAnalyzedData'"):
            try:
                local[key] = decode(data)
            except Exception:
                local[key] = None
        djay6 = set(local)
        self.djay6_seen = bool(djay6)
        self.tracks = []
        progress("Loading saved beat grids and edits")
        grids = grid_edits.all_edits()   # (a tempo you changed in the grid editor shows in the lists)
        ests = phrase_grids.summaries()  # (Phrase's estimate, for a song with no analysis file from djay)
        sixes = phrase_grids.djay6_summaries()   # (djay 6's grid, worked out from what djay 6 keeps readable)
        s = config.load_settings()
        # (djay's analysis files only while djay's library is in use: off, a song djay once analysed has no djay grid here)
        has_grid: set[str] = set()
        allowed = False
        if (ests or djay6) and dx.available():
            progress("Checking access to djay analysis")
            has_grid, allowed = _analysed(s["djay"].get("metadata") or config.DJAY_METADATA)
            if not allowed:
                progress("Warning: macOS blocked djay analysis. Using local grids.")
        progress(f"Matching {len(ests):,} saved grids to songs")
        unreadable = djay6 - has_grid if allowed else set()   # (djay 6 analysed it, and no earlier djay left a file we can read)
        # djay 6's grid is worked out only for those: a grid djay 5 or earlier made is never replaced. While macOS won't
        # let the server read djay's analysis, for none (which songs have one isn't known)
        self.djay6_ev = {k: ev for k in unreadable if (ev := djay_hints.collect(local[k], an_rec.get(k), ud_rec.get(k),
                                                                                  ((local[k] or {}).get("titleIDs") or [{}])[0].get("duration")))}
        self.djay5_known = allowed
        del local, an_rec, ud_rec
        mine = song_edits.all_edits()    # (your own title / artist / rating, kept in Phrase DJ: song_edits.py)
        def add_row(key, item, paths, own=False):
            title = item.get("title") or item.get("titleID", {}).get("title", "")
            artist = item.get("titleID", {}).get("artist", "")
            src = grid_edits.grid_source(key in has_grid, grids.get(key), key in ests, sixes.get(key))
            raw = ests.get(key) if src in ("phrase", "djay6") else None   # (a djay 6 grid's estimate underneath, if any)
            est, six = (raw, None) if src == "phrase" else (None, sixes.get(key) if src == "djay6" else None)
            bpm0 = (six or {}).get("bpm") or (est or {}).get("bpm") or analyzed.get(key, (None, None))[0] or item.get("bpm")
            djay_key = item.get("musicalKeySignatureIndex") if item.get("musicalKeySignatureIndex") is not None else analyzed.get(key, (None, None))[1]
            self.tracks.append({
                "uuid": key, "title": title, "artist": artist,
                "bpm": grid_edits.edited_bpm(bpm0, grids.get(key) or {}),
                "bpm0": bpm0, "estimated": (bool(est) and not est.get("trusted")) or (bool(six) and six["how"] not in phrase_grids.EXACT),   # (trusted: imported from a DJ app)
                "grid6": six and six["how"], "grid6About": six and six["about"],   # (djay 6's grid: seen in djay, rebuilt, or the estimate pinned or voted)
                "djay": bool(analyzed.get(key, (None, None))[0]) and key not in unreadable,   # (djay has analysed it: its BPM, grid and key)
                "djay6": key in unreadable,   # (djay 6 has analysed it: its BPM and key are here, its grid isn't)
                "key": djay_key if djay_key is not None else (est or {}).get("key"),
                "keyEstimated": djay_key is None and (est or {}).get("key") is not None and not (est or {}).get("trusted"),
                "rating": ratings.get(key), "plays": plays.get(key) or 0,
                "duration": item.get("duration"), "paths": paths, "own": own, "djayShift": key in shifted,
                "phaseShare": (raw or {}).get("phaseShare"), "barsClean": (raw or {}).get("barsClean"),
                "picked": (raw or {}).get("picked"), "review": (raw or {}).get("review"),
                "names": {os.path.basename(p).lower() for p in paths},
                "stems": {norm(os.path.splitext(os.path.basename(p))[0]) for p in paths},
                "nt": norm(title), "na": norm(artist),   # (djay's: what songs are matched by)
            })
            if mine.get(key):
                self.apply_mine(self.tracks[-1], mine[key])

        for key, data in self.db.execute("select key, data from database2 where collection='mediaItems'"):
            try:
                item = decode(data)
            except Exception:
                continue
            add_row(key, item, [p for p in locs.get(key, []) if not p.startswith("/.file/")])
        progress("Checking imported songs for duplicates")
        self.add_own_songs(add_row)
        self.by_id = {t["uuid"]: t for t in reversed(self.tracks)}   # (reversed: a repeated id finds its first row, as a scan did)

        progress(f"Reading playlists and history for {len(self.tracks):,} songs")
        self.load_playlists()
        self.load_history()
        progress(f"Opening library with {len(self.playlists):,} playlists")
        if self.djay6_ev or sixes:   # (also when djay 6's grids there are may no longer apply)
            djay6_sync_soon()

    def add_own_songs(self, add_row):
        """The songs dropped into Phrase DJ. One djay now has too (same id, or the same file under another id) goes to djay:
        one song, not two, with what you did to it (hand_over)."""
        mine = own_songs.songs()
        if not mine:
            return
        djay_ids = {t["uuid"]: t for t in self.tracks}
        djay_files = {own_songs.same_path(p): t["uuid"] for t in self.tracks for p in t["paths"]}
        handed = []
        for key, song in sorted(mine.items(), key=lambda kv: kv[1].get("added") or 0):
            to = key if key in djay_ids else djay_files.get(own_songs.same_path(song["path"]))
            if to:
                if to == key or hand_over(key, to):
                    handed.append(key)
                continue
            add_row(key, own_songs.record("mediaItems", key), [song["path"]], own=True)
        if handed:
            own_songs.remove(handed)

    def load_history(self):
        """djay's History sessions (historySessions, historySessionItems: read only), newest first; each song once, in
        the order played; only songs in the library; empty sessions left out."""
        assert self.db is not None
        known = {t["uuid"] for t in self.tracks}
        items = {}
        for key, data in self.db.execute("select key, data from database2 where collection='historySessionItems'"):
            try:
                it = decode(data)
                items[key] = (it.get("titleID") or {}).get("uuid")
            except Exception:
                pass
        out = []
        for key, data in self.db.execute("select key, data from database2 where collection='historySessions'"):
            try:
                s = decode(data)
                start = float(s.get("startDate") or 0) + 978307200   # (seconds since 2001-01-01)
            except Exception:
                continue
            tracks = list(dict.fromkeys(u for u in (items.get(i) for i in s.get("itemUUIDs") or []) if u in known))
            if not tracks:
                continue
            when = time.localtime(start)
            out.append({"id": key.upper(), "name": "History · " + time.strftime("%a %-d %b %Y, %H:%M", when), "date": start,
                        "path": [], "history": True, "tracks": tracks})
        out.sort(key=lambda h: h["date"], reverse=True)
        self.history = out

    def load_playlists(self):
        """djay's playlists and folders (mediaItemPlaylists), walked in djay's sidebar order."""
        assert self.db is not None
        rows = {}
        for coll in ("mediaItemPlaylists", "mediaItemPlaylistItems"):
            rows[coll] = {}
            for key, data in self.db.execute("select key, data from database2 where collection=?", (coll,)):
                try:
                    rows[coll][key] = decode(data)
                except Exception:
                    pass
        pls, entries = rows["mediaItemPlaylists"], rows["mediaItemPlaylistItems"]
        known = {t["uuid"] for t in self.tracks}
        out, seen, folders, order = [], set(), {}, []   # order: folders and playlists as the sidebar shows them

        def walk(pid, path, parent=None):   # (parent: the shown folder it's in, None at the top)
            p = pls.get(pid)
            if not p or pid in seen:
                return []
            seen.add(pid)
            if p.get("type") == 1 or p.get("childUUIDs"):  # folder: its playlists' tracks, in order, once each
                shown = bool(p.get("parentUUID"))
                sub = path + ([p.get("name", "")] if shown else [])  # the top "Playlists" folder isn't shown
                if shown:
                    order.append(pid)
                tracks, n0 = [], len(out)
                for c in p.get("childUUIDs") or []:
                    tracks += walk(c, sub, pid if shown else parent)
                folders[pid] = {"id": pid, "name": p.get("name", ""), "path": path, "folder": True, "playlists": len(out) - n0,
                                "shown": shown, "parent": parent, "tracks": list(dict.fromkeys(tracks))}
                return tracks
            tracks = [(entries.get(i) or {}).get("mediaItemUUID") for i in p.get("itemUUIDs") or []]
            keep = [(u, n) for n, u in enumerate(tracks, 1) if u in known]   # n: its place in djay's playlist (djay's #)
            out.append({"id": pid, "name": p.get("name", ""), "path": path, "parent": parent,
                        "tracks": [u for u, _ in keep], "nums": [n for _, n in keep]})
            order.append(pid)
            return out[-1]["tracks"]

        for pid, p in pls.items():
            if not p.get("parentUUID") or p.get("parentUUID") not in pls:
                walk(pid, [])
        for pid in pls:  # anything a folder forgot to list
            walk(pid, [])
        self.playlists = out
        self.folders = folders
        self.order = order

    def playlist(self, pid):
        """A playlist, or a folder (all the tracks of the playlists inside it)."""
        self.refresh()
        return next((p for p in self.playlists if p["id"] == pid), None) or self.folders.get(pid)

    def match_playlist(self, uris, texts, track_ids):
        """Recognize a dropped playlist: by its name in the dropped text, or because the dropped
        tracks are (almost) exactly one playlist's tracks. Returns (best, candidates)."""
        self.refresh()
        cands = []
        names = {norm(t) for t in texts if t}
        for p in self.playlists:
            if norm(p["name"]) in names or norm(" / ".join(p["path"] + [p["name"]])) in names:
                cands.append((2.0, p))
        dropped = set(track_ids)
        if len(dropped) >= 2:
            for p in self.playlists:
                pt = set(p["tracks"])
                if pt:
                    j = len(dropped & pt) / len(dropped | pt)
                    if j >= 0.9:
                        cands.append((1 + j, p))
        if names and dropped:  # several playlists share a name ("01"): prefer the one holding the dropped tracks
            cands = [(sc + len(dropped & set(p["tracks"])) / max(1, len(p["tracks"])), p) for sc, p in cands]
        best = {}
        for sc, p in cands:
            if sc > best.get(p["id"], (0,))[0]:
                best[p["id"]] = (sc, p)
        ranked = [p for _, p in sorted(best.values(), key=lambda x: -x[0])]
        return (ranked[0] if ranked else None), ranked[:8]

    @staticmethod
    def apply_mine(t, e):
        """Your edits (song_edits) over a song's row: `mine` the fields that are yours, `djayInfo` djay's values."""
        base = t.get("djayInfo") or {k: t.get(k) for k in song_edits.FIELDS}
        for k in song_edits.FIELDS:
            t[k] = e[k] if k in e else base.get(k)
        t.setdefault("keyEstimated0", bool(t.get("keyEstimated")))   # (djay's / the estimate's, before yours)
        t["keyEstimated"] = False if "key" in e else t["keyEstimated0"]   # (a key you set is a key: it syncs and matches)
        t["djayInfo"] = base
        t["mine"] = sorted(e)
        t["nm"] = f"{norm(t.get('title') or '')} {norm(t.get('artist') or '')}" if e.get("title") or e.get("artist") else ""
        if not e:
            t.pop("mine", None)

    def brief(self, t, why):
        return {"uuid": t["uuid"], "title": t["title"], "artist": t["artist"], "bpm": t["bpm"],
                "duration": t["duration"], "why": why}

    def match(self, names, uris, texts):
        self.refresh()
        out, seen = [], set()

        def add(t, why):
            if t["uuid"] not in seen:
                seen.add(t["uuid"])
                out.append(self.brief(t, why))

        paths = [url_path(u) for u in uris if u and not u.startswith("#")]
        for p in paths:                                   # 1. exact file path
            for t in self.tracks:
                if p in t["paths"]:
                    add(t, "Same file path")
        basenames = {os.path.basename(p).lower() for p in paths} | {n.lower() for n in names if n}
        for t in self.tracks:                             # 2. same file name
            if basenames & t["names"]:
                add(t, "Same file name")
        stems = {norm(os.path.splitext(b)[0]) for b in basenames}
        for t in self.tracks:                             # 3. title inside the file name
            if t["nt"] and len(t["nt"]) > 2 and any(t["nt"] in s for s in stems):
                add(t, "Title found in file name")
        for raw in texts:                                 # 4. dropped text: title (+ artist)
            s = norm(raw)
            if not s:
                continue
            hits = [t for t in self.tracks if t["nt"] and t["nt"] in s]
            hits.sort(key=lambda t: (not (t["na"] and t["na"] in s), -len(t["nt"])))
            for t in hits:
                add(t, "Title and artist in dropped text" if t["na"] and t["na"] in s else "Title in dropped text")
        return out[:25]

    def search(self, q):
        self.refresh()
        words = norm(q).split()
        if not words:
            return []
        hits = [t for t in self.tracks if all(w in f"{t['nt']} {t['na']} {t.get('nm', '')}" for w in words)]   # (nm: your title / artist too)
        hits.sort(key=lambda t: (not t["nt"].startswith(words[0]), t["nt"]))
        return [self.brief(t, "Search") for t in hits[:30]]

    def page(self, uuid):
        self.refresh()
        t = self.by_id.get(uuid)
        if not t:
            return None
        item = dx.get(self.db, "mediaItems", uuid)
        d = dx.export(self.db, uuid, item, full=True)
        d["own"], d["djay6"] = t.get("own"), t.get("djay6")
        if t.get("mine"):   # (your title / artist / rating: song_edits; djay's library is unchanged)
            tr, us = d.get("track") or {}, d.get("user") or {}
            tr["title"], tr["artist"] = t["title"], t["artist"]
            if "rating" in t["mine"]:
                us["rating"] = t["rating"]
        a = d["analysis"] = d["analysis"] or {}
        g = a["beatGrid"] = a.get("beatGrid") or {}
        grid_edits.apply(uuid, g)  # your edit or downbeat fix, if any (djay's grid is untouched); Phrase's estimate, if it has no other
        if not g.get("beats"):
            return unanalyzed(d)
        if g.get("estimate") or g.get("djay6") or str(g.get("model") or "").startswith("OneLibrary"):   # an estimate, djay 6's grid or a grid
            # imported from a OneLibrary drive: where djay has no waveform here either, the page draws it from the audio (/api/peaks)
            a.setdefault("waveform", {"sampleRate": 20.0, "rms": [], "max": []})
            a.setdefault("transientActivation", {"fps": 105.0, "values": []})
            if not a.get("key") and t.get("key") is not None:   # (djay's key where its library has one, as the deck shows)
                a["key"] = {"keyIndex": t["key"], "estimated": bool(t.get("keyEstimated"))}
        base = (t.get("djayInfo") or {}).get("key", t.get("key"))   # the key without yours: djay's, or Phrase's estimate
        d["keyBase"] = {"keyIndex": base, "estimated": bool(t.get("keyEstimated0", t.get("keyEstimated")))}
        if "key" in (t.get("mine") or []):   # your key (song_edits, set here): over djay's and the estimate
            a["key"] = {"keyIndex": t["key"], "mine": True}
        return render(d)


def unanalyzed(d):
    """Fallback page for tracks with no beat grid: djay hasn't analyzed them (no .djayMetadata file we can read), and
    Phrase DJ hasn't estimated one yet. With djay 6 or later, loading the song in djay gives no grid here (djay6_in_use)."""
    from html import escape as e
    t, u = d["track"], d["user"]
    cues = "".join(f"<li>Cue {c['hotcue']} at {int(c['time'] // 60)}:{c['time'] % 60:05.2f}</li>" for c in u["hotCues"])
    files = "".join(f"<li>{e(url_path(f))}</li>" for f in d["files"] if "/.file/" not in f)
    six = djay6_in_use()
    if d.get("own"):
        why = ("<p><strong>This song came straight into Phrase DJ,</strong> so its beat grid is Phrase DJ's own, worked out from the audio."
               + ("" if six else " Adding the file to djay and loading it on a deck there gives djay's grid too, which gets the downbeats right more often.") + "</p>")
    elif d.get("djay6"):
        why = ("<p><strong>djay Pro 6 has analysed this song,</strong> but it keeps its analysis in a form other apps can't read, so "
               "there's no beat grid from djay here yet.</p><p>Phrase DJ rebuilds djay 6's grid from what djay does keep readable: "
               "its Magic Cue Points (turn them on in djay), or a hot cue you name <strong>1</strong> on a downbeat, set with "
               "Quantize on.</p>")
    elif six:
        why = ("<p><strong>This song has no beat grid yet,</strong> and djay can't give it one here: djay Pro 6 keeps the analysis "
               "it makes in a form other apps can't read.</p>")
    else:
        why = """<p><strong>djay hasn't analysed this song yet,</strong> so it has no beat grid. There are two ways to get one:</p>
  <p><strong>Load it on a deck in djay once,</strong> then open it here again. That's still the surer way to get the downbeats right.</p>"""
    later = "" if six else " If djay analyses the song later, djay's grid takes over, unless Settings ▸ Library prefers Phrase DJ's own grids."
    return f"""<title>{e(t['title'] or '')}</title>
<style>
:root {{ --bg:#f4f6f9; --panel:#fff; --ink:#12161d; --muted:#6b7382; --line:#dfe3ea; }}
@media (prefers-color-scheme: dark) {{ :root {{ --bg:#0f1216; --panel:#171b21; --ink:#eceff4; --muted:#8d95a3; --line:#2a3039; color-scheme: dark; }} }}
body {{ background:var(--bg); color:var(--ink); font:15px/1.5 "Archivo","Helvetica Neue",Arial,sans-serif; padding-inline:max(16px, env(safe-area-inset-left, 0px)); }}
.box {{ max-width:1140px; margin:0 auto; background:var(--panel); border:1px solid var(--line); border-radius:10px; padding:20px; display:flex; flex-direction:column; gap:10px; }}
h1 {{ margin:0; font-size:34px; }} .m {{ color:var(--muted); }} ul {{ margin:0; padding-left:20px; }} li {{ overflow-wrap:anywhere; }}
</style>
<div class="box">
  <h1>{e(t['title'] or '')}</h1>
  <div class="m">{e(' · '.join(str(x) for x in [t['artist'], t['album'], t['year']] if x))}</div>
  {why}
  <p><button type="button" id="est-go">Estimate a grid</button> <span id="est-note" class="m" role="status"></span></p>
  <p class="m">Phrase DJ works one out from the audio, usually in under 15 seconds (Settings ▸ Library ▸ Grid estimates says how). On a test library of 1,171 songs, 9 in 10 beats of hip hop, dance and drum &amp; bass landed within 15 ms of djay's, and about 6 in 10 songs had djay's downbeats: check it, and fix it in Grid mode if it's off.{later}</p>
  <script>(() => {{
    const u = {json.dumps(d["uuid"])}, go = document.getElementById("est-go"), note = document.getElementById("est-note");
    let active = false;
    const ask = async (body) => {{ const r = await fetch("/api/estimate" + (body ? "" : "?uuid=" + u), body ? {{ method: "POST", headers: {{ "Content-Type": "application/json" }}, body: JSON.stringify(body) }} : {{}}); const j = await r.json(); if (!r.ok) throw new Error(j.error || r.status); return j; }};
    const watch = async () => {{
      try {{
        const s = await ask();
        if (s.song === "done") {{ if (active) location.reload(); return; }}
        if (s.song === "failed") {{ go.disabled = false; note.textContent = "Couldn't estimate this song: " + s.error; return; }}
        go.disabled = !!s.song; active = !!s.song;
        if (s.song) {{ note.textContent = s.song === "running" ? "Working it out…" : s.held || "Waiting its turn…"; setTimeout(watch, 1000); }}
      }} catch (e) {{ go.disabled = false; note.textContent = "Couldn't ask Phrase DJ's server: " + e.message; }}
    }};
    go.onclick = async () => {{ go.disabled = true; note.textContent = "Starting…"; try {{ await ask({{ uuids: [u] }}); watch(); }} catch (e) {{ go.disabled = false; note.textContent = e.message; }} }};
    watch();
  }})();</script>
  <p class="m">Plays: {u['playCount'] or 0} · BPM in library: {t['bpm'] or '–'}</p>
  {f'<div><strong>Hot cues</strong><ul>{cues}</ul></div>' if cues else ''}
  {f'<div><strong>Files</strong><ul class="m">{files}</ul></div>' if files else ''}
</div>"""


PHRASING_PY = config.HELPER_PY

# ---- stem separation: runs in the native-ARM venv ----
sys.path.insert(0, os.path.join(HERE, "stems"))
import paths as stempaths  # noqa: E402

STEMS_PY = config.STEMS_PY
JOBS = {}            # uuid -> {"state": queued|running|error, "pct", "msg", "error"}
JOB_QUEUE = queue.Queue()


def _cleanup_partial(dest, uuid=None):
    """Remove what a cancelled or failed job left behind: a half-written STEM file, and its record
    folder if the job never got as far as writing anything into it. Never touches anything else."""
    if not config.drive_ready():
        return
    if dest and os.path.exists(dest + ".part"):
        os.remove(dest + ".part")
    rec = os.path.join(stempaths.CACHE, uuid) if uuid else None
    if rec and os.path.isdir(rec) and not os.listdir(rec):
        os.rmdir(rec)


import play_history  # noqa: E402  (your sets: what you played, kept in Phrase DJ)
import onelibrary  # noqa: E402  (OneLibrary drives: rekordbox's and djay's USB format)
import serato_lib  # noqa: E402  (Serato DJ's library: imported in place, through the OneLibrary import)
import rekordbox_lib  # noqa: E402  (rekordbox's own library on this Mac: the same)
import djay_midi_import  # noqa: E402  (djay's controller mappings, for any MIDI controller: Settings ▸ Controller mapping)
import phrase_cues  # noqa: E402  (your hot cues, kept in Phrase DJ)
import demo_songs  # noqa: E402  (the two songs a new copy comes with)
import djay_cues  # noqa: E402  (the one writer to djay's library: hot cues, on request)
try:   # (Spotify: log in, list playlists, sync them to files through YouTube. In the source only: the installer leaves
       # it out (tools/package.sh), and then the pages don't offer it: window.FEATURES, skeleton())
    import spotify_sync  # noqa: E402
except ModuleNotFoundError as e:
    if e.name != "spotify_sync":
        raise
    spotify_sync = None

QUEUE_FILE = os.path.join(config.STATE_DIR, "stem_queue.json")
SHUTTING_DOWN = False  # survives server restarts


QUEUE_LOCK = threading.Lock()  # request threads and the worker both save; one shared temp file made them collide


def save_queue():
    """Persist waiting/running jobs so a server restart resumes them instead of losing them.
    Never raises: a failed save must not kill the worker thread or a request."""
    if SHUTTING_DOWN:   # (stopping: a separation cut short stays saved as it was, to resume next time)
        return
    try:
        with QUEUE_LOCK:
            pending = [{k: j.get(k) for k in ("uuid", "src", "dest", "title", "artist", "est", "queuedAt", "quality")}
                       for j in sorted(list(JOBS.values()), key=lambda j: j.get("queuedAt", 0))
                       if j["state"] in ("queued", "running")]
            os.makedirs(config.STATE_DIR, exist_ok=True)
            tmp = f"{QUEUE_FILE}.{threading.get_ident()}.tmp"
            with open(tmp, "w") as f:
                json.dump(pending, f)
            os.replace(tmp, QUEUE_FILE)
    except Exception as e:
        print(f"couldn't save the stem queue: {e}", file=sys.stderr)


def notify(title, text):
    """macOS notification (Notification Center), so a finished job is noticed even with the viewer in the background."""
    try:
        subprocess.Popen(["osascript", "-e", "on run argv", "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                          "-e", "end run", title, text], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


BATCH = {"done": 0, "failed": 0}  # results since the queue was last empty, for the summary notification


def announce(job):
    """Tell the user a job finished: one notification per track when it's on its own, one summary for a batch.
    Failures are always reported."""
    name = " — ".join(x for x in (job.get("title"), job.get("artist")) if x) or "Track"
    ok = job["state"] == "done"
    if job["state"] in ("done", "error"):
        BATCH["done" if ok else "failed"] += 1
    waiting = any(j["state"] in ("queued", "running") for j in list(JOBS.values()))
    if job["state"] == "error":
        notify("Stem separation failed", f"{name}: {job.get('error') or 'unknown error'}")
    if waiting:
        return
    n, bad = BATCH["done"], BATCH["failed"]
    BATCH.update(done=0, failed=0)
    if n + bad == 0:
        return
    if n + bad == 1:
        if ok:
            notify("Stems ready", f"{name} · STEM file saved")
    else:
        notify("Stem queue finished", f"{n} STEM file{'s' if n != 1 else ''} saved" + (f", {bad} failed" if bad else ""))


def restore_queue():
    try:
        with open(QUEUE_FILE) as f:
            pending = json.load(f)
    except (OSError, ValueError):
        return 0
    for j in pending:
        if not j.get("uuid") or j["uuid"] in JOBS:
            continue
        JOBS[j["uuid"]] = {**j, "state": "queued", "pct": 0, "msg": "Resumed after a server restart"}
        JOB_QUEUE.put(j["uuid"])
    return len(pending)


# share of the overall bar each model pass covers (matches the PROGRESS steps in stems/separate.py)
STAGE_SPANS = {"Separating vocals": (8, 50), "Separating drums and bass": (50, 88)}   # only if no SPAN line came first


PAUSE_FILE = os.path.join(config.STATE_DIR, "stem_queue_paused")  # exists = paused (survives restarts)
# offline separation (stems/separate.py --quality), saved as STEM files: Best, or Stem Fission's small model (Settings ▸
# Stems, experimental: 2026-12-30); real-time stems (2026-11-25) replaced Fast and High. est: time against the song's length
# (2026-11-24, BS-RoFormer for drums + bass, M2 Pro 16 GB: a vocal pass ~0.3× the song, drums + bass ~0.75×, writing ~0.07×;
# Best measured 1.71× and 1.76×)
class _Quality(TypedDict):
    name: str
    est: float


QUALITIES: dict[str, _Quality] = {"best": {"name": "Best", "est": 1.75}, "small": {"name": "Stem Fission Small", "est": 0.95}}
PIPELINE = 3   # stems/separate.py's "pipeline": stems made before it are worth separating again (2: Demucs, whose weights
#   can't be sold, and loud songs lost part of each stem to OTHER; 1: more voice left in OTHER)
QUALITY_RANK = {"fast": 0, "high": 1, "best": 2, "small": 2}   # (songs separated at Fast or High before: worth doing again)
QUALITY_FILE = os.path.join(config.STATE_DIR, "stem_quality")
SMALL_MIN_GB = 15   # Stem Fission takes ~5 GB of the GPU's memory: a 16 GB Mac has it to spare, an 8 GB one doesn't


def stem_quality():
    """What songs are separated and saved with: the one chosen in Settings ▸ Stems (Best, unless this Mac can run it)."""
    try:
        with open(QUALITY_FILE) as f:
            q = f.read().strip()
    except OSError:
        q = ""
    return q if q == "small" and MAC_GB >= SMALL_MIN_GB else "best"


def set_stem_quality(q):
    if q not in QUALITIES:
        raise ValueError("quality must be best or small")
    if q == "small" and MAC_GB < SMALL_MIN_GB:
        raise ValueError("Stem Fission needs a Mac with 16 GB of memory or more")
    os.makedirs(config.STATE_DIR, exist_ok=True)
    with open(QUALITY_FILE, "w") as f:
        f.write(q)


def small_model_files():
    """Stem Fission's downloaded weights (stems/fission), a stopped download's .part too."""
    return glob.glob(os.path.join(glob.escape(config.MORE_MODELS), "stem-fission-v1-Small-*.pt*"))


def quality_settings():
    """For Settings: the quality chosen, whether this Mac can run the other one, and how much of its model is here."""
    return {"quality": stem_quality(), "small": {"available": MAC_GB >= SMALL_MIN_GB,
                                                 "bytes": sum(os.path.getsize(f) for f in small_model_files())}}


def remove_small_model():
    """Delete Stem Fission's model (it downloads again if it's used again) and go back to Best, so the next song doesn't
    download it. ValueError while a song is being separated with it, or waiting to be."""
    if any(j["state"] in ("queued", "running") and (j.get("quality") or stem_quality()) == "small" for j in list(JOBS.values())):
        raise ValueError("Songs in the stem queue use Stem Fission. Wait until they're done, or cancel them, then remove it.")
    set_stem_quality("best")
    for f in small_model_files():
        os.remove(f)
    print("stems: Stem Fission's model removed", file=sys.stderr, flush=True)


# real-time stems (stems/live.py, which the app runs): a song without a STEM file is separated as it plays, by the
# engine chosen in Settings ▸ Stems. stems/LIVE.md compares them.
LIVE_FILE = os.path.join(config.STATE_DIR, "live_stems")
LIVE_COLD_FILE = os.path.join(config.STATE_DIR, "live_stems_cold")   # there: the model loads with the first song, not at launch
LIVE_ENGINES = {
    "scnet": {"name": "SCNet small", "note": "Faster: about 6 to 8 times quicker than BS-RoFormer (on an M2 Pro, 13 to 18 times "
              "real time, keeping up with two decks at once). A little less clean: some bleed between the stems."},
    "roformer": {"name": "BS-RoFormer", "note": "Better: the same model as Best's drums and bass, nearly as clean. It needs a "
                 "big graphics chip (an M Max or Ultra): on others it falls behind, and the song plays as it is."},
    "stemgen": {"name": "StemgenRT", "dev": True, "note": "For comparison only: stems sooner, but far more bleed between them. Its "
                "model is for non-commercial use (CC BY-NC-SA 4.0), so it isn't part of the app; it shows here when it's downloaded."},
}


# Auto (the default): BS-RoFormer where it keeps up, SCNet small elsewhere. Measured 2026-11-27: BS-RoFormer ~2x real
# time on an M2 Pro (16 GPU cores, 16 GB), which fell behind; ~4.5x on an M3 Max (40 cores, 36 GB: Jamie's, stems/LIVE.md).
AUTO_ROFORMER_CORES, AUTO_ROFORMER_GB = 30, 32


def gpu_cores():
    """The Mac's GPU cores (Apple Silicon: ioreg's gpu-core-count), or 0 if it can't be read."""
    try:
        out = subprocess.run(["ioreg", "-rc", "AGXAccelerator", "-d1"], capture_output=True, text=True, timeout=5).stdout
        m = re.search(r'"gpu-core-count" = (\d+)', out)
        return int(m.group(1)) if m else 0
    except (OSError, subprocess.SubprocessError):
        return 0


def live_auto():
    """What Auto picks on this Mac, and why (for Settings)."""
    cores, gb = gpu_cores(), round(MAC_GB)
    big = cores >= AUTO_ROFORMER_CORES and gb >= AUTO_ROFORMER_GB
    mac = f"{cores} graphics cores and {gb} GB" if cores else f"{gb} GB"
    return {"engine": "roformer" if big else "scnet",
            "why": f"This Mac has {mac}: Auto uses {'BS-RoFormer' if big else 'SCNet small'} "
                   f"(BS-RoFormer on Macs with {AUTO_ROFORMER_CORES} or more graphics cores and {AUTO_ROFORMER_GB} GB or more)."}


def live_engines():
    """Each engine and whether its model is here."""
    have = {"roformer": os.path.exists(os.path.join(config.STEM_MODELS, "model_bs_roformer_ep_17_sdr_9.6568.ckpt")),
            "scnet": os.path.exists(os.path.join(config.STEM_MODELS, "scnet_checkpoint_musdb18.ckpt")),
            "stemgen": all(os.path.exists(os.path.join(config.STEM_MODELS, "stemgenrt", f"{k}.onnx")) for k in ("drums", "bass", "vocals"))}
    out = {k: {**v, "available": have[k] and os.path.exists(STEMS_PY)} for k, v in LIVE_ENGINES.items()}
    return {k: v for k, v in out.items() if v["available"] or not v.get("dev")}   # (a dev-only engine: only once it's here)


def live_preload():
    """Whether the app loads the engine's model at launch (on unless turned off): the first song's stems come ~3 s sooner,
    at the cost of the model's memory from launch."""
    return not os.path.exists(LIVE_COLD_FILE)


def set_live_preload(on):
    if on:
        if os.path.exists(LIVE_COLD_FILE):
            os.remove(LIVE_COLD_FILE)
    else:
        os.makedirs(config.STATE_DIR, exist_ok=True)
        open(LIVE_COLD_FILE, "w").close()


# how fast this Mac separates in real time: the app measures it as an engine's model loads (LiveStems.swift) and says so
# here. {engine: {x: times faster than the music, device: gpu / cpu, mac, ramGB}, "advised": the verdict last shown}
LIVE_MEASURED_FILE = os.path.join(config.STATE_DIR, "live_stems_measured.json")


def live_measured():
    try:
        with open(LIVE_MEASURED_FILE) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def set_live_measured(m=None, advised=None):
    d = live_measured()
    if m:
        if m.get("engine") not in LIVE_ENGINES or not float(m["x"]) > 0:
            raise ValueError("measured needs an engine and x")
        # (the fastest it's been seen: a load while the Mac was busy says less about the Mac than a quiet one)
        d[m["engine"]] = {"x": max(round(float(m["x"]), 2), (d.get(m["engine"]) or {}).get("x") or 0), "device": str(m.get("device") or ""), "mac": str(m.get("mac") or "")[:80],
                          "ramGB": int(m.get("ramGB") or 0)}
    if advised:
        d["advised"] = live_advice(d).get("verdict")
    os.makedirs(config.STATE_DIR, exist_ok=True)
    tmp = LIVE_MEASURED_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f)
    os.replace(tmp, LIVE_MEASURED_FILE)


def live_advice(measured=None):
    """What to do about real-time stems on this Mac, from the measured speed of the engine songs play with (SCNet small or
    BS-RoFormer; StemgenRT's: BS-RoFormer's): fast (two decks at once need 2x and room to catch up after a jump), ok (one
    deck) or slow (it can't keep up: turn it off and save stems instead). pending: not yet shown, and worth a dialog
    (activity.js shows it once; Settings and the onboarding always say it)."""
    d = live_measured() if measured is None else measured
    on = live_engine()
    on = on if on in ("roformer", "scnet") else "roformer"
    m = d.get(on)
    if not m:
        return {}
    x = m["x"]
    verdict = "fast" if x >= 3 else "ok" if x >= 1.5 else "slow"
    speed = f"{x:.1f}×" if x < 10 else f"{x:.0f}×"
    save = "Settings ▸ Stems ▸ Separate and save does a whole playlist, and a song's menu in the library does one. Saved stems are the cleanest, and cost nothing while you play."
    text = {"fast": f"This Mac separates {speed} faster than the music plays: enough for two decks at once.",
            "ok": f"This Mac separates {speed} faster than the music plays: enough for one deck. With two songs without saved stems "
                  f"playing at once, their stems can fall behind (a song plays whole where its stems aren't ready). Saving stems "
                  f"for the songs you play most avoids that. {save}",
            "slow": f"This Mac separates only {speed} as fast as the music plays, so real-time stems can't keep up: songs would mostly "
                    f"play whole, and the work heats the Mac. Better here: turn real-time stems off and save stems ahead of time. {save}"}[verdict]
    return {"verdict": verdict, "x": x, "device": m.get("device"), "suggest": "off" if verdict == "slow" else on, "text": text,
            "pending": verdict != "fast" and d.get("advised") != verdict and live_engine() == on}


def live_settings():
    """choice: what Settings shows chosen (auto, an engine, or off); engine: what songs play with (Auto worked out);
    measured / advice: how fast this Mac runs them (live_advice)."""
    return {"choice": live_choice(), "engine": live_engine(), "auto": live_auto(), "engines": live_engines(), "preload": live_preload(),
            "measured": live_measured(), "advice": live_advice()}


def live_choice():
    try:
        with open(LIVE_FILE) as f:
            e = f.read().strip()
    except OSError:
        e = ""
    return e if e == "off" or e == "auto" or e in LIVE_ENGINES else "auto"


def live_engine():
    """The engine songs without stems play with: the one chosen (Auto: live_auto's), if it's here; else another; "off"."""
    e = live_choice()
    if e == "off":
        return e
    if e == "auto":
        e = live_auto()["engine"]
    avail = live_engines()
    if avail.get(e, {}).get("available"):
        return e
    return next((k for k, v in avail.items() if v["available"]), "off")


def set_live_engine(e):
    if e not in ("off", "auto") and e not in LIVE_ENGINES:
        raise ValueError("engine must be auto, scnet, roformer, stemgen or off")
    os.makedirs(config.STATE_DIR, exist_ok=True)
    with open(LIVE_FILE, "w") as f:
        f.write(e)


def queue_paused():
    return os.path.exists(PAUSE_FILE)


def paused_for_music():
    try:
        with open(PAUSE_FILE) as f:
            return f.read().strip() == "music"
    except OSError:
        return False


def set_queue_paused(on, why=""):
    """why: "music" (the app, while music plays: StemPause.swift), else you (the stems queue's button). Only the music
    holds the analysis queue (a few seconds a song): your pause is for the stems."""
    os.makedirs(config.STATE_DIR, exist_ok=True)
    if on:
        with open(PAUSE_FILE, "w") as f:
            f.write(why)
    elif os.path.exists(PAUSE_FILE):
        os.remove(PAUSE_FILE)


# a recording longer than this (a DJ mix) isn't separated: the separator holds the whole file in memory, and a 64-minute
# one grew past 14 GB, pushing everything else on the Mac (the decks' audio too) out to disk
MAX_STEM_SECONDS = 20 * 60


def next_job():
    """The waiting job that comes first: earliest in queue order (queuedAt; "move to front" moves it ahead)."""
    waiting = [j for j in list(JOBS.values()) if j.get("state") == "queued"]
    return min(waiting, key=lambda j: j.get("queuedAt") or 0) if waiting else None


def move_to_front(uuid):
    job = JOBS.get(uuid)
    if not job or job["state"] != "queued":
        return
    first = next_job()
    if first is not job:
        job["queuedAt"] = (first.get("queuedAt") or time.time()) - 1
        save_queue()


# ---- Phrase's estimated grids, for a song with no djay grid (or any song, when Settings ▸ Library prefers Phrase DJ's
# own grids), one at a time, made the way Settings says (config.grids): on their own unless Settings turns that off
# (estimate_auto), at once for a song loaded on a deck (estimate_now), else when you ask. It waits while music plays (the app's
# pause, not one you make in the stems queue), but a song being loaded doesn't; it can be stopped ----
class _EstimateQueue(TypedDict):
    waiting: list[str]
    current: str | None
    done: int
    total: int
    failed: dict[str, str]
    finished: set[str]
    proc: subprocess.Popen[str] | None
    held: str | None
    stopping: bool
    urgent: set[str]
    startedAt: float | None
    expected: float | None


EST: _EstimateQueue = {"waiting": [], "current": None, "done": 0, "total": 0, "failed": {}, "finished": set(),
                       "proc": None, "held": None, "stopping": False, "urgent": set(), "startedAt": None, "expected": None}
EST_COND = threading.Condition()


def hand_over(old, new):
    """A dropped song turned up in djay under another id (its tags read differently there): what you did to it goes with it,
    copied where the djay song has nothing of its own. False if the data folder isn't here: tried again later."""
    if not config.drive_ready():
        return False
    for d in (config.EDITS_DIR, config.COLORS_DIR, config.GRID_DIR, phrase_grids.DIR):
        src, dst = os.path.join(d, old + ".json"), os.path.join(d, new + ".json")
        if os.path.isfile(src) and not os.path.exists(dst):
            shutil.copy2(src, dst)
    src, dst = os.path.join(config.STEMS_META, old), os.path.join(config.STEMS_META, new)
    if os.path.isdir(src) and not os.path.exists(dst):
        shutil.copytree(src, dst)
        mp = os.path.join(dst, "meta.json")
        try:
            with open(mp) as f:
                m = json.load(f)
            m["uuid"] = new
            with open(mp, "w") as f:
                json.dump(m, f)
        except (OSError, ValueError):
            pass
    sidebar.replace_song(old, new)
    if old in excluded():
        set_excluded([new], True)
    print(f"own songs: {old} is now djay's {new}", file=sys.stderr, flush=True)
    return True


def songs_add(paths, sources=None):
    """Files or folders dropped on the app (or found in a watched folder: sources {path: that folder}). Returns {added,
    existing, moved, skipped, note}. New songs get an estimated grid: the one case where nobody has to ask, since they
    have nothing else. A song of ours whose file is gone, found again at a new place (the same title, artist and length),
    moves there: it keeps everything kept by its id."""
    sources = sources or {}
    files, skipped = own_songs.expand(paths, limit=None if sources else own_songs.MAX_FILES)
    tags = _song_tags(files) if files else []
    with LOCK:
        LIB.refresh()
        by_id = LIB.by_id
        by_file = {own_songs.same_path(p): t for t in LIB.tracks for p in t["paths"]}
    added, existing, rows, seen, moves = [], [], [], set(), {}
    brief = lambda u, title, artist: {"uuid": u, "title": title, "artist": artist}
    for s in tags:
        if s.get("error"):
            skipped.append({"path": s["path"], "why": s["error"]})
            continue
        u = own_songs.song_id(s["title"], s["artist"], s["duration"])
        t = by_file.get(own_songs.same_path(s["path"])) or by_id.get(u)
        if t and t.get("own") and not by_file.get(own_songs.same_path(s["path"])) and not any(os.path.exists(p) for p in t["paths"]):
            moves[t["uuid"]] = (s["path"], sources.get(s["path"]))   # (its file moved: found again here)
        elif t:
            existing.append(brief(t["uuid"], t["title"], t["artist"]))
        elif u in seen:
            skipped.append({"path": s["path"], "why": "the same title, artist and length as another file in this drop"})
        else:
            seen.add(u)
            rows.append({"id": u, **{k: s[k] for k in ("title", "artist", "duration")}, "path": s["path"], "from": sources.get(s["path"])})
            added.append(brief(u, s["title"], s["artist"]))
    note = None
    if moves:
        own_songs.relink(moves)
        with LOCK:
            LIB.refresh()
    if rows:
        own_songs.add(rows)
        with LOCK:
            LIB.refresh()
        need = [r["id"] for r in rows if not phrase_grids.load(r["id"])]   # (dropped before, removed, dropped again: its estimate is still there)
        try:
            if need:
                estimate_request(need)
        except ValueError as e:
            note = str(e)
    return {"added": added, "existing": existing, "moved": len(moves), "skipped": skipped, "note": note, "estimating": bool(rows) and not note}


def _song_tags(files):
    """The files' title, artist and length (song_tags.py, in the stems Python): [{path, title, artist, duration} or {path, error}]."""
    r = subprocess.run([*config.STEMS_RUN, os.path.join(HERE, "song_tags.py")], input=json.dumps(files), capture_output=True, text=True,
                       timeout=60 + len(files))
    if r.returncode:
        raise ValueError("couldn't read the files' tags")
    return json.loads(r.stdout)


def songs_remove(uuids):
    """Songs dropped here leave the list. The file isn't touched, and what's kept by id (estimate, edits, stems) stays, so
    dropping the file again brings it all back."""
    mine = own_songs.songs()
    if any(u not in mine for u in uuids):
        raise ValueError("only songs you dropped into Phrase DJ can be removed here: djay's stay in djay's library")
    with EST_COND:
        EST["waiting"][:] = [u for u in EST["waiting"] if u not in uuids]
        EST["urgent"].difference_update(uuids)
    own_songs.remove(uuids)
    for u in uuids:
        sidebar.replace_song(u, None)
    with LOCK:
        LIB.refresh()
    return {"ok": True, "removed": len(uuids)}


# ---- Spotify (spotify_sync.py): a synced playlist's downloads come in as dropped songs, and the playlist as one of ours,
# in a Spotify folder

def spotify_add(path):
    """A downloaded song into the library: its uuid (the song already here, if it is)."""
    r = songs_add([path])
    got = r["added"] + r["existing"]
    if got:
        return got[0]["uuid"]
    with LOCK:
        LIB.refresh()
        key = own_songs.same_path(path)
        t = next((t for t in LIB.tracks if any(own_songs.same_path(p) == key for p in t["paths"])), None)
    if not t:
        raise ValueError((r["skipped"] or [{}])[0].get("why") or "couldn't add it to the library")
    return t["uuid"]


def spotify_playlist(pid, name, uuids):
    """The synced playlist: ours with this id brought up to date (Spotify's order and name), else a new one in the
    Spotify folder. Its id."""
    with LOCK:
        LIB.refresh()
        cur = sidebar.find(LIB, pid) if pid else None
        if cur and cur.get("own") and not cur.get("folder"):
            sidebar.change(LIB, {"op": "remove-tracks", "id": pid, "tracks": cur["tracks"]})
            sidebar.change(LIB, {"op": "add-tracks", "id": pid, "tracks": uuids})
            if cur["name"] != name:
                sidebar.change(LIB, {"op": "rename", "id": pid, "name": name})
        else:
            folder = next((n["id"] for n in sidebar.flat(LIB) if n.get("folder") and n.get("own") and n["name"] == "Spotify"), None)
            folder = folder or sidebar.change(LIB, {"op": "new-folder", "name": "Spotify"})["id"]
            pid = sidebar.change(LIB, {"op": "new-playlist", "name": name, "tracks": uuids, "parent": folder})["id"]
        LIB.refresh()
    return pid


# ---- OneLibrary drives (rekordbox's USB format, djay Pro's too: onelibrary.py): import playlists, songs, grids, keys and
# hot cues. The drive is only read. New songs are copied off it (it'll be unplugged) into the data folder's Imported/

def onelib_root(root):
    """A mounted drive with a OneLibrary, or ValueError."""
    for d in onelibrary.drives():
        if d["root"] == root:
            return root
    raise ValueError("that drive isn't connected, or has no OneLibrary")


def onelib_dest(drive, path, root):
    """Where a song from the drive is copied to: the data folder's Imported/<drive>/<its path on the drive>."""
    rel = os.path.relpath(path, root)
    rel = rel[len("Contents" + os.sep):] if rel.startswith("Contents" + os.sep) else rel
    safe = re.sub(r'[/:\\]', "-", drive).strip() or "drive"
    return os.path.join(config.STEMS_ROOT, "Imported", safe, rel)


def onelib_match(r):
    """Each song on the drive: (song, library uuid or None). Matched by its id (title, artist, length: djay's id too) or
    by file name and size."""
    with LOCK:
        LIB.refresh()
        by_id = LIB.by_id
        by_file, by_path = {}, {}
        for t in LIB.tracks:
            for p in t["paths"]:
                by_path[own_songs.same_path(p)] = t
                try:
                    by_file[(os.path.basename(p).lower(), os.path.getsize(p))] = t
                except OSError:
                    pass
    out = []
    for s in r["songs"]:
        t = (by_path.get(own_songs.same_path(s["path"])) or by_id.get(own_songs.song_id(s["title"], s["artist"], s["duration"]))
             or by_file.get((s["fileName"].lower(), s["size"])))
        out.append((s, t["uuid"] if t else None))
    return out


def onelib_pick(r, playlist_ids):
    """The songs (content ids) in these playlists and folders (None: every song on the drive)."""
    if playlist_ids is None:
        return {s["cid"] for s in r["songs"]}
    want, kids = set(playlist_ids), {}
    for p in r["playlists"]:
        kids.setdefault(p["parent"], []).append(p)
    out, todo = set(), [p for p in r["playlists"] if p["id"] in want]
    while todo:
        p = todo.pop()
        out.update(p["songs"])
        todo.extend(kids.get(p["id"], []))
    return out


def onelib_preview(root):
    """What an import of this drive would do: its playlists, songs already here, songs to copy (and their size)."""
    r = onelibrary.read_drive(onelib_root(root))
    m = onelib_match(r)
    new = [s for s, u in m if not u and s["exists"]]
    return {"name": r["name"], "app": r["app"], "songs": len(r["songs"]), "inLibrary": sum(1 for _, u in m if u),
            "toCopy": len(new), "copyBytes": sum(s["size"] or 0 for s in new), "missing": sum(1 for s, u in m if not u and not s["exists"]),
            "withGrid": sum(1 for s in new if s["grid"]), "withCues": sum(1 for s in new if s["cues"]),
            "dest": os.path.join(config.STEMS_ROOT, "Imported"), "driveReady": config.drive_ready(),
            "playlists": [{"id": p["id"], "name": p["name"], "parent": p["parent"], "folder": p["folder"], "count": len(p["songs"])} for p in r["playlists"] if not p["smart"]],
            "history": len(r["history"])}


def onelib_import(root, playlist_ids=None):
    """Import in the background (onelibrary.status() follows it): copy the new songs, give them the drive's grid, key and
    hot cues, add them as if dropped, then the playlists (and History) in a folder named after the drive."""
    root = onelib_root(root)
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected: imported songs are copied there")
    if onelibrary.status().get("running"):
        raise ValueError("an import is already running")
    onelibrary._set(running=True, kind="import", source="onelibrary", phase="Reading the drive", done=0, total=0, error=None, result=None, drive=os.path.basename(root))
    threading.Thread(target=_onelib_run, args=(root, playlist_ids), daemon=True).start()
    return onelibrary.status()


def _onelib_run(root, playlist_ids):
    _lib_run(lambda: onelibrary.read_drive(root), playlist_ids, copy_from=root, label="OneLibrary")


def _lib_run(read, playlist_ids, copy_from=None, label="OneLibrary"):
    """An import from another DJ app's library (read(): onelibrary.read_drive's shape), followed by onelibrary.status().
    copy_from: a drive the new songs are copied off (it'll be unplugged); None: they're added where they are (Serato's
    library), and an import of the same library again rebuilds its folder and brings the app's newer grids and cues to
    songs it brought in before, unless they were changed here since (import_record)."""
    try:
        r = read()
        in_place = copy_from is None
        pick = onelib_pick(r, playlist_ids)
        m = [(s, u) for s, u in onelib_match(r) if s["cid"] in pick]
        new = [s for s, u in m if not u and s["exists"]]
        uuid_of = {s["cid"]: u for s, u in m if u}
        copied = []
        if in_place:
            copied = [(s, s["path"]) for s in new]
        else:
            onelibrary._set(phase="Copying songs", total=len(new))
            for k, s in enumerate(new):
                dest = onelib_dest(r["name"], s["path"], copy_from)
                if not (os.path.exists(dest) and os.path.getsize(dest) == s["size"]):
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copyfile(s["path"], dest + ".part")
                    os.replace(dest + ".part", dest)
                copied.append((s, dest))
                onelibrary._set(done=k + 1)
        onelibrary._set(phase="Adding songs")
        tags = _song_tags([d for _, d in copied]) if copied else []   # (no tags read: the import stops, and says so)
        tag_of = {t["path"]: t for t in tags if not t.get("error")}
        with LOCK:
            LIB.refresh()
            have = {t["uuid"] for t in LIB.tracks}
        kept = {"grids": 0, "cues": 0, "updated": 0}
        model = f"OneLibrary ({r['app']})" if label == "OneLibrary" else r["app"]
        record = import_record(r["root"]) if in_place else {}
        given = set()
        def give(s, u, title, artist, duration):
            """The app's grid, key and cues for a song new here; for one it brought in before (in place), its newer ones,
            unless they've been changed here since. Once a song (two files of one song: the first one's)."""
            if u in given:
                return
            given.add(u)
            before = record.get(u)
            grid = {**s["grid"], "key": s["key"], "keyMargin": None, "phaseShare": None, "barsClean": None, "model": model,
                    "trusted": True} if s["grid"] else None
            mine = phrase_grids.load(u)
            if grid and (not mine or (before and mine.get("model") == model and before.get("grid") == _grid_sig(mine)
                                      and _grid_sig(grid) != before.get("grid"))):
                phrase_grids.save(u, grid, title, artist)
                kept["updated" if mine else "grids"] += 1
            cues_now = phrase_cues.get(u)
            if s["cues"] and (cues_now is None or (before and cues_now == before.get("cues") and s["cues"] != before.get("srcCues"))):
                try:
                    phrase_cues.set_cues(u, s["cues"], duration)
                    kept["updated" if cues_now is not None else "cues"] += 1
                except ValueError:
                    pass
            if in_place:
                record[u] = {"grid": _grid_sig(grid), "cues": phrase_cues.get(u) if s["cues"] else None, "srcCues": s["cues"] or None}
        for s, dest in copied:
            t = tag_of.get(dest)
            if not t:
                continue
            u = own_songs.song_id(t["title"], t["artist"], t["duration"])
            uuid_of[s["cid"]] = u
            if u in have:
                continue   # (here already under another file: it keeps what it has)
            give(s, u, t["title"], t["artist"], t["duration"])
        if in_place:   # (songs brought in by an earlier import of this library: its newer grids and cues)
            for s, u in m:
                if u and u in record:
                    give(s, u, s["title"], s["artist"], s["duration"])
            import_record(r["root"], record)
        added = songs_add([d for _, d in copied]) if copied else {"added": [], "existing": []}
        onelibrary._set(phase="Making playlists")
        folder, made = None, 0
        with LOCK:
            LIB.refresh()
            name = lib_folder_name(r, label)
            before = next((n for n in sidebar.flat(LIB) if n.get("name") == name and n.get("folder") and n.get("own")), None)
            if before and in_place:   # (imported before, in place: the same folder, its playlists made again)
                folder = before["id"]
                for n in reversed(sidebar.subtree(LIB, [folder])[1:]):
                    sidebar.change(LIB, {"op": "delete", "id": n["id"]})
            else:
                if before:   # (a drive imported before: this one dated, the other left as it is)
                    name = f"{r['name']} ({label}, {time.strftime('%-d %b %Y %H:%M')})"
                folder = sidebar.change(LIB, {"op": "new-folder", "name": name})["id"]
            ids = {None: folder}
            for p in r["playlists"]:   # (parents come first: sorted by parent, then order)
                if p["smart"] or (playlist_ids is not None and not (set(p["songs"]) & pick) and not p["folder"]):
                    continue
                parent = ids.get(p["parent"], folder)
                if p["folder"]:
                    ids[p["id"]] = sidebar.change(LIB, {"op": "new-folder", "name": p["name"], "parent": parent})["id"]
                else:
                    tracks = [uuid_of[c] for c in p["songs"] if c in uuid_of]
                    ids[p["id"]] = sidebar.change(LIB, {"op": "new-playlist", "name": p["name"], "tracks": tracks, "parent": parent})["id"]
                    made += 1
            if r["history"]:
                hf = sidebar.change(LIB, {"op": "new-folder", "name": "History", "parent": folder})["id"]
                for h in r["history"]:
                    sidebar.change(LIB, {"op": "new-playlist", "name": h["name"], "tracks": [uuid_of[c] for c in h["songs"] if c in uuid_of], "parent": hf})
                    made += 1
            LIB.refresh()
        onelibrary._set(running=False, phase="Done", folderName=name, result={"copied": 0 if in_place else len(copied), "inLibrary": sum(1 for _, u in m if u),
                        "added": len(added.get("added") or []), "grids": kept["grids"], "cues": kept["cues"], "updated": kept["updated"], "playlists": made,
                        "folder": folder, "missing": sum(1 for s, u in m if not u and not s["exists"])})
    except Exception as e:  # noqa: BLE001 - shown in Settings
        onelibrary._set(running=False, phase="Stopped", error=str(e))


def _grid_sig(g):
    """A grid in brief, to tell whether it's changed: its first and last beats, how many, its first downbeat."""
    b = (g or {}).get("beats") or []
    return [round(b[0], 3), round(b[-1], 3), len(b), (g or {}).get("firstDownBeatIndex")] if b else None


IMPORTS_FILE = os.path.join(os.path.dirname(config.SETTINGS_FILE), "library-imports.json")


def import_record(root, record=None):
    """What an in-place import of this library gave each song ({uuid: {grid, cues}}), so an import again knows which
    ones are still as it left them. With record: keep it."""
    if record is None:
        return dict(datafile.read_or_empty(IMPORTS_FILE, {}).get(root) or {})
    d = dict(datafile.read(IMPORTS_FILE) or {})   # (as it is now: one that can't be read raises, and nothing is saved over it)
    d[root] = record
    datafile.write(IMPORTS_FILE, d, ensure_ascii=False)
    return record


# ---- other DJ apps' libraries on this Mac, imported in place (songs left where they are; the libraries only read):
# Serato DJ (serato_lib.py: a library per drive) and rekordbox 6 / 7 (rekordbox_lib.py: master.db) ----

LIB_APPS = {"serato": (serato_lib, "Serato"), "rekordbox": (rekordbox_lib, "rekordbox")}


def lib_folder_name(r, label):
    """The sidebar folder an app's library is imported into: "<drive> (Serato)", "rekordbox"."""
    return r["name"] if r["name"] == label else f"{r['name']} ({label})"


def lib_root(app, root):
    mod, label = LIB_APPS[app]
    for lib in mod.libraries():
        if lib["root"] == root:
            return root
    raise ValueError(f"no {label} library there")


def lib_preview(app, root):
    """What an import of this library would do: its playlists / crates, songs already here, songs to add, missing."""
    mod, label = LIB_APPS[app]
    r = mod.read_library(lib_root(app, root))
    m = onelib_match(r)
    new = [s for s, u in m if not u and s["exists"]]
    name = lib_folder_name(r, label)
    return {"name": r["name"], "app": r["app"], "folderName": name, "songs": len(r["songs"]), "inLibrary": sum(1 for _, u in m if u),
            "toAdd": len(new), "missing": sum(1 for s, u in m if not u and not s["exists"]),
            "withGrid": sum(1 for s in new if s["grid"]), "withCues": sum(1 for s in new if s["cues"]), "history": len(r["history"]),
            "again": any(n.get("name") == name and n.get("folder") for n in sidebar.flat(LIB)),
            "playlists": [{"id": p["id"], "name": p["name"], "parent": p["parent"], "folder": p["folder"], "count": len(p["songs"])}
                          for p in r["playlists"] if not p["smart"]]}


def lib_import(app, root, playlist_ids=None):
    mod, label = LIB_APPS[app]
    root = lib_root(app, root)
    if onelibrary.status().get("running"):
        raise ValueError("an import is already running")
    where = "" if app == "rekordbox" else f" ({os.path.basename(os.path.dirname(root)) if root != serato_lib.HOME_LIB else 'this Mac'})"
    onelibrary._set(running=True, kind="import", source=app, phase="Reading the library", done=0, total=0, error=None, result=None,
                    drive=label + where)
    threading.Thread(target=_lib_run, args=(lambda: mod.read_library(root), playlist_ids), kwargs={"copy_from": None, "label": label}, daemon=True).start()
    return onelibrary.status()


def onelib_targets():
    """Drives an export can go to: mounted volumes other than the startup disk that can be written (a USB drive or SD
    card): [{root, name, free, hasLibrary, format}]. Players read FAT32 and exFAT (and HFS+ on newer ones)."""
    out = []
    data = os.path.realpath(config.STEMS_ROOT or "/") + os.sep   # (the drive Phrase DJ's data is on: never offered)
    try:
        names = sorted(os.listdir("/Volumes"))
    except OSError:
        names = []
    for n in names:
        root = os.path.join("/Volumes", n)
        try:
            real = os.path.realpath(root)
            if real == "/" or data.startswith(real + os.sep) or not os.path.isdir(root) or not os.access(root, os.W_OK):
                continue
            st = os.statvfs(root)
        except OSError:
            continue
        fmt = ""
        try:
            fmt = subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=5).stdout
            fmt = next((ln.split("(")[1].split(",")[0] for ln in fmt.splitlines() if f" on {root} (" in ln), "")
        except (OSError, subprocess.TimeoutExpired, IndexError):
            fmt = ""
        out.append({"root": root, "name": n, "free": st.f_bavail * st.f_frsize, "hasLibrary": os.path.isfile(os.path.join(root, onelibrary.DB_REL)),
                    "format": fmt, "playerReadable": fmt in ("msdos", "exfat", "hfs", "")})
    return sorted(out, key=lambda d: not d["playerReadable"])


def onelib_export_songs(uuids):
    """Our songs as an export takes them: details, the file, the grid as it's used (your edits too), key, hot cues."""
    with LOCK:
        LIB.refresh()
        by = LIB.by_id
    out, missing = [], 0
    for u in dict.fromkeys(uuids):
        t = by.get(u)
        path = next((p for p in t.get("paths", []) if os.path.isfile(p)), None) if t else None
        if not t or not path:
            missing += 1
            continue
        g = current_grid(u)   # (takes the lock itself)
        with LOCK:
            rec = dx.get(LIB.db, "mediaItemUserData", u) or {}
        cues = [{"hotcue": c["number"], "time": c["time"], **({"endTime": c["endTime"]} if c.get("endTime") is not None else {}),
                 **({"name": c["comment"]} if c.get("comment") else {})}
                for c in rec.get("cuePoints") or [] if isinstance(c.get("number"), int) and 1 <= c["number"] <= 8
                and c.get("time") is not None and c["time"] >= 0]
        out.append({"uuid": u, "title": t["title"], "artist": t["artist"], "path": path, "duration": t["duration"], "bpm": t["bpm"],
                    "keyIndex": t.get("key"), "rating": t.get("rating"), "cues": cues,
                    "grid": {k: g.get(k) for k in ("beats", "firstDownBeatIndex", "beatsPerBar")}})
    return out, missing


def onelib_export(root, ids):
    """Export these playlists and folders (sidebar ids) to a drive, in the background (onelibrary.status())."""
    if not any(d["root"] == root for d in onelib_targets()):
        raise ValueError("that drive isn't connected or can't be written")
    if onelibrary.status().get("running"):
        raise ValueError("an import or export is already running")
    with LOCK:
        LIB.refresh()
        nodes = sidebar.subtree(LIB, ids)
    if not any(not n["folder"] and n["songs"] for n in nodes):
        raise ValueError("those playlists have no songs")
    onelibrary._set(running=True, kind="export", phase="Getting ready", done=0, total=0, error=None, result=None, drive=os.path.basename(root), folderName=None)
    threading.Thread(target=_onelib_export_run, args=(root, nodes), daemon=True).start()
    return onelibrary.status()


def _onelib_export_run(root, nodes):
    try:
        songs, missing = onelib_export_songs([u for n in nodes for u in n["songs"]])
        need = sum(os.path.getsize(s["path"]) for s in songs)
        if need > os.statvfs(root).f_bavail * os.statvfs(root).f_frsize:
            raise ValueError(f"not enough room on the drive: {need / 1e9:.1f} GB of songs")
        r = onelibrary.export_drive(root, songs, nodes, lambda done, total, phase: onelibrary._set(done=done, total=total, phase=phase))
        onelibrary._set(running=False, phase="Done", result={**r, "missing": missing})
    except Exception as e:  # noqa: BLE001 - shown in Settings
        onelibrary._set(running=False, phase="Stopped", error=str(e))


# ---- watched folders (Settings ▸ Library): new music in them is added as if it had been dropped, a song that moved
# inside one follows its file, and a song that came from one leaves when its file is gone, but only while the folder
# itself is there (an unplugged drive empties nothing; songs dropped by hand never leave on their own). Polled every
# WATCH_EVERY seconds, and at once after a change or "Check now": the standard library has no file events. A file
# looked at already (in djay's library under another path, or unreadable) isn't read again until it changes.
class _WatchState(TypedDict):
    lock: LockType
    wake: threading.Event
    seen: dict[str, float]
    last: float | None
    scanning: bool
    added: int
    moved: int
    removed: int
    error: str | None


WATCH: _WatchState = {"lock": threading.Lock(), "wake": threading.Event(), "seen": {}, "last": None, "scanning": False,
                      "added": 0, "moved": 0, "removed": 0, "error": None}
WATCH_EVERY = 120
WATCH_BATCH = 200   # files a tag read (one helper process each)


def watch_folders():
    return [f for f in (config.load_settings().get("watchFolders") or []) if isinstance(f, str)]


def _under(path, folder):
    return bool(path) and own_songs.same_path(path).startswith(own_songs.same_path(folder).rstrip(os.sep) + os.sep)


def watch_scan():
    """One look at every watched folder. Returns what changed {added, moved, removed}."""
    if not WATCH["lock"].acquire(blocking=False):
        return {"busy": True}   # (a look already under way)
    WATCH["scanning"] = True
    try:
        folders = [f for f in watch_folders() if os.path.isdir(f)]
        with LOCK:
            LIB.refresh()
            known = {own_songs.same_path(p) for t in LIB.tracks for p in t["paths"]}
        new = []
        for f in folders:
            for p in own_songs.expand([f], limit=None)[0]:
                sp = own_songs.same_path(p)
                if sp in known:
                    continue
                try:
                    mt = os.path.getmtime(p)
                except OSError:
                    continue
                if WATCH["seen"].get(sp) != mt:
                    new.append((p, sp, mt, f))
        added = moved = 0
        for i in range(0, len(new), WATCH_BATCH):   # (new files first: a moved song is found again before it'd leave)
            part = new[i:i + WATCH_BATCH]
            r = songs_add([p for p, *_ in part], sources={p: f for p, _, _, f in part})
            added, moved = added + len(r["added"]), moved + r["moved"]
            for _, sp, mt, _ in part:
                WATCH["seen"][sp] = mt
        gone = [u for u, s in own_songs.songs().items() if s.get("from") and any(_under(s.get("path"), f) for f in folders)
                and not os.path.exists(s["path"])]
        if gone:
            songs_remove(gone)
        WATCH.update(added=WATCH["added"] + added, moved=WATCH["moved"] + moved, removed=WATCH["removed"] + len(gone), error=None)
        if added or moved or gone:
            print(f"watched folders: {added} added, {moved} moved, {len(gone)} gone", file=sys.stderr, flush=True)
        return {"added": added, "moved": moved, "removed": len(gone)}
    except (ValueError, OSError, subprocess.SubprocessError) as e:
        WATCH["error"] = str(e)
        print(f"watched folders: {e}", file=sys.stderr, flush=True)
        return {"error": str(e)}
    finally:
        WATCH["scanning"] = False
        WATCH["last"] = time.time()
        WATCH["lock"].release()


def _watch_loop():
    time.sleep(8)   # (the server's up first)
    while True:
        if watch_folders():
            watch_scan()
        WATCH["wake"].wait(WATCH_EVERY)
        WATCH["wake"].clear()


def watch_status():
    mine = own_songs.songs()
    return {"folders": [{"path": f, "exists": os.path.isdir(f), "songs": sum(s.get("from") == f for s in mine.values())} for f in watch_folders()],
            "last": WATCH["last"], "scanning": WATCH["scanning"], "error": WATCH["error"],
            "added": WATCH["added"], "moved": WATCH["moved"], "removed": WATCH["removed"], "every": WATCH_EVERY}


DJAY6_SYNC = {"running": False, "again": False}
DJAY6_LOCK = threading.Lock()
DJAY6_RUN = threading.Lock()   # (one pass at a time: the background one, or a song just estimated)
DJAY6_NONE = {}   # uuid -> the (evidence, estimate) signatures djay 6's points gave no grid on: not worked out again till one changes


def djay6_sync(uuids=None):
    """Work out the djay 6 grid (djay_hints) of each song whose djay 6 data, or estimate, changed since its grid was
    worked out, and save it beside the song's estimate (phrase_grids.set_djay6): the given songs, or every song djay 6
    has analysed that has no djay 5 grid (LIB.djay6_ev). The library's lists are read again after, when one changed.
    Returns how many changed."""
    if not config.drive_ready():
        return 0
    with LOCK:
        evs = dict(LIB.djay6_ev)
        rows = dict(LIB.by_id)
        known = LIB.djay5_known
    changed, kinds = 0, {}
    with DJAY6_RUN:
        state = phrase_grids.djay6_state()   # (from each file as it is now, read again only where it changed)
        todo = list(evs) if uuids is None else [u for u in uuids if u in evs]
        if uuids is None and known:   # (a song djay 6 no longer has anything readable for, or one with a djay 5 grid: its
            # djay 6 grid goes. Not while which songs have a djay 5 grid isn't known)
            todo += [u for u, st in state.items() if st["has"] and u not in evs and u in rows]
        for u in todo:
            ev = evs.get(u)
            s, st = djay_hints.sig(ev), state.get(u) or {}
            if st.get("has") and st["version"] == djay_hints.ALGO and st["sig"] == s and st["rawSig"] == st["raw"]:
                continue   # (up to date)
            if not st.get("has") and (ev is None or DJAY6_NONE.get(u) == (s, st.get("raw"))):
                continue   # (worked out before, on these points and this estimate: no grid)
            e = phrase_grids.read(u)
            raw = e if phrase_grids.has_estimate(e) else None
            old, rs = (e or {}).get("djay6"), djay_hints.raw_sig(raw)
            if old and old.get("version") == djay_hints.ALGO and old.get("sig") == s and old.get("rawSig") == rs:
                continue
            block = djay_hints.solve(ev, raw)
            if block is None:
                DJAY6_NONE[u] = (s, rs)
                if old is None:
                    continue
            t = rows.get(u) or {}
            try:
                phrase_grids.set_djay6(u, block, t.get("title"), t.get("artist"))
            except OSError as err:
                print(f"djay 6 grid: {t.get('artist')} - {t.get('title')} ({u[:8]}): can't be saved: {err}", file=sys.stderr, flush=True)
                continue
            changed += 1
            kind = block["how"] if block else "removed"
            kinds[kind] = kinds.get(kind, 0) + 1
            what = (djay_hints.describe(block) if block else "removed (djay 6's points no longer give one)" if ev else
                    "removed (its djay 5 grid stays, or djay 6 has nothing readable for it now)")
            print(f"djay 6 grid: {t.get('artist')} - {t.get('title')} ({u[:8]}): {what}", file=sys.stderr, flush=True)
    if changed:
        print(f"djay 6 grids: {changed} changed (" + ", ".join(f"{n} {k}" for k, n in sorted(kinds.items()))
              + f"); {len(evs)} of the songs djay 6 has analysed have no djay 5 grid", file=sys.stderr, flush=True)
        with LOCK:
            LIB.dirty = True
    return changed


def djay6_sync_soon():
    """djay6_sync for every song djay 6 has analysed, in the background (one at a time: asked again while one runs, it
    runs once more after)."""
    with DJAY6_LOCK:
        if DJAY6_SYNC["running"]:
            DJAY6_SYNC["again"] = True
            return
        DJAY6_SYNC["running"] = True

    def run():
        while True:
            try:
                djay6_sync()
            except Exception as err:  # noqa: BLE001 - a grid that can't be worked out never stops the library
                print(f"djay 6 grids: {type(err).__name__}: {err}", file=sys.stderr, flush=True)
            with DJAY6_LOCK:
                if not DJAY6_SYNC["again"]:
                    DJAY6_SYNC["running"] = False
                    return
                DJAY6_SYNC["again"] = False
    threading.Thread(target=run, name="djay6-sync", daemon=True).start()


# ---- djay 6's grid, seen in djay (djay_seen.py): the app (DjayLearn.swift) drives djay and reads its waveform

def learn_songs(pid):
    """A djay playlist's (or folder's) songs for Settings ▸ Library's "Learn grids from djay": each one's uuid, title,
    artist and whether to learn it: not one with a djay 5 grid (that one stays: djay 6 mostly shows it too), nor one
    already learned."""
    with LOCK:
        LIB.refresh()
        p = LIB.playlist(pid)
        by_id = LIB.by_id
    if not p:
        return None
    six = phrase_grids.djay6_summaries()
    seen = {u for u, e in six.items() if e["how"] == "seen"}
    again = {u for u in seen if six[u].get("again")}   # (a part unseen, or asked for: learned again)
    songs = []
    for u in p["tracks"]:
        t = by_id.get(u)
        if t:
            has = bool(phrase_grids.sections(u))
            songs.append({"uuid": u, "title": t.get("title"), "artist": t.get("artist"), "djay5": bool(t.get("djay")),
                          "seen": u in seen, "learn": not t.get("djay") and (u not in seen or u in again), "hasSections": has,
                          "sections": not has or u in again})
    # toLearn: songs to visit (a grid to learn, or djay 6's sections to read); seen: grids learned before
    return {"id": pid, "name": p.get("name"), "songs": songs, "toLearn": sum(s["learn"] or s["sections"] for s in songs),
            "grids": sum(s["learn"] for s in songs), "seen": sum(s["seen"] for s in songs),
            "djay5": sum(s["djay5"] for s in songs), "withSections": sum(s["hasSections"] for s in songs)}


def learn_identify(pid, title, artist, force=False, yardstick=False):
    """The song djay shows ({uuid, title, learn}), from its title and artist as read off djay's screen, among the
    playlist's songs (then the whole library). learn: no djay 5 grid and not learned yet (force: learn it again).
    sections: djay 6's sections not read yet (force: read them again), for every song, djay 5 grid or not.
    yardstick (testing: PhraseDJ --djay-learn … yardstick): songs with djay 5's grid too, to score the learner against
    it; their learned grid is kept but never used (djay 5's comes first)."""
    d = learn_songs(pid) if pid else None
    songs = (d or {}).get("songs") or []
    u = djay_seen.identify(title, artist, songs)
    if not u:
        with LOCK:
            pool = [{"uuid": t["uuid"], "title": t.get("title"), "artist": t.get("artist")} for t in LIB.tracks]
        u = djay_seen.identify(title, artist, pool)
    if not u:
        return {"uuid": None}
    with LOCK:
        t = LIB.by_id.get(u) or {}
    s = next((x for x in songs if x["uuid"] == u), None)
    six = (phrase_grids.djay6_summaries().get(u) or {})
    djay5, seen = bool(t.get("djay")), six.get("how") == "seen"
    force = force or bool(six.get("again"))   # (a part unseen, or Learn djay 6 Grid Again)
    return {"uuid": u, "title": t.get("title"), "artist": t.get("artist"), "inPlaylist": s is not None,
            "djay5": djay5, "seen": seen, "learn": (yardstick or not djay5) and (force or not seen),
            "sections": force or not phrase_grids.sections(u)}


LEARN_STATUS: dict = {}   # the app's last word on a run of Learn grids from djay (DjayLearn.swift), with "at"


def learn_status():
    """A run of Learn grids from djay for the activity indicator: while it runs, and a few minutes after it ends."""
    s = dict(LEARN_STATUS)
    if not s:
        return None
    ended = s.get("state") not in ("running", "paused")
    if time.time() - s["at"] > (300 if ended else 3600):   # (an app that went away mid-run says nothing more)
        return None
    return s


def learn_again(uuids):
    """A song's menu: Learn djay 6 Grid Again. Its learned grid stays in use until the next run of a playlist it's in
    learns it again. Returns how many songs were marked."""
    n = 0
    for u in uuids:
        e = phrase_grids.read(u) or {}
        block = e.get("djaySeen")
        if block and not block.get("again"):
            phrase_grids.set_seen(u, {**block, "again": True})
            n += 1
    with LOCK:
        LIB.dirty = True
    return n


def learn_song(r):
    """One song's readings from the app: kept (djay_seen.save_readings), worked out, and saved as its djay 6 grid.
    Returns what the page shows."""
    u = str(r.get("uuid") or "")
    with LOCK:
        t = LIB.by_id.get(u)
    if not t:
        raise ValueError("that song isn't in your library")
    if not isinstance(r.get("shots"), list) or not r.get("clock0"):
        raise ValueError("no readings")
    r["learned"] = djay_seen.stamp()
    r.pop("songZoom", None)
    djay_seen.save_readings(r)
    block = djay_seen.solve(r, djay_seen.session_zoom(r.get("session")))
    if block and block.get("zoomFrom") == "song":   # (a steady song fits djay's zoom itself: the session's others use it)
        r["songZoom"] = block["zoom"] / 1000
        djay_seen.save_readings(r)
    phrase_grids.set_seen(u, block, t.get("title"), t.get("artist"))
    what = djay_seen.describe(block) if block else "djay shows no beat grid for it"
    if isinstance(r.get("sectionBar"), dict):
        what += "; " + learn_sections(u, r["sectionBar"], (block or {}).get("length") or r.get("clock0"), log=False)["about"]
    print(f"djay 6 grid: {t.get('artist')} - {t.get('title')} ({u[:8]}): {what}", file=sys.stderr, flush=True)
    with LOCK:
        LIB.dirty = True
    return {"uuid": u, "title": t.get("title"), "ok": bool(block), "about": what, **(djay_seen.summary(block) or {})}


def learn_sections(u, bar, length=None, log=True):
    """djay 6's sections from the app's reading of djay's section bar (djay_seen.sections), each start on the song's beat
    (the grid it plays on: djay 5's, the one learned from djay 6, or the estimate), kept as the song's djay 6 sections:
    its sections wherever you haven't made your own (phrasing/analyze.py). Returns what the page shows."""
    with LOCK:
        t = LIB.by_id.get(u)
    if not t:
        raise ValueError("that song isn't in your library")
    seen = (phrase_grids.read(u) or {}).get("djaySeen") or {}
    length = length or seen.get("length") or t.get("duration")
    block = djay_seen.sections(bar, float(length or 0), current_grid(u).get("beats") or None)
    phrase_grids.set_sections(u, block, t.get("title"), t.get("artist"))
    what = djay_seen.describe_sections(block)
    if log:
        print(f"djay 6 sections: {t.get('artist')} - {t.get('title')} ({u[:8]}): {what}", file=sys.stderr, flush=True)
    return {"uuid": u, "title": t.get("title"), "ok": bool(block and block["sections"]), "about": what}


def learn_finish(session):
    """The session's songs worked out again with its zoom, now that every song is in (a song learned early had only its
    own seek 0/1 pair, or the few songs before it). Returns how many changed."""
    zoom = djay_seen.session_zoom(session)
    changed = 0
    for r in djay_seen.all_readings():
        if r.get("session") != session or not zoom:
            continue
        old = (phrase_grids.read(r["uuid"]) or {}).get("djaySeen")
        block = djay_seen.solve(r, zoom)
        if block and old and block["beats"] == old.get("beats"):
            continue
        with LOCK:
            t = LIB.by_id.get(r["uuid"]) or {}
        phrase_grids.set_seen(r["uuid"], block, t.get("title"), t.get("artist"))
        changed += 1
    if changed:
        print(f"djay 6 grids seen in djay: {changed} worked out again with the session's zoom ({zoom * 1000:.4f} ms per pixel)",
              file=sys.stderr, flush=True)
        with LOCK:
            LIB.dirty = True
    return changed


def _no_djay_grid(uuid):
    return not ((dx.analysis(uuid, full=False) or {}).get("beatGrid") or {}).get("beats")


def _est_file(t):
    return next((p for p in t.get("paths") or [] if os.path.isfile(p)), None)


def estimate_candidates():
    """The library's songs an estimate could help: a file on this Mac, and no estimate yet or one made another way than
    Settings now asks (not one imported from a DJ app). Songs djay has analysed only when Settings prefers Phrase's grids."""
    s = config.load_settings()
    analysed, allowed = _analysed(s["djay"].get("metadata") or config.DJAY_METADATA)
    if not allowed and dx.available():
        return []
    if not config.grids().get("useDjay", True):
        analysed = set()
    algo = config.grids()["algorithm"]
    made = {u for u, e in phrase_grids.summaries().items() if e.get("trusted") or e.get("algorithm") == algo}
    if config.grids().get("useDjay", True):   # (djay 6's own grid, seen or rebuilt: no estimate needed)
        made |= {u for u, e in phrase_grids.djay6_summaries().items() if e["how"] in phrase_grids.EXACT}
    with LOCK:
        rows = [t for t in LIB.tracks if t["uuid"] not in analysed and t["uuid"] not in made]
    return [t["uuid"] for t in rows if _est_file(t)]


def estimate_request(uuids, urgent=False):
    """Add songs to the queue. A song with a djay grid is refused here, while djay's grids are preferred (Settings), and
    checked again before saving. urgent: a song being loaded on a deck: first, and not held while music plays."""
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected, so an estimate can't be saved right now")
    with LOCK:
        by_id = LIB.by_id
    added = dict.fromkeys(uuids)
    rebuilt = {u for u, e in phrase_grids.djay6_summaries().items() if e["how"] in phrase_grids.EXACT}
    for u in added:
        t = by_id.get(u)
        if not t:
            raise ValueError("that song isn't in your library")
        if config.grids().get("useDjay", True) and (not _no_djay_grid(u) or u in rebuilt):
            raise ValueError(f"that song has {'djay 6' if u in rebuilt else 'djay'}'s grid, which is kept (Settings ▸ Library can prefer Phrase DJ's own)")
        if not _est_file(t):
            raise ValueError("this song's file isn't on this Mac: is its drive connected?")
    with EST_COND:
        if not EST["waiting"] and not EST["current"]:
            EST.update(done=0, total=0, failed={}, finished=set())
        new = [u for u in added if u not in EST["waiting"] and u != EST["current"]]
        for u in new:
            EST["failed"].pop(u, None)
            EST["finished"].discard(u)
        if urgent:   # (one already waiting in the background, on a deck now: first, and not held while music plays)
            moved = [u for u in added if u in EST["waiting"]]
            for u in moved:
                EST["waiting"].remove(u)
            EST["waiting"][:0] = moved
            EST["urgent"].update(moved)
        # one song (asked for from its page) goes first; a whole library goes to the back
        if len(new) == 1 or urgent:
            EST["waiting"][:0] = new
        else:
            EST["waiting"].extend(new)
        if urgent:
            EST["urgent"].update(new)
        EST["total"] += len(new)
        EST_COND.notify_all()
    return estimate_status()


def analyse_request(uuids, urgent=False):
    """Analyse in a library's menu, or a song loaded on a deck: the songs with no djay grid and no estimate yet go into
    the estimate queue (their beat grid and key, from the audio); the rest are counted. urgent (a deck waiting for it):
    first in the queue, and not held while music plays (one song, about 15 s: the deck can't play it without)."""
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected, so an analysis can't be saved right now")
    with LOCK:
        by_id = LIB.by_id
    made = phrase_grids.summaries()
    rebuilt = {u for u, e in phrase_grids.djay6_summaries().items() if e["how"] in phrase_grids.EXACT}   # (djay 6's own grid: no estimate needed)
    out = {"queued": 0, "hasGrid": 0, "estimated": 0, "noFile": 0, "gone": 0}
    need = []
    for u in dict.fromkeys(u for u in uuids if isinstance(u, str)):
        t = by_id.get(u)
        if not t:
            out["gone"] += 1
        elif not _no_djay_grid(u) or u in rebuilt:
            out["hasGrid"] += 1
        elif u in made:
            out["estimated"] += 1
        elif not _est_file(t):
            out["noFile"] += 1
        else:
            need.append(u)
    if need:
        estimate_request(need, urgent=urgent)
        out["queued"] = len(need)
    return {**out, "paused": paused_for_music(), **estimate_status(need[0] if len(need) == 1 else None)}



def estimate_now(uuid, wait=120):
    """A song loaded on a deck with no grid at all: estimated ahead of the rest, waited for. True once it has a grid."""
    if not config.grids().get("auto", True):
        return False
    try:
        estimate_request([uuid], urgent=True)
    except ValueError:
        return False
    end = time.time() + wait
    with EST_COND:
        while time.time() < end and (EST["current"] == uuid or uuid in EST["waiting"]):
            EST_COND.wait(1)
        return uuid in EST["finished"]


def estimate_auto():
    """Settings ▸ Library ▸ grids estimated on their own (the default): every song without a grid, to the back of the
    queue (it waits while music plays)."""
    if not config.grids().get("auto", True):
        return
    try:
        need = estimate_candidates()
        if need:
            estimate_request(need)
            print(f"grid estimates: {len(need)} song(s) without a grid queued", file=sys.stderr, flush=True)
    except ValueError as e:
        print(f"grid estimates: not queued ({e})", file=sys.stderr, flush=True)


def estimate_stop():
    with EST_COND:
        EST["waiting"].clear()
        EST["urgent"].clear()
        if EST["proc"] and EST["current"]:
            EST["stopping"] = True
            EST["proc"].kill()
        EST_COND.notify_all()
    return estimate_status()


def estimate_clear():
    """The last batch's count and failures forgotten (the activity menu's Clear all); nothing while one runs."""
    with EST_COND:
        if not EST["waiting"] and not EST["current"]:
            EST.update(done=0, total=0, failed={}, finished=set())
    return estimate_status()


# how long one estimate takes (measured 2026-11-26 on an M-series Mac: 2-3 s for a 4-5 minute song, plus ~5 s to start
# the model when it isn't running yet): for the progress bars, which fill by the time it should take
EST_START, EST_PER_SECOND = 5.0, 0.012


def estimate_status(uuid=None, queue=False):
    """The queue: counts; `uuid`: that song's state, and (running) how far along it should be; `queue`: the songs in it,
    the one running first (a library shows them)."""
    with EST_COND:
        cur = EST["current"]
        out: dict[str, object] = {"running": bool(cur or EST["waiting"]), "current": cur, "waiting": len(EST["waiting"]),
                                  "done": EST["done"], "total": EST["total"], "failed": len(EST["failed"]), "held": EST["held"]}
        started = EST["startedAt"]
        if cur and started is not None:
            out["elapsed"], out["expected"] = round(time.time() - started, 2), EST["expected"]
        if queue:
            out["queue"] = ([cur] if cur else []) + list(EST["waiting"])
        if uuid:
            out["song"] = "running" if uuid == cur else "waiting" if uuid in EST["waiting"] else "failed" if uuid in EST["failed"] \
                else "done" if uuid in EST["finished"] else None
            out["error"] = EST["failed"].get(uuid)
    return out


def _est_held():
    """Why the analysis queue waits, or None. Only for music playing (the app's pause), and never for a song a deck is
    waiting for. Not for a stem job running (one is, nearly always, through a library's re-separation; the beat model
    is small next to the separator), nor for the stems queue paused by you."""
    with EST_COND:
        urgent = bool(EST["waiting"]) and EST["waiting"][0] in EST["urgent"]
    if paused_for_music() and not urgent:
        return "Waiting: music is playing (it starts once nothing has played for 3 minutes)"
    return None


def _est_one(p, uuid, t):
    """One song through the worker: its answer, saved unless djay's grid is preferred and the song has one by now.
    False: the worker is gone."""
    p.stdin.write(json.dumps({"uuid": uuid, "path": _est_file(t), "algorithm": config.grids()["algorithm"]}) + "\n")
    p.stdin.flush()
    if not select.select([p.stdout], [], [], 600)[0]:   # (ten minutes is no song's time: something has hung)
        p.kill()
    line = p.stdout.readline()
    if not line:
        return False
    a = json.loads(line)
    if a.get("error"):
        raise ValueError(a["error"])
    if config.grids().get("useDjay", True) and not _no_djay_grid(uuid):   # djay analysed it meanwhile: its grid stands
        return True
    phrase_grids.save(uuid, a["grid"], t.get("title"), t.get("artist"))
    print(f"grid estimate: {t.get('artist')} - {t.get('title')} ({uuid[:8]}): {a['grid']['bpm']} BPM, {a['grid'].get('picked')}'s grid", file=sys.stderr, flush=True)
    if uuid in LIB.djay6_ev:   # (djay 6's points, on the new estimate; the song's row read again, from the grid that wins)
        djay6_sync([uuid])
        with LOCK:
            LIB.dirty = True
    with LOCK:
        t.update(bpm=a["grid"]["bpm"], bpm0=a["grid"]["bpm"], estimated=True, phaseShare=a["grid"].get("phaseShare"), barsClean=a["grid"].get("barsClean"),
                 picked=a["grid"].get("picked"), review=a["grid"].get("review"))
        if t.get("key") is None:
            t.update(key=a["grid"]["key"], keyEstimated=True)
    return True


def estimate_worker():
    p = None
    while True:
        with EST_COND:
            while not EST["waiting"]:
                if p:   # (nothing left to do: the model's memory goes back)
                    p.communicate(); p = EST["proc"] = None
                EST["held"] = None
                EST_COND.wait()
        held = _est_held()
        with EST_COND:
            urgent = bool(EST["waiting"]) and EST["waiting"][0] in EST["urgent"]
            EST["held"] = None if urgent else held
            if held and not urgent:
                if p:   # (its models' memory, several GB, goes back while the music plays; the next one starts them again)
                    p.communicate(); p = EST["proc"] = None
                EST_COND.wait(1)
                continue
            if not EST["waiting"]:
                continue
            uuid = EST["current"] = EST["waiting"].pop(0)
            EST["urgent"].discard(uuid)
            warm = bool(p and p.poll() is None)
        with LOCK:
            dur = (LIB.by_id.get(uuid) or {}).get("duration") or 300
        with EST_COND:
            EST["startedAt"], EST["expected"] = time.time(), round((0 if warm else EST_START) + 1 + EST_PER_SECOND * dur, 1)
        err = None
        try:
            if not p or p.poll() is not None:
                p = subprocess.Popen([*config.STEMS_RUN, os.path.join(HERE, "estimate_worker.py")], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, text=True, bufsize=1)
                with EST_COND:
                    EST["proc"] = p
            with LOCK:
                t = LIB.by_id.get(uuid, {})
            if not _est_one(p, uuid, t):
                err = "the estimate stopped before it finished"
                p.kill(); p.wait()   # (gone, stopped or hung: reaped, not left a zombie)
                p = None
        except Exception as e:  # noqa: BLE001 - one song's failure doesn't stop the rest
            err = str(e) or type(e).__name__
        with EST_COND:
            EST["current"], EST["startedAt"] = None, None
            EST["done"] += 1
            if EST["stopping"]:   # (you stopped it: not a failure)
                EST["stopping"] = False
            elif err:
                EST["failed"][uuid] = err
                print(f"grid estimate failed: {uuid[:8]}: {err}", file=sys.stderr, flush=True)
            else:
                EST["finished"].add(uuid)
            EST_COND.notify_all()


def stems_worker():
    """Runs one separation at a time (the GPU is the bottleneck), always the first waiting job in queue order.
    Output is merged into one pipe so a chatty model can't fill stderr and stall the job. While the queue is
    paused, waiting jobs stay waiting (the one running finishes). JOB_QUEUE only wakes it up."""
    while True:
        JOB_QUEUE.get()
        while True:
            while queue_paused() or yielding():
                time.sleep(1)
            job = next_job()
            if job is None:
                break
            uuid = job["uuid"]
            run_one(uuid, job)


def run_one(uuid, job):
    """Run one job; whatever happens, the worker carries on with the next."""
    try:
        run_job(uuid, job)
    except Exception as e:  # never let one job take the worker down with it
        job.pop("proc", None)
        job.update(state="error", error=f"{type(e).__name__}: {e}", finishedAt=time.time())
        save_queue()
    announce(job)
    took = (job.get("finishedAt") or time.time()) - (job.get("startedAt") or time.time())
    print(f"stems: {uuid[:8]} {job['state']} ({job.get('quality')}) in {took:.0f} s{': ' + job['error'] if job.get('error') else ''}", file=sys.stderr, flush=True)
    if job["state"] == "done":
        try:
            phrasing(uuid)  # analyze the phrasing now (with the new stems) so the page opens ready
        except Exception:
            pass


STEM_STALL = 600   # seconds with no output from a separation before it's taken as hung (run_job)


# ---- real-time stems first: while a deck plays a song with live stems (the app says so every ~10 s, StemPause.swift),
# the separation running now is frozen (SIGSTOP) and none starts, so the GPU is the live stems'. Frozen, not stopped:
# nothing is lost, and it carries on where it was once the app stops asking (or 45 s after it last did: an app that quit
# or crashed). Measured 2026-11-27, M2 Pro: live stems 1.2x real time beside a Best separation, 2.1x with it frozen.
# But a frozen separation keeps its GPU memory (it can't be swapped out: ~5.4 GB in its drums and bass step), and on that
# 16 GB Mac it and the live model took 9.8 GB, so everything else swapped and songs loaded slowly. So under
# FREEZE_MIN_GB of memory it's stopped instead and goes back to the front of the queue (starting again later: up to a
# song's separation lost, ~8 min at most). ----
FREEZE_MIN_GB = 32
MAC_GB = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / 2 ** 30
YIELD = {"until": 0.0}
YIELD_LOCK = threading.Lock()
YIELD_SECONDS = 45


def yielding():
    return time.time() < YIELD["until"]


def stems_yield(seconds):
    """The app: live stems are playing (seconds > 0: for that long, unless asked again), or not any more (0)."""
    with YIELD_LOCK:
        YIELD["until"] = time.time() + min(float(seconds), 120) if seconds > 0 else 0.0
    apply_yield()


def _job_pids(p):
    """The separation's process and its own (ffmpeg, while it decodes)."""
    kids = subprocess.run(["pgrep", "-P", str(p.pid)], capture_output=True, text=True).stdout.split()
    return [p.pid, *(int(k) for k in kids)]


def apply_yield():
    """The running separation frozen or carried on (or, on a Mac with less memory, stopped), as the app last asked."""
    on = yielding()
    with YIELD_LOCK:
        for j in list(JOBS.values()):
            p = j.get("proc")
            if j.get("state") != "running" or not p or p.poll() is not None or bool(j.get("frozen")) == on:
                continue
            if on and MAC_GB < FREEZE_MIN_GB:   # (stopped; run_job puts it back first in the queue)
                if not j.get("yielded"):
                    j.update(yielded=True, msg="Stopped for real-time stems: starts again after")
                    p.terminate()
                    print(f"stems: stopped {j.get('title')!r} for real-time stems ({MAC_GB:.0f} GB Mac): it starts again after",
                          file=sys.stderr, flush=True)
                continue
            for pid in _job_pids(p):
                try:
                    os.kill(pid, signal.SIGSTOP if on else signal.SIGCONT)
                except OSError:
                    pass
            if on:
                j.update(frozen=True, msgBefore=j.get("msg"), msg="Paused while real-time stems play")
            else:
                j.update(frozen=False, msg=j.pop("msgBefore", None) or j.get("msg"))
            print(f"stems: {'froze' if on else 'carried on with'} {j.get('title')!r} (real-time stems {'playing' if on else 'done'})",
                  file=sys.stderr, flush=True)


def yield_watch():
    """Every 2 s: a yield that ran out carries the separation on; one that started since is frozen too."""
    while True:
        time.sleep(2)
        try:
            apply_yield()
        except Exception as e:   # (never stop watching)
            print(f"stems: yield watch: {e}", file=sys.stderr, flush=True)


def run_job(uuid, job):
    job.update(state="running", pct=1, msg="Starting", startedAt=time.time())
    save_queue()
    tail = []
    job["quality"] = job.get("quality") if job.get("quality") in QUALITIES else stem_quality()   # (Fast / High, queued before: Best)
    p = subprocess.Popen([*config.STEMS_RUN, os.path.join(HERE, "stems", "separate.py"), uuid,
                          "--src", job["src"], "--dest", job["dest"], "--quality", job["quality"]],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
    job["proc"] = p
    # a watchdog: no output at all for STEM_STALL seconds (every stage reports progress far more often) and the job is
    # taken as hung, stopped and marked failed, so the queue goes on (it had no limit: a hung separation held it)
    heard = [time.monotonic()]
    stalled = threading.Event()

    def watch():
        while p.poll() is None:
            if job.get("frozen"):   # (frozen for real-time stems: not a hang)
                heard[0] = time.monotonic()
            if time.monotonic() - heard[0] > STEM_STALL:
                stalled.set(); p.kill(); return
            time.sleep(5)
    threading.Thread(target=watch, daemon=True).start()
    span, pinned = None, False  # (start %, end %) of the current model pass, for its own progress bar
    assert p.stdout is not None  # stdout=PIPE
    for line in p.stdout:  # text mode turns the models' \r progress updates into lines
        heard[0] = time.monotonic()
        line = line.rstrip("\n")
        if line.startswith("SPAN "):   # the next model pass fills this part of the bar
            _, a, b = line.split()
            span = (float(a), float(b)); pinned = True
            continue
        if line.startswith("PROGRESS "):
            _, pct, msg = line.split(" ", 2)
            job.update(pct=float(pct), msg=msg)
            if not pinned:
                span = STAGE_SPANS.get(msg.split(" (")[0])
            pinned = False
            continue
        m2 = re.search(r"(\d{1,3})%\|", line)
        if m2 and span:
            job["pct"] = max(job["pct"], span[0] + (span[1] - span[0]) * min(100, int(m2.group(1))) / 100)
        elif line.strip() and "%|" not in line:
            tail = (tail + [line])[-15:]
    rc = p.wait()
    job.pop("proc", None)
    if job.pop("yielded", None) and job["state"] == "running":   # (stopped for real-time stems: first in line again)
        _cleanup_partial(job["dest"], uuid)
        first = next_job()
        job.update(state="queued", pct=0, msg="Waiting: stopped for real-time stems, starts again after", startedAt=None,
                   queuedAt=min(job.get("queuedAt") or time.time(), ((first.get("queuedAt") or time.time()) - 1) if first else time.time()))
        save_queue()
        JOB_QUEUE.put(uuid)
        return
    if job["state"] == "cancelled":
        _cleanup_partial(job["dest"], uuid)
    elif stalled.is_set():
        job.update(state="error", error=f"stopped: no progress for {STEM_STALL // 60} minutes", finishedAt=time.time())
        _cleanup_partial(job["dest"], uuid)
    elif rc != 0:
        errs = [l for l in tail if not l.startswith("{")]
        job.update(state="error", error=(errs[-1] if errs else "separation failed"), finishedAt=time.time())
        _cleanup_partial(job["dest"], uuid)
    else:
        job.update(state="done", pct=100, msg="Done", finishedAt=time.time())
    save_queue()


def track_by_id(uuid):
    with LOCK:
        LIB.refresh()
        return LIB.by_id.get(uuid)


def stems_status(uuid):
    t = track_by_id(uuid)
    meta = stempaths.read_meta(uuid)
    out = {"available": os.path.exists(STEMS_PY), "driveReady": config.drive_ready(),
           "title": (t or {}).get("title"), "artist": (t or {}).get("artist"), "duration": (t or {}).get("duration"),
           "live": live_engine()}   # (the app: how to play it without a STEM file)
    job = JOBS.get(uuid)
    if meta and meta.get("file") and os.path.isfile(meta["file"]):
        out.update(state="done", file=meta["file"], bytes=meta.get("bytes"), seconds=meta.get("seconds"),
                   stems=list(stempaths.STEM_ORDER), quality=meta.get("quality") or "fast", outdated=(meta.get("pipeline") or 1) < PIPELINE,
                   setting=stem_quality(),   # (another quality than the song's: the page offers to separate it again)
                   made=os.path.getmtime(meta["file"]))   # (changed: new stems since the page loaded them)
        if job and job["state"] in ("queued", "running"):   # being separated again (another quality): these stems stay till then
            out["reseparating"] = {k: v for k, v in job.items() if k in ("state", "pct", "msg", "quality", "est")}
        elif job and job["state"] in ("cancelled", "error"):   # that ended without new ones
            out["againEnded"] = {"state": job["state"], "error": job.get("error")}
        return out
    if job and job["state"] in ("queued", "running", "error"):
        out.update({k: v for k, v in job.items() if k != "proc"})
    else:
        out["state"] = "none"
    out["hasPeaks"] = os.path.exists(os.path.join(stempaths.CACHE, uuid, "peaks.json"))  # lanes without FLACs
    src = stempaths.pick_source((t or {}).get("paths", []))
    dest = (meta or {}).get("file") or stempaths.default_dest(src)
    out.update(source=src, dest=dest or stempaths.suggested_dest((t or {}).get("artist"), (t or {}).get("title")),
               needsDest=not dest, free=stempaths.free_bytes(dest or stempaths.STEMS_ROOT),
               estimateSeconds=round(QUALITIES[stem_quality()]["est"] * (t or {}).get("duration", 0) + 10) if t else None, quality=stem_quality())
    if not src:
        out["error"] = "The audio file isn't on any connected drive."
    return out


def start_stems(uuid, body, dry=False):
    """Queue a song's separation; ValueError says why it can't be. dry: only check that it can."""
    t = track_by_id(uuid)
    src = stempaths.pick_source((t or {}).get("paths", []))
    if not src:
        raise ValueError("the audio file isn't on any connected drive")
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected")
    meta = stempaths.read_meta(uuid) or {}
    dest = (body.get("dest") or "").strip() or meta.get("file") or stempaths.default_dest(src)
    if not dest:
        raise ValueError("this file isn't in your music folder, so choose where its stems should go")
    dest = os.path.abspath(os.path.expanduser(dest))
    stempaths.check_dest(dest, uuid)
    free = stempaths.free_bytes(dest)
    if free is not None and free < 2 * 1024 ** 3:
        raise ValueError(f"less than 2 GB free on that drive ({free / 1024 ** 3:.1f} GB)")
    if JOBS.get(uuid, {}).get("state") in ("queued", "running"):
        return
    dur = (t or {}).get("duration") or 0
    if dur > MAX_STEM_SECONDS:
        raise ValueError(f"it's {dur / 60:.0f} minutes long: recordings over {MAX_STEM_SECONDS // 60} minutes (mixes) aren't separated, they need more memory than the Mac has")
    if dry:
        return
    q = body.get("quality") if body.get("quality") in QUALITIES else None   # None: the setting when it runs
    JOBS[uuid] = {"uuid": uuid, "title": (t or {}).get("title"), "artist": (t or {}).get("artist"),
                  "state": "queued", "pct": 0, "msg": "Waiting", "src": src, "dest": dest, "quality": q,
                  "est": round(QUALITIES[q or stem_quality()]["est"] * dur + 10), "queuedAt": time.time()}
    JOB_QUEUE.put(uuid)
    save_queue()


def cancel_stems(uuid):
    job = JOBS.get(uuid)
    if not job or job["state"] not in ("queued", "running"):
        return
    running = job["state"] == "running"
    job.update(state="cancelled", msg="Cancelled", finishedAt=time.time())
    save_queue()
    if running and job.get("proc"):
        job["proc"].terminate()
        if job.get("frozen"):   # (a frozen process only acts on the signal once it runs again)
            for pid in _job_pids(job["proc"]):
                try:
                    os.kill(pid, signal.SIGCONT)
                except OSError:
                    pass


def upgrade_stems(body):
    """Separate and save, at `quality` (the setting's), the songs of a playlist (or folder) with no STEM file yet, or one
    made at a lower quality (Best and Stem Fission don't replace each other) or by an older pipeline (`all`: every one of
    them). Stems already there stay till the new ones are written."""
    q = body.get("quality") or stem_quality()
    if q not in QUALITIES:
        raise ValueError("quality must be best or small")
    with LOCK:
        pl = find_playlist(str(body.get("playlist") or ""))
    if not pl:
        raise ValueError("choose a playlist")
    queued = skipped = 0
    for u in pl["tracks"]:
        meta = stempaths.read_meta(u) or {}
        has = meta.get("file") and os.path.isfile(meta["file"])
        if has and not body.get("all") and (meta.get("pipeline") or 1) >= PIPELINE and QUALITY_RANK.get(meta.get("quality") or "fast", 0) >= QUALITY_RANK[q]:
            skipped += 1
            continue
        if JOBS.get(u, {}).get("state") in ("queued", "running"):
            continue
        try:
            start_stems(u, {"quality": q})
            queued += 1
        except ValueError:
            pass   # (its file isn't on a connected drive, or it has nowhere to go)
    return {"queued": queued, "already": skipped, **stems_queue()}


def batch_stems(body):
    """Queue several tracks: `items`, each {"uuid", optional "dest"}, or every song of a `playlist` (or folder). Songs
    with stems are left alone, or with `again` they're the ones separated: at the setting's quality, unless that made
    their stems already (they stay till the new ones are written). `dry`: queue nothing, only say what would be.
    Returns one result per song, the quality, and about how long the queued ones take."""
    again, dry, whole, q = bool(body.get("again")), bool(body.get("dry")), bool(body.get("playlist")), stem_quality()
    items = body.get("items") or []
    if whole:
        with LOCK:
            pl = find_playlist(str(body["playlist"]))
        if not pl:
            raise ValueError("no such playlist")
        divs = sidebar.song_dividers()   # (silent tracks shown as dividers)
        items = [{"uuid": u} for u in dict.fromkeys(pl["tracks"]) if u not in divs]
    out, secs = [], 0
    for it in items:
        uuid = str(it.get("uuid", ""))
        if not re.fullmatch(r"[0-9a-f]{32}", uuid):
            out.append({"uuid": uuid, "result": "error", "error": "bad track id"})
            continue
        if (again or whole) and JOBS.get(uuid, {}).get("state") in ("queued", "running"):
            out.append({"uuid": uuid, "result": "waiting"})
            continue
        st = stems_status(uuid)
        done = st.get("state") == "done"
        if done and not again:
            out.append({"uuid": uuid, "result": "has-stems", "file": st.get("file")})
            continue
        if again and (not done or (st["quality"] == q and not st["outdated"])):
            out.append({"uuid": uuid, "result": "same" if done else "no-stems"})
            continue
        try:
            start_stems(uuid, {**({"dest": it["dest"]} if it.get("dest") else {}), **({"quality": q} if again else {})}, dry)
            out.append({"uuid": uuid, "result": "queued"})
            secs += QUALITIES[q]["est"] * (st.get("duration") or 0) + 10
        except ValueError as e:
            res = {"uuid": uuid, "result": "error", "error": str(e)}
            if st.get("needsDest") and not it.get("dest"):
                res.update(result="needs-dest", dest=st.get("dest"))
            out.append(res)
    return {"results": out, "quality": q, "qualityName": QUALITIES[q]["name"], "seconds": round(secs)}


def missing_stems(queue=False):
    """Every song in the djay library without a STEM file (and not already waiting or separating): how many can be
    separated, and with queue=True, queue them all. A song whose audio file isn't on a connected drive is skipped. One
    elsewhere on the data folder's drive is mirrored like MUSIC-LIBRARY (ROTARY-FARM/x.mp3 → MUSIC-LIBRARY-STEMS/ROTARY-FARM/x.stem.mp4);
    one off the drive gets the suggested place (MUSIC-LIBRARY-STEMS/_other/Artist - Title.stem.mp4). A song whose
    separation failed before is tried again."""
    if not config.drive_ready():
        return {"driveReady": False, "count": 0}
    states = stem_states()
    with LOCK:
        LIB.refresh()
        tracks = list(LIB.tracks)
    ready, outside, no_file, too_long, secs = [], 0, 0, 0, 0
    for t in tracks:
        if states.get(t["uuid"]) in ("done", "queued", "running"):
            continue
        if (t.get("duration") or 0) > MAX_STEM_SECONDS:   # (a mix: see MAX_STEM_SECONDS)
            too_long += 1
            continue
        src = stempaths.pick_source(t.get("paths", []))
        if not src:
            no_file += 1
            continue
        dest = None
        if not stempaths.default_dest(src):
            outside += 1
            drive = os.path.realpath(config.DRIVE) if config.DRIVE else None
            if drive and os.path.realpath(src).startswith(drive + os.sep):
                rel = os.path.relpath(os.path.realpath(src), drive)
                dest = os.path.join(stempaths.STEMS_ROOT, os.path.splitext(rel)[0] + stempaths.STEM_EXT)
            else:
                dest = stempaths.suggested_dest(t.get("artist"), t.get("title"))
        ready.append((t["uuid"], dest))
        secs += 0.5 * (t.get("duration") or 0) + 10
    out = {"driveReady": True, "count": len(ready), "outside": outside, "noFile": no_file, "tooLong": too_long, "seconds": round(secs)}
    if queue:
        queued, failed = 0, []
        for uuid, dest in ready:
            try:
                start_stems(uuid, {"dest": dest} if dest else {})
                queued += 1
            except ValueError as e:
                failed.append({"uuid": uuid, "error": str(e)})
        out.update(queued=queued, failed=failed[:20], failedCount=len(failed), **stems_queue())
    return out


def edited_uuids():
    """The songs whose phrases you've edited (EDITS_DIR/<uuid>.json): the libraries mark them ✎."""
    try:
        return {f[:-5] for f in os.listdir(EDITS_DIR) if f.endswith(".json")}
    except OSError:
        return set()


def stems_library():
    """Every track with a saved STEM file, with the details the library list shows."""
    if not config.drive_ready():
        return {"driveReady": False, "items": []}
    with LOCK:
        LIB.refresh()
        by_id = LIB.by_id
    items, ed = [], edited_uuids()
    for m in _stem_metas():
        f = m["file"]
        t = by_id.get(m.get("uuid")) or {}
        items.append({"uuid": m.get("uuid"), "title": t.get("title"), "artist": t.get("artist"), "bpm": t.get("bpm"),
                      "key": t.get("key"), "estimated": t.get("estimated"), "keyEstimated": t.get("keyEstimated"), "own": t.get("own"), "rating": t.get("rating"), "plays": t.get("plays"), "duration": t.get("duration"),
                      "file": f, "bytes": m.get("bytes"), "created": m.get("created"), "edited": m.get("uuid") in ed})
    return {"driveReady": True, "items": items}


_STEM_METAS = {}   # meta.json path -> ((mtime, size), its JSON): the lists ask on every request, a record rarely changes


def _stem_metas():
    """Every STEM record (stems/<uuid>/meta.json) whose file is there. A record is read again only when it changed."""
    out, seen = [], set()
    for mp in glob.glob(os.path.join(stempaths.CACHE, "*", "meta.json")):
        try:
            st = os.stat(mp)
            hit = _STEM_METAS.get(mp)
            if not hit or hit[0] != (st.st_mtime_ns, st.st_size):
                with open(mp) as f:
                    hit = _STEM_METAS[mp] = ((st.st_mtime_ns, st.st_size), json.load(f))
        except (OSError, ValueError):
            continue
        seen.add(mp)
        m = hit[1]
        if m.get("file") and os.path.isfile(m["file"]):
            out.append(m)
    for mp in _STEM_METAS.keys() - seen:   # (records gone: forgotten)
        _STEM_METAS.pop(mp, None)
    return out


def stem_states():
    """uuid -> "done" for tracks with a STEM file, else the queue state (queued/running/error)."""
    out = {m.get("uuid"): "done" for m in _stem_metas()}
    for u, j in list(JOBS.items()):
        if u not in out and j["state"] in ("queued", "running", "error"):
            out[u] = j["state"]
    return out


DRAG_JS = os.path.join(HERE, "tools", "dragpb.js")


def dragged_playlist():
    """What the last drag on this Mac carried: djay's playlist drags only hold a private
    "user:<playlist id>" type, which browsers can't read. Returns {changeCount, playlist}."""
    try:
        r = subprocess.run(["osascript", "-l", "JavaScript", DRAG_JS], capture_output=True, text=True, timeout=5)
        pb = json.loads(r.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {"changeCount": None, "playlist": None}
    found = None
    for it in pb.get("items", []):
        gid = it.get("com.algoriddim.medialibrary.user.ALCUserPlaylistGroup") or \
            (it.get("com.algoriddim.medialibrary.MediaGroup") or "").removeprefix("user:")
        if re.fullmatch(r"[0-9A-Fa-f-]{36}", gid or ""):
            with LOCK:
                p = LIB.playlist(gid.upper())
            if p:
                found = {"id": p["id"], "name": p["name"], "path": p["path"], "count": len(p["tracks"]),
                         "folder": bool(p.get("folder"))}
                break
    return {"changeCount": pb.get("changeCount"), "playlist": found}


ALL_STEMS = "00000000-0000-0000-0000-000000000000"   # a pseudo-playlist: every song with a STEM file, across all playlists


def all_stems_playlist(st):
    """Every song in djay's library that has a STEM file, by artist then title. Call holding LOCK."""
    tracks = sorted((t for t in LIB.tracks if st.get(t["uuid"]) == "done"),
                    key=lambda t: ((t.get("artist") or "").lower(), (t.get("title") or "").lower()))
    return {"id": ALL_STEMS, "name": "All Stems", "path": [], "virtual": True, "tracks": [t["uuid"] for t in tracks]}


ALL_MUSIC = "00000000-0000-0000-0000-000000000001"   # a pseudo-playlist: every song in djay's library (the sidebar's Music)


def all_music_playlist():
    """Every song in djay's library, by title. Call holding LOCK."""
    tracks = sorted(LIB.tracks, key=lambda t: ((t.get("title") or "").lower(), (t.get("artist") or "").lower()))
    return {"id": ALL_MUSIC, "name": "Music", "path": [], "virtual": True, "tracks": [t["uuid"] for t in tracks]}


ADDED = "00000000-0000-0000-0000-000000000003"   # a pseudo-playlist: the songs dropped into Phrase DJ, newest first


def added_playlist():
    """Call holding LOCK."""
    mine = own_songs.songs()
    tracks = sorted((t for t in LIB.tracks if t.get("own")), key=lambda t: -((mine.get(t["uuid"]) or {}).get("added") or 0))
    return {"id": ADDED, "name": "Added to Phrase DJ", "path": [], "virtual": True, "tracks": [t["uuid"] for t in tracks]}


GRIDS_TO_CHECK = "00000000-0000-0000-0000-000000000004"   # a pseudo-playlist: grids nobody has confirmed, least reliable first


def grid_check_of(t, edit=None):
    """Why this song's grid needs a look, or None. The odds are how many estimates like it had the same downbeats as djay:
    an estimate made before there was a choice of algorithm, from the benchmark of 1,065 songs by phaseShare (how much
    Beat This!'s downbeats agree with each other); one made since, from the 1,171-song benchmark (research/beat-grids-2026-11),
    by whose grid it kept: beatgrid's, where it agreed with Beat This!'s beats, is right about 85% of the time."""
    edit = edit or {}
    if edit.get("confirmed"):
        return None
    six = t.get("grid6")   # (djay 6's grid: djay_hints)
    if six in phrase_grids.EXACT:   # (djay 6's own grid: seen in djay, or rebuilt from its Magic Cues and BPM)
        return None
    if six in ("pinned", "voted"):
        return {"level": 2, "label": "Likely right", "why": f"djay 6 set beat 1: {t.get('grid6About')}."}
    tip = (" Or in djay 6, with Quantize on, set a hot cue named 1 on a downbeat: Phrase DJ then takes djay's grid."
           if t.get("djay6") and not six else "")
    c = _estimate_check(t)
    if c and tip:
        c["why"] += tip
    return c


def _estimate_check(t):
    if t.get("estimated"):
        share = t.get("phaseShare") or 0
        if t.get("picked") == "beatgrid":
            flagged = "; ".join(t.get("review") or [])
            if t.get("phaseShare") is not None:   # (the hybrid: beatgrid's grid, checked against Beat This!'s)
                return {"level": 2, "label": "Likely right", "why": "About 6 in 7 estimates like this had the same downbeats as djay."
                        + (f" beatgrid says: {flagged}." if flagged else "")}
            return {"level": 1, "label": "Uncertain", "why": f"beatgrid says: {flagged}." if flagged else
                    "beatgrid's grid, with no second opinion to check it against (Settings ▸ Library ▸ Grid estimates: Best checks it)."}
        odds = ("1 in 5", "1 in 3", "2 in 3") if t.get("picked") else ("1 in 5", "1 in 3", "3 in 4")
        if share < .5:
            c = {"level": 0, "label": "Check downbeat", "why": "In Phrase editor, check that beat 1 lands on the first beat of each bar. "
                 f"Only about {odds[0]} similar grids matched djay’s downbeats."}
        elif share < .7:
            c = {"level": 1, "label": "Uncertain", "why": f"About {odds[1]} estimates like this had the same downbeats as djay."}
        else:
            c = {"level": 2, "label": "Likely right", "why": f"About {odds[2]} estimates like this had the same downbeats as djay."}
        return c
    if t.get("djayShift"):
        return {"level": 3, "label": "djay edit", "why": "You shifted this grid in djay with an edit Phrase DJ can't read, so here it's djay's automatic grid."}
    return None


def grid_checks():
    """The songs to check, least reliable first; djay's edits we can't read come last. Call holding LOCK."""
    edits = grid_edits.all_edits()
    rows = [(t, grid_check_of(t, edits.get(t["uuid"]))) for t in LIB.tracks]
    rows = [(t, c) for t, c in rows if c]
    rows.sort(key=lambda r: (r[1]["level"], r[0].get("phaseShare") or 0, r[0].get("barsClean") or 0, (r[0].get("title") or "").lower()))
    return [{"uuid": t["uuid"], "title": t["title"], "artist": t["artist"], **c} for t, c in rows]


def grids_to_check_playlist():
    """Call holding LOCK."""
    return {"id": GRIDS_TO_CHECK, "name": "Grids to check", "path": [], "virtual": True, "tracks": [c["uuid"] for c in grid_checks()]}


def find_playlist(pid, st=None):
    """A playlist or folder (djay's, or Phrase DJ's own: sidebar.py; a folder's songs as the sidebar has it), All
    Stems or Music. Call holding LOCK."""
    LIB.refresh()
    if pid == ALL_STEMS:
        return all_stems_playlist(st if st is not None else (stem_states() if config.drive_ready() else {}))
    if pid == ALL_MUSIC:
        return all_music_playlist()
    if pid == ADDED:
        return added_playlist()
    if pid == GRIDS_TO_CHECK:
        return grids_to_check_playlist()
    return sidebar.find(LIB, pid) or next((h for h in LIB.history if h["id"] == pid), None) or next((h for h in phrase_sets() if h["id"] == pid), None)


def phrase_sets():
    """Phrase DJ's own sets (play_history), as History sessions: songs still in the library. Call holding LOCK."""
    return play_history.sets({t["uuid"] for t in LIB.tracks})


def history_summary():
    """Your sets in Phrase DJ, then djay's History sessions (when djay is used), each newest first: to hide what was
    played in them."""
    with LOCK:
        LIB.refresh()
        return {"sessions": [{"id": h["id"], "name": h["name"], "count": len(h["tracks"]), "source": h.get("source", "djay"),
                              **({"modes": h["modes"]} if h.get("modes") else {})} for h in phrase_sets() + LIB.history]}


def without_tracks(ids):
    """Every song in these playlists, folders or History sessions (unknown ids ignored). Call holding LOCK."""
    out = set()
    for i in ids:
        p = find_playlist(i)
        if p:
            out.update(p["tracks"])
    return out


_KNOWN = {"sig": None, "list": []}


def known_controllers():
    """The controllers Phrase DJ knows out of the box (controllers/*.json; Settings ▸ Controller mapping lists them):
    [{name, maker, models, match, sound (its own sound card, the headphones on it), own (worked by the app's own code:
    the Rane, the S3), controls}], by maker. Read again only when a file changes."""
    d = os.path.join(HERE, "controllers")
    files = sorted(f for f in os.listdir(d) if f.endswith(".json") and f != "actions.json")
    sig = [(f, os.path.getmtime(os.path.join(d, f))) for f in files]
    if sig != _KNOWN["sig"]:
        out = []
        for f in files:
            try:
                with open(os.path.join(d, f), encoding="utf-8") as fh:
                    p = json.load(fh)
            except (OSError, ValueError):
                continue
            own = not p.get("generic")
            out.append({"name": p.get("name") or f, "maker": p.get("maker") or "", "models": p.get("models") or "",
                        "match": p.get("match") or [], "sound": own or bool(p.get("audioDevice")), "own": own,
                        "controls": len(p.get("controls") or [])})
        out.sort(key=lambda c: (str(c["maker"]).lower(), str(c["name"]).lower()))
        _KNOWN.update(sig=sig, list=out)
    return _KNOWN["list"]


def sidebar_summary():
    """The library sidebar (TWO / FOUR DECK): Music and All Stems, then the tree of folders and playlists."""
    st = stem_states() if config.drive_ready() else {}
    with LOCK:
        LIB.refresh()
        counts = lambda tr: (len(tr), sum(st.get(u) == "done" for u in tr))
        top = [all_music_playlist(), all_stems_playlist(st)]
        if own_songs.songs():
            top.append(added_playlist())
        to_check = grids_to_check_playlist()
        if to_check["tracks"]:
            top.append(to_check)
        tree = sidebar.sidebar(LIB, counts)
    return {"driveReady": config.drive_ready(), "tree": tree,
            "top": [{"id": p["id"], "name": p["name"], "kind": "playlist", "virtual": True, "count": len(p["tracks"]),
                     "stems": sum(st.get(u) == "done" for u in p["tracks"])} for p in top]}


def local_audio_file(track):
    """An available original, including a song downloaded into Phrase DJ."""
    return next((p for p in (track or {}).get("paths") or [] if os.path.isfile(p)), None)


def playable_track(uuid, by_id, states):
    """A saved STEM or a local original for live separation; a grid is checked by the helper."""
    return uuid in by_id and (states.get(uuid) == "done" or local_audio_file(by_id[uuid]) is not None)


def playlists_summary():
    """Music and All Stems, then the folders and playlists in the sidebar's order (djay's and Phrase DJ's own). A folder
    ({folder: true, playlists: n}) comes just before what's in it; picking it plays every song of every playlist inside
    it (each once)."""
    st = stem_states() if config.drive_ready() else {}
    with LOCK:
        LIB.refresh()
        pls = [all_music_playlist(), all_stems_playlist(st)] + [p for p in sidebar.flat(LIB) if not p.get("folder") or p.get("playlists")]
        by_id = LIB.by_id
    # A slow external drive mustn't hold up the opener or other library requests.
    available = {u for u in by_id if playable_track(u, by_id, st)}
    return {"driveReady": config.drive_ready(), "playlists": [
        {"id": p["id"], "name": p["name"], "path": p["path"], "count": len(p["tracks"]), "virtual": p.get("virtual", False),
         "stems": sum(st.get(u) == "done" for u in p["tracks"]), "playable": sum(u in available for u in p["tracks"]),
         **({"folder": True, "playlists": p["playlists"]} if p.get("folder") else {})} for p in pls]}


def playlist_detail(pid, without=()):
    """A playlist's songs; without: ids of playlists, folders or History sessions whose songs are left out."""
    with LOCK:
        p = find_playlist(pid)
        by_id = LIB.by_id
        gone = without_tracks(without) if p and without else set()
        checks = {c["uuid"]: c for c in grid_checks()} if pid == GRIDS_TO_CHECK else {}
    if not p:
        return None
    hidden = sum(u in gone for u in p["tracks"])
    if gone:
        keep = [(i, u) for i, u in enumerate(p["tracks"]) if u not in gone]
        nums = p.get("nums") or []
        p = {**p, "tracks": [u for _, u in keep], "nums": [nums[i] if i < len(nums) else i + 1 for i, _ in keep]}
    st = stem_states() if config.drive_ready() else {}
    ed = edited_uuids()
    items, nums = [], p.get("nums") or []   # (djay's # in a playlist; a folder or All Stems: in order)
    for i, u in enumerate(p["tracks"]):
        t = by_id.get(u) or {}
        j = JOBS.get(u) or {}
        source = local_audio_file(t)
        items.append({"uuid": u, "n": nums[i] if i < len(nums) else i + 1, "title": t.get("title"), "artist": t.get("artist"), "bpm": t.get("bpm"),
                      "key": t.get("key"), "estimated": t.get("estimated"), "keyEstimated": t.get("keyEstimated"), "own": t.get("own"), "rating": t.get("rating"), "plays": t.get("plays"), "duration": t.get("duration"),
                      "stem": st.get(u), "playable": u in by_id and (st.get(u) == "done" or source is not None),
                      "pct": j.get("pct") if st.get(u) == "running" else None, "edited": u in ed, "djay": t.get("djay"), "djay6": t.get("djay6"),
                      "grid6": t.get("grid6"), "grid6About": t.get("grid6About"),
                      **({"mine": t["mine"], "djayInfo": t.get("djayInfo")} if t.get("mine") else {}),
                      "file": source, **({"check": checks[u]} if u in checks else {})})
    divs, style = sidebar.dividers(p["id"])
    return {"id": p["id"], "name": p["name"], "path": p["path"], "driveReady": config.drive_ready(), "items": items, "hidden": hidden,
            "dividers": divs, "dividerStyle": style, "songDividers": sidebar.song_dividers()}


def _shown_items(pid, without, only):
    """A playlist's detail and its items as the list shows them (only: the uuids to keep, in this order); (None, None)
    if there's no such playlist."""
    d = playlist_detail(pid, without)
    if not d:
        return None, None
    items = d["items"]
    if only is not None:
        by = {it["uuid"]: it for it in items}
        items = [by[u] for u in only if u in by]
    return d, items


def playlist_m3u8(pid, without=(), only=None):
    """A playlist as an .m3u8 (to import into djay: File > Import): only songs with a local file (streaming ones are
    left out, counted). only: the uuids to keep, in this order (the list as shown: search, Hide played)."""
    d, items = _shown_items(pid, without, only)
    if not d:
        return None
    lines, skipped = ["#EXTM3U"], 0
    for it in items:
        if not it.get("file"):
            skipped += 1
            continue
        name = " - ".join(x for x in (it.get("artist"), it.get("title")) if x) or os.path.basename(it["file"])
        lines += [f"#EXTINF:{round(it.get('duration') or 0) or -1},{name}", it["file"]]
    return {"name": d["name"], "text": "\n".join(lines) + "\n", "songs": len(items) - skipped, "skipped": skipped}


DJ_KIND = {".mp3": "MP3 File", ".m4a": "M4A File", ".mp4": "M4A File", ".aac": "M4A File", ".alac": "M4A File", ".wav": "WAV File",
           ".aif": "AIFF File", ".aiff": "AIFF File", ".flac": "FLAC File", ".ogg": "OGG File"}


def playlist_djay_xml(pid, without=(), only=None):
    """A playlist as a Rekordbox-style collection XML, the playlist file djay Pro imports (External Apps > RB Collection >
    Select File; it has no .m3u import). djay only takes a file that says it is rekordbox's, so the PRODUCT line does.
    Songs point at djay's own files (the first of its locations on this Mac), never Phrase's stems; streaming ones are left
    out, counted. only: the uuids to keep, in this order (the list as shown)."""
    from xml.sax.saxutils import quoteattr as qa
    d, items = _shown_items(pid, without, only)
    if not d:
        return None
    tracks, keys, ids, skipped = [], [], {}, 0
    for it in items:
        f = it.get("file")
        if not f:
            skipped += 1
            continue
        if f not in ids:
            ids[f] = n = len(ids) + 1
            a = {"TrackID": n, "Name": it.get("title") or os.path.splitext(os.path.basename(f))[0], "Artist": it.get("artist") or "",
                 "Kind": DJ_KIND.get(os.path.splitext(f)[1].lower(), "Audio File"), "TotalTime": round(it.get("duration") or 0),
                 "Location": "file://localhost" + urllib.parse.quote(f)}
            if it.get("bpm"):
                a["AverageBpm"] = f"{float(it['bpm']):.2f}"
            tracks.append("    <TRACK " + " ".join(f"{k}={qa(str(v))}" for k, v in a.items()) + "/>")
        keys.append(f'        <TRACK Key="{ids[f]}"/>')
    x = ['<?xml version="1.0" encoding="UTF-8"?>', '<DJ_PLAYLISTS Version="1.0.0">',
         '  <PRODUCT Name="rekordbox" Version="6.8.5" Company="AlphaTheta"/>', f'  <COLLECTION Entries="{len(tracks)}">', *tracks,
         "  </COLLECTION>", "  <PLAYLISTS>", '    <NODE Type="0" Name="ROOT" Count="1">',
         f'      <NODE Name={qa(d["name"] or "Playlist")} Type="1" KeyType="0" Entries="{len(keys)}">', *keys, "      </NODE>",
         "    </NODE>", "  </PLAYLISTS>", "</DJ_PLAYLISTS>"]
    return {"name": d["name"], "text": "\n".join(x) + "\n", "songs": len(keys), "skipped": skipped}


def activity():
    """Everything working in the background, for the pages' activity indicator (activity.js): the stem queue, Phrase's
    grid estimates (with the songs' names) and Spotify's downloads."""
    est = estimate_status()
    with EST_COND:
        failed = list(EST["failed"].items())[-10:]
    with LOCK:
        by_id = LIB.by_id
    named = lambda u: {k: (by_id.get(u) or {}).get(k) for k in ("title", "artist")}
    est.update(song=named(est["current"]) if est["current"] else None, failedItems=[{"uuid": u, **named(u), "error": e} for u, e in failed])
    return {"stems": stems_queue(), "grids": est, "spotify": spotify_sync.job() if spotify_sync else None, "liveAdvice": live_advice(),
            "djayLearn": learn_status()}


def stems_queue():
    jobs = sorted(JOBS.values(), key=lambda j: j.get("queuedAt", 0))
    items = [{k: j.get(k) for k in ("uuid", "title", "artist", "state", "pct", "msg", "error", "est", "dest", "quality",
                                    "queuedAt", "startedAt", "finishedAt")} for j in jobs]
    left = 0.0
    for j in jobs:
        if j["state"] == "queued":
            left += j.get("est") or 0
        elif j["state"] == "running":
            left += (j.get("est") or 0) * (1 - (j.get("pct") or 0) / 100)
    return {"items": items, "secondsLeft": round(left), "driveReady": config.drive_ready(), "paused": queue_paused(), "yielding": yielding(),
            "active": sum(j["state"] in ("queued", "running") for j in jobs)}


EDITS_DIR = config.EDITS_DIR  # hand fixes to section boundaries (META-DATA in the data folder); never written to djay


def _save_json(path, data):
    """Replace one of our JSON files in the data folder atomically."""
    tmp = f"{path}.{threading.get_ident()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=1)
    os.replace(tmp, path)


class _RetrainState(TypedDict):
    timer: threading.Timer | None
    running: bool
    again: bool


RETRAIN: _RetrainState = {"timer": None, "running": False, "again": False}
RETRAIN_LOCK = threading.Lock()


def schedule_retrain(delay=60):
    """Relearn phrasing boundaries from your edits (phrasing/train.py) once you've stopped editing
    for `delay` seconds. One run at a time; an edit during a run queues one more afterwards."""
    with RETRAIN_LOCK:
        if RETRAIN["timer"]:
            RETRAIN["timer"].cancel()
        RETRAIN["timer"] = threading.Timer(delay, _retrain)
        RETRAIN["timer"].daemon = True
        RETRAIN["timer"].start()


def _retrain():
    with RETRAIN_LOCK:
        RETRAIN["timer"] = None
        if RETRAIN["running"]:
            RETRAIN["again"] = True
            return
        RETRAIN["running"] = True
    try:
        if config.drive_ready() and os.path.exists(PHRASING_PY):
            r = subprocess.run([*config.HELPER_RUN, os.path.join(HERE, "phrasing", "train.py")], capture_output=True, text=True, timeout=1800)
            lines = (r.stdout + r.stderr).strip().splitlines()
            print("phrasing model retrained: " + " | ".join(l.strip() for l in lines if l.strip().startswith(("Mean", "Saved", "Only", "Traceback"))
                                                            or "Error" in l), file=sys.stderr, flush=True)
    except Exception as e:
        print(f"phrasing retrain failed: {e}", file=sys.stderr, flush=True)
    finally:
        with RETRAIN_LOCK:
            RETRAIN["running"] = False
            again, RETRAIN["again"] = RETRAIN["again"], False
        if again:
            schedule_retrain(5)


def current_grid(uuid):
    """The grid sections are numbered on: djay's (with its own edits), then your downbeat fix."""
    with LOCK:
        g = dict(dx.effective_beat_grid(LIB.db, uuid))
    return grid_edits.apply(uuid, g)


def stamp_times(uuid, sections, end, grid=None):
    """Note each cut's time (and the grid it was made on), so the cuts stay put in the music if djay's
    grid changes later (phrasing/analyze.py remaps them by time)."""
    g = grid or current_grid(uuid)
    beats, bpb, fd = g.get("beats") or [], g.get("beatsPerBar") or 4, g.get("firstDownBeatIndex") or 0
    if not beats:
        return None
    at = lambda bar, beat: beats[min(len(beats) - 1, max(0, fd + (int(bar) - 1) * bpb + (int(beat or 1) - 1)))]
    for z in sections:
        z["t"] = round(at(z["startBar"], z["startBeat"]), 4)
    if end:
        end["t"] = round(at(end["bar"], end["beat"]), 4)
    return djay_grid.signature(beats, fd, g.get("editedBeatsPerBar"))


def save_edits(uuid, body):
    """Validate and store section fixes from the viewer as phrasing/edits/<uuid>.json."""
    bars = int(body["bars"])
    clean, pos = [], []
    for z in body["sections"]:
        kind = str(z.get("type") or "")
        if kind not in config.SECTION_TYPES:
            raise ValueError(f"section type must be one of {', '.join(config.SECTION_TYPES)}")
        note = " ".join(str(z.get("note") or "").split())[:config.NOTE_MAX]
        bar, beat = int(z["startBar"]), int(z.get("startBeat") or 1)
        pos.append((bar, beat))
        clean.append({"startBar": bar, "startBeat": beat, "type": kind, "note": note})
    # (the first section may start before bar 1: pickup beats before the first downbeat, down to the track's first beat;
    # the analysis checks that against the grid)
    if (not clean or pos[0] < (-3, 1) or any(b <= a for a, b in zip(pos, pos[1:]))
            or pos[-1][0] > bars or any(not 1 <= bt <= 16 for _, bt in pos)):
        raise ValueError("sections must go forward in time")
    end = None
    if body.get("end"):  # trimmed end point (exclusive), after the last section's start
        end = {"bar": int(body["end"]["bar"]), "beat": int(body["end"].get("beat") or 1)}
        if (end["bar"], end["beat"]) <= pos[-1] or end["bar"] > bars + 1 or not 1 <= end["beat"] <= 16:
            raise ValueError("the trimmed end must come after the last section starts")
    with LOCK:
        t = LIB.by_id.get(uuid)
    sig = stamp_times(uuid, clean, end, current_grid(uuid))
    colors = {str(k): str(v) for k, v in (body.get("colors") or {}).items()
              if str(k) in config.SECTION_TYPES and re.fullmatch(r"[A-Za-z]{3,24}", str(v))}  # type -> HTML color name
    data = {"uuid": uuid, "title": (t or {}).get("title"), "artist": (t or {}).get("artist"), "bars": bars,
            "sections": clean, "colors": colors, "end": end, "gridSig": sig,
            "updated": datetime.datetime.now().isoformat(timespec="seconds")}
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected, so edits can't be saved right now")
    config.makedirs_on_drive(EDITS_DIR)
    _save_json(os.path.join(EDITS_DIR, f"{uuid}.json"), data)
    djson_touch(uuid)


# ---- DJSON (djson/SPEC.md): a song's data exported as a file, and a file read back as proposals you accept. The library
# lock is held only for reading the library; hashing the audio (ffmpeg, the whole file) runs outside it.
def djson_full(uuid):
    """(the song's DJSON document with its audio's hashes, its audio file), or (None, None) for no such song."""
    import djson_phrase as dp
    with LOCK:
        doc, path = dp.export(LIB.db, uuid, hash_audio=False), dp.audio_path(LIB.db, uuid)
        t = LIB.by_id.get(uuid, {})
    if not doc:
        return None, None
    tags = (doc.get("audio") or {}).get("tags")
    if isinstance(tags, dict) and t.get("mine"):   # (your title / artist: song_edits)
        for k in ("title", "artist"):
            if k in t["mine"] and t.get(k):
                tags[k] = t[k]
    return dp.with_audio(doc, path), path


def djson_never(uuid, doc, path):
    """Settings ▸ Metadata ▸ Never share: why this song mustn't be shared (its artist, a playlist or folder in the
    sidebar it's in, or a folder its file is in), or None."""
    never = (config.SETTINGS.get("djson") or {}).get("never") or {}
    low = lambda xs: {str(x).strip().casefold() for x in xs or [] if str(x).strip()}
    artists, playlists = low(never.get("artists")), low(never.get("playlists"))
    artist = str(((doc or {}).get("audio") or {}).get("tags", {}).get("artist") or "").strip().casefold()
    if artist and (artist in artists or any(a in artists for a in re.split(r"\s*(?:,|&|\bfeat\.?|\bft\.?|\bx\b|\band\b)\s*", artist) if a)):
        return "its artist is on your never-share list"
    if playlists:
        with LOCK:
            hit = next((p["name"] for p in sidebar.flat(LIB) if p.get("name", "").strip().casefold() in playlists and uuid in p.get("tracks", ())), None)
        if hit:
            return f"it's in “{hit}”, on your never-share list"
    if path:
        real = os.path.realpath(path)
        for f in never.get("folders") or []:
            f = os.path.realpath(os.path.expanduser(str(f)))
            if real.startswith(f.rstrip(os.sep) + os.sep):
                return "its folder is on your never-share list"
    return None


def djson_to_share(uuid):
    """For djson_share: (the song's document, None), or (None, why it isn't shared)."""
    doc, path = djson_full(uuid)
    if not doc:
        return None, "no such song"
    why = djson_never(uuid, doc, path)
    return (None, why) if why else (doc, None)


def djson_export(uuid):
    import djson_phrase as dp
    import djson_share
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected, so the DJSON file can't be saved right now")
    doc, path = djson_full(uuid)
    if not doc:
        raise ValueError("no such song")
    problems = dp.djson.check(doc)
    if problems:
        raise ValueError("not written: " + "; ".join(problems))
    out, why = dp.save_beside(doc, path, uuid)
    never = djson_never(uuid, doc, path)
    shared = (None, never) if never else djson_share.shareable(doc)
    if djson_share.enabled() and shared[0]:
        djson_share.share(uuid, djson_to_share)
    return {"path": out, "beside": why is None, "why": why, "hashed": bool(doc["audio"].get("hashes")),
            "claims": [c["type"] for c in doc["claims"]], "share": djson_share.enabled(),
            "shared": [c["type"] for c in shared[0]["claims"]] if shared[0] else [], "notShared": shared[1]}


def djson_found(uuid):
    """PHRASE EDITOR, when a song opens: its DJSON file if it has one (djson_phrase.find_sidecar), and whether that
    differs from what the song has now. Nothing is applied: the page offers it for review."""
    import djson_phrase as dp
    with LOCK:
        path = dp.audio_path(LIB.db, uuid)
    f, where = dp.find_sidecar(path, uuid)
    if not f:
        return djson_found_db(uuid, path)
    out = {"path": f, "where": where}
    try:
        r = djson_preview(uuid, dp.djson.load(f))
    except (OSError, ValueError) as e:
        return {**out, "error": f"it couldn't be read ({e})"}
    if "error" in r:
        return {**out, "error": r["error"]}
    differs = [c["type"] for c in r["claims"] if not c["same"] and c.get("canAccept")]
    if not differs:   # (the song's own file says what it has: the database may still know better)
        db = djson_found_db(uuid, path)
        if db.get("db"):
            return db
    return {**out, "match": r.get("match"), "differs": differs}


def djson_found_db(uuid, path):
    """Settings ▸ Metadata ▸ Share meta data: the song in the DJSON database (djson_share.lookup), when it's there and
    says something different from what the song has. Hashing the audio (about a second, once) happens only while the
    database has songs; the server is asked only about a song that's in its index."""
    import djson_phrase as dp
    import djson_share
    if not djson_share.enabled() or not path:
        return {"path": None}
    try:
        if not djson_share.index():
            return {"path": None}
        doc = djson_share.lookup(dp.song_hashes(path))
    except Exception as e:   # (the network, the audio: never in the way of opening the song)
        print(f"djson share: lookup {uuid}: {e}", file=sys.stderr, flush=True)
        return {"path": None}
    if not doc or djson_share.only_ours(doc):
        return {"path": None}
    r = djson_preview(uuid, doc)
    if "error" in r:
        return {"path": None}
    differs = [c["type"] for c in r["claims"] if not c["same"] and c.get("canAccept")]
    if not differs:
        return {"path": None}
    st = {c["type"]: c.get("status") for c in doc.get("claims") or []}
    return {"path": None, "db": True, "doc": doc, "differs": differs, "status": {k: st.get(k) for k in differs},
            "url": f"{djson_share.SITE}/db/{djson_share.packets_hash(doc)}"}


# ---- DJSON for many songs: a playlist, a selection or the whole library, in the background (one song at a time: each is
# hashed once, ffmpeg reading the whole file; again only when the audio changed). Files Phrase DJ didn't write are left
# alone and listed. And kept up to date: a song whose file Phrase DJ wrote is exported again after its grid or sections
# change (Settings ▸ Metadata ▸ Keep DJSON files up to date, on unless turned off).
class _BulkExport(TypedDict, total=False):
    state: str
    name: str
    only: str
    total: int
    done: int
    written: int
    unchanged: int
    aside: int
    other: list[str]
    errors: list[str]
    current: str | None
    stop: bool
    startedAt: float
    finishedAt: float | None


DJSON_BULK: _BulkExport = {"state": "idle"}
DJSON_BULK_LOCK = threading.Lock()
DJSON_TOUCHED = {}   # uuid -> its update's timer (a burst of edits: one export, after the last)


def djson_auto():
    return bool((config.SETTINGS.get("djson") or {}).get("autoUpdate", True))


def djson_edited():
    """The songs with your own fixes: section edits or a grid edit."""
    return edited_uuids() | set(grid_edits.all_edits())


def djson_one(uuid, only_existing=False):
    import djson_phrase as dp
    with LOCK:
        doc, path = dp.export(LIB.db, uuid, hash_audio=False), dp.audio_path(LIB.db, uuid)
    if not doc:
        return {"result": "error", "file": None, "why": "no such song"}
    return dp.write_song(doc, path, uuid, only_existing=only_existing)


def djson_touch(uuid):
    """After a grid or section change: the song's DJSON file again, if Phrase DJ wrote one and the setting is on; and
    shared with the DJSON database, if that's on (whether or not the song has a file)."""
    import djson_share
    auto, share = djson_auto(), djson_share.enabled()
    if not auto and not share:
        return
    def go():
        DJSON_TOUCHED.pop(uuid, None)
        if auto:
            try:
                r = djson_one(uuid, only_existing=True)
                if r["result"] == "written":
                    print(f"djson: updated {r['file']}", file=sys.stderr, flush=True)
            except Exception as e:   # (an update never gets in the way of the edit itself)
                print(f"djson: couldn't update {uuid}: {e}", file=sys.stderr, flush=True)
        if share:
            djson_share.share(uuid, djson_to_share)
    old = DJSON_TOUCHED.get(uuid)
    if old:
        old.cancel()
    t = DJSON_TOUCHED[uuid] = threading.Timer(2.0, go)
    t.daemon = True
    t.start()


def djson_bulk_start(body):
    """POST /api/djson/bulk {uuids | playlist | all: true, only: "all" | "edited", name}: start exporting."""
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected, so DJSON files can't be saved right now")
    if body.get("all"):
        with LOCK:
            uuids = [t["uuid"] for t in LIB.tracks]
        name = "the whole library"
    elif body.get("playlist"):
        d = playlist_detail(str(body["playlist"]).upper())
        if not d:
            raise ValueError("no such playlist")
        uuids, name = [it["uuid"] for it in d["items"]], f"“{d['name']}”"
    else:
        uuids = [u for u in body.get("uuids") or [] if re.fullmatch(r"[0-9a-f]{32}", str(u))]
        name = str(body.get("name") or f"{len(uuids)} songs")
    uuids = list(dict.fromkeys(uuids))
    only = "edited" if body.get("only") == "edited" else "all"
    if only == "edited":
        ed = djson_edited()
        uuids = [u for u in uuids if u in ed]
    with DJSON_BULK_LOCK:
        if DJSON_BULK.get("state") == "running":
            raise ValueError("a DJSON export is already running")
        DJSON_BULK.update(state="running", name=name, only=only, total=len(uuids), done=0, written=0, unchanged=0,
                          aside=0, other=[], errors=[], current=None, stop=False, startedAt=time.time(), finishedAt=None)
    threading.Thread(target=_djson_bulk_run, args=(uuids,), daemon=True).start()
    return djson_bulk_status()


def _djson_bulk_run(uuids):
    with LOCK:
        names = {t["uuid"]: " – ".join(x for x in (t.get("artist"), t.get("title")) if x) for t in LIB.tracks}
    for u in uuids:
        if DJSON_BULK.get("stop") or not config.drive_ready():
            break
        DJSON_BULK["current"] = names.get(u) or u
        try:
            r = djson_one(u)
        except Exception as e:
            r = {"result": "error", "file": None, "why": str(e)}
        with DJSON_BULK_LOCK:
            B = DJSON_BULK
            B["done"] += 1
            if r["result"] in ("written", "unchanged"):
                if r["result"] == "written":
                    B["written"] += 1
                else:
                    B["unchanged"] += 1
                if r.get("why"):
                    B["aside"] += 1
            elif r["result"] == "other" and len(B["other"]) < 200:
                path = r["file"]
                assert path is not None  # the existing sidecar we did not overwrite
                B["other"].append(path)
            elif r["result"] == "error" and len(B["errors"]) < 200:
                B["errors"].append(f"{names.get(u) or u}: {r.get('why')}")
    with DJSON_BULK_LOCK:
        DJSON_BULK.update(state="stopped" if DJSON_BULK.get("stop") or DJSON_BULK["done"] < DJSON_BULK["total"] else "done",
                          current=None, finishedAt=time.time())
    B = DJSON_BULK
    print(f"djson: {B['state']}: {B['name']}: {B['written']} written, {B['unchanged']} unchanged, {len(B['other'])} not ours, "
          f"{len(B['errors'])} failed, {B['done']} of {B['total']}", file=sys.stderr, flush=True)


def djson_bulk_status():
    with DJSON_BULK_LOCK:
        out = {k: v for k, v in DJSON_BULK.items() if k != "stop"}
    out["autoUpdate"] = djson_auto()
    return out


def djson_doc(body):
    """The document a request is about: sent whole ({doc}), or a .djson file on this Mac ({path}: the app's file chooser)."""
    import djson_phrase as dp
    if body.get("doc") is not None:
        return body["doc"]
    path = os.path.expanduser(str(body.get("path") or ""))
    if not path.lower().endswith((".djson", ".json")) or not os.path.isfile(path):
        raise ValueError("choose a .djson file")
    if os.path.getsize(path) > 20 * 1024 ** 2:
        raise ValueError("that file is too big to be a DJSON file")
    try:
        return dp.djson.load(path)
    except (UnicodeDecodeError, json.JSONDecodeError) as e:
        raise ValueError(f"that file isn't JSON ({e})") from e


def djson_preview(uuid, doc):
    """What the document would change (djson_phrase.import_preview), its audio checked against this song's file."""
    import djson_phrase as dp
    if not isinstance(doc, dict):
        raise ValueError("not a DJSON document")
    with LOCK:
        path = dp.audio_path(LIB.db, uuid)
    match, why = dp.check_audio(path, doc)
    if match == "none":
        return {"error": f"This DJSON file isn't for this song: {why}.", "match": match}
    with LOCK:
        r = dp.import_preview(LIB.db, uuid, doc, hash_audio=False)
    if "error" not in r:
        r.update(match=match, matchNote=why)
    return r


def djson_accept(uuid, doc, kinds):
    """Apply the claims you accepted: a grid as your grid edit (save_grid), sections as your section edit (save_edits,
    numbered on the grid as it is after that). Key, events and cues are shown only. Returns the preview afterwards."""
    import djson_phrase as dp
    r = djson_preview(uuid, doc)
    if "error" in r:
        raise ValueError(r["error"])
    by = {c["type"]: c for c in r["claims"]}
    done = []
    if "beatgrid" in kinds and (by.get("beatgrid") or {}).get("canAccept"):
        save_grid(uuid, by["beatgrid"]["edit"])
        done.append("beatgrid")
    if "sections" in kinds and (by.get("sections") or {}).get("canAccept"):
        body = dp.sections_body(dp.claim_of(doc, "sections")["value"], current_grid(uuid))
        if not body:
            raise ValueError("the sections don't fit this song's grid")
        old = dp.read_json(os.path.join(EDITS_DIR, f"{uuid}.json")) or {}
        body["colors"] = old.get("colors") or {}
        save_edits(uuid, body)
        schedule_retrain()
        done.append("sections")
    if done:   # (exported as "imported" while it stays as accepted: not shared, not counted as agreement)
        with LOCK:
            now = dp.export(LIB.db, uuid, hash_audio=False) or {"claims": []}
        db = (doc.get("claims") or [{}])[0].get("provenance", {}).get("kind") == "consensus"
        dp.note_accepted(uuid, [c for c in now["claims"] if c["type"] in done], "DJSON database" if db else "DJSON file")
    after = djson_preview(uuid, doc)
    after["accepted"] = done
    return after


def save_section_colors(uuid, body):
    """The dice in the deck modes: new section colors (type -> HTML color name) for a song. A song with section edits
    keeps them there (only its colors change: not an edit to learn from); any other in META-DATA/section-colors."""
    colors = {str(k): str(v) for k, v in (body.get("colors") or {}).items()
              if str(k) in config.SECTION_TYPES and re.fullmatch(r"[A-Za-z]{3,24}", str(v))}
    if not colors:
        raise ValueError("no colors")
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected, so colors can't be saved right now")
    path = os.path.join(EDITS_DIR, f"{uuid}.json")
    if os.path.exists(path):
        with open(path) as f:
            data = json.load(f)
        data["colors"] = colors
    else:
        config.makedirs_on_drive(config.COLORS_DIR)
        path, data = os.path.join(config.COLORS_DIR, f"{uuid}.json"), {"uuid": uuid, "colors": colors}
    data["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
    _save_json(path, data)
    djson_touch(uuid)
    return colors


def grid_underneath(uuid):
    """The grid under anything you did here: djay's as djay uses it (its own grid edits applied), or Phrase's estimate."""
    with LOCK:
        g = dict(dx.effective_beat_grid(LIB.db, uuid) or {})
    grid_edits.base_estimate(uuid, g, grid_edits.load_edit(uuid))
    if not g.get("beats"):
        raise ValueError("djay hasn't analyzed this track's beats")
    return g


def preview_grid(uuid, edit):
    """What a grid edit would give, saving nothing: the one place the page's Grid mode gets its beats."""
    g = grid_edits.edit_grid(grid_underneath(uuid), grid_edits.clean(edit))
    return {k: g.get(k) for k in ("beats", "firstDownBeatIndex", "beatsPerBar", "bpm")}


def save_grid(uuid, edit):
    """Save a grid edit (an empty one: back to the grid underneath). Saved sections follow by time (analyze.remap_by_time)."""
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected, so the grid can't be saved right now")
    base = grid_underneath(uuid)
    clean = grid_edits.clean(edit)
    with LOCK:
        t = LIB.by_id.get(uuid) or {}
    if clean:
        grid_edits.save_edit(uuid, clean, base, t.get("title"), t.get("artist"))
    else:
        grid_edits.delete(uuid)
    with LOCK:
        if t:
            t["bpm"] = grid_edits.edited_bpm(t.get("bpm0"), clean)
    print(f"grid edit: {t.get('artist')} - {t.get('title')} ({uuid[:8]}): {json.dumps(clean) if clean else 'cleared, back to the grid underneath'} · "
          f"{t.get('bpm0')} → {t.get('bpm')} BPM", file=sys.stderr, flush=True)
    djson_touch(uuid)
    return preview_grid(uuid, clean)


def set_downbeat(uuid, beat):
    """Make beats[beat] a downbeat (beat 1 of a bar), or restore djay's downbeat when beat is None.
    Only the phase changes (firstDownBeatIndex becomes beat % beatsPerBar), so bar 1 stays near the
    start. Saved phrasing edits keep their positions in time and are renumbered to the new bars.
    A song with a grid edit: it goes into the edit, and None removes the whole edit."""
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected, so the downbeat can't be saved right now")
    edit = grid_edits.load_edit(uuid)
    if edit:
        if beat is None:
            save_grid(uuid, {})
            return {"edited": False}
        if edit.get("anchors"):
            raise ValueError("this song has anchors, which decide its downbeats: change them in Grid mode")
        beats = current_grid(uuid).get("beats") or []
        if not 0 <= int(beat) < len(beats):
            raise ValueError("that beat isn't in the track")
        return save_grid(uuid, {**edit, "beatOne": beats[int(beat)]})
    g = grid_underneath(uuid)  # djay's grid as djay uses it (its own grid edits applied), or Phrase's estimate; "djay's downbeat" means that one's
    beats, bpb, djay_fd = g.get("beats") or [], g.get("beatsPerBar") or 4, g.get("firstDownBeatIndex") or 0
    if not beats:
        raise ValueError("djay hasn't analyzed this track's beats")
    old_fd = grid_edits.load(uuid, len(beats))
    old_fd = djay_fd if old_fd is None else old_fd
    if beat is None:
        new_fd = djay_fd
    else:
        beat = int(beat)
        if not 0 <= beat < len(beats):
            raise ValueError("that beat isn't in the track")
        new_fd = beat % bpb
    if new_fd != old_fd:
        renumber_edits(uuid, old_fd, new_fd, bpb, len(beats))
    with LOCK:
        t = LIB.by_id.get(uuid) or {}
    if new_fd == djay_fd:
        grid_edits.delete(uuid)
    else:
        grid_edits.save(uuid, new_fd, len(beats), djay_fd, t.get("title"), t.get("artist"))
    print(f"downbeat: {t.get('artist')} - {t.get('title')} ({uuid[:8]}): beat 1 on beat {old_fd} → {new_fd} of the bar (the grid's own: {djay_fd})",
          file=sys.stderr, flush=True)
    return {"firstDownBeatIndex": new_fd, "djayFirstDownBeatIndex": djay_fd, "edited": new_fd != djay_fd}


def renumber_edits(uuid, old_fd, new_fd, bpb, nbeats):
    """Rewrite saved section edits for a new downbeat, keeping every cut on the same beat in time."""
    path = os.path.join(EDITS_DIR, f"{uuid}.json")
    if not os.path.exists(path):
        return
    with open(path) as f:
        e = json.load(f)
    to_gb = lambda bar, beat: old_fd + (int(bar) - 1) * bpb + (int(beat or 1) - 1)
    to_pos = lambda gb: ((gb - new_fd) // bpb + 1, (gb - new_fd) % bpb + 1)
    nbars = len(range(new_fd, nbeats, bpb))
    secs, last = [], -1
    for z in e.get("sections", []):
        gb = to_gb(z["startBar"], z.get("startBeat"))
        gb = new_fd if gb == old_fd else max(new_fd, gb)  # a song that started at bar 1 still does
        if gb <= last:
            continue
        last = gb
        bar, beat = to_pos(gb)
        secs.append({**z, "startBar": bar, "startBeat": beat})
    end = None
    if e.get("end") and secs:
        gb = min(to_gb(e["end"]["bar"], e["end"].get("beat")), new_fd + nbars * bpb)
        if gb > last and gb < new_fd + nbars * bpb:
            bar, beat = to_pos(gb)
            end = {"bar": bar, "beat": beat}
    if not secs:
        return os.remove(path)
    e.update(sections=secs, end=end, bars=nbars)
    beats = (current_grid(uuid).get("beats") or [])  # same beats, new downbeat: times unchanged, signature updated
    if beats:
        e["gridSig"] = djay_grid.signature(beats, new_fd)
    _save_json(path, e)


AUTODJ = {"proc": None}
AUTODJ_LOCK = threading.Lock()


# How long the helper may take to answer before it's taken as hung: stopped, started again on the next question, and
# this one answered with an error (it had no limit: one stuck song left every later deck load "Loading…" for good).
# A song's first analysis is the slow part; what it has analysed is kept on disk, so a restart doesn't lose it.
AUTODJ_TIMEOUT = {"track": 120, "played": 30, "mashplayed": 30}
AUTODJ_TIMEOUT_DEFAULT = 300


def autodj(req):
    """Ask the Auto-DJ helper (autodj/service.py, phrasing venv) one question; it keeps tracks in memory."""
    limit = AUTODJ_TIMEOUT.get(req.get("cmd"), AUTODJ_TIMEOUT_DEFAULT)
    if not AUTODJ_LOCK.acquire(timeout=limit):   # (another question still with it)
        return {"error": "the Auto-DJ helper is busy; try again"}
    try:
        p = AUTODJ["proc"]
        if p is None or p.poll() is not None:
            p = AUTODJ["proc"] = subprocess.Popen([*config.HELPER_RUN, os.path.join(HERE, "autodj", "service.py")],
                                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        assert p.stdin is not None and p.stdout is not None  # stdin=PIPE, stdout=PIPE
        try:
            p.stdin.write(json.dumps(req) + "\n"); p.stdin.flush()
        except (BrokenPipeError, OSError):
            return {"error": "the Auto-DJ helper stopped"}
        # (one line per answer: nothing is left buffered after the last, so the pipe shows when the next begins)
        if not select.select([p.stdout], [], [], limit)[0]:
            print(f"Auto-DJ helper: no answer to {req.get('cmd')!r} in {limit} s; stopping it", file=sys.stderr, flush=True)
            p.kill(); p.wait()
            AUTODJ["proc"] = None
            return {"error": f"the Auto-DJ helper didn't answer in {limit} s; it starts again on the next try"}
        line = p.stdout.readline()
    finally:
        AUTODJ_LOCK.release()
    return json.loads(line) if line else {"error": "the Auto-DJ helper stopped"}


# songs AUTO-MODE and MASHUP never pick by themselves (marked ⊘ in every library; a song you pick still plays):
# META-DATA/excluded.json in the data folder, with the rest of Phrase DJ's data (never in djay's library)
EXCLUDED_FILE = os.path.join(config.META_ROOT, "excluded.json")
EXCLUDED_LOCK = threading.Lock()


def excluded():
    """For showing and picking: the excluded songs (none when the file can't be read: logged)."""
    return set(datafile.read_or_empty(EXCLUDED_FILE, {}).get("uuids") or [])


def set_excluded(uuids, on):
    uuids = {u for u in uuids if isinstance(u, str) and re.fullmatch(r"[0-9a-f]{32}", u)}
    config.require_drive()
    with EXCLUDED_LOCK:
        # (as the file is now: one there that can't be read raises datafile.Unreadable, and nothing is saved over it.
        # It's on the external drive, where a read failing once is likeliest; it read as "none", and the next ⊘ saved
        # that over every exclusion)
        cur = set((datafile.read(EXCLUDED_FILE) or {}).get("uuids") or [])
        cur = (cur | uuids) if on else (cur - uuids)
        config.makedirs_on_drive(config.META_ROOT)
        datafile.write(EXCLUDED_FILE, {"uuids": sorted(cur)})
    return cur


def song_keys():
    """Every song's key for AUTO-MODE / MASHUP, and the ones that are Phrase DJ's estimates: those pick songs that fit
    (about 7 in 10 estimates are close enough to mix: better than no matching, as without djay every key is one), but
    no song is pitch-shifted to fit one. Call holding LOCK."""
    keys = {t["uuid"]: t.get("key") for t in LIB.tracks}
    return keys, {t["uuid"] for t in LIB.tracks if t.get("keyEstimated") and t.get("key") is not None}


def no_est_shift(plan, est):
    """An AUTO-MODE plan without its key shift when either song's key is an estimate (planner.py, left as it is: a
    change there analyses every song again)."""
    k = (plan or {}).get("key") or {}
    if not plan or not (plan.get("in") in est or plan.get("out") in est) or not (k.get("in") or k.get("outMusic") is not None):
        return plan
    plan["key"] = {**k, "in": 0, "outMusic": None}
    plan["steps"] = [s for s in plan.get("steps") or [] if s.get("kind") != "key"]
    plan["timeline"] = [x for x in plan.get("timeline") or [] if ": key: " not in x]
    return plan


def autodj_next(body):
    """Rank library metadata first. Only the shortlisted songs need file and grid checks."""
    started = time.monotonic()
    with LOCK:
        pl = find_playlist(str(body.get("playlist") or ""))
        keys, est = song_keys()
        by_id = LIB.by_id
    if not pl:
        raise ValueError("choose a playlist")
    listed = time.monotonic()
    st = stem_states() if config.drive_ready() else {}
    ex = excluded()
    tracks = {}
    for u in pl["tracks"]:
        if u in ex or u not in by_id:
            continue
        t = by_id[u]
        tracks[u] = {"bpm": t.get("bpm"), "artist": t.get("artist"), "title": t.get("title"),
                     "key": keys.get(u), "paths": None if st.get(u) == "done" else t.get("paths") or []}
    params = dict(body.get("params") or {})
    if params.get("force") and not playable_track(params["force"], by_id, st):
        raise ValueError("that song has no available local audio or saved STEM file")
    if body.get("current") in est:   # (playing a song on an estimated key: choose by key, shift nothing)
        params["keyRange"] = 0
    sent = time.monotonic()
    out = autodj({"cmd": "next", "tracks": tracks, "current": body.get("current"), "params": params})
    finished = time.monotonic()
    no_est_shift(out.get("plan"), est)
    out.setdefault("ready", 0)
    out.update(playlist=pl["name"], candidates=len(tracks))
    mode = "transition" if body.get("current") else "opener"
    print(f"Auto-DJ {mode}: {len(tracks)} candidates, {out['ready']} verified, {len(out.get('missing', []))} missing, "
          f"library {(listed-started)*1000:.0f} ms, metadata {(sent-listed)*1000:.0f} ms, helper {(finished-sent)*1000:.0f} ms "
          f"({out.get('selectionMs', '?')} ms selecting, {out.get('analysisMs', '?')} ms checking audio and grids)", file=sys.stderr)
    return out


def warm_autodj():
    """At start, in the background: the Auto-DJ / MASHUP helper reads every song-with-stems' analysis (from its disk
    cache, or makes it), a few songs at a time so a real request never waits long behind it."""
    time.sleep(3)
    try:
        st = stem_states() if config.drive_ready() else {}
        songs = [u for u, s in st.items() if s == "done"]
        for i in range(0, len(songs), 5):
            autodj({"cmd": "warm", "tracks": songs[i:i + 5]})
            time.sleep(0.05)   # let a waiting request have the helper (a lock doesn't queue: it could wait for all of them)
    except Exception as e:  # noqa: BLE001 - only a head start
        print(f"Auto-DJ warm-up stopped: {e}", file=sys.stderr, flush=True)


def mashup_next(body):
    """MASHUP: the set's opening pair, or the next acapella / instrumental with its planned change (autodj/mashup.py).
    body: {what, instPlaylist, vocPlaylist, state, params, skip, force}; only tracks with a STEM file."""
    with LOCK:
        pi, pv = find_playlist(str(body.get("instPlaylist") or "")), find_playlist(str(body.get("vocPlaylist") or ""))
        keys, est = song_keys()
    if not pi or not pv:
        raise ValueError("choose an instrumental playlist and an acapella playlist")
    st = stem_states() if config.drive_ready() else {}
    ex = excluded()
    insts = [u for u in pi["tracks"] if st.get(u) == "done" and u not in ex]
    vocs = [u for u in pv["tracks"] if st.get(u) == "done" and u not in ex]
    out = autodj({"cmd": "mashup", "what": body.get("what"), "insts": insts, "vocs": vocs,
                  "keys": {u: keys.get(u) for u in set(insts) | set(vocs)}, "state": body.get("state") or {},
                  "params": {**(body.get("params") or {}), "estKeys": sorted(est & (set(insts) | set(vocs)))},
                  "skip": body.get("skip") or [], "force": body.get("force")})
    out.update(instReady=len(insts), vocReady=len(vocs), instMissing=len(pi["tracks"]) - len(insts),
               vocMissing=len(pv["tracks"]) - len(vocs), instPlaylist=pi["name"], vocPlaylist=pv["name"])
    return out


def phrasing(uuid):
    """Run phrasing/analyze.py in its own venv (numpy/scipy live there, not here)."""
    if not re.fullmatch(r"[0-9a-f]{32}", uuid):
        return 400, json.dumps({"error": "bad track id"})
    if not os.path.exists(PHRASING_PY):
        return 404, json.dumps({"error": "phrasing analysis isn't set up (its Python isn't there)"})
    r = subprocess.run([*config.HELPER_RUN, os.path.join(HERE, "phrasing", "analyze.py"), "--uuid", uuid, "--json"],
                       capture_output=True, text=True, timeout=180)
    out = r.stdout.strip().splitlines()
    if r.returncode or not out:
        return 404, json.dumps({"error": (r.stderr.strip().splitlines() or ["no result"])[-1]})
    return 200, out[-1]


LIB = Library()


# ---- setup (onboarding, Settings ▸ Library): where djay's library is, whether Phrase may use it, Phrase's data folder
def _other_djs():
    """The onboarding's hint: rekordbox / Serato DJ on this Mac (the app or its library), so it can say their libraries
    can be imported. Only looks for files: the libraries themselves are read when offered (/api/onelibrary)."""
    rb = bool(glob.glob("/Applications/rekordbox*/rekordbox.app") or glob.glob("/Applications/rekordbox*.app")
              or os.path.isfile(rekordbox_lib.where()[0]))
    se = bool(glob.glob("/Applications/Serato DJ*.app") or os.path.isfile(os.path.join(serato_lib.HOME_LIB, "database V2")))
    return {"rekordbox": rb, "serato": se}


def _analysed(meta):
    """The songs djay has analysis files for (their ids), and whether macOS let Phrase look (djay's Group Container
    is another app's data: macOS asks first). Files can outlive songs removed from djay, so count against the library."""
    try:
        ids = set()
        with os.scandir(meta) as shards:
            for d in shards:
                if d.is_dir():
                    ids.update(f.name[:-len(".djayMetadata")] for f in os.scandir(d.path) if f.name.endswith(".djayMetadata"))
        return ids, True
    except PermissionError:
        return set(), False
    except OSError:
        return set(), True


def _writable(path):
    p = path
    while p and not os.path.exists(p):
        p = os.path.dirname(p)
    return bool(p) and os.access(p, os.W_OK)


def djay6_in_use():
    """djay Pro 6 or later: installed here, or the library already has songs it analysed. djay 6 keeps the analysis it
    makes (beat grid, song structure, waveform) in a form other apps can't read, so Phrase DJ has the analysis files djay
    5 and earlier made, and no djay grid for a song only djay 6 has analysed: loading a song in djay doesn't give one."""
    v = djay_cues._version((djay_cues.djay_app() or {}).get("version"))
    return LIB.djay6_seen or bool(v and v[0] >= 6)


def setup_status():
    s = config.load_settings()
    dj, lib = s["djay"], s["djay"].get("library") or config.DJAY_LIBRARY
    meta = dj.get("metadata") or config.DJAY_METADATA
    db = os.path.join(lib, "MediaLibrary.db")
    found = os.path.isfile(db)
    analysed, allowed = _analysed(meta) if os.path.isdir(meta) else (set(), True)
    saved = max((os.path.getmtime(f) for f in glob.glob(db + "*")), default=None) if found else None
    app = djay_cues.djay_app()
    root = s["dataRoot"]
    try:
        free = shutil.disk_usage(next(p for p in (root, os.path.dirname(root), os.path.expanduser("~")) if os.path.exists(p))).free
    except (OSError, StopIteration):
        free = None
    in_use = dx.available()
    analysed_ids = analysed
    analysed = sum(t["uuid"] in analysed_ids for t in LIB.tracks) if in_use else 0   # of the songs in the library
    return {"onboarded": bool(s.get("onboarded")), "settingsFile": config.SETTINGS_FILE, "ownSongs": len(own_songs.songs()),
            "djay": {"enabled": bool(dj.get("enabled", True)), "allowCueWrites": bool(dj.get("allowCueWrites")),
                     "library": lib, "metadata": meta, "libraryFound": found, "metadataFound": os.path.isdir(meta),
                     "metadataAllowed": allowed, "analysed": analysed, "lastSaved": saved, "app": app, "cueWritesBlocked": djay_cues.version_problem(app),
                     "running": djay_cues.djay_running(), "defaultLibrary": config.DJAY_LIBRARY, "defaultMetadata": config.DJAY_METADATA,
                     "noGrid": sum(t["uuid"] not in analysed_ids and not t.get("estimated") and not t.get("grid6") for t in LIB.tracks) if in_use else 0,
                     "djay6": djay6_in_use(), "djay6Only": sum(1 for t in LIB.tracks if t.get("djay6")) if in_use else 0,
                     "djay6Grids": sum(1 for t in LIB.tracks if t.get("grid6") in ("seen", "rebuilt", "pinned")) if in_use else 0,
                     "tracks": len(LIB.tracks) if in_use else 0, "playlists": len(LIB.playlists) if in_use else 0},
            "data": {"root": root, "default": config.DEFAULT_DATA_ROOT, "exists": os.path.isdir(root), "writable": _writable(root),
                     "free": free, "driveReady": config.drive_ready(), "inUse": os.path.realpath(root) == os.path.realpath(config.STEMS_ROOT)},
            "djson": _djson_info(root), "watch": watch_status(), "otherDJs": _other_djs(),
            "grids": {**s["grids"], "beatgridInstalled": _beatgrid_installed()}}


_BEATGRID = {}


def _beatgrid_installed():
    """Whether the estimate worker's Python has beatgrid (without it, every estimate is Beat This!'s). Asked once."""
    if "ok" not in _BEATGRID:
        try:
            _BEATGRID["ok"] = subprocess.run([*config.STEMS_RUN, "-c", "import beatgrid"], capture_output=True, timeout=60).returncode == 0
        except (OSError, subprocess.SubprocessError):
            _BEATGRID["ok"] = False
    return _BEATGRID["ok"]


def _djson_info(root):
    """Settings ▸ Metadata: the fallback folder for DJSON files (META-DATA/djson in the data folder: songs whose own folder
    can't take one) and how many are there. The rest are beside their songs."""
    meta = os.path.join(root, "META-DATA")
    d = os.path.join(meta, "djson")
    try:
        count = sum(n.endswith(".djson") for n in os.listdir(d))
    except OSError:
        count = 0
    import djson_share
    return {"dir": d, "meta": meta, "exists": os.path.isdir(d), "metaExists": os.path.isdir(meta), "count": count,
            "autoUpdate": djson_auto(), "edited": len(djson_edited()), "tracks": len(LIB.tracks), "share": djson_share.status(),
            "never": (config.SETTINGS.get("djson") or {}).get("never") or {}}


def _restart_server():
    """Start this server again (a new data folder: every module's paths come from the settings at start)."""
    def go():
        time.sleep(0.6)
        print("setup: restarting the server for the new data folder", file=sys.stderr, flush=True)
        os.execv(sys.executable, [sys.executable] + sys.argv)
    threading.Thread(target=go, daemon=True).start()


def save_setup(body):
    """POST /api/setup: the choices from the onboarding or Settings ▸ Library. Checked, saved, applied: djay's
    library at once (read again, the Auto-DJ helper starts over); a new data folder by restarting the server
    (refused while stems are being separated)."""
    s = config.load_settings()
    dj = dict(s["djay"])
    for k in ("enabled", "allowCueWrites"):
        if k in (body.get("djay") or {}):
            dj[k] = bool(body["djay"][k])
    for k in ("library", "metadata"):
        v = (body.get("djay") or {}).get(k)
        if v:
            dj[k] = os.path.abspath(os.path.expanduser(v))
    inner = os.path.join(dj["library"], "djay Media Library.djayMediaLibrary")   # (the folder holding djay's library chosen)
    if not os.path.isfile(os.path.join(dj["library"], "MediaLibrary.db")) and os.path.isfile(os.path.join(inner, "MediaLibrary.db")):
        dj["library"] = inner
    if dj.get("enabled") and not os.path.isfile(os.path.join(dj["library"], "MediaLibrary.db")):
        return 400, {"error": f"There's no djay library (MediaLibrary.db) in {dj['library']}."}
    restart = False
    if body.get("dataRoot"):
        root = os.path.abspath(os.path.expanduser(body["dataRoot"]))
        for bad in (dj["library"], dj["metadata"], os.path.expanduser("~/Music/djay")):
            if os.path.realpath(root) == os.path.realpath(bad) or os.path.realpath(root).startswith(os.path.realpath(bad) + os.sep):
                return 400, {"error": "Phrase's files can't go inside djay's library."}
        if os.path.realpath(root) != os.path.realpath(config.STEMS_ROOT):
            if stems_queue()["active"]:
                return 409, {"error": "Stems are being separated: wait for them (or clear the queue) before moving Phrase's data folder."}
            if not _writable(root):
                return 400, {"error": f"Phrase can't write to {root}."}
            try:
                os.makedirs(root, exist_ok=True)
            except OSError as e:
                return 400, {"error": f"Couldn't make {root}: {e}"}
            restart = True
        s["dataRoot"] = root
        if os.path.realpath(root) != os.path.realpath(config.STEMS_ROOT):
            s["musicRoot"] = None   # (the mirrored-music layout belongs to the data folder it was set up with: moved, songs anywhere)
    if "onboarded" in body:
        s["onboarded"] = bool(body["onboarded"])
    if "watchFolders" in body:   # [folder, …]: music folders Phrase DJ watches (they must be there when they're added)
        got, old = [], set(s.get("watchFolders") or [])
        for f in body["watchFolders"] or []:
            f = os.path.abspath(os.path.expanduser(str(f)))
            if f not in old and not os.path.isdir(f):
                return 400, {"error": f"There's no folder at {f}."}
            if any(os.path.realpath(f) == os.path.realpath(b) or os.path.realpath(f).startswith(os.path.realpath(b) + os.sep)
                   for b in (dj["library"], os.path.expanduser("~/Music/djay"), s["dataRoot"])):
                return 400, {"error": "That's djay's library or Phrase's own data folder, not a music folder."}
            if f not in got:
                got.append(f)
        s["watchFolders"] = got
        WATCH["seen"].clear()
        WATCH["wake"].set()   # (looked at at once)
    for k in ("autoUpdate", "share"):   # (share: Share meta data, the DJSON database)
        if k in (body.get("djson") or {}):
            s["djson"] = {**(s.get("djson") or {}), k: bool(body["djson"][k])}
    if isinstance((body.get("djson") or {}).get("never"), dict):   # {artists, playlists, folders}: lines of text
        nv = body["djson"]["never"]
        s["djson"] = {**(s.get("djson") or {}), "never": {k: [str(x).strip() for x in nv.get(k) or [] if str(x).strip()][:500]
                                                          for k in ("artists", "playlists", "folders")}}
    if (body.get("djson") or {}).get("share"):
        import djson_share
        threading.Thread(target=djson_share.index, kwargs={"force": True}, daemon=True).start()   # (ready for the next song)
    grids = dict(s["grids"])   # {useDjay, algorithm, auto}: how songs get their beat grids (config.grids)
    for k in ("useDjay", "auto"):
        if k in (body.get("grids") or {}):
            grids[k] = bool(body["grids"][k])
    if "algorithm" in (body.get("grids") or {}):
        if body["grids"]["algorithm"] not in config.GRID_ALGORITHMS:
            return 400, {"error": f"There's no grid algorithm called {body['grids']['algorithm']}."}
        grids["algorithm"] = body["grids"]["algorithm"]
    source_changed = grids["useDjay"] != s["grids"].get("useDjay", True)
    s["grids"] = grids
    s["djay"] = dj
    config.save_settings(s)
    config.SETTINGS.update(s)
    if (dx.LIB, dx.META, dx.ENABLED) != (dj["library"], dj["metadata"], dj["enabled"]) or source_changed:
        dx.LIB, dx.META, dx.ENABLED = dj["library"], dj["metadata"], dj["enabled"]
        LIB.stamp = None; LIB.refresh()
        p = AUTODJ["proc"]
        if p is not None and p.poll() is None:
            p.kill()   # (the Auto-DJ helper reads djay and the grid settings itself: it starts again with the settings)
    print(f"setup saved: djay {'on' if dj['enabled'] else 'off'} ({dj['library']}), writes {'allowed' if dj['allowCueWrites'] else 'off'}, "
          f"grids {'djay first' if grids['useDjay'] else 'Phrase first'} ({grids['algorithm']}), data {s['dataRoot']}{' (restarting)' if restart else ''}", file=sys.stderr, flush=True)
    if restart:
        _restart_server()
    return 200, {"ok": True, "restart": restart, "status": setup_status()}

EMBED = """
<style>html, body { margin: 0; } body { padding-block: 8px 24px !important; }</style>
<script>
if (window.parent !== window) {
  for (const ev of ["dragenter", "dragover"]) addEventListener(ev, e => { e.preventDefault(); parent.postMessage({ djayDrag: true }, location.origin); });
}
</script>"""


def skeleton(body):
    return ("<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
            "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1, viewport-fit=cover\">"
            "<style>body{margin:0;font-size:14px}[hidden]{display:none!important}</style>"
            # (what this copy has, for the pages: Spotify isn't in the installer)
            "<script>window.FEATURES = " + json.dumps({"spotify": bool(spotify_sync)}) + "</script></head><body>"
            + config.with_drive(body) + "</body></html>")


LOCK = threading.Lock()  # the library's sqlite copy is shared between request threads

SAFE_CODECS = {"mp3", "aac", "flac", "pcm_s16le", "pcm_s24le", "pcm_f32le", "opus", "vorbis"}
MIME = {".mp3": "audio/mpeg", ".m4a": "audio/mp4", ".mp4": "audio/mp4", ".flac": "audio/flac",
        ".wav": "audio/wav", ".ogg": "audio/ogg", ".opus": "audio/ogg"}
AUDIO_CACHE = config.AUDIO_CACHE
_playable = {}   # (path, its mtime) -> (file, mime)


def playable(path, uuid):
    """(file, mime) the browser can play. Formats browsers can't decode (AIFF, Apple Lossless,
    .mov) get a one-time AAC copy in audio_cache/; the original file is only read."""
    key = (path, os.path.getmtime(path))   # (a file replaced since: looked at again)
    if key in _playable:
        return _playable[key]
    ext = os.path.splitext(path)[1].lower()
    codec = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                            "stream=codec_name", "-of", "csv=p=0", path],
                           capture_output=True, text=True, timeout=30).stdout.strip()
    if ext in MIME and codec in SAFE_CODECS:
        res = (path, MIME[ext])
    else:
        os.makedirs(AUDIO_CACHE, exist_ok=True)
        out = os.path.join(AUDIO_CACHE, uuid + ".m4a")
        if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(path):
            tmp = out + f".{threading.get_ident()}.tmp.m4a"
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", path, "-vn", "-c:a", "aac",
                            "-b:a", "256k", "-movflags", "+faststart", tmp], check=True, timeout=600)
            os.replace(tmp, out)
        res = (out, "audio/mp4")
    _playable[key] = res
    return res


ART_CACHE = config.ART_CACHE
ART_SIZE = 128                     # px, square: sharp at 2x for the deck header's thumbnail
ART_FILES = ("cover", "folder", "front")   # a picture beside the song, when none is in the file
_art_gate = threading.Semaphore(3)  # a playlist scroll asks for many at once


def album_art(path, uuid):
    """The song's album art as a small JPEG in ART_CACHE (None: it has none). Read from the file (its embedded
    picture) or a cover / folder / front .jpg / .png beside it; the song and its folder are only read. A song with
    none leaves a <uuid>.none marker so ffmpeg isn't run for it again (both are made again when the song is newer)."""
    out, none = os.path.join(ART_CACHE, uuid + ".jpg"), os.path.join(ART_CACHE, uuid + ".none")
    when = os.path.getmtime(path)
    for f, res in ((out, out), (none, None)):
        if os.path.exists(f) and os.path.getmtime(f) >= when:
            return res
    with _art_gate:
        if os.path.exists(out) and os.path.getmtime(out) >= when:   # (another request made it meanwhile)
            return out
        os.makedirs(ART_CACHE, exist_ok=True)
        tmp = out + f".{threading.get_ident()}.tmp.jpg"
        vf = f"scale={ART_SIZE}:{ART_SIZE}:force_original_aspect_ratio=increase,crop={ART_SIZE}:{ART_SIZE}"

        def grab(src, *pick):
            try:
                r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", src, *pick, "-frames:v", "1",
                                    "-vf", vf, "-q:v", "4", tmp], capture_output=True, timeout=30)
            except (OSError, subprocess.SubprocessError):
                return False
            return r.returncode == 0 and os.path.exists(tmp) and os.path.getsize(tmp) > 0

        ok = grab(path, "-map", "0:v:0")
        if not ok:
            try:
                near = {n.lower(): n for n in os.listdir(os.path.dirname(path))}
            except OSError:
                near = {}
            side = next((near[n + e] for n in ART_FILES for e in (".jpg", ".jpeg", ".png") if n + e in near), None)
            ok = bool(side) and grab(os.path.join(os.path.dirname(path), side))
        if ok:
            os.replace(tmp, out)
            if os.path.exists(none):
                os.remove(none)
            return out
        if os.path.exists(tmp):
            os.remove(tmp)
        open(none, "w").close()
        return None


# VIDEO's 3D layer: Screen Sampler's model library (OBJ files on its site, fetched the first time one is picked and
# kept here, so they work offline after) and models you add (.obj / .glb / .gltf). Never inside djay's library.
MODELS_DIR = os.path.expanduser("~/Library/Application Support/PhraseDJ/models")
MODELS_SITE = "https://screen-sampler.evan-roth.com/3d/"
MODELS_UA = {"User-Agent": "PhraseDJ/1.0"}   # (the site turns away Python's own)
MODEL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 _.()-]{0,80}\.(obj|glb|gltf)")


def video_models():
    """The library's model names (its index, cached) and the ones you added."""
    lib_dir, idx = os.path.join(MODELS_DIR, "library"), os.path.join(MODELS_DIR, "library", "files.json")
    names = []
    try:
        with urllib.request.urlopen(urllib.request.Request(MODELS_SITE + "files.json", headers=MODELS_UA), timeout=5) as r:
            names = [n for n in json.loads(r.read()) if MODEL_NAME.fullmatch(n)]
        os.makedirs(lib_dir, exist_ok=True)
        with open(idx, "w") as f:
            json.dump(names, f)
    except (OSError, ValueError):
        try:
            with open(idx) as f:
                names = json.load(f)
        except (OSError, ValueError):   # offline and never fetched: the models already here
            names = sorted(n for n in os.listdir(lib_dir) if MODEL_NAME.fullmatch(n)) if os.path.isdir(lib_dir) else []
    cdir = os.path.join(MODELS_DIR, "custom")
    custom = sorted(n for n in os.listdir(cdir) if MODEL_NAME.fullmatch(n)) if os.path.isdir(cdir) else []
    return {"library": names, "custom": custom}


def video_model_file(kind, name):
    """A model's file: a library one fetched from the site the first time; None when there's no such model."""
    if kind not in ("library", "custom") or not MODEL_NAME.fullmatch(name):
        return None
    path = os.path.join(MODELS_DIR, kind, name)
    if not os.path.exists(path) and kind == "library":
        os.makedirs(os.path.dirname(path), exist_ok=True)
        try:
            with urllib.request.urlopen(urllib.request.Request(MODELS_SITE + urllib.parse.quote(name), headers=MODELS_UA), timeout=60) as r:
                data = r.read()
            with open(path + ".part", "wb") as f:
                f.write(data)
            os.replace(path + ".part", path)
        except OSError:
            return None
    return path if os.path.exists(path) else None


# Served as they are, read on every request (--reload changes them): path -> (file here, content type)
FILES = {
    "/video3d.js": ("video3d.js", "application/javascript"),   # VIDEO's 3D layer (on the waveform layer's page, ?kind=3d)
    "/keyboard-map.js": ("keyboard_map.js", "application/javascript"),   # the keyboard layouts, for TWO / FOUR DECK and Settings ▸ Keyboard
    "/section-dice.js": ("section_dice.js", "application/javascript"),   # the section color dice, for the deck modes
    "/set-log.js": ("set_log.js", "application/javascript"),   # one line about a song for the app's log (the deck modes)
    "/autodj-shared.js": ("autodj_shared.js", "application/javascript"),   # the code AUTO-MODE and MASHUP share (autodj.html, mashup.html)
    "/song-drop.js": ("song_drop.js", "application/javascript"),   # music files dropped on the app: the app's window hands them to the page
    "/library-panel.js": ("library_panel.js", "application/javascript"),   # the library itself, shared by PHRASE EDITOR, TWO DECK and FOUR DECK
    "/library-panel.css": ("library_panel.css", "text/css"),
    "/library-marks.js": ("library_marks.js", "application/javascript"),   # excluded (⊘) and played-this-session (✓) marks, shared by the libraries
    "/no-library.js": ("no_library.js", "application/javascript"),   # the deck pages' notice when there's no djay library (turned off, or not found)
    "/controller-lights.js": ("controller_lights.js", "application/javascript"),   # the controller's lights, by action (TWO DECK, AUTO-MODE, MASHUP)
    "/hw-highlight.js": ("hw_highlight.js", "application/javascript"),   # Settings ▸ Controllers: the controls a controller works, highlighted / magnified
    "/videowave": ("videowave.html", "text/html"),   # VIDEO's waveform layer: the decks' waveforms on a transparent page (as it is)
}
# The pages, each in skeleton(): path -> file here
PAGES = {
    "/": "drop_page.html",   # the outer viewer (search, drop a file); Phrase DJ's SINGLE with no song is /single
    "/autodj": "autodj.html",   # the Auto-DJ screen (plays in Phrase DJ's two-deck engine)
    "/mashup": "mashup.html",   # MASHUP: acapellas over instrumentals (Phrase DJ's four-deck engine)
    "/twodeck": "twodeck.html", "/fourdeck": "twodeck.html",   # two- / four-deck mode: mixing by hand on the same engine (one page)
    "/welcome": "welcome.html",   # the onboarding (first launch; Settings ▸ Run setup again)
    "/settings": "settings.html",   # settings for every mode (tempo range, audio outputs, …)
    "/video": "video.html",   # VIDEO: clips on a second screen (Phrase DJ also serves this page itself)
}


def _text(name):
    with open(os.path.join(HERE, name)) as f:
        return f.read()


class Handler(BaseHTTPRequestHandler):
    def send_file(self, path, mime):
        size = os.path.getsize(path)
        start, end, code = 0, size - 1, 200
        m = re.fullmatch(r"bytes=(\d*)-(\d*)", (self.headers.get("Range") or "").strip())
        if m and (m.group(1) or m.group(2)):
            if m.group(1):
                start = int(m.group(1))
                end = min(int(m.group(2)) if m.group(2) else size - 1, size - 1)
            else:
                start = max(0, size - int(m.group(2)))
            if start > end:
                self.send_response(416)
                self.send_header("Content-Range", f"bytes */{size}")
                self.end_headers()
                return
            code = 206
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(end - start + 1))
        if code == 206:
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
        self.end_headers()
        try:
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(262144, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
        except (BrokenPipeError, ConnectionResetError):
            pass  # the browser stopped reading (seek or pause); normal for media requests

    def peaks(self, uuid):
        if not re.fullmatch(r"[0-9a-f]{32}", uuid):
            return self.send(400, json.dumps({"error": "bad track id"}))
        with LOCK:
            LIB.refresh()
            t = LIB.by_id.get(uuid)
        path = next((p for p in (t or {}).get("paths", []) if os.path.isfile(p)), None)
        if not path or not os.path.exists(PHRASING_PY):
            return self.send(404, json.dumps({"error": "no reachable audio file"}))
        out = os.path.join(AUDIO_CACHE, uuid + ".peaks.json")
        if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(path):
            os.makedirs(AUDIO_CACHE, exist_ok=True)
            r = subprocess.run([*config.HELPER_RUN, os.path.join(HERE, "peaks.py"), path, out],
                               capture_output=True, text=True, timeout=300)
            if r.returncode or not os.path.exists(out):
                return self.send(500, json.dumps({"error": (r.stderr.strip().splitlines() or ["peaks failed"])[-1]}))
        with open(out) as f:
            self.send(200, f.read())

    def stem_audio(self, uuid, stem):
        """One stem from the .stem.mp4 (track 0 is the mix), copied out once into audio_cache/stems/."""
        meta = stempaths.read_meta(uuid) if re.fullmatch(r"[0-9a-f]{32}", uuid) else None
        f = (meta or {}).get("file")
        if not f or not os.path.isfile(f) or stem not in stempaths.STEM_ORDER:
            return self.send(404, json.dumps({"error": "no such stem"}))
        out = os.path.join(config.AUDIO_CACHE, "stems", f"{uuid}-{stem}.m4a")
        if not os.path.exists(out) or os.path.getmtime(out) < os.path.getmtime(f):
            os.makedirs(os.path.dirname(out), exist_ok=True)
            tmp = out + f".{threading.get_ident()}.tmp.m4a"
            r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", f, "-map",
                                f"0:a:{stempaths.STEM_ORDER.index(stem) + 1}", "-c", "copy", tmp], capture_output=True)
            if r.returncode:
                return self.send(500, json.dumps({"error": "couldn't read that stem from the STEM file"}))
            os.replace(tmp, out)
        self.send_file(out, "audio/mp4")

    def audio(self, uuid):
        with LOCK:
            LIB.refresh()
            t = LIB.by_id.get(uuid)
        path = next((p for p in (t or {}).get("paths", []) if os.path.isfile(p)), None)
        if not path:
            return self.send(404, json.dumps({"error": "audio file not found on any connected drive"}))
        try:
            f, mime = playable(path, uuid)
        except Exception as e:
            return self.send(500, json.dumps({"error": f"couldn't prepare audio: {e}"}))
        self.send_file(f, mime)

    def art(self, uuid):
        with LOCK:
            t = LIB.by_id.get(uuid)
        path = next((p for p in (t or {}).get("paths", []) if os.path.isfile(p)), None)
        f = album_art(path, uuid) if path else None
        if not f:   # (204, not 404: the image's error event still fires, and the console stays quiet)
            self.send_response(204); self.send_header("Cache-Control", "max-age=3600"); self.end_headers()
            return
        with open(f, "rb") as fh:
            b = fh.read()
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "max-age=86400")
        self.end_headers()
        self.wfile.write(b)

    def send(self, code, body, ctype="application/json"):
        b = body.encode() if isinstance(body, str) else body
        self.send_response(code)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(b)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(b)

    def json_body(self):
        """The request's JSON body ({} when it has none)."""
        return json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        m = re.fullmatch(r"/api/art/([0-9a-f]{32})", u.path)
        if m:   # the song's album art, a small JPEG (204: it has none)
            return self.art(m.group(1))
        if u.path.startswith("/audio/"):
            parts = u.path.split("/")
            if len(parts) > 3 and parts[3]:
                return self.stem_audio(parts[2], parts[3])
            return self.audio(parts[2])
        if u.path == "/api/djson/bulk":
            return self.send(200, json.dumps(djson_bulk_status()))
        if u.path == "/api/djson/share":   # Settings ▸ Metadata ▸ Share meta data: what's been shared, what's waiting
            import djson_share
            return self.send(200, json.dumps(djson_share.status()))
        m = re.fullmatch(r"/api/djson/([0-9a-f]{32})/found", u.path)
        if m:   # PHRASE EDITOR: the song's own DJSON file (beside it), and whether it differs
            try:
                return self.send(200, json.dumps(djson_found(m.group(1))))
            except (ValueError, KeyError, TypeError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        m = re.fullmatch(r"/api/track/nogrid/([0-9a-f]{32})", u.path)
        if m:   # Load without analysis: the song as a deck shows it with no beat grid (it plays; nothing counts beats)
            with LOCK:
                t = LIB.by_id.get(m.group(1))
            if not t:
                return self.send(404, json.dumps({"error": "that song isn't in your library"}))
            return self.send(200, json.dumps({"uuid": t["uuid"], "title": t.get("title"), "artist": t.get("artist"), "bpm": None, "beats": [],
                                              "firstDownBeatIndex": 0, "beatsPerBar": 4, "bars": 0, "duration": t.get("duration") or 0,
                                              "sections": [], "lines": [], "vocalPhrases": [], "phrases": [], "colors": {}, "keyIndex": None,
                                              "cues": phrase_cues.get(t["uuid"]) or [], "noGrid": True,
                                              "gridNote": "No beat grid yet: SYNC, loops and beat jumps are off"}))
        m = re.fullmatch(r"/api/autodj/track/([0-9a-f]{32})", u.path)
        if m:
            out = autodj({"cmd": "track", "uuid": m.group(1)})
            # (no grid yet: Phrase DJ's own, now, waited for; ?now=0: not (TWO DECK shows the analysis, with Load without analysis)
            if out.get("error") == "that track can't be analysed" and q.get("now") != ["0"] and estimate_now(m.group(1)):
                out = autodj({"cmd": "track", "uuid": m.group(1)})
            if "error" not in out:   # (Phrase's estimate is labelled on the deck; its key isn't keyIndex, so nothing matches on it)
                with LOCK:
                    t = LIB.by_id.get(m.group(1), {})
                if t.get("mine"):   # (your title / artist on the deck)
                    out["title"], out["artist"] = t["title"], t["artist"]
                if "key" in (t.get("mine") or []):   # your key (set in PHRASE EDITOR): a key like djay's, so key sync uses it
                    out["keyIndex"], out["keyMine"] = t["key"], True
                    out.pop("keyEstimate", None)
                mc = phrase_cues.get(m.group(1))
                if mc is not None:   # your hot cues, as they are now (the helper's answer may be from before a change)
                    out["cues"], out["cuesMine"] = mc, True
                edit = grid_edits.load_edit(m.group(1))
                c = grid_check_of(t, edit)
                if t.get("grid6") or t.get("estimated"):
                    out["gridSource"] = "djay6" if t.get("grid6") else "estimate"
                    if t.get("keyEstimated"):
                        out["keyEstimate"] = t.get("key")
                if c:   # (a confirmed grid needs no warning)
                    out["gridNote"] = "djay's automatic grid: your shift in djay isn't read here" if c["level"] == 3 else f"Estimated grid, {'edited, ' if edit else ''}not confirmed: {c['label'].lower()}"
            return self.send(404 if "error" in out else 200, json.dumps(out))
        if u.path == "/api/grid-check":   # the grids to check, in order
            with LOCK:
                LIB.refresh()
                return self.send(200, json.dumps({"items": grid_checks()}))
        if u.path == "/api/stems/quality":   # what songs are separated and saved with
            return self.send(200, json.dumps(quality_settings()))
        if u.path == "/api/stems/live":   # real-time stems: the engine chosen, each one's, and whether it loads at launch
            return self.send(200, json.dumps(live_settings()))
        if u.path == "/api/estimate":   # ?uuid=: how that song is doing; ?candidates=1: how many songs could have one
            out = estimate_status((q.get("uuid") or [None])[0], bool(q.get("queue")))
            if q.get("candidates"):
                out.update(candidates=len(estimate_candidates()), estimated=sum(1 for e in phrase_grids.summaries().values() if not e.get("trusted")))
            return self.send(200, json.dumps(out))
        if u.path == "/api/stems/queue":
            return self.send(200, json.dumps(stems_queue()))
        if u.path == "/api/activity":   # what's running in the background: stems, grid estimates, Spotify downloads (activity.js)
            return self.send(200, json.dumps(activity()))
        if u.path.startswith("/fonts/"):   # Archivo and IBM Plex Mono (fonts/fonts.css), bundled: the pages don't ask Google
            f = os.path.normpath(os.path.join(HERE, u.path.lstrip("/")))
            kind = {".woff2": "font/woff2", ".css": "text/css"}.get(os.path.splitext(f)[1])
            if f.startswith(os.path.join(HERE, "fonts") + os.sep) and kind and os.path.isfile(f):
                return self.send_file(f, kind)
            return self.send(404, json.dumps({"error": "no such file"}))
        if u.path.startswith("/vendor/three/"):   # three.js (r160) and its loaders, for VIDEO's 3D layer
            f = os.path.normpath(os.path.join(HERE, u.path.lstrip("/")))
            if f.startswith(os.path.join(HERE, "vendor", "three") + os.sep) and f.endswith(".js") and os.path.isfile(f):
                return self.send_file(f, "application/javascript")
            return self.send(404, json.dumps({"error": "no such file"}))
        if u.path in FILES:   # (outside LOCK, as the pages: a file never waits for the library)
            name, ctype = FILES[u.path]
            return self.send(200, _text(name), ctype)
        if u.path in PAGES:
            return self.send(200, skeleton(_text(PAGES[u.path])), "text/html")
        if u.path == "/api/video/models":
            return self.send(200, json.dumps(video_models()))
        m = re.fullmatch(r"/video-models/(library|custom)/([^/]+)", u.path)
        if m:
            f = video_model_file(m.group(1), unquote(m.group(2)))
            return self.send_file(f, "model/gltf-binary" if f.endswith(".glb") else "text/plain") if f else self.send(404, json.dumps({"error": "no such model"}))
        if u.path == "/api/excluded":
            return self.send(200, json.dumps({"uuids": sorted(excluded())}))
        if u.path == "/activity.js":   # the background-activity indicator (stems, grids, downloads), shared by the pages
            return self.send(200, config.with_drive(_text("activity.js")), "application/javascript")
        if u.path == "/api/library/stems":
            return self.send(200, json.dumps(stems_library()))
        if u.path == "/api/stems/missing":   # every library song without stems: how many could be separated
            return self.send(200, json.dumps(missing_stems()))
        if u.path == "/api/drag":
            return self.send(200, json.dumps(dragged_playlist()))
        if u.path == "/api/playlists":
            return self.send(200, json.dumps(playlists_summary()))
        if u.path == "/api/djay-learn":   # ?playlist=<djay playlist or folder id>: its songs, which to learn
            d = learn_songs(q.get("playlist", [""])[0].upper())
            return self.send(200 if d else 404, json.dumps(d or {"error": "no such playlist in djay"}))
        if u.path == "/api/sidebar":
            return self.send(200, json.dumps(sidebar_summary()))
        if u.path == "/api/history":
            return self.send(200, json.dumps(history_summary()))
        if u.path == "/api/controllers":   # the controllers known out of the box (Settings ▸ Controller mapping)
            return self.send(200, json.dumps({"controllers": known_controllers()}))
        if u.path == "/api/midimap/djay":   # ?device=<MIDI name>: djay's mappings for it (and all of yours)
            return self.send(200, json.dumps({"candidates": djay_midi_import.candidates(q.get("device", [""])[0])}))
        if u.path == "/api/onelibrary":   # drives with a OneLibrary, Serato's libraries, and the import running (or last done)
            return self.send(200, json.dumps({"drives": onelibrary.drives(), "targets": onelib_targets(), "serato": serato_lib.libraries(),
                                              "rekordbox": rekordbox_lib.libraries(), "job": onelibrary.status()}))
        m = re.fullmatch(r"/api/playlists/([0-9A-Fa-f-]{36})(/m3u8)?", u.path)
        if m:
            without = [w.upper() for w in ",".join(q.get("without", [])).split(",") if re.fullmatch(r"[0-9A-Fa-f-]{36}", w)]
            if m.group(2):
                d = playlist_m3u8(m.group(1).upper(), without)
            else:
                d = playlist_detail(m.group(1).upper(), without)
            return self.send(200 if d else 404, json.dumps(d or {"error": "no such playlist in djay"}))
        m = re.fullmatch(r"/api/stems/([0-9a-f]{32})(/peaks)?", u.path)
        if m:
            if m.group(2):
                p = os.path.join(stempaths.CACHE, m.group(1), "peaks.json")
                if not os.path.exists(p):
                    return self.send(404, json.dumps({"error": "no stems yet"}))
                with open(p) as f:
                    return self.send(200, f.read())
            return self.send(200, json.dumps(stems_status(m.group(1))))
        if u.path.startswith("/api/peaks/"):
            return self.peaks(u.path.split("/")[3])
        if u.path.startswith("/api/phrasing/"):  # runs in its own process; no lock needed
            return self.send(*phrasing(u.path.split("/")[3]))
        if u.path.startswith("/api/spotify") and not spotify_sync:
            return self.send(404, json.dumps({"error": "Spotify isn't part of this copy of Phrase DJ"}))
        if spotify_sync and u.path == "/api/spotify":   # Settings ▸ Library ▸ Spotify: the login, and the sync running (or last done)
            return self.send(200, json.dumps(spotify_sync.status()))
        if spotify_sync and u.path in ("/api/spotify/playlists", "/api/spotify/tracks"):   # the account's playlists; ?id=: one's tracks (?fresh=1: read again)
            try:
                fresh = bool(q.get("fresh"))
                if u.path.endswith("playlists"):
                    with LOCK:
                        available = set(LIB.by_id)
                    return self.send(200, json.dumps({"playlists": spotify_sync.playlists(fresh, available)}))
                ts = spotify_sync.with_have(spotify_sync.tracks((q.get("id") or [""])[0], fresh=fresh))
                with LOCK:   # (a song taken out of the library since: not loadable from here)
                    by_id = LIB.by_id
                st = stem_states() if config.drive_ready() else {}
                # (the songs here: their tempo, and how sure it is (djay's analysis or Phrase DJ's estimate), and stems)
                here = lambda t, L: {**t, "bpm": L.get("bpm"), "estimated": L.get("estimated"), "djay": L.get("djay"), "djay6": L.get("djay6"), "stem": st.get(t["uuid"])}
                return self.send(200, json.dumps({"tracks": [here(t, by_id[t["uuid"]]) if t["uuid"] in by_id else {**t, "uuid": None} for t in ts]}))
            except (ValueError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        with LOCK:
            self.get_locked(u, q)

    def get_locked(self, u, q):
        try:
            if u.path == "/single":  # SINGLE with no song loaded: the usual page, the library to pick from
                return self.send(200, skeleton(render_empty()), "text/html")
            if u.path == "/start":   # the app's first page: the onboarding until it's done, else TWO DECK
                self.send_response(302); self.send_header("Location", "/twodeck" if config.load_settings().get("onboarded") else "/welcome")
                self.send_header("Content-Length", "0"); self.end_headers(); return
            if u.path == "/api/setup":
                return self.send(200, json.dumps(setup_status()))
            if u.path == "/api/search":
                return self.send(200, json.dumps(LIB.search(q.get("q", [""])[0])))
            if u.path.startswith("/track/"):
                html = LIB.page(u.path.split("/")[2])
                if html is None:
                    return self.send(404, skeleton("<p>That track isn't in your djay library.</p>"), "text/html")
                return self.send(200, skeleton(html + EMBED), "text/html")
            if u.path == "/api/resync":   # Settings ▸ Resync with djay Pro: read its library again now (LOCK is held here
                # already: every GET runs under it), and the Auto-DJ helper starts over (it re-reads every song's analysis
                # on its next use; a question it's answering now gets "the helper stopped" and is asked again)
                dx.forget_checks()   # (djay's analysis files: looked at again, not the copies Phrase keeps)
                n0 = len(LIB.tracks); LIB.stamp = None; LIB.refresh()
                out = {"tracks": len(LIB.tracks), "added": len(LIB.tracks) - n0, "playlists": len(LIB.playlists)}
                p = AUTODJ["proc"]
                if p is not None and p.poll() is None:
                    p.kill()
                return self.send(200, json.dumps(out))
            if u.path == "/api/dev/stamp":   # (--reload: how many times the pages have changed; a development app watches it)
                return self.send(200, json.dumps({"pages": DEV["pages"], "since": DEV["since"]})) if "--reload" in sys.argv else self.send(404, json.dumps({"error": "not --reload"}))
            if u.path == "/api/demo/load":   # the demo songs TWO DECK loads on its decks, the first time only (demo_songs.py)
                return self.send(200, json.dumps(demo_songs.load_once()))
            if u.path == "/api/status":
                LIB.refresh()
                return self.send(200, json.dumps({"tracks": len(LIB.tracks), "bundle": config.BUNDLE, "uid": os.getuid()}))   # (bundle: the packaged app's server; uid: whose it is, as ports are shared by every account on the Mac)
            self.send(404, json.dumps({"error": "not found"}))
        except Exception as e:
            self.send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}))

    def do_DELETE(self):
        path = urlparse(self.path).path
        m = re.fullmatch(r"/api/grid/([0-9a-f]{32})", path)
        if m:
            try:
                return self.send(200, json.dumps(set_downbeat(m.group(1), None)))
            except (ValueError, KeyError, TypeError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        m = re.fullmatch(r"/api/phrasing-edits/([0-9a-f]{32})", path)
        if not m:
            return self.send(404, json.dumps({"error": "not found"}))
        if not config.drive_ready():
            return self.send(400, json.dumps({"error": f"{config.drive_label()} isn't connected"}))
        path = os.path.join(EDITS_DIR, f"{m.group(1)}.json")
        if os.path.exists(path):
            os.remove(path)
            schedule_retrain()
            djson_touch(m.group(1))
        self.send(200, json.dumps({"ok": True}))

    def do_POST(self):
        path = urlparse(self.path).path
        if path == "/api/song-edit":   # {uuid, field: title / artist / rating, value (null: djay's again)}: song_edits (never djay's library)
            try:
                body = self.json_body()
                uuid, field = body.get("uuid"), body.get("field")
                if not isinstance(uuid, str) or not re.fullmatch(r"[0-9a-f]{32}", uuid):
                    raise ValueError("no such song")
                with LOCK:
                    LIB.refresh()
                    t = LIB.by_id.get(uuid)
                    if t is None:
                        raise ValueError("that song isn't in the library")
                    v = song_edits.clean(field, body.get("value"))
                    if v is not None and v == (t.get("djayInfo") or {k: t.get(k) for k in song_edits.FIELDS}).get(field):
                        v = None   # (the same as djay's: djay's again, not a copy of it)
                    e = song_edits.set_field(uuid, field, v)
                    LIB.apply_mine(t, e)
                    return self.send(200, json.dumps({"uuid": uuid, "title": t["title"], "artist": t["artist"], "rating": t["rating"],
                                                       "key": t.get("key"), "keyEstimated": bool(t.get("keyEstimated")),
                                                       "mine": t.get("mine") or [], "djayInfo": t.get("djayInfo")}))
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        m = re.fullmatch(r"/api/cues/([0-9a-f]{32})", path)
        if m:   # {cues: [{hotcue, time, endTime?, name?}] | null}: your hot cues in Phrase DJ (phrase_cues; null: djay's again)
            uuid = m.group(1)
            try:
                body = self.json_body()
                with LOCK:
                    LIB.refresh()
                    t = LIB.by_id.get(uuid)
                if t is None:
                    raise ValueError("that song isn't in the library")
                kept = phrase_cues.set_cues(uuid, body.get("cues"), t.get("duration"))
                djson_touch(uuid)
                what = "djay's again" if kept is None else f"{len(kept)} kept in Phrase DJ"
                print(f"hot cues for {t.get('title')} ({uuid}): {what}", file=sys.stderr, flush=True)
                return self.send(200, json.dumps({"ok": True, "cues": kept, "mine": kept is not None}))
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path == "/api/library/refresh":   # re-read djay's library now (not waiting for its files' times to change)
            try:
                with LOCK:   # (the copy is closed and replaced: never while another request reads it)
                    LIB.stamp = None
                    LIB.refresh()
                estimate_auto()
                return self.send(200, json.dumps({"ok": True, "tracks": len(LIB.tracks), "playlists": len(LIB.playlists)}))
            except Exception as e:
                return self.send(500, json.dumps({"error": str(e)}))
        if path == "/api/sidebar":   # a change to the library sidebar: sidebar.change (never djay's library)
            try:
                body = self.json_body()
                with LOCK:
                    LIB.refresh()
                    return self.send(200, json.dumps(sidebar.change(LIB, body)))
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path in ("/api/m3u8", "/api/djay-xml"):   # {id, without, only}: the list as shown, as an .m3u8 / djay's import XML (nothing written here)
            try:
                body = self.json_body()
                ids = lambda v: [str(w).upper() for w in v or [] if re.fullmatch(r"[0-9A-Fa-f-]{36}", str(w))]
                only = body.get("only")
                d = (playlist_djay_xml if path == "/api/djay-xml" else playlist_m3u8)(str(body.get("id") or "").upper(), ids(body.get("without")),
                                  [str(x) for x in only] if isinstance(only, list) else None)
                return self.send(200 if d else 404, json.dumps(d or {"error": "no such playlist"}))
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path in ("/api/match-playlist", "/api/drop-log"):
            try:
                body = self.json_body()
                if path == "/api/drop-log":  # the last drop's raw contents, to learn what djay sends
                    os.makedirs(config.WORK_DIR, exist_ok=True)
                    with open(os.path.join(config.WORK_DIR, "last_drop.json"), "w") as f:
                        json.dump(body, f, indent=1)
                    return self.send(200, json.dumps({"ok": True}))
                with LOCK:
                    LIB.refresh()
                    paths = {url_path(x) for x in body.get("uris", [])}
                    ids = [t["uuid"] for t in LIB.tracks if paths.intersection(t["paths"])]  # exact files only
                    ids += [str(x) for x in body.get("uuids", [])]
                    best, cands = LIB.match_playlist(body.get("uris", []), body.get("texts", []), ids)
                slim = lambda p: {"id": p["id"], "name": p["name"], "path": p["path"], "count": len(p["tracks"])}
                return self.send(200, json.dumps({"playlist": slim(best) if best else None,
                                                  "candidates": [slim(p) for p in cands]}))
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path == "/api/video/models":   # a model you add: the file's bytes, its name in ?name=
            name = os.path.basename(unquote((parse_qs(urlparse(self.path).query).get("name") or [""])[0]))
            n = int(self.headers.get("Content-Length", 0))
            if not MODEL_NAME.fullmatch(name) or not 0 < n <= 200_000_000:
                return self.send(400, json.dumps({"error": "an .obj, .glb or .gltf file, up to 200 MB"}))
            d = os.path.join(MODELS_DIR, "custom")
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, name), "wb") as f:
                f.write(self.rfile.read(n))
            return self.send(200, json.dumps({"ok": True, "name": name}))
        if path == "/api/analyse":   # {uuids: [...], urgent}: Analyse (a library's menu), or a song loaded on a deck
            try:
                body = self.json_body()
                return self.send(200, json.dumps(analyse_request(list(body.get("uuids") or []), bool(body.get("urgent")))))
            except ValueError as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path in ("/api/estimate", "/api/estimate/stop", "/api/estimate/clear"):   # {uuids: [...]} or {all: true}: only songs with no djay grid
            try:
                body = self.json_body()
                if path.endswith("stop"):
                    return self.send(200, json.dumps(estimate_stop()))
                if path.endswith("clear"):
                    return self.send(200, json.dumps(estimate_clear()))
                return self.send(200, json.dumps(estimate_request(estimate_candidates() if body.get("all") else list(body.get("uuids") or []))))
            except ValueError as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path == "/api/midimap/translate":   # {path (a .djayMidiMapping), device}: as a Phrase DJ mapping for that device
            try:
                body = self.json_body()
                f = str(body.get("path") or "")
                if not f.endswith(".djayMidiMapping") or not os.path.isfile(f):
                    raise ValueError("not a djay mapping file (.djayMidiMapping)")
                return self.send(200, json.dumps(djay_midi_import.translate(f, str(body.get("device") or "") or None)))
            except (ValueError, TypeError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
            except Exception as e:  # noqa: BLE001 - a plist we can't read
                return self.send(400, json.dumps({"error": f"couldn't read it: {e}"}))
        if path.startswith("/api/djay-learn/"):   # Settings ▸ Library ▸ Learn grids from djay (the app: DjayLearn.swift)
            try:
                body = self.json_body()
                if path == "/api/djay-learn/identify":   # {playlist, title, artist[, force, yardstick]}
                    return self.send(200, json.dumps(learn_identify(str(body.get("playlist") or ""), str(body.get("title") or ""),
                                                                    str(body.get("artist") or ""), bool(body.get("force")),
                                                                    bool(body.get("yardstick")))))
                if path == "/api/djay-learn/song":   # one song's readings (djay_seen)
                    return self.send(200, json.dumps(learn_song(body)))
                if path == "/api/djay-learn/sections":   # {uuid, bar}: djay 6's sections only (a song keeping djay 5's grid)
                    return self.send(200, json.dumps(learn_sections(str(body.get("uuid") or ""), body.get("bar") or {})))
                if path == "/api/djay-learn/status":   # the app's progress, for the activity indicator
                    LEARN_STATUS.clear()
                    LEARN_STATUS.update({k: body.get(k) for k in ("state", "msg", "learned", "sections", "skipped", "missed", "step", "songs", "last")},
                                        at=time.time())
                    return self.send(200, "{}")
                if path == "/api/djay-learn/clear":   # the activity indicator's Clear all: a run that has ended
                    if LEARN_STATUS.get("state") not in ("running", "paused"):
                        LEARN_STATUS.clear()
                    return self.send(200, "{}")
                if path == "/api/djay-learn/again":   # {uuids}: learn these songs again in the next run
                    return self.send(200, json.dumps({"marked": learn_again([str(u) for u in body.get("uuids") or []])}))
                if path == "/api/djay-learn/finish":   # {session}
                    return self.send(200, json.dumps({"changed": learn_finish(str(body.get("session") or ""))}))
                return self.send(404, json.dumps({"error": "no such request"}))
            except (ValueError, TypeError, KeyError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path == "/api/onelibrary/export":   # {root, ids: sidebar playlists and folders}
            try:
                body = self.json_body()
                ids = body.get("ids")
                if not isinstance(ids, list) or not ids:
                    raise ValueError("choose a playlist to export")
                return self.send(200, json.dumps(onelib_export(str(body.get("root") or ""), [str(i) for i in ids])))
            except (ValueError, TypeError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        m = re.fullmatch(r"/api/(serato|rekordbox)/(preview|import)", path)
        if m:   # {root (a _Serato_ folder, rekordbox's master.db)[, playlists: ids | null]}
            try:
                body = self.json_body()
                root = str(body.get("root") or "")
                if m.group(2) == "preview":
                    return self.send(200, json.dumps(lib_preview(m.group(1), root)))
                pls = body.get("playlists")
                return self.send(200, json.dumps(lib_import(m.group(1), root, [str(i) for i in pls] if isinstance(pls, list) else None)))
            except (ValueError, TypeError, OSError, RuntimeError, subprocess.TimeoutExpired) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path in ("/api/onelibrary/preview", "/api/onelibrary/import"):   # {root[, playlists: ids | null]}
            try:
                body = self.json_body()
                root = str(body.get("root") or "")
                if path.endswith("preview"):
                    return self.send(200, json.dumps(onelib_preview(root)))
                pls = body.get("playlists")
                return self.send(200, json.dumps(onelib_import(root, [int(i) for i in pls] if isinstance(pls, list) else None)))
            except (ValueError, TypeError, OSError, subprocess.TimeoutExpired) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path == "/api/history/played":   # {uuid, page}: a song heard 15 s on a deck (library_marks.js): your play history
            try:
                body = self.json_body()
                sid = play_history.played(body.get("uuid"), str(body.get("page") or ""))
                return self.send(200, json.dumps({"ok": True, "set": sid}))
            except (ValueError, TypeError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path == "/api/watch/scan":   # Settings ▸ Library ▸ Check now: the watched folders looked at now, its result back
            if not watch_folders():
                return self.send(400, json.dumps({"error": "No folders are watched"}))
            res = watch_scan()
            if res.get("busy"):   # (a look already under way: its result shows in the status)
                for _ in range(600):
                    if not WATCH["scanning"]:
                        break
                    time.sleep(0.5)
            return self.send(200, json.dumps({**res, "status": watch_status()}))
        if path in ("/api/songs/add", "/api/songs/remove"):   # {paths: [...]} from a drop on the app; {uuids: [...]} to take them off the list
            try:
                body = self.json_body()
                return self.send(200, json.dumps(songs_add(list(body.get("paths") or [])) if path.endswith("add") else songs_remove(list(body.get("uuids") or []))))
            except (ValueError, OSError, subprocess.SubprocessError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path.startswith("/api/spotify/"):   # login, logout {user?}, switch {user}, client {clientId, redirectUri?}, sync {id, name, tracks?}, stop
            if not spotify_sync:
                return self.send(404, json.dumps({"error": "Spotify isn't part of this copy of Phrase DJ"}))
            try:
                body = self.json_body()
                act = path.rpartition("/")[2]
                if act == "sync":
                    ids = body.get("tracks")
                    out = spotify_sync.start(str(body.get("id") or ""), str(body.get("name") or "Spotify playlist").strip()[:200],
                                             [str(i) for i in ids] if isinstance(ids, list) else None)
                elif act == "client":
                    out = spotify_sync.set_client(body.get("clientId"), body.get("redirectUri"))
                elif act == "youtube":   # {cookies}: the app signed in to YouTube (YouTubeSignIn.swift); {}: signed out
                    out = spotify_sync.set_youtube(body.get("cookies"))
                elif act in ("logout", "switch"):
                    out = getattr(spotify_sync, act)(str(body.get("user") or "") or None)
                elif act in ("login", "stop", "clear"):
                    out = getattr(spotify_sync, act)()
                else:
                    return self.send(404, json.dumps({"error": "not found"}))
                return self.send(200, json.dumps(out))
            except (ValueError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path == "/api/stems/missing/queue":   # queue every library song without stems
            return self.send(200, json.dumps(missing_stems(queue=True)))
        if path in ("/api/stems/live", "/api/stems/upgrade", "/api/stems/quality"):
            try:
                body = self.json_body()
                if path == "/api/stems/quality":   # {"quality": best or small}, or {"removeModel": true}: Stem Fission's
                    if body.get("removeModel"):
                        remove_small_model()
                    else:
                        set_stem_quality(body["quality"])
                    return self.send(200, json.dumps(quality_settings()))
                if path == "/api/stems/live":   # {"engine"}, {"preload"}, {"measured"} (the app) and / or {"advised"} (the advice was shown)
                    if "engine" in body:
                        set_live_engine(body["engine"])
                    if "preload" in body:
                        set_live_preload(bool(body["preload"]))
                    if body.get("measured") or body.get("advised"):
                        set_live_measured(body.get("measured"), body.get("advised"))
                    return self.send(200, json.dumps(live_settings()))
                return self.send(200, json.dumps(upgrade_stems(body)))
            except (ValueError, KeyError, TypeError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path in ("/api/stems/queue/pause", "/api/stems/queue/resume"):   # ?why=music: the app, while music plays
            set_queue_paused(path.endswith("pause"), (parse_qs(urlparse(self.path).query).get("why") or [""])[0])
            return self.send(200, json.dumps(stems_queue()))
        if path == "/api/stems/queue/yield":   # ?seconds=45: real-time stems are playing (the app); 0: not any more
            try:
                stems_yield(float((parse_qs(urlparse(self.path).query).get("seconds") or [YIELD_SECONDS])[0]))
            except ValueError:
                return self.send(400, json.dumps({"error": "seconds must be a number"}))
            return self.send(200, json.dumps(stems_queue()))
        if re.fullmatch(r"/api/stems/[0-9a-f]{32}/front", path):   # separate this waiting track next
            move_to_front(path.split("/")[3])
            return self.send(200, json.dumps(stems_queue()))
        if path in ("/api/stems/batch", "/api/stems/queue/clear", "/api/stems/queue/cancel-waiting") or re.fullmatch(r"/api/stems/[0-9a-f]{32}/cancel", path):
            try:
                body = self.json_body()
                if path == "/api/stems/batch":
                    return self.send(200, json.dumps({**batch_stems(body), **stems_queue()}))
                if path == "/api/stems/queue/cancel-waiting":
                    for k in [k for k, j in JOBS.items() if j["state"] == "queued"]:
                        cancel_stems(k)
                    return self.send(200, json.dumps(stems_queue()))
                if path == "/api/stems/queue/clear":
                    for k in [k for k, j in JOBS.items() if j["state"] in ("done", "error", "cancelled")]:
                        JOBS.pop(k, None)
                    return self.send(200, json.dumps(stems_queue()))
                cancel_stems(path.split("/")[3])
                return self.send(200, json.dumps(stems_queue()))
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        m = re.fullmatch(r"/api/stems/([0-9a-f]{32})", path)
        if m:
            try:
                start_stems(m.group(1), self.json_body())
                return self.send(200, json.dumps(stems_status(m.group(1))))
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path in ("/api/djson/bulk", "/api/djson/bulk/stop"):   # DJSON for many songs
            try:
                body = self.json_body()
                if path.endswith("/stop"):
                    DJSON_BULK["stop"] = True
                    return self.send(200, json.dumps(djson_bulk_status()))
                return self.send(200, json.dumps(djson_bulk_start(body)))
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        m = re.fullmatch(r"/api/djson/([0-9a-f]{32})/(export|preview|accept)", path)
        if m:   # DJSON: export (writes <song file>.djson beside the song), preview {doc} or {path}, accept {…, claims}
            try:
                body = self.json_body()
                if m.group(2) == "export":
                    return self.send(200, json.dumps(djson_export(m.group(1))))
                if m.group(2) == "preview":
                    return self.send(200, json.dumps(djson_preview(m.group(1), djson_doc(body))))
                return self.send(200, json.dumps(djson_accept(m.group(1), djson_doc(body), body.get("claims") or [])))
            except (ValueError, KeyError, TypeError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        m = re.fullmatch(r"/api/grid/([0-9a-f]{32})/(preview|edit)", path)
        if m:   # Grid mode: {edit}
            try:
                body = self.json_body()
                do = preview_grid if m.group(2) == "preview" else save_grid
                return self.send(200, json.dumps(do(m.group(1), body["edit"])))
            except (ValueError, KeyError, TypeError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        m = re.fullmatch(r"/api/grid/([0-9a-f]{32})", path)
        if m:
            try:
                body = self.json_body()
                return self.send(200, json.dumps(set_downbeat(m.group(1), body["beat"])))
            except (ValueError, KeyError, TypeError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path == "/api/excluded":   # {uuids: [...], excluded: true | false}
            try:
                body = self.json_body()
                cur = set_excluded(body.get("uuids") or [], bool(body.get("excluded", True)))
                return self.send(200, json.dumps({"uuids": sorted(cur)}))
            except (ValueError, TypeError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path in ("/api/autodj/next", "/api/autodj/played"):
            try:
                body = self.json_body()
                if path == "/api/autodj/next":
                    out = autodj_next(body)
                else:
                    if not config.drive_ready():
                        raise ValueError(f"{config.drive_label()} isn't connected")
                    out = autodj({"cmd": "played", **{k: body.get(k) for k in ("uuid", "entry", "exit")}})
                return self.send(400 if "error" in out and "next" not in out else 200, json.dumps(out))
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path in ("/api/mashup/next", "/api/mashup/played"):
            try:
                body = self.json_body()
                if path == "/api/mashup/next":
                    out = mashup_next(body)
                else:
                    if not config.drive_ready():
                        raise ValueError(f"{config.drive_label()} isn't connected")
                    out = autodj({"cmd": "mashplayed", **{k: body.get(k) for k in ("uuid", "entry", "exit")}})
                return self.send(400 if "error" in out and "next" not in out and "inst" not in out else 200, json.dumps(out))
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path == "/api/setup":
            try:
                body = self.json_body()   # (read before taking the lock: a slow upload never holds up the library)
                with LOCK:
                    code, out = save_setup(body)
                return self.send(code, json.dumps(out))
            except (ValueError, OSError) as e:
                return self.send(400, json.dumps({"error": f"{type(e).__name__}: {e}"}))
        m = re.fullmatch(r"/api/djay-cues/([0-9a-f]{32})", path)
        if m:  # "Update djay Pro": the only write to djay's library (see djay_cues.py for the safeguards)
            try:
                body = self.json_body()
                t = track_by_id(m.group(1)) or {}
                if t.get("own"):
                    raise djay_cues.CueWriteError("djay doesn't have this song: you dropped it into Phrase DJ. Add it to djay first")
                res = djay_cues.write_cues(m.group(1), body.get("cues") or [], body.get("saved") or [], t.get("duration"))
                print(f"djay hot cues updated for {t.get('title')} ({m.group(1)}); backup {res['backup']}", file=sys.stderr, flush=True)
                n_set = len(res["cues"])
                return self.send(200, json.dumps({"ok": True, "cues": res["cues"],
                                                  "message": f"djay Pro now has these {n_set} hot cue{'s' if n_set != 1 else ''}. A backup of djay's library was saved first."}))
            except djay_cues.CueWriteError as e:
                return self.send(409, json.dumps({"error": str(e)}))
            except (ValueError, KeyError, TypeError, OSError, sqlite3.Error) as e:
                return self.send(400, json.dumps({"error": f"{type(e).__name__}: {e}"}))
        m = re.fullmatch(r"/api/section-colors/([0-9a-f]{32})", path)
        if m:
            try:
                return self.send(200, json.dumps({"ok": True, "colors": save_section_colors(m.group(1), self.json_body())}))
            except (ValueError, KeyError, TypeError, OSError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        m = re.fullmatch(r"/api/phrasing-edits/([0-9a-f]{32})", path)
        if m:
            try:
                save_edits(m.group(1), self.json_body())
                schedule_retrain()  # your edits teach the automatic phrasing (debounced, in the background)
                return self.send(200, json.dumps({"ok": True}))
            except (ValueError, KeyError, TypeError) as e:
                return self.send(400, json.dumps({"error": str(e)}))
        if path != "/api/match":
            return self.send(404, json.dumps({"error": "not found"}))
        try:
            body = self.json_body()
            with LOCK:
                res = LIB.match(body.get("names", []), body.get("uris", []), body.get("texts", []))
            self.send(200, json.dumps(res))
        except Exception as e:
            self.send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}))

    # Slow requests: normal ones stay quiet; one that takes over SLOW_REQUEST s is logged (method, path without its
    # query string, which can hold file paths, status, and time). The clock starts once the request line is read, so a
    # kept-alive connection idling between requests doesn't count.
    SLOW_REQUEST = 1.0

    def parse_request(self):
        self._t0 = time.monotonic()
        return super().parse_request()

    def send_response(self, code, message=None):
        if self._t_status is None:
            self._t_status, self._status = time.monotonic(), code
        super().send_response(code, message)

    def handle_one_request(self):
        self._t0 = self._t_status = self._status = None
        try:
            super().handle_one_request()
        finally:
            if self._t0 is not None:
                total = time.monotonic() - self._t0
                first = (self._t_status or time.monotonic()) - self._t0
                path = (getattr(self, "path", None) or "").split("?", 1)[0]
                # (audio is streamed at the player's pace: only its wait for the first byte counts)
                if first > self.SLOW_REQUEST or (total > self.SLOW_REQUEST and not path.startswith("/audio/")):
                    print(f"slow request: {self.command} {path} -> {self._status} in {total * 1000:.0f} ms"
                          f" (status after {first * 1000:.0f} ms) [{threading.current_thread().name}]",
                          file=sys.stderr, flush=True)

    def log_message(self, format, *args):
        pass


class Server(ThreadingHTTPServer):
    def handle_error(self, request, client_address):
        server_log.request_error("server", client_address)


# --reload (development: tools/dev.sh): the server starts itself again when its Python changes (its own, the helpers',
# config's), and counts changes to the pages (/api/dev/stamp: a development app reloads its page when that moves on)
DEV = {"restart": False, "pages": 0, "since": time.time()}
DEV_SKIP = {".git", ".venv", "app", "dist", "work", "audio_cache", "models", "cache", "out", "__pycache__", "packaging", "gridbench"}


def dev_reload(srv):
    def scan():
        seen = {}
        for d, dirs, files in os.walk(HERE):
            dirs[:] = [x for x in dirs if x not in DEV_SKIP and not x.startswith(".")]
            for f in files:
                if f.endswith((".py", ".html", ".js", ".css")):
                    p = os.path.join(d, f)
                    try:
                        seen[p] = os.stat(p).st_mtime_ns
                    except OSError:
                        pass
        return seen
    last = scan()
    while True:
        time.sleep(0.5)
        now = scan()
        changed = [p for p in now.keys() | last.keys() if now.get(p) != last.get(p)]
        last = now
        if any(p.endswith(".py") for p in changed):
            # A broken import during an edit must not take down the running library.
            check = subprocess.run([sys.executable, "-c", "import phrasedj_server"], cwd=HERE)
            if check.returncode:
                print("--reload: import failed. Keeping the current server until the next Python edit.", flush=True)
                continue
            print(f"--reload: {', '.join(os.path.relpath(p, HERE) for p in changed if p.endswith('.py'))} changed: starting again", flush=True)
            DEV["restart"] = True
            srv.shutdown()
            return
        if changed:
            DEV["pages"] += 1
            print(f"--reload: {', '.join(os.path.relpath(p, HERE) for p in changed)} changed: pages reload", flush=True)


def main():
    server_log.setup()
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8777)
    ap.add_argument("--no-open", action="store_true")
    ap.add_argument("--reload", action="store_true", help="start again when the code changes (development)")
    args = ap.parse_args()
    print(f"server starting: python {sys.version.split()[0]}, pid {os.getpid()}, port {args.port}, "
          f"{'packaged: ' + config.BUNDLE if config.BUNDLE else 'from source'}, cwd {os.getcwd()}",
          file=sys.stderr, flush=True)
    LIB.refresh()
    try:   # (a new copy's first start: its demo songs, before any page asks for the library)
        demo_songs.seed(LIB, log=lambda m: print(m, file=sys.stderr, flush=True))
    except Exception as e:
        print(f"demo songs: not added: {e!r}", file=sys.stderr, flush=True)
    url = f"http://127.0.0.1:{args.port}/"
    try:
        srv = Server(("127.0.0.1", args.port), Handler)
        srv.daemon_threads = True
        server_log.write_pid(args.port)
        resumed = restore_queue()
        threading.Thread(target=warm_autodj, daemon=True).start()
        if spotify_sync:
            spotify_sync.attach(spotify_add, spotify_playlist)   # (Spotify syncs: how they reach the library; any a restart cut short go on)
        threading.Thread(target=lambda: (time.sleep(20), estimate_auto()), daemon=True).start()   # (grids for songs without one: once the server's settled)
        threading.Thread(target=stems_worker, daemon=True).start()
        threading.Thread(target=yield_watch, daemon=True).start()
        threading.Thread(target=estimate_worker, daemon=True).start()
        threading.Thread(target=_watch_loop, daemon=True).start()   # (watched music folders: Settings ▸ Library)
        if args.reload:
            threading.Thread(target=dev_reload, args=(srv,), daemon=True).start()
        if resumed:
            print(f"Resumed {resumed} stem job(s) from before the restart.", flush=True)
    except OSError:
        raise SystemExit(f"Port {args.port} is already in use. Try: python3 phrasedj_server.py --port {args.port + 1}") from None
    print(f"Phrase DJ: {len(LIB.tracks)} tracks loaded. Open {url}  (Ctrl+C to stop)", flush=True)
    meta = config.load_settings()["djay"].get("metadata") or config.DJAY_METADATA
    analysed, allowed = _analysed(meta) if os.path.isdir(meta) else (set(), True)
    print(f"djay analysis: {len(analysed)} songs readable" if allowed else "djay analysis: macOS won't let this server read it, so songs get Phrase DJ's grids",
          flush=True)
    if not args.no_open:
        webbrowser.open(url)
    # stopped (the packaged app quitting sends SIGTERM): as Ctrl+C, and the helpers it started stop too (a separation
    # cut short is still in the saved queue: it starts again next time)
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    if config.BUNDLE:   # (the packaged app's server: gone with the app, even when it crashed or was force-quit)
        parent = os.getppid()
        def watch_parent():
            while True:
                time.sleep(2)
                if os.getppid() != parent:
                    print("the app is gone: stopping", file=sys.stderr, flush=True)
                    os.kill(os.getpid(), signal.SIGTERM)
                    return
        threading.Thread(target=watch_parent, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        global SHUTTING_DOWN
        SHUTTING_DOWN = True
        for proc in [AUTODJ.get("proc"), EST.get("proc")] + [j.get("proc") for j in list(JOBS.values())]:
            if proc is not None and proc.poll() is None:
                proc.terminate()
        shutil.rmtree(LIB.tmp or "", ignore_errors=True)
    if DEV["restart"]:   # (--reload: the same command again, in this process: the app's connection to it stays put)
        srv.server_close()
        os.execv(sys.executable, [sys.executable, *sys.argv])


if __name__ == "__main__":
    main()
