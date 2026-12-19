"""The DJSON database (djson.evan-roth.com): sharing a song's public data with it, and looking songs up in it.
Settings ▸ Metadata ▸ Share meta data (beta), off unless turned on. Standard library only.

Sharing: a song you export (one or many) or fix (grid, sections) is sent as a public copy (shareable): beat grid, key, sections and
musical events, the audio's fingerprint, title and artist. Never cue points, file names, Phrase DJ's own data (ext) or
edit times. One request at a time from a queue, each song again only when what it would send changed (SENT). The
server queues it and adds it within a few minutes (its POST /v0/submissions; djson/PLAN.md in that site's repo).

Who sent it: a random token made once on this Mac (TOKEN_FILE). The server keeps only its SHA-256, as one source.

Looking up: a copy of the database's list of fingerprints (/v0/index, refreshed hourly), matched here, so the server
never learns what's in a library; only a song that's in it is fetched.
A song the database has gets its grid and key from it instead of an estimate (the server's _est_from_db).
"""
import copy
import hashlib
import json
import os
import queue
import secrets
import sys
import threading
import time
import urllib.error
import urllib.request
from typing import Any

import config

SITE = os.environ.get("PHRASEDJ_DJSON_SITE") or "https://djson.evan-roth.com"
MAIN_ALG = "packets-sha256-v1"
SHARED_TYPES = ("beatgrid", "key", "sections", "events")   # (cue points are personal: they stay on this Mac)
SHARED_TAGS = ("title", "artist")
HOME = os.path.dirname(config.SETTINGS_FILE)               # ~/Library/Application Support/PhraseDJ: this Mac's, not the data folder's
TOKEN_FILE = os.path.join(HOME, "djson-token")
SENT_FILE = os.path.join(HOME, "djson-shared.json")        # fingerprint -> sha256 of what was last sent for it
INDEX_FILE = os.path.join(HOME, "djson-index.json")
INDEX_AGE = 3600
UA = {"User-Agent": "PhraseDJ/1.0"}   # (Cloudflare turns away Python's own)

LOCK = threading.Lock()
STATE: dict[str, Any] = {"sent": 0, "queued": 0, "skipped": 0, "lastSent": None, "lastError": None, "paused": None}
_Q = queue.Queue()
_PENDING = set()
_WORKER = None
_INDEX: dict[str, Any] = {"etag": None, "fetchedAt": 0, "items": {}}
_DOCS = {}   # (hash, updated) -> the consensus document


def enabled():
    return bool((config.SETTINGS.get("djson") or {}).get("share", False))


