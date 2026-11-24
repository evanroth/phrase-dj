#!/usr/bin/env python3
"""Put one track's djay user-data record (hot cues, ratings, play count…) back exactly as it was in a backup.

Undoes an "Update djay Pro" write. Only that one record changes; everything else you've done in djay since
the backup is kept. djay Pro must be quit. The library files are backed up again first (work/djay-backups/).

Usage:  python3 tools/restore_djay_record.py <track uuid> <backup folder> [--dry-run]
  e.g.  python3 tools/restore_djay_record.py c7ac7655ad7186f3b213d96733f42646 work/djay-backups/20261016-120056
"""
import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import djay_cues  # noqa: E402  (DB path, djay_running, backup)
from tsaf import decode  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("uuid")
    ap.add_argument("backup_dir")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    src = os.path.join(a.backup_dir, "MediaLibrary.db")
    old = sqlite3.connect(f"file:{src}?immutable=1", uri=True).execute(
        "select data from database2 where collection='mediaItemUserData' and key=?", (a.uuid,)).fetchone()
    if not old:
        sys.exit("that track isn't in the backup")
    old = old[0]
    d = decode(old)
    print(f"Backup record: {len(old)} bytes, hot cues "
          f"{[(c.get('number'), round(c.get('time', -1), 2)) for c in d.get('cuePoints', []) if c.get('time', -1) >= 0]}")
    if a.dry_run:
        return
    if djay_cues.djay_running():
        sys.exit("djay Pro is open: quit it first, then run this again")
    where = djay_cues.backup()
    con = sqlite3.connect(djay_cues.DB, timeout=5, isolation_level=None)
    try:
        con.execute("BEGIN IMMEDIATE")
        if djay_cues.djay_running():
            con.execute("ROLLBACK")
            sys.exit("djay Pro was opened: nothing changed")
        n = con.execute("update database2 set data=? where collection='mediaItemUserData' and key=?", (old, a.uuid)).rowcount
        if n != 1:
            con.execute("ROLLBACK")
            sys.exit("record not found in djay's library: nothing changed")
        con.execute("COMMIT")
        check = con.execute("select data from database2 where collection='mediaItemUserData' and key=?", (a.uuid,)).fetchone()[0]
        print("Restored." if check == old else "WARNING: the record didn't read back as expected", f"(library backed up first to {where})")
    finally:
        con.close()


if __name__ == "__main__":
    main()
