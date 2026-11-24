"""Write hot cues back into djay Pro's library: the ONE place this project changes djay's data.

The user allowed exactly this on 2026-10-16 ("Update djay Pro" in the track viewer), knowing that djay
syncs hot cues through iCloud and a direct write bypasses that sync (iCloud may later restore the old
cues; other devices won't get the new ones). Everything else about djay stays read-only.

Safeguards, in order:
  0. djay Pro's version must be one its library records were checked with (TESTED_DJAY or older). A newer djay may
     store them differently, so writing turns itself off until Phrase DJ is checked with it and updated.
  1. djay Pro must not be running (it would keep its own copy in memory and could overwrite ours).
  2. The track's current cues in djay must equal the ones the viewer showed (`saved`), so nothing made
     in djay meanwhile is lost.
  3. The library files (MediaLibrary.db, -wal, -shm) are copied to work/djay-backups/<time>-<uuid>/ first;
     the newest 20 backups are kept.
  4. Only the cuePoints of that one mediaItemUserData record change, via tsaf_rw.patch_cue_points
     (verified on every track in the library: unchanged cues give byte-identical records; edits change
     nothing else in the record).
  5. Written in one SQLite transaction, then read back and checked.
"""
import datetime
import glob
import os
import plistlib
import re
import shutil
import sqlite3
import subprocess

import config
import tsaf_rw
from djay_export import LIB
from tsaf import decode

DB = os.path.join(LIB, "MediaLibrary.db")
BACKUPS = os.path.join(config.STATE_DIR, "djay-backups")
KEEP_BACKUPS = 20
DJAY_PROCESS = "/Applications/djay Pro.app/Contents/MacOS/djay Pro"
# The newest djay Pro whose library records were checked. 2026-11-24, djay Pro 5.6.11: on a copy of the library, all
# 1,644 user-data records re-emit byte for byte (tsaf_rw.roundtrip_ok), and every one with a hot cue list (1,273)
# patches to identical bytes with its cues unchanged; the other 371 are refused (no cue list yet). Raise it only after
# running the same check on the newer version.
TESTED_DJAY = "5.6.11"


class CueWriteError(Exception):
    pass


def djay_running():
    r = subprocess.run(["pgrep", "-f", DJAY_PROCESS], capture_output=True, text=True)
    return r.returncode == 0 and bool(r.stdout.strip())


def djay_app():
    """djay's app: its path and version (the App Store's "djay - DJ App & AI Mixer" installs as djay Pro.app)."""
    for a in sorted(glob.glob("/Applications/djay*.app")):
        try:
            with open(os.path.join(a, "Contents", "Info.plist"), "rb") as f:
                return {"path": a, "version": plistlib.load(f).get("CFBundleShortVersionString")}
        except (OSError, ValueError):
            continue
    return None


def _version(v):
    """(5, 6, 11) from "5.6.11"; None if it doesn't start with a number."""
    m = re.match(r"\d+(?:\.\d+)*", str(v or ""))
    return tuple(int(x) for x in m.group(0).split(".")) if m else None


def version_problem(app=None):
    """Why hot cues can't be written to this djay Pro, or None if its version is TESTED_DJAY or older."""
    app = app or djay_app()
    v = _version(app and app.get("version"))
    if v is None:
        return "djay Pro's version couldn't be read"
    tested = _version(TESTED_DJAY)
    if v + (0,) * (len(tested) - len(v)) > tested:
        return f"djay Pro {app['version']} is newer than Phrase DJ has been checked with ({TESTED_DJAY})"
    return None


def _plain(record_cues):
    """Hot cues 1-8 that are set, as {hotcue, time, name}, sorted."""
    return sorted(({"hotcue": n, "time": t, "name": name} for n, t, name, _ in record_cues
                   if n is not None and 1 <= n <= 8 and t is not None and t >= 0), key=lambda c: c["hotcue"])


def _same(a, b):
    key = lambda cs: [(int(c["hotcue"]), round(float(c["time"]), 3), c.get("name") or "") for c in sorted(cs, key=lambda c: int(c["hotcue"]))]
    ka, kb = key(a), key(b)
    return len(ka) == len(kb) and all(x[0] == y[0] and abs(x[1] - y[1]) < 0.002 and x[2] == y[2] for x, y in zip(ka, kb))


