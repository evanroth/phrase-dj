"""A dropped song's title, artist and length, as djay would read them: a song with no title tag is titled by its file name.
Run in the stems Python (mutagen). stdin: a JSON list of paths; stdout: a JSON list of {path, title, artist, duration} or
{path, error}."""
import json
import os
import sys

import mutagen


def first(tags, *keys):
    for k in keys:
        try:
            v = tags.get(k) if tags is not None else None
        except (KeyError, ValueError):
            v = None
        if v:
            v = v.text if hasattr(v, "text") else v
            return str(v[0] if isinstance(v, (list, tuple)) else v)
    return ""


def read(p):
    m = mutagen.File(p, easy=True)
    if m is None or not getattr(m.info, "length", 0):
        raise ValueError("no audio in this file")
    title, artist = first(m.tags, "title"), first(m.tags, "artist")
    if not title or not artist:   # (the easy view doesn't read AIFF's or WAV's ID3 tags)
        raw = mutagen.File(p)
        title, artist = title or first(raw.tags, "TIT2", "title"), artist or first(raw.tags, "TPE1", "artist")
    return {"path": p, "title": title or os.path.splitext(os.path.basename(p))[0], "artist": artist, "duration": m.info.length}


def main():
    out = []
    for p in json.load(sys.stdin):
        try:
            out.append(read(p))
        except Exception as e:  # noqa: BLE001 - one bad file doesn't stop the rest
            out.append({"path": p, "error": str(e) or type(e).__name__})
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
