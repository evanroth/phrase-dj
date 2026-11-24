"""Your own title, artist, rating and key for a song, kept in Phrase DJ only: djay's library is never written (it syncs
through iCloud, and its title is copied into records it matches a song's analysis by). A list beside the settings,
uuid -> {title?, artist?, rating?, key?}; a field not there is djay's (or Phrase's estimate, for the key). Every Phrase DJ mode shows yours (the server's
library applies them as it reads djay's, and DJSON exports carry them). Standard library only."""
import json
import os
import threading

import config
import datafile

FILE = os.path.join(os.path.dirname(config.SETTINGS_FILE), "song-edits.json")
FIELDS = ("title", "artist", "rating", "key")
LOCK = threading.Lock()
_cache = (None, {})


def _stamp():
    try:
        return os.path.getmtime(FILE)
    except OSError:
        return None


def all_edits():
    """{uuid: {field: value}}, read again only when the file changed."""
    global _cache
    st = _stamp()
    if st != _cache[0]:
        _cache = (st, datafile.read_or_empty(FILE, {}))
    return _cache[1]


def get(uuid):
    return all_edits().get(uuid) or {}


def clean(field, value):
    """A field's value as kept (None: back to djay's). Title / artist: text, trimmed (empty: djay's); rating 0-5
    (0: no stars, which is yours too; None: djay's); key: djay's key index 0-23 (even: a major key, odd: its relative
    minor; set in PHRASE EDITOR)."""
    if field not in FIELDS:
        raise ValueError(f"can't edit {field!r}")
    if value is None:
        return None
    if field == "key":
        if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 23:
            raise ValueError("a key is 0 to 23 (djay's key index)")
        return value
    if field == "rating":
        v = int(value)
        if not 0 <= v <= 5:
            raise ValueError("a rating is 0 to 5 stars")
        return v
    v = " ".join(str(value).split())
    if len(v) > 300:
        raise ValueError("that's too long")
    return v or None


def set_field(uuid, field, value):
    """Keep (or with None, drop) one field of a song's. Returns the song's edits after."""
    v = clean(field, value)
    with LOCK:
        d = dict(datafile.read(FILE) or {})   # (as it is now: one that can't be read raises, and nothing is saved over it)
        e = dict(d.get(uuid) or {})
        if v is None:
            e.pop(field, None)
        else:
            e[field] = v
        if e:
            d[uuid] = e
        else:
            d.pop(uuid, None)
        os.makedirs(os.path.dirname(FILE), exist_ok=True)
        datafile.write(FILE, d, indent=1, ensure_ascii=False)
        global _cache
        _cache = (_stamp(), d)
        return e


def apply(d):
    """A song's dict (uuid, title, artist, rating …) with your edits over djay's; `edited`: the fields that are yours,
    `djay`: djay's values of those."""
    e = get(d.get("uuid"))
    if not e:
        return d
    out = dict(d)
    out["djay"] = {k: d.get(k) for k in e}
    out.update(e)
    out["edited"] = sorted(e)
    return out