def validate(cues, duration):
    out, seen = [], set()
    for c in cues:
        n, t, name = int(c["hotcue"]), float(c["time"]), " ".join(str(c.get("name") or "").split())[:100]
        if not 1 <= n <= 8 or n in seen:
            raise CueWriteError("hot cues must be numbered 1-8, once each")
        if not 0 <= t <= (duration or 1e9) + 1:
            raise CueWriteError(f"hot cue {n} is outside the track")
        seen.add(n)
        out.append({"hotcue": n, "time": t, "name": name})
    return out


def backup():
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    dest = os.path.join(BACKUPS, stamp)
    os.makedirs(dest, exist_ok=True)
    for f in glob.glob(DB + "*"):
        shutil.copy2(f, dest)
    for old in sorted(glob.glob(os.path.join(BACKUPS, "*")))[:-KEEP_BACKUPS]:
        shutil.rmtree(old, ignore_errors=True)
    return dest


def write_cues(uuid, cues, saved, duration=None):
    """Replace hot cues 1-8 of one track in djay Pro's library. Returns {cues, backup}."""
    cues = validate(cues, duration)
    # (Phrase DJ promises to only read djay unless this was allowed in Settings ▸ Library: read afresh, here)
    if not config.load_settings()["djay"].get("allowCueWrites"):
        raise CueWriteError("Writing to djay Pro is off (Settings ▸ Library); djay wasn't changed")
    why = version_problem()
    if why:
        raise CueWriteError(f"{why}, so writing hot cues to it is off until Phrase DJ is updated; djay wasn't changed")
    # 2026-10-16: switched off. A write corrupted Doesn't Just Happen's record in djay ("[ADCCuePoint
    # fingerprintFloatsArray]: unrecognized selector"); no more writes until the cause is found and fixed.
    raise CueWriteError("Updating djay Pro is switched off while a problem with it is fixed; djay wasn't changed")
    if djay_running():
        raise CueWriteError("djay Pro is open. Quit djay Pro, then press Update again")
    if not os.path.exists(DB):
        raise CueWriteError("djay Pro's library wasn't found")
    con = sqlite3.connect(DB, timeout=5, isolation_level=None)
    try:
        con.execute("PRAGMA busy_timeout = 5000")
        row = con.execute("select data from database2 where collection='mediaItemUserData' and key=?", (uuid,)).fetchone()
        if not row or not row[0]:
            raise CueWriteError("djay has no user data for this track yet (set one hot cue in djay first)")
        if not _same(_plain(tsaf_rw.read_cues(row[0])), saved):
            raise CueWriteError("this track's hot cues changed in djay since you opened it; reload the page and try again")
        new = tsaf_rw.patch_cue_points(row[0], cues)
        got = _plain(tsaf_rw.read_cues(new))
        before, after = decode(row[0]), decode(new)
        if not _same(got, cues) or {k: v for k, v in before.items() if k != "cuePoints"} != {k: v for k, v in after.items() if k != "cuePoints"}:
            raise CueWriteError("the new record didn't check out, so nothing was written")
        where = backup()
        if djay_running():  # opened while we were backing up
            raise CueWriteError("djay Pro was opened. Quit it, then press Update again")
        con.execute("BEGIN IMMEDIATE")
        cur = con.execute("select data from database2 where collection='mediaItemUserData' and key=?", (uuid,)).fetchone()
        if not cur or cur[0] != row[0]:
            con.execute("ROLLBACK")
            raise CueWriteError("djay's library changed while updating; nothing was written")
        con.execute("update database2 set data=? where collection='mediaItemUserData' and key=?", (new, uuid))
        con.execute("COMMIT")
        check = con.execute("select data from database2 where collection='mediaItemUserData' and key=?", (uuid,)).fetchone()[0]
        if check != new:
            raise CueWriteError(f"the write didn't read back as expected; the backup is in {where}")
        return {"cues": _plain(tsaf_rw.read_cues(check)), "backup": where}
    finally:
        con.close()
