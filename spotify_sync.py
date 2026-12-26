"""Spotify: link an account, list its playlists, and sync a playlist (or some of its tracks) to files. Each track is found
on YouTube and downloaded with yt-dlp (the spotdl trick: Spotify's audio can't be downloaded), tagged with Spotify's
title, artist and album, and added to the library as if dropped. Ported from Stuy Radio's tools/add.py.

Login is Spotify's PKCE flow, so no client secret is kept. Phrase DJ has no Spotify app of its own yet: the client ID
comes from Settings ▸ Library (or SPOTIFY_CLIENT_ID), from an app at developer.spotify.com whose redirect URI is
REDIRECT (or SPOTIFY_REDIRECT_URI). Spotify only lets a development-mode app's own allow-listed users log in.

Standard library only (it runs in the server). The library side (adding songs, the sidebar playlist) is the server's,
handed to start()."""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import tempfile
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, HTTPServer
from _thread import LockType
from typing import TypedDict

import config
import datafile

API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
REDIRECT = "http://127.0.0.1:8888/callback"
SCOPES = "playlist-read-private playlist-read-collaborative user-library-read"
TOKENS = os.path.join(config.SUPPORT_DIR, "spotify.json")   # the logins (mode 0600); logging out deletes the account's
LIKED = "liked"   # Liked Songs, listed as a playlist
FOLDER = os.path.join(config.STEMS_ROOT, "Spotify")          # the downloads, and what they are (MANIFEST)
MANIFEST = os.path.join(FOLDER, "spotify.json")              # {tracks: {spotify id: {file, uuid, youtube}}, playlists: {spotify id: sidebar id}}
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
LOGIN_WAIT = 300   # seconds the login page has to come back
# titles that usually mean "not the studio track asked for" (unless Spotify's title says it too)
BAD_WORDS = ("live", "cover", "karaoke", "instrumental", "reaction", "sped up", "slowed", "nightcore", "8d audio",
             "lyrics video", "behind the scenes", "interview", "tutorial", "remix", "mashup", "loop", "1 hour", "extended")


class SpotifyError(ValueError):
    """A Spotify request that failed, said for the page (a ValueError: the server answers it as a 400). status: the HTTP
    status, if Spotify answered."""
    def __init__(self, msg, status=0):
        super().__init__(msg)
        self.status = status


def clean(s):
    """Spotify's non-breaking spaces and runs of spaces made plain."""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s or "")).strip()


def safe_filename(s):
    s = re.sub(r'[<>:"|?*\x00-\x1f]', "", clean(s).replace("/", "-").replace("\\", "-"))
    return s[:150].strip(" .") or "untitled"


# ---- settings and the login

def client_id():
    return (config.SETTINGS.get("spotify") or {}).get("clientId") or os.environ.get("SPOTIFY_CLIENT_ID") or ""


def redirect_uri():
    return (config.SETTINGS.get("spotify") or {}).get("redirectUri") or os.environ.get("SPOTIFY_REDIRECT_URI") or REDIRECT


def set_client(cid, redirect=None):
    """Settings ▸ Library: the Spotify app's client ID (and its redirect URI, if not REDIRECT). A new app logs out."""
    cid = str(cid or "").strip()
    if cid and not re.fullmatch(r"[0-9a-f]{32}", cid):
        raise ValueError("a Spotify client ID is 32 letters and digits (developer.spotify.com ▸ your app ▸ Settings)")
    redirect = str(redirect or "").strip() or None
    if redirect and not re.fullmatch(r"http://127\.0\.0\.1:\d+/\S*", redirect):
        raise ValueError("the redirect URI must be http://127.0.0.1:<port>/<path>, as Spotify has it for the app")
    s = config.load_settings()
    if cid != (s.get("spotify") or {}).get("clientId"):
        logout(everyone=True)   # (logins belong to the app they were made with)
    s["spotify"] = {**(s.get("spotify") or {}), "clientId": cid or None, "redirectUri": redirect}
    config.save_settings(s)
    config.SETTINGS.update(s)
    return status()


TOKENS_LOCK = threading.Lock()


def _store():
    """The logins: {accounts: {Spotify user id: {access, expires, refresh, clientId, user: {id, name}}}, current: user id}."""
    d = datafile.read_or_empty(TOKENS, {})
    return {"accounts": d.get("accounts") or {}, "current": d.get("current")}


