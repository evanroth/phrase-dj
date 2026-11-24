"""Phrase DJ's own JSON data files (sidebar, own songs, song edits, exclusions): read so that a file that's there but
can't be read is never taken for an empty one, and written atomically with the last good copy kept beside it.

A read error (a drive that hiccups, a half-written file) used to read as "nothing yet", and the next change saved that
empty state over the real file: playlists, edits or exclusions gone. Now only a missing file is empty; any other error
raises Unreadable, and the caller refuses to save. Standard library only."""
import json
import os
import shutil
import sys
import threading


class Unreadable(ValueError):
    """The file is there but couldn't be read or isn't what it should be (a ValueError: the server's handlers answer
    it as an error the page shows, not a dropped connection)."""


def read(path, kind=dict):
    """The file's JSON (of type `kind`), or None when there's no file. Raises Unreadable for anything else."""
    try:
        with open(path) as f:
            d = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError) as e:
        raise Unreadable(f"couldn't read {os.path.basename(path)} ({e}); nothing was saved, so it isn't overwritten") from e
    if not isinstance(d, kind):
        raise Unreadable(f"{os.path.basename(path)} isn't in the expected form; nothing was saved, so it isn't overwritten")
    return d


def read_or_empty(path, empty, kind=dict):
    """For showing: the file's JSON, or `empty` when there's none or it can't be read (logged). Never save what this
    returns: read the file again with `read` first."""
    try:
        d = read(path, kind)
    except Unreadable as e:
        print(f"data file: {e}", file=sys.stderr, flush=True)
        return empty
    return empty if d is None else d


def write(path, data, **dump):
    """Replace the file atomically, the copy it replaces kept as <file>.bak (the folder must exist: on the external
    drive, the caller has checked it's there)."""
    tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, **dump)
    if os.path.exists(path):
        try:
            shutil.copy2(path, path + ".bak")
        except OSError:
            pass
    os.replace(tmp, path)
