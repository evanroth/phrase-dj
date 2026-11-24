#!/usr/bin/env python3
"""OneLibrary's database (PIONEER/rekordbox/exportLibrary.db on a USB drive or SD card, as rekordbox and djay Pro write
it), for onelibrary.py. One JSON request on stdin, one JSON answer on stdout:

    {"cmd": "read", "db": <path>}                  every table we use, as rows: read from a copy, never the drive
    {"cmd": "write", "db": <path>, "schema": {...}, "tables": {...}[, "replace": true]}
                                                   a database at <path> from rows per table (replace: over the one there)
    {"cmd": "read-master", "db": <path>, "tables": [...]}
                                                   rekordbox's own library (master.db, rekordbox 6 and 7: rekordbox_lib.py),
                                                   those tables only, read from a copy

The database is SQLite encrypted with SQLCipher. Its key is the same on every drive (it isn't tied to a licence or a
computer); AlphaTheta hasn't published it. rekordbox's own master.db has another fixed key (opened rekordbox
7.2.20's on 2026-11-20). Both keys come from pyrekordbox (https://github.com/dylanljones/pyrekordbox, MIT licence:
Copyright (c) 2022-2025, Dylan Jones), installed beside Phrase DJ: they aren't in Phrase DJ's own source.

Runs in the stems Python (sqlcipher3 from the sqlcipher3-wheels package, and pyrekordbox):
arch -arm64 stems/.venv/bin/python."""
import json
import os
import shutil
import sys
import tempfile

# the tables a OneLibrary from djay Pro holds (2026-11-16), in the order rows can go in (what's referred to, first)
TABLES = ("property", "color", "key", "genre", "label", "image", "artist", "album", "content", "djay_content", "cue",
          "playlist", "playlist_content", "history", "history_content", "myTag", "myTag_content", "hotCueBankList",
          "hotCueBankList_cue", "menuItem", "category", "sort", "recommendedLike", "djay_migrations")


def _key(which="onelibrary"):
    """The database key: "onelibrary" (a drive's exportLibrary.db) or "master" (rekordbox's master.db), as pyrekordbox
    keeps them (pyrekordbox/onelibrary/database.py and masterdb/database.py: BLOB; utils.py: deobfuscate)."""
    from pyrekordbox.utils import deobfuscate
    if which == "master":
        from pyrekordbox.masterdb.database import BLOB
    else:
        from pyrekordbox.onelibrary.database import BLOB
    return deobfuscate(BLOB)


def _connect(path, which="onelibrary"):
    from sqlcipher3 import dbapi2 as sq
    c = sq.connect(path)
    c.execute(f"PRAGMA key = '{_key(which)}'")
    c.execute("select count(*) from sqlite_master").fetchone()   # (a wrong key, or not a OneLibrary: fails here)
    return c


def _plain(v):
    return {"hex": v.hex()} if isinstance(v, (bytes, bytearray, memoryview)) else v


def read(db, which="onelibrary", only=None):
    """Every table's rows ({table: [{column: value}]}) and its schema ({table: create SQL}); only: just those tables.
    The database and its write-ahead log are copied first (the log can hold most of it: djay and rekordbox leave it
    there), so the drive isn't written, not even by SQLite tidying up."""
    with tempfile.TemporaryDirectory() as tmp:
        for ext in ("", "-wal", "-shm"):
            if os.path.exists(db + ext):
                shutil.copyfile(db + ext, os.path.join(tmp, "library.db" + ext))
        c = _connect(os.path.join(tmp, "library.db"), which)
        schema = {n: sql for n, sql in c.execute("select name, sql from sqlite_master where type = 'table'")
                  if only is None or n in only}
        tables = {}
        for t in schema:
            cur = c.execute(f'select * from "{t}"')
            cols = [d[0] for d in cur.description]
            tables[t] = [{k: _plain(v) for k, v in zip(cols, row)} for row in cur]
        c.close()
    return {"schema": schema, "tables": tables}


def write(db, schema, tables, replace=False):
    """A OneLibrary database at db: the schema given (create SQL per table), then the rows. Refused if one is there,
    unless replace (the caller read it and passes its rows on). Written beside it and moved into place once complete, so a
    half-written one is never left as the drive's library; the old one's write-ahead log goes with it (left, SQLite would
    apply it to the new one)."""
    if os.path.exists(db) and not replace:
        raise ValueError("there is already a library there")
    os.makedirs(os.path.dirname(db), exist_ok=True)
    tmp = db + ".phrase-tmp"
    for ext in ("", "-wal", "-shm", "-journal"):
        if os.path.exists(tmp + ext):
            os.remove(tmp + ext)
    c = _connect(tmp)
    c.execute("PRAGMA journal_mode = DELETE")
    for t in TABLES:
        if t in schema:
            c.execute(schema[t])
    for t in TABLES:
        for row in tables.get(t) or []:
            cols = list(row)
            vals = [bytes.fromhex(v["hex"]) if isinstance(v, dict) and "hex" in v else v for v in row.values()]
            c.execute(f'insert into "{t}" ({", ".join(f"[{k}]" for k in cols)}) values ({", ".join("?" * len(cols))})', vals)
    c.commit()
    c.close()
    old = db + ".phrase-old"
    for ext in ("-wal", "-shm", "-journal", ""):
        if os.path.exists(db + ext):
            os.replace(db + ext, old + ext)
    os.replace(tmp, db)
    for ext in ("-wal", "-shm", "-journal", ""):
        if os.path.exists(old + ext):
            os.remove(old + ext)
    return {"ok": True}


def main():
    q = json.loads(sys.stdin.read())
    try:
        if q["cmd"] == "read":
            out = read(q["db"])
        elif q["cmd"] == "read-master":
            out = read(q["db"], "master", set(q.get("tables") or ()))
        elif q["cmd"] == "write":
            out = write(q["db"], q["schema"], q["tables"], bool(q.get("replace")))
        else:
            raise ValueError(f"unknown command {q['cmd']!r}")
    except Exception as e:  # noqa: BLE001 - the server shows why
        out = {"error": f"{type(e).__name__}: {e}"}
    sys.stdout.write(json.dumps(out))


if __name__ == "__main__":
    main()
