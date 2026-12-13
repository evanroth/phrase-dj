#!/usr/bin/env python3
"""One-time (2026-10-16): move saved sections onto djay's edited grids, keeping every cut at the same time.

Until now the app ignored the grid edits made in djay (djay_grid.py). Sections you saved were numbered on
djay's automatic grid plus your in-app downbeat fix; this converts each cut to its time on that grid, then
to the nearest beat of the grid djay actually uses, and stores the times (so later grid changes in djay
are followed automatically, see analyze.remap_by_time). An in-app downbeat fix that now just repeats djay's
own downbeat is removed. Backs up META-DATA/phrasing-edits and grid-edits first. Only touches META-DATA.

Usage:  python3 phrasing/migrate_grid.py [--dry-run]
"""
import argparse
import datetime
import glob
import json
import os
import shutil
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config  # noqa: E402
import djay_export as dx  # noqa: E402
import djay_grid  # noqa: E402
import grid_edits  # noqa: E402


def pos_at(beats, fd, bpb, t):
    gb = max(fd, djay_grid._nearest(beats, t))
    return (gb - fd) // bpb + 1, (gb - fd) % bpb + 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    config.require_drive()
    db, tmp = dx.open_db()
    if not a.dry_run:
        dest = os.path.join(config.META_ROOT, "backups", "grid-migration-" + datetime.datetime.now().strftime("%Y%m%d-%H%M%S"))
        for d in (config.EDITS_DIR, config.GRID_DIR):
            if os.path.isdir(d):
                shutil.copytree(d, os.path.join(dest, os.path.basename(d)))
        print(f"Backed up to {dest}\n")
    for path in sorted(glob.glob(os.path.join(config.EDITS_DIR, "*.json"))):
        e = json.load(open(path))
        uuid = e["uuid"]
        auto = (dx.analysis(uuid, full=False) or {}).get("beatGrid") or {}
        if not auto.get("beats"):
            print(f"{e.get('title')}: no beat grid, skipped"); continue
        ud = dx.get(db, "mediaItemUserData", uuid) or {}
        eff = djay_grid.effective_grid(auto, ud.get("beatGridEdits"))
        bpb = auto.get("beatsPerBar") or 4
        old = grid_edits.apply(uuid, dict(auto))  # what the sections were numbered on
        ob, ofd = old["beats"], old["firstDownBeatIndex"]
        # an in-app downbeat fix that now repeats djay's own downbeat is redundant
        ov = grid_edits.load(uuid, len(auto["beats"]))
        note = ""
        if ov is not None and len(eff["beats"]) == len(auto["beats"]) and ov % bpb == eff["firstDownBeatIndex"] % bpb:
            note = " · your in-app downbeat fix now matches djay's, so it's removed"
            if not a.dry_run:
                grid_edits.delete(uuid)
        elif ov is not None:
            note = " · your in-app downbeat fix stays"
        new = eff if (note.endswith("removed") or ov is None) else grid_edits.apply(uuid, dict(eff))
        nb, nfd = new["beats"], new["firstDownBeatIndex"]
        at = lambda bar, beat: ob[min(len(ob) - 1, max(0, ofd + (int(bar) - 1) * bpb + (int(beat or 1) - 1)))]
        secs, last, moves = [], None, []
        for z in e["sections"]:
            t = z.get("t", at(z["startBar"], z.get("startBeat")))
            bar, beat = pos_at(nb, nfd, bpb, t)
            if (bar, beat) == last:
                continue
            last = (bar, beat)
            if (bar, beat) != (z["startBar"], z.get("startBeat") or 1):
                moves.append(f"{z['startBar']}.{z.get('startBeat') or 1}→{bar}.{beat}")
            secs.append({**z, "startBar": bar, "startBeat": beat, "t": round(t, 4)})
        end = None
        if last is not None and e.get("end"):
            t = e["end"].get("t", at(e["end"]["bar"], e["end"].get("beat")))
            bar, beat = pos_at(nb, nfd, bpb, t)
            if (bar, beat) > last:
                end = {"bar": bar, "beat": beat, "t": round(t, 4)}
        nbars = len(nb[nfd::bpb])
        out = {**e, "sections": secs, "end": end, "bars": nbars, "gridSig": djay_grid.signature(nb, nfd)}
        applied = ", ".join(eff["djayEdits"]["applied"]) or "none"
        print(f"{e.get('title')}: djay grid edits applied: {applied}; "
              f"{'cuts renumbered (same times): ' + ', '.join(moves) if moves else 'bar numbers unchanged'}{note}")
        if not a.dry_run:
            tmpf = path + ".tmp"
            with open(tmpf, "w") as f:
                json.dump(out, f, indent=1)
            os.replace(tmpf, path)


if __name__ == "__main__":
    main()
