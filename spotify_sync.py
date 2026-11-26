"""Spotify: link an account, list its playlists, and sync a playlist (or some of its tracks) to files. Each track is found
on YouTube and downloaded with yt-dlp (the spotdl trick: Spotify's audio can't be downloaded), tagged with Spotify's
title, artist and album, and added to the library as if dropped. Ported from Stuy Radio's tools/add.py.

Login is Spotify's PKCE flow, so no client secret is kept. Phrase DJ has no Spotify app of its own yet: the client ID
comes from Settings ▸ Library (or SPOTIFY_CLIENT_ID), from an app at developer.spotify.com whose redirect URI is
REDIRECT (or SPOTIFY_REDIRECT_URI). Spotify only lets a development-mode app's own allow-listed users log in.

Standard library only (it runs in the server). The library side (adding songs, the sidebar playlist) is the server's,
handed to start()."""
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
from http.server import BaseHTTPRequestHandler, HTTPServer

import config
import datafile

API = "https://api.spotify.com/v1"
ACCOUNTS = "https://accounts.spotify.com"
REDIRECT = "http://127.0.0.1:8888/callback"
SCOPES = "playlist-read-private playlist-read-collaborative"
TOKENS = os.path.join(config.SUPPORT_DIR, "spotify.json")   # the login (mode 0600); logging out deletes it
FOLDER = os.path.join(config.STEMS_ROOT, "Spotify")          # the downloads, and what they are (MANIFEST)
MANIFEST = os.path.join(FOLDER, "spotify.json")              # {tracks: {spotify id: {file, uuid, youtube}}, playlists: {spotify id: sidebar id}}
UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
LOGIN_WAIT = 300   # seconds the login page has to come back
# titles that usually mean "not the studio track asked for" (unless Spotify's title says it too)
BAD_WORDS = ("live", "cover", "karaoke", "instrumental", "reaction", "sped up", "slowed", "nightcore", "8d audio",
             "lyrics video", "behind the scenes", "interview", "tutorial", "remix", "mashup", "loop", "1 hour", "extended")


class SpotifyError(ValueError):
    """A Spotify request that failed, said for the page (a ValueError: the server answers it as a 400)."""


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
        logout()
    s["spotify"] = {**(s.get("spotify") or {}), "clientId": cid or None, "redirectUri": redirect}
    config.save_settings(s)
    config.SETTINGS.update(s)
    return status()


def _tokens():
    return datafile.read_or_empty(TOKENS, {})


def _save_tokens(t):
    os.makedirs(os.path.dirname(TOKENS), exist_ok=True)
    fd = os.open(TOKENS + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        json.dump(t, f)
    os.replace(TOKENS + ".tmp", TOKENS)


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
        ex = SpotifyError(f"Spotify: {msg}")
        ex.status = e.code
        raise ex from None
    except urllib.error.URLError as e:
        raise SpotifyError(f"couldn't reach Spotify ({e.reason})") from None


def _grant(form):
    """The token endpoint's answer, kept: access token, its expiry, the refresh token (Spotify may send a new one)."""
    t = _http("POST", f"{ACCOUNTS}/api/token", form={**form, "client_id": client_id()})
    old = _tokens()
    keep = {**old, "access": t["access_token"], "expires": time.time() + int(t.get("expires_in") or 3600),
            "refresh": t.get("refresh_token") or old.get("refresh"), "clientId": client_id()}
    _save_tokens(keep)
    return keep


def _token():
    t = _tokens()
    if not t.get("refresh") or t.get("clientId") != client_id():
        raise SpotifyError("not logged in to Spotify")
    if t.get("expires", 0) - 60 < time.time():
        t = _grant({"grant_type": "refresh_token", "refresh_token": t["refresh"]})
    return t["access"]


def get(path, **params):
    url = path if path.startswith("http") else f"{API}/{path}"
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    return _http("GET", url, token=_token())


LOGIN = {"lock": threading.Lock(), "srv": None, "error": None}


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
                _grant({"grant_type": "authorization_code", "code": q["code"][0], "redirect_uri": redirect_uri(),
                        "code_verifier": verifier})
                me = get("me")
                _save_tokens({**_tokens(), "user": {"id": me.get("id"), "name": me.get("display_name") or me.get("id")}})
                done["ok"], page = True, "Phrase DJ is linked to your Spotify account. You can close this tab."
            except SpotifyError as e:
                done["error"], page = str(e), f"Phrase DJ couldn't log in: {e}"
            b = f"<!doctype html><meta charset=utf-8><title>Phrase DJ</title><p style='font:16px system-ui;margin:3em'>{page}</p>".encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def log_message(self, *a):
            pass

    with LOGIN["lock"]:
        old = LOGIN["srv"]
        if old:
            old.stop = True   # (an earlier try still listening: it lets go of the port within a second)
        for k in range(12):
            try:
                srv = HTTPServer(("127.0.0.1", red.port or 80), Callback)
                break
            except OSError as e:
                if not old or k == 11:
                    raise ValueError(f"port {red.port} is busy ({e.strerror}): close what's using it and try again") from None
                time.sleep(0.25)
        srv.timeout, srv.stop = 1, False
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
        "code_challenge_method": "S256", "code_challenge": challenge})
    webbrowser.open(url)
    return {**status(), "url": url}