def _load(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def token():
    """This Mac's sharing token, made the first time it's needed (only the server's SHA-256 of it names a source)."""
    t = (_load_text(TOKEN_FILE) or "").strip()
    if len(t) == 64 and all(c in "0123456789abcdef" for c in t):
        return t
    t = secrets.token_hex(32)
    os.makedirs(HOME, exist_ok=True)
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write(t + "\n")
    return t


def _load_text(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return None


def packets_hash(doc):
    return next((h.get("value") for h in (doc.get("audio") or {}).get("hashes") or []
                 if isinstance(h, dict) and h.get("alg") == MAIN_ALG and len(str(h.get("value") or "")) == 64), None)


def shareable(doc):
    """(the public copy of an exported document, None) or (None, why it isn't shared). The same rules as the database's
    own share tool (dbtool.py shareable): the claim types above, each marked public unless it was marked private; the
    audio's hashes, codec, title and artist; the timeline. No ext, author or edit times. A song needs a fingerprint,
    and a title and an artist (an untagged file is usually a recording of your own, and the database couldn't name it)."""
    a = doc.get("audio") or {}
    if not packets_hash(doc):
        return None, "its audio couldn't be read for a fingerprint"
    tags = {k: str(a["tags"][k]).strip() for k in SHARED_TAGS if str((a.get("tags") or {}).get(k) or "").strip()}
    if len(tags) < len(SHARED_TAGS):
        return None, "it has no title or no artist"
    claims = []
    for c in doc.get("claims") or []:
        if c.get("type") not in SHARED_TYPES or c.get("visibility") == "private":
            continue
        if (c.get("provenance") or {}).get("kind") == "imported":
            continue   # (taken from a DJSON file or the database as it was: a copy, not a second opinion)
        c = copy.deepcopy(c)
        c["visibility"] = "public"
        for k in ("author", "createdAt"):
            (c.get("provenance") or {}).pop(k, None)
        claims.append(c)
    if not claims:
        return None, "it has no beat grid, key or sections of its own yet"
    audio = {"hashes": [{"alg": h["alg"], "value": h["value"]} for h in a["hashes"] if isinstance(h, dict) and h.get("alg") and h.get("value")]}
    if a.get("codec"):
        audio["codec"] = a["codec"]
    audio["tags"] = tags
    out = {"djson": doc.get("djson"), "kind": "submission", "audio": audio, "timeline": doc.get("timeline")}
    if doc.get("alignment"):
        out["alignment"] = doc["alignment"]
    out["claims"] = claims
    return out, None


def digest(doc):
    return hashlib.sha256(json.dumps(doc, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _log(msg):
    print(f"djson share: {msg}", file=sys.stderr, flush=True)


# ---- sending: a queue of songs, one request at a time. make_doc(uuid) gives (the song's exported document with its
# audio hashes, None), or (None, why it isn't shared: your never-share list); it runs on this thread, so hashing never
# holds up a request.

def share(uuid, make_doc):
    """Queue a song to be shared (when the setting is on). Repeats while it waits are one send."""
    global _WORKER
    if not enabled():
        return False
    with LOCK:
        if uuid in _PENDING:
            return True
        _PENDING.add(uuid)
        STATE["queued"] = len(_PENDING)
        if _WORKER is None or not _WORKER.is_alive():
            _WORKER = threading.Thread(target=_run, args=(make_doc,), daemon=True, name="djson-share")
            _WORKER.start()
    _Q.put(uuid)
    return True


def _run(make_doc):
    while True:
        uuid = _Q.get()
        with LOCK:
            _PENDING.discard(uuid)
            STATE["queued"] = len(_PENDING)
        if not enabled():
            continue
        try:
            _send_one(uuid, make_doc)
        except Exception as e:   # (sharing never gets in the way of anything else)
            STATE["lastError"] = str(e)
            _log(f"{uuid}: {e}")


def _send_one(uuid, make_doc, tries=3):
    doc, why = make_doc(uuid)
    pub = None
    if doc:
        pub, why = shareable(doc)
    if not pub:
        STATE["skipped"] += 1
        _log(f"{uuid} not shared: {why}")
        return
    h, d = packets_hash(pub), digest(pub)
    sent = _load(SENT_FILE, {})
    if sent.get(h) == d:
        return   # (sent already, just as it is)
    body = json.dumps(pub, separators=(",", ":"), ensure_ascii=False).encode()
    for attempt in range(tries):
        req = urllib.request.Request(SITE + "/v0/submissions", data=body, method="POST",
                                     headers={**UA, "Content-Type": "application/json", "Authorization": f"Bearer {token()}"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                r.read()
            with LOCK:
                sent = _load(SENT_FILE, {})
                sent[h] = d
                _save(SENT_FILE, sent)
            STATE.update(sent=STATE["sent"] + 1, lastSent=time.time(), lastError=None, paused=None)
            _log(f"shared {uuid} ({h[:12]}…: {', '.join(c['type'] for c in pub['claims'])})")
            return
        except urllib.error.HTTPError as e:
            try:
                why = json.loads(e.read().decode()).get("error") or e.reason
            except (ValueError, OSError):
                why = e.reason
            if e.code in (429, 503):   # too many this hour, or the server is behind: wait as long as it says
                wait = min(3600, max(60, int(e.headers.get("Retry-After") or 600)))
                STATE["paused"] = time.time() + wait
                _log(f"waiting {wait} s: {why}")
                time.sleep(wait)
                STATE["paused"] = None
                continue
            STATE["lastError"] = f"the database refused a song: {why}"
            _log(f"{uuid} refused ({e.code}): {why}")
            return
        except (urllib.error.URLError, OSError) as e:
            STATE["lastError"] = f"couldn't reach {SITE.split('//')[-1]} ({getattr(e, 'reason', e)})"
            _log(STATE["lastError"])
            time.sleep(60 * (attempt + 1))
    # (still not sent: it goes again with the song's next export or fix)


def status():
    sent = _load(SENT_FILE, {})
    return {"on": enabled(), "site": SITE, "shared": len(sent), "queued": STATE["queued"], "lastSent": STATE["lastSent"],
            "lastError": STATE["lastError"], "paused": STATE["paused"], "songs": len(_INDEX["items"]) or None}


# ---- looking up

def _get(url, headers=None, timeout=20):
    req = urllib.request.Request(url, headers={**UA, **(headers or {})})
    return urllib.request.urlopen(req, timeout=timeout)


_REFRESHING = threading.Event()


def index(force=False, wait=True):
    """{hash: updated} for every song in the database: a copy kept here, fetched again when an hour old (304 if
    unchanged). A network failure keeps the last copy. wait=False: the copy as it is, never waiting on the network (an
    old one is fetched again in the background)."""
    with LOCK:
        if not _INDEX["items"] and not _INDEX["fetchedAt"]:
            _INDEX.update(_load(INDEX_FILE, {}) or {})
            _INDEX.setdefault("items", {})
        fresh = time.time() - (_INDEX.get("fetchedAt") or 0) < INDEX_AGE
    if fresh and not force:
        return _INDEX["items"]
    if not wait:
        if not _REFRESHING.is_set():
            _REFRESHING.set()
            def go():
                try:
                    index(force=True)
                finally:
                    _REFRESHING.clear()
            threading.Thread(target=go, daemon=True, name="djson-index").start()
        return _INDEX["items"]
    try:
        with _get(SITE + "/v0/index", {"If-None-Match": _INDEX["etag"]} if _INDEX.get("etag") and _INDEX["items"] else None) as r:
            j = json.load(r)
            items = {h: u for alg, h, u in j.get("items") or [] if alg == MAIN_ALG}
            with LOCK:
                _INDEX.update(etag=r.headers.get("ETag"), fetchedAt=time.time(), items=items)
    except urllib.error.HTTPError as e:
        with LOCK:
            _INDEX["fetchedAt"] = time.time() if e.code == 304 else time.time() - INDEX_AGE + 300   # (an error: again in 5 min)
    except (urllib.error.URLError, OSError, ValueError) as e:
        _log(f"couldn't fetch the index ({getattr(e, 'reason', e)})")
        with LOCK:
            _INDEX["fetchedAt"] = time.time() - INDEX_AGE + 300
        return _INDEX["items"]
    with LOCK:
        try:
            _save(INDEX_FILE, _INDEX)
        except OSError:
            pass
    return _INDEX["items"]


def lookup(hashes, timeout=20, wait=True):
    """The database's consensus document for a song with these audio hashes (djson.audio_hashes), or None. Only when
    one of them is in the index is anything fetched. wait: as index()'s."""
    have = index(wait=wait)
    h = next((x.get("value") for x in hashes or [] if x.get("alg") == MAIN_ALG and x.get("value") in have), None)
    if not h:
        return None
    key = (h, have[h])
    if key not in _DOCS:
        try:
            with _get(f"{SITE}/v0/audio/{MAIN_ALG}/{h}", timeout=timeout) as r:
                doc = json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise
        if len(_DOCS) > 200:
            _DOCS.clear()
        _DOCS[key] = doc
    return _DOCS[key]


def only_ours(doc):
    """Is this consensus just what this Mac sent? (Every claim from one source, and that song shared from here.) Then
    it isn't news, even when it differs a little: a fix made since is on its way."""
    h = packets_hash(doc)
    if not h or h not in _load(SENT_FILE, {}):
        return False
    return all(((c.get("support") or {}).get("independentSources") or 0) <= 1 for c in doc.get("claims") or [])