def _save_store(d):
    os.makedirs(os.path.dirname(TOKENS), exist_ok=True)
    fd = os.open(TOKENS + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(d, f)
    os.replace(TOKENS + ".tmp", TOKENS)


def _put(uid, account, use=False):
    with TOKENS_LOCK:
        d = _store()
        d["accounts"][uid] = account
        if use or not d["current"]:
            d["current"] = uid
        _save_store(d)


def _accounts(store=None):
    """The logins made with this client ID: {user id: account}."""
    return {u: a for u, a in (store or _store())["accounts"].items() if a.get("refresh") and a.get("clientId") == client_id()}


def current():
    """The account in use: its user id, or None."""
    d = _store()
    acc = _accounts(d)   # (the file read once)
    return d["current"] if d["current"] in acc else next(iter(acc), None)


def _http(method, url, token=None, form=None):
    req = urllib.request.Request(url, method=method, headers={"User-Agent": "PhraseDJ"})
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if form is not None:
        req.data = urllib.parse.urlencode(form).encode()
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        try:
            j = json.loads(e.read() or b"{}")
        except ValueError:
            j = {}
        err = j.get("error")
        msg = err.get("message") if isinstance(err, dict) else j.get("error_description") or err or e.reason
        if e.code == 429:
            msg = f"Spotify says too many requests: try again in {e.headers.get('Retry-After') or 'a while'} s ({msg})"
        raise SpotifyError(f"Spotify: {msg}", e.code) from None
    except urllib.error.URLError as e:
        raise SpotifyError(f"couldn't reach Spotify ({e.reason})") from None


def _grant(form, refresh=None):
    """The token endpoint's answer: access token, its expiry, the refresh token (Spotify may send a new one)."""
    t = _http("POST", f"{ACCOUNTS}/api/token", form={**form, "client_id": client_id()})
    return {"access": t["access_token"], "expires": time.time() + int(t.get("expires_in") or 3600),
            "refresh": t.get("refresh_token") or refresh, "clientId": client_id()}


def _token(uid=None):
    uid = uid or current()
    a = _accounts().get(uid)
    if not a:
        raise SpotifyError("not logged in to Spotify")
    if a.get("expires", 0) - 60 < time.time():
        a = {**a, **_grant({"grant_type": "refresh_token", "refresh_token": a["refresh"]}, a["refresh"])}
        _put(uid, a)
    return a["access"]


def get(path, uid=None, **params):
    """A Web API GET, as the account uid (None: the one in use)."""
    url = path if path.startswith("http") else f"{API}/{path}"
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    return _http("GET", url, token=_token(uid))


class _LoginServer(HTTPServer):
    stop = False
    timeout = 1


class _LoginState(TypedDict):
    lock: LockType
    srv: _LoginServer | None
    error: str | None


LOGIN: _LoginState = {"lock": threading.Lock(), "srv": None, "error": None}


def login():
    """Start a login: a one-shot listener on the redirect URI, and Spotify's page in the browser. status() follows it."""
    cid = client_id()
    if not cid:
        raise ValueError("add your Spotify app's client ID first")
    red = urllib.parse.urlparse(redirect_uri())
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    done = {}

    class Callback(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urllib.parse.urlparse(self.path)
            if u.path != (red.path or "/"):
                self.send_response(404)
                self.end_headers()
                return
            q = urllib.parse.parse_qs(u.query)
            try:
                if q.get("state") != [state]:
                    raise SpotifyError("the login came back from another try: try again")
                if "code" not in q:
                    raise SpotifyError(f"Spotify said {(q.get('error') or ['no'])[0]}")
                tok = _grant({"grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": redirect_uri(),
                              "code_verifier": verifier})
                me = _http("GET", f"{API}/me", token=tok["access"])
                name = me.get("display_name") or me.get("id")
                _put(me["id"], {**tok, "user": {"id": me["id"], "name": name}}, use=True)
                done["ok"], page = True, f"Phrase DJ is linked to {name}'s Spotify account. You can close this tab."
            except SpotifyError as e:
                done["error"], page = str(e), f"Phrase DJ couldn't log in: {e}"
            b = f"<!doctype html><meta charset=utf-8><title>Phrase DJ</title><p style='font:16px system-ui;margin:3em'>{page}</p>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, format, *args):
            pass

    with LOGIN["lock"]:
        old = LOGIN["srv"]
        if old:
            old.stop = True   # (an earlier try still listening: it lets go of the port within a second)
        for k in range(12):
            try:
                srv = _LoginServer(("127.0.0.1", red.port or 80), Callback)
                break
            except OSError as e:
                if not old or k == 11:
                    raise ValueError(f"port {red.port} is busy ({e.strerror}): close what's using it and try again") from None
                time.sleep(0.25)
        LOGIN["srv"], LOGIN["error"] = srv, None

    def serve():
        end = time.time() + LOGIN_WAIT
        try:
            while not done and not srv.stop and time.time() < end:
                srv.handle_request()
        finally:
            srv.server_close()
            with LOGIN["lock"]:
                if LOGIN["srv"] is srv:
                    LOGIN["srv"] = None
                    LOGIN["error"] = done.get("error") or (None if done or srv.stop else "the login timed out: try again")
    threading.Thread(target=serve, daemon=True).start()
    url = f"{ACCOUNTS}/authorize?" + urllib.parse.urlencode({
        "client_id": cid, "response_type": "code", "redirect_uri": redirect_uri(), "scope": SCOPES, "state": state,
        "code_challenge_method": "S256", "code_challenge": challenge,
        "show_dialog": "true"})   # (Spotify's page, with "Not you?", even when the browser is logged in: to add another account)
    webbrowser.open(url)
    return {**status(), "url": url}


def switch(uid):
    if uid not in _accounts():
        raise ValueError("that Spotify account isn't logged in here")
    with TOKENS_LOCK:
        d = _store()
        d["current"] = uid
        _save_store(d)
    return status()


def logout(uid=None, everyone=False):
    """Log out the account uid (None: the one in use), or every account."""
    if everyone:
        with LOGIN["lock"]:
            if LOGIN["srv"]:
                LOGIN["srv"].stop = True
    with TOKENS_LOCK:
        d = _store()
        for u in list(d["accounts"]) if everyone else [uid or current()]:
            d["accounts"].pop(u, None)
        if d["current"] not in d["accounts"]:
            d["current"] = next(iter(d["accounts"]), None)
        _save_store(d)
    return status()


def status():
    acc, uid = _accounts(), current()
    return {"clientId": client_id(), "redirectUri": redirect_uri(), "linked": bool(uid), "user": acc[uid]["user"] if uid else None,
            "accounts": [a["user"] for a in acc.values()], "waiting": bool(LOGIN["srv"]), "loginError": LOGIN["error"],
            "youtube": os.path.exists(YT_COOKIES), "job": job()}


# ---- playlists and their tracks

def key(pid, uid=None):
    """A playlist's key in the manifest: its id; Liked Songs, the account's."""
    return f"{LIKED}:{uid or current()}" if pid == LIKED else pid


CACHE, CACHE_FOR = {}, 600   # {(user id, "playlists" or a playlist id): (when read, what)}: the library tab asks often
CACHE_LOCKS = {}   # one read of a key at a time: a second request waits for the first's answer, not a second read
PAGE_READERS = 6   # pages read at once (Liked Songs, 50 a page one after another, took ~25 s for 2,300 songs)


def _cached(k, fresh, read):
    with CACHE_LOCKS.setdefault(k, threading.Lock()):
        hit = CACHE.get(k)
        if fresh or not hit or time.time() - hit[0] > CACHE_FOR:
            hit = CACHE[k] = (time.time(), read())
        return hit[1]


def _pages(first, uid):
    """A paged list's pages, in order, from its first: the rest read at once, by offset (each is a round trip to Spotify)."""
    nxt, total, limit = first.get("next"), first.get("total") or 0, first.get("limit") or 0
    if not nxt or not limit:
        return [first]
    u = urllib.parse.urlsplit(nxt)
    q = urllib.parse.parse_qs(u.query)
    urls = [urllib.parse.urlunsplit(u._replace(query=urllib.parse.urlencode({**q, "offset": [str(o)]}, doseq=True)))
            for o in range(int(q.get("offset", [limit])[0]), total, limit)]
    _token(uid)   # (refreshed once, here: not by each reader)
    with ThreadPoolExecutor(PAGE_READERS) as ex:
        return [first, *ex.map(lambda url: get(url, uid), urls)]


def playlists(fresh=False, available=None):
    """The account's playlists, with download status for their last-read tracks. Listing never fetches track lists."""
    uid = current()
    if not uid:
        raise SpotifyError("not logged in to Spotify")
    ready = config.drive_ready()
    man = manifest() if ready else {"tracks": {}, "playlists": {}, "playlistTracks": {}}
    out = _cached((uid, "playlists"), fresh, lambda: _read_playlists(uid))

    def summary(p):
        k = key(p["id"], uid)
        hit = CACHE.get((uid, p["id"]))
        ids = [t["id"] for t in hit[1]] if hit else man["playlistTracks"].get(k)
        state = "none"
        if not ready or (ids is None and k in man["playlists"]):
            state = "unknown"
        elif ids is not None:
            have = sum(bool(e and e.get("uuid") and (available is None or e["uuid"] in available))
                       for e in (_have(man, sid) for sid in ids))
            complete = bool(p["count"]) and len(ids) == p["count"]
            state = "full" if complete and have == len(ids) else "partial" if have else "none"
        return {**p, "synced": state == "full", "syncStatus": state}

    return [summary(p) for p in out]


def _liked_count(uid):
    try:
        return get("me/tracks", uid, limit=1).get("total")
    except SpotifyError as e:
        if e.status not in (401, 403):   # (logged in before Liked Songs were asked for: shown, and opening it says so)
            raise
        return None


def _read_playlists(uid):
    _token(uid)
    with ThreadPoolExecutor(1) as ex:   # (the Liked Songs count while the playlists are read)
        liked = ex.submit(_liked_count, uid)
        pages = _pages(get("me/playlists", uid, limit=50), uid)
        out = [{"id": LIKED, "name": "Liked Songs", "owner": None, "mine": True, "count": liked.result()}]
    for page in pages:
        for p in page.get("items") or []:
            if not p:
                continue
            n = (p.get("items") or p.get("tracks") or {}).get("total")
            owner = p.get("owner") or {}
            out.append({"id": p["id"], "name": clean(p.get("name")) or "Untitled", "owner": owner.get("display_name") or owner.get("id"),
                        "mine": owner.get("id") == uid, "count": n})
    return out


def _track(t):
    """Spotify's track, in brief: {id, title, artist, album, duration (s)}."""
    return {"id": t["id"], "title": clean(t.get("name")), "artist": clean(", ".join(a.get("name", "") for a in t.get("artists") or [])),
            "album": clean((t.get("album") or {}).get("name")), "duration": round((t.get("duration_ms") or 0) / 1000) or None}


def _first_page(pid, uid):
    if pid == LIKED:
        try:
            return get("me/tracks", uid, limit=50)
        except SpotifyError as e:
            if e.status == 403:
                raise SpotifyError("Spotify hasn't let Phrase DJ read your Liked Songs: log in again (Add account) to allow it") from None
            raise
    try:
        return get(f"playlists/{pid}/items", uid, limit=100, additional_types="track")
    except SpotifyError as e:
        if e.status not in (400, 404, 405, 410):
            raise
    return get(f"playlists/{pid}/tracks", uid, limit=100, additional_types="track")


def tracks(pid, uid=None, fresh=False):
    """A playlist's tracks (or Liked Songs'), in its order, read as the account uid (None: the one in use); read again
    after CACHE_FOR, or when fresh. The Web API serves a playlist's at /items (since February 2026) or /tracks (apps
    from before), and only for a playlist the account owns or collaborates on; others come from Spotify's public embed
    page, which shows only the first 100."""
    if not re.fullmatch(r"[A-Za-z0-9]+", pid or ""):
        raise ValueError("no such playlist")
    uid = uid or current()
    return _cached((uid, pid), fresh, lambda: _read_tracks(pid, uid))


def _read_tracks(pid, uid):
    try:
        first = _first_page(pid, uid)
    except SpotifyError as e:
        if pid == LIKED or e.status != 403:
            raise
        return _embed_tracks(pid)
    out = []
    for page in _pages(first, uid):
        for e in page.get("items") or []:
            t = (e or {}).get("item") or (e or {}).get("track")
            if t and t.get("type", "track") == "track" and t.get("id") and not t.get("is_local"):
                out.append(_track(t))
    return out


def _embed_tracks(pid):
    req = urllib.request.Request(f"https://open.spotify.com/embed/playlist/{pid}", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            html = r.read().decode("utf-8", "replace")
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
        if not m:
            raise ValueError("missing playlist data")
        raw = json.loads(m.group(1))["props"]["pageProps"]["state"]["data"]["entity"]["trackList"]
    except (OSError, AttributeError, KeyError, TypeError, ValueError) as e:
        raise SpotifyError(f"Spotify won't list this playlist's tracks, and its public page couldn't be read ({e})") from None
    out = []
    for t in raw:
        sid = (t.get("uri") or "").rpartition(":")[2]
        if sid and t.get("title"):
            out.append({"id": sid, "title": clean(t["title"]), "artist": clean(t.get("subtitle")), "album": "",
                        "duration": round(t["duration"] / 1000) if t.get("duration") else None})
    return out


def manifest():
    d = datafile.read_or_empty(MANIFEST, {})
    return {"tracks": d.get("tracks") or {}, "playlists": d.get("playlists") or {},
            "playlistTracks": d.get("playlistTracks") or {}}


def _have(man, sid):
    e = man["tracks"].get(sid)
    return e if e and os.path.isfile(os.path.join(FOLDER, e["file"])) else None


def with_have(ts):
    """The tracks, each with whether it's been downloaded (have), and its song's uuid then."""
    man = manifest() if config.drive_ready() else {"tracks": {}}
    return [{**t, "have": bool(e), "uuid": e.get("uuid") if e else None} for t, e in ((t, _have(man, t["id"])) for t in ts)]


# ---- YouTube: find each track, download it

YT_COOKIES = os.path.join(config.SUPPORT_DIR, "youtube_cookies.txt")   # YouTube's sign-in (the app's YouTubeSignIn.swift), mode 0600


class NeedsYouTube(ValueError):
    """YouTube won't let yt-dlp download until it's signed in ("Sign in to confirm you're not a bot")."""


def _ytdlp():
    """Homebrew's yt-dlp when it's there (kept up to date, as YouTube needs), else the one in Phrase DJ's Python; signed
    in to YouTube when the app has done that (YouTube asks some Macs to before it lets them download)."""
    exe = shutil.which("yt-dlp")
    cookies = ["--cookies", YT_COOKIES] if os.path.exists(YT_COOKIES) else []
    return [exe, *cookies] if exe else [*config.STEMS_RUN, "-m", "yt_dlp", *cookies]


def _ytdlp_env():
    """The environment for yt-dlp, without preload scripts meant for Node or Bun: a coding agent's shell sets them, the app
    opened from it passes them on, and they crash the Deno that yt-dlp solves YouTube's player with (no audio offered)."""
    return {k: v for k, v in os.environ.items() if k not in ("NODE_OPTIONS", "BUN_OPTIONS")}


def set_youtube(cookies):
    """The app's YouTube cookies (a Netscape cookies.txt), or None: signed out."""
    if cookies is None:
        if os.path.exists(YT_COOKIES):
            os.remove(YT_COOKIES)
        return status()
    if not str(cookies).startswith("# Netscape HTTP Cookie File") or "youtube.com" not in cookies:
        raise ValueError("those aren't YouTube's cookies")
    tmp = YT_COOKIES + ".tmp"
    with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
        f.write(cookies)
    os.replace(tmp, YT_COOKIES)
    _resume()
    return status()


def score(entry, artist, title, want):
    """A search result's likeness to the track: the length counts most, the rest breaks ties."""
    t = (entry.get("title") or "").lower()
    ch = (entry.get("channel") or entry.get("uploader") or "").lower()
    dur, s = entry.get("duration"), 0.0
    if want and dur:
        d = abs(dur - want)
        s += 60 if d <= 3 else 40 if d <= 10 else 10 if d <= 25 else -min(60, d / 2)
    if ch.endswith(" - topic"):   # (YouTube's own uploads of the released audio)
        s += 30
    if "official" in t or "official" in ch:
        s += 8
    if artist and artist.split(",")[0].strip().lower() in ch:
        s += 12
    tl = title.lower()
    s -= 18 * sum(1 for w in BAD_WORDS if w in t and w not in tl)
    words = [w for w in re.split(r"[^a-z0-9]+", tl) if len(w) > 2]
    if words:
        s += 20 * sum(1 for w in words if w in t) / len(words)
    return s


def find(t, n=5):
    """YouTube's best matches for a track, best first."""
    q = f"{t['artist'].split(',')[0].strip()} {t['title']}".strip()
    r = subprocess.run([*_ytdlp(), "--ignore-config", "-J", "--flat-playlist", "--no-warnings", f"ytsearch{n}:{q}"],
                       capture_output=True, text=True, timeout=60, env=_ytdlp_env())
    try:
        es = [e for e in json.loads(r.stdout).get("entries") or [] if e and e.get("id")]
    except ValueError:
        es = []
    return sorted(es, key=lambda e: -score(e, t["artist"], t["title"], t["duration"]))


def download(t, stop):
    """The track's audio from YouTube as <artist> - <title>.m4a in FOLDER, tagged as Spotify has it: (file name, video id).
    Raises ValueError with the reason when no upload will do."""
    cands = find(t)
    if not cands:
        raise ValueError("not found on YouTube")
    base = safe_filename(f"{t['artist']} - {t['title']}" if t["artist"] else t["title"])
    name = base + ".m4a"
    if os.path.exists(os.path.join(FOLDER, name)):   # (another track with the same name: this one gets its id too)
        name = f"{base} [{t['id']}].m4a"
    work = tempfile.mkdtemp(prefix=".dl-", dir=FOLDER)
    try:
        why = "no upload with a matching length"
        for c in cands[:4]:
            if stop.is_set():
                raise ValueError("stopped")
            if t["duration"] and (not c.get("duration") or abs(c["duration"] - t["duration"]) > 30):
                continue   # (another version, or a livestream: never used)
            p = subprocess.Popen([*_ytdlp(), "--ignore-config", "--no-warnings", "--quiet", "--no-progress", "--no-playlist",
                                  "-f", "bestaudio[ext=m4a]/bestaudio/best", "-x", "--audio-format", "m4a", "--embed-thumbnail",
                                  "--retries", "3", "-o", os.path.join(work, "a.%(ext)s"), f"https://www.youtube.com/watch?v={c['id']}"],
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=_ytdlp_env())
            JOB["proc"] = p
            try:
                out, err = p.communicate(timeout=600)
            except subprocess.TimeoutExpired:
                p.kill()
                out, err = p.communicate()
            JOB["proc"] = None
            got = os.path.join(work, "a.m4a")
            if p.returncode == 0 and os.path.isfile(got):
                tagged = os.path.join(work, "b.m4a")
                tags = [x for k in ("title", "artist", "album") if t.get(k) for x in ("-metadata", f"{k}={t[k]}")]
                r = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-i", got, "-map", "0", "-c", "copy", *tags,
                                    "-metadata", f"comment=spotify:track:{t['id']} youtube:{c['id']}", tagged], capture_output=True)
                if r.returncode:
                    raise ValueError("couldn't tag the download (ffmpeg)")
                os.replace(tagged, os.path.join(FOLDER, name))
                return name, c["id"]
            for f in os.listdir(work):   # (never let the next one find a broken file)
                os.remove(os.path.join(work, f))
            if stop.is_set():
                raise ValueError("stopped")
            msg = (err or out or "").strip().splitlines()
            why = (msg[-1] if msg else "yt-dlp failed")[:200]
            if "Requested format is not available" in why:   # (yt-dlp couldn't solve YouTube's player: only pictures offered)
                why = "YouTube offered no audio: yt-dlp may be out of date (brew upgrade yt-dlp)"
            if "not a bot" in why:   # (every other upload, and track, hits the same wall)
                raise NeedsYouTube("YouTube signed Phrase DJ out: sign in again" if os.path.exists(YT_COOKIES)
                                   else "YouTube wants you to sign in before it lets Phrase DJ download")
        raise ValueError(why)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---- the sync job: one at a time, the rest queued, followed by status()["job"]. The one running and those queued are
# kept in QUEUE_FILE, so a server restart (a new version, --reload) picks them up again where the downloads got to

class _SyncJob(TypedDict):
    lock: LockType
    state: dict
    item: dict | None
    queue: list[dict]
    stop: threading.Event
    proc: subprocess.Popen[str] | None
    resume: dict | None   # the sync waiting for YouTube's sign-in


JOB: _SyncJob = {"lock": threading.Lock(), "state": {}, "item": None, "queue": [], "stop": threading.Event(),
                 "proc": None, "resume": None}
QUEUE_FILE = os.path.join(config.STATE_DIR, "spotify_queue.json")
LIBRARY = {}   # the server's side (attach): add(path) -> uuid; make(sidebar id or None, name, uuids) -> sidebar id


def job():
    with JOB["lock"]:
        # (each waiting sync: its playlist, and the song when it's one of them; "song": None, the whole playlist)
        return {**JOB["state"], "queued": [{"name": q["name"], "song": q.get("song")} for q in JOB["queue"]]}


def clear():
    """The last sync's result and failures forgotten (the activity menu's Clear all); nothing while one runs."""
    with JOB["lock"]:
        if not JOB["state"].get("running"):
            JOB["state"], JOB["resume"] = {}, None
            _save_queue()
    return job()


def _set(**kw):
    with JOB["lock"]:
        JOB["state"].update(kw)


def _begin(item):
    """(JOB's lock held) the state of a sync starting."""
    JOB["stop"].clear()
    JOB["item"] = item
    JOB["state"] = {"running": True, "playlist": item["name"], "song": item.get("song"), "id": item["pid"], "phase": "Reading the playlist", "done": 0,
                    "total": 0, "current": None, "currentId": None, "failed": [], "error": None, "result": None}


def _save_queue():
    """(JOB's lock held)"""
    todo = [q for q in (JOB["item"], JOB["resume"]) if q] + JOB["queue"]
    try:
        os.makedirs(os.path.dirname(QUEUE_FILE), exist_ok=True)
        datafile.write(QUEUE_FILE, [{**q, "ids": sorted(q["ids"]) if q["ids"] else None} for q in todo])
    except OSError as e:
        print(f"spotify: couldn't save the sync queue ({e})", flush=True)


def attach(add, make_playlist):
    """The server's library: how a download comes in, and how a synced playlist is made (see start). Syncs a restart
    cut short start again."""
    LIBRARY.update(add=add, make=make_playlist)
    saved = [q for q in datafile.read_or_empty(QUEUE_FILE, [], kind=list) if isinstance(q, dict) and q.get("pid") and q.get("uid")]
    if not saved or not config.drive_ready():
        return
    # (each song got on its own named again, before taking the lock: it may read the playlist from Spotify)
    queue = [{"pid": q["pid"], "uid": q["uid"], "name": q.get("name") or "Spotify playlist", "ids": set(q["ids"]) if q.get("ids") else None,
              "song": q.get("song") or _song_label(q["pid"], q["uid"], q.get("ids"))} for q in saved]
    with JOB["lock"]:
        JOB["queue"] = queue
        first = JOB["queue"].pop(0)
        _begin(first)
    print(f"spotify: {len(saved)} sync(s) from before the restart, started again", flush=True)
    threading.Thread(target=_worker, args=(first,), daemon=True).start()


def _song_label(pid, uid, ids):
    """What a sync of some of a playlist's tracks gets: the song ("Artist - Title"), or how many (None: the whole
    playlist). From the playlist's tracks as read (cached: the list was just shown)."""
    if not ids:
        return None
    if len(ids) > 1:
        return f"{len(ids)} songs"
    try:
        t = next((t for t in tracks(pid, uid) if t["id"] == ids[0]), None)
    except (ValueError, OSError):
        t = None
    return f"{t['artist']} - {t['title']}" if t and t["artist"] else t["title"] if t else "1 song"


def start(pid, name, ids):
    """Sync a playlist (or Liked Songs) of the account in use, in the background, after any sync already running: its
    tracks not yet here (ids: only these) are downloaded and added (LIBRARY's add), then the playlist is made or
    brought up to date with every track of it that's here (LIBRARY's make)."""
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected: songs from Spotify are saved there")
    uid = current()
    if not uid:
        raise SpotifyError("not logged in to Spotify")
    if pid == LIKED:   # (each account's own)
        name = f"Liked Songs ({_accounts()[uid]['user']['name']})"
    item = {"pid": pid, "uid": uid, "name": name, "ids": set(ids) if ids else None, "song": _song_label(pid, uid, ids)}
    same = lambda q: q and (q["pid"], q["uid"], q["ids"]) == (pid, uid, item["ids"])
    with JOB["lock"]:
        go = not JOB["state"].get("running") and not JOB["resume"]   # (waiting for YouTube: after that one)
        if go:
            _begin(item)
        elif not same(JOB["item"]) and not any(same(q) for q in JOB["queue"]):
            JOB["queue"].append(item)
        _save_queue()
    if go:
        threading.Thread(target=_worker, args=(item,), daemon=True).start()
    return job()


def stop():
    """Stop the sync running, and drop those queued."""
    with JOB["lock"]:
        JOB["queue"].clear()
        JOB["item"] = JOB["resume"] = None
        _save_queue()
    JOB["stop"].set()
    p = JOB["proc"]
    if p is not None and p.poll() is None:
        p.kill()
    return job()


def _worker(item):
    while item:
        end = _run(item)
        with JOB["lock"]:
            if end.get("needsYouTube"):   # (this one, then the rest, once signed in)
                JOB["resume"], item = JOB["item"], None
            else:
                item = JOB["queue"].pop(0) if JOB["queue"] else None
            if item:
                _begin(item)
            else:
                JOB["item"] = None
                JOB["state"].update(end, running=False, current=None, currentId=None)
            _save_queue()


def _resume():
    """The sync waiting for YouTube's sign-in, started again (its downloads so far are kept)."""
    with JOB["lock"]:
        item = JOB["resume"]
        if not item or JOB["state"].get("running"):
            return
        JOB["resume"] = None
        _begin(item)
        _save_queue()
    threading.Thread(target=_worker, args=(item,), daemon=True).start()


def _record(man):
    os.makedirs(FOLDER, exist_ok=True)
    datafile.write(MANIFEST, man, indent=1)


def _run(item):
    """One sync; how it ended (phase, result or error)."""
    pid, ids = item["pid"], item["ids"]
    try:
        ts = tracks(pid, item["uid"], fresh=True)
        os.makedirs(FOLDER, exist_ok=True)
        man = manifest()
        man["playlistTracks"][key(pid, item["uid"])] = [t["id"] for t in ts]
        _record(man)
        pick = [t for t in ts if ids is None or t["id"] in ids]
        todo = [t for t in pick if not _have(man, t["id"])]
        _set(phase="Downloading", total=len(todo))
        failed, got = [], 0
        for k, t in enumerate(todo):
            if JOB["stop"].is_set():
                break
            _set(current=f"{t['artist']} - {t['title']}", currentId=t["id"])
            try:
                f, vid = download(t, JOB["stop"])
                man["tracks"][t["id"]] = {"file": f, "uuid": LIBRARY["add"](os.path.join(FOLDER, f)), "youtube": vid, "title": t["title"], "artist": t["artist"]}
                _record(man)
                got += 1
            except NeedsYouTube:
                raise
            except (ValueError, OSError, subprocess.SubprocessError) as e:
                if not JOB["stop"].is_set():
                    failed.append({"id": t["id"], "title": t["title"], "artist": t["artist"], "why": str(e)})
                    _set(failed=list(failed))
            _set(done=k + 1)
        _set(phase="Making the playlist", current=None)
        uuids = [e["uuid"] for e in (_have(man, t["id"]) for t in ts) if e and e.get("uuid")]
        k = key(pid, item["uid"])
        if uuids or man["playlists"].get(k):   # (nothing here yet: no empty playlist)
            man["playlists"][k] = LIBRARY["make"](man["playlists"].get(k), item["name"], uuids)
            _record(man)
        return {"phase": "Stopped" if JOB["stop"].is_set() else "Done",
                "result": {"downloaded": got, "already": len(pick) - len(todo), "failed": len(failed), "inPlaylist": len(uuids), "tracks": len(ts)}}
    except NeedsYouTube as e:   # (paused: the rest would hit the same wall; signing in starts it again, set_youtube)
        return {"phase": "Waiting for YouTube", "error": str(e), "needsYouTube": time.time()}
    except Exception as e:  # noqa: BLE001 - shown in Settings
        return {"phase": "Stopped", "error": str(e)}