def logout():
    with LOGIN["lock"]:
        if LOGIN["srv"]:
            LOGIN["srv"].stop = True
    try:
        os.remove(TOKENS)
    except FileNotFoundError:
        pass
    return status()


def status():
    t = _tokens()
    linked = bool(t.get("refresh")) and t.get("clientId") == client_id()
    return {"clientId": client_id(), "redirectUri": redirect_uri(), "linked": linked, "user": t.get("user") if linked else None,
            "waiting": bool(LOGIN["srv"]), "loginError": LOGIN["error"], "job": job()}


# ---- playlists and their tracks

def playlists():
    """The account's playlists (its own and those it follows): [{id, name, owner, mine, count}]."""
    me = (_tokens().get("user") or {}).get("id")
    out, page = [], get("me/playlists", limit=50)
    while True:
        for p in page.get("items") or []:
            if not p:
                continue
            n = (p.get("items") or p.get("tracks") or {}).get("total")
            owner = p.get("owner") or {}
            out.append({"id": p["id"], "name": clean(p.get("name")) or "Untitled", "owner": owner.get("display_name") or owner.get("id"),
                        "mine": owner.get("id") == me, "count": n})
        if not page.get("next"):
            return out
        page = get(page["next"])


def _track(t):
    """Spotify's track, in brief: {id, title, artist, album, duration (s)}."""
    return {"id": t["id"], "title": clean(t.get("name")), "artist": clean(", ".join(a.get("name", "") for a in t.get("artists") or [])),
            "album": clean((t.get("album") or {}).get("name")), "duration": round((t.get("duration_ms") or 0) / 1000) or None}


def tracks(pid):
    """A playlist's tracks, in its order. The Web API serves them at /items (since February 2026) or /tracks (apps from
    before), and only for a playlist the account owns or collaborates on; others come from Spotify's public embed page,
    which shows only the first 100."""
    if not re.fullmatch(r"[A-Za-z0-9]+", pid or ""):
        raise ValueError("no such playlist")
    out = []
    try:
        for route in ("items", "tracks"):
            try:
                page = get(f"playlists/{pid}/{route}", limit=100, additional_types="track")
                break
            except SpotifyError as e:
                if route == "tracks" or getattr(e, "status", 0) not in (400, 404, 405, 410):
                    raise
        while True:
            for e in page.get("items") or []:
                t = (e or {}).get("item") or (e or {}).get("track")
                if t and t.get("type", "track") == "track" and t.get("id") and not t.get("is_local"):
                    out.append(_track(t))
            if not page.get("next"):
                return out
            page = get(page["next"])
    except SpotifyError as e:
        if getattr(e, "status", 0) != 403:
            raise
    return _embed_tracks(pid)


def _embed_tracks(pid):
    req = urllib.request.Request(f"https://open.spotify.com/embed/playlist/{pid}", headers={"User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            html = r.read().decode("utf-8", "replace")
        m = re.search(r'<script id="__NEXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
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
    return {"tracks": d.get("tracks") or {}, "playlists": d.get("playlists") or {}}


def _have(man, sid):
    e = man["tracks"].get(sid)
    return e if e and os.path.isfile(os.path.join(FOLDER, e["file"])) else None


def with_have(ts):
    """The tracks, each with whether it's been downloaded (have)."""
    man = manifest() if config.drive_ready() else {"tracks": {}}
    return [{**t, "have": bool(_have(man, t["id"]))} for t in ts]


# ---- YouTube: find each track, download it

def _ytdlp():
    """Homebrew's yt-dlp when it's there (kept up to date, as YouTube needs), else the one in Phrase DJ's Python."""
    exe = shutil.which("yt-dlp")
    return [exe] if exe else [*config.STEMS_RUN, "-m", "yt_dlp"]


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
                       capture_output=True, text=True, timeout=60)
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
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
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
            if "not a bot" in why:
                break   # (every other upload hits the same wall)
        raise ValueError(why)
    finally:
        shutil.rmtree(work, ignore_errors=True)


# ---- the sync job: one at a time, followed by status()["job"]

JOB = {"lock": threading.Lock(), "state": {}, "stop": threading.Event(), "proc": None}


def job():
    with JOB["lock"]:
        return dict(JOB["state"])


def _set(**kw):
    with JOB["lock"]:
        JOB["state"].update(kw)


def start(pid, name, ids, add, make_playlist):
    """Sync a playlist in the background: its tracks not yet here (ids: only these) are downloaded and added
    (add(path) -> the song's uuid), then the playlist is made or brought up to date with every track of it that's here
    (make_playlist(sidebar id or None, name, uuids) -> its sidebar id)."""
    if not config.drive_ready():
        raise ValueError(f"{config.drive_label()} isn't connected: songs from Spotify are saved there")
    with JOB["lock"]:
        if JOB["state"].get("running"):
            raise ValueError("a Spotify sync is already running")
        JOB["stop"].clear()
        JOB["state"] = {"running": True, "playlist": name, "id": pid, "phase": "Reading the playlist", "done": 0, "total": 0,
                        "current": None, "failed": [], "error": None, "result": None}
    threading.Thread(target=_run, args=(pid, name, set(ids) if ids else None, add, make_playlist), daemon=True).start()
    return job()


def stop():
    JOB["stop"].set()
    p = JOB["proc"]
    if p is not None and p.poll() is None:
        p.kill()
    return job()


def _record(man):
    os.makedirs(FOLDER, exist_ok=True)
    datafile.write(MANIFEST, man, indent=1)


def _run(pid, name, ids, add, make_playlist):
    try:
        ts = tracks(pid)
        os.makedirs(FOLDER, exist_ok=True)
        man = manifest()
        pick = [t for t in ts if ids is None or t["id"] in ids]
        todo = [t for t in pick if not _have(man, t["id"])]
        _set(phase="Downloading", total=len(todo))
        failed, got = [], 0
        for k, t in enumerate(todo):
            if JOB["stop"].is_set():
                break
            _set(current=f"{t['artist']} - {t['title']}")
            try:
                f, vid = download(t, JOB["stop"])
                man["tracks"][t["id"]] = {"file": f, "uuid": add(os.path.join(FOLDER, f)), "youtube": vid, "title": t["title"], "artist": t["artist"]}
                _record(man)
                got += 1
            except (ValueError, OSError, subprocess.SubprocessError) as e:
                if not JOB["stop"].is_set():
                    failed.append({"id": t["id"], "title": t["title"], "artist": t["artist"], "why": str(e)})
                    _set(failed=list(failed))
            _set(done=k + 1)
        _set(phase="Making the playlist", current=None)
        uuids = [e["uuid"] for e in (_have(man, t["id"]) for t in ts) if e and e.get("uuid")]
        if uuids or man["playlists"].get(pid):   # (nothing here yet: no empty playlist)
            man["playlists"][pid] = make_playlist(man["playlists"].get(pid), name, uuids)
            _record(man)
        stopped = JOB["stop"].is_set()
        _set(running=False, phase="Stopped" if stopped else "Done",
             result={"downloaded": got, "already": len(pick) - len(todo), "failed": len(failed), "inPlaylist": len(uuids), "tracks": len(ts)})
    except Exception as e:  # noqa: BLE001 - shown in Settings
        _set(running=False, phase="Stopped", current=None, error=str(e))
