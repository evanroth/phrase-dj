#!/usr/bin/env python3
"""One-time: convert saved phrasing edits from letters + free-text roles (A/B/C) to section types + notes.

Each section's role is mapped with label.to_type (unnamed ones use the section's vocal activity),
and per-letter colors become per-type colors. Idempotent: files already in the new format are skipped.

Usage:  phrasing/.venv/bin/python phrasing/migrate_types.py [--dry-run]
"""
import argparse
import glob
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import analyze  # noqa: E402
import config  # noqa: E402
import label  # noqa: E402


def migrate(path, dry):
    e = json.load(open(path))
    secs = e.get("sections") or []
    if all(z.get("type") in config.SECTION_TYPES for z in secs) and all(k in config.SECTION_TYPES for k in e.get("colors") or {}):
        return f"already uses types: {e.get('title')}"
    r = analyze.analyze(e["uuid"])
    if r and r.get("edited") and len(r["sections"]) == len(secs):
        typed = [{"type": s["type"], "note": s["note"]} for s in r["sections"]]
        colors = r["colors"]
    else:  # edits no longer match the beat grid: map without vocal info
        typed = [analyze.section_label(z) for z in secs]
        colors = analyze.upgrade_colors(e.get("colors"), secs, typed)
    old = [f"{z.get('letter', '')} {z.get('role', '')}".strip() for z in secs]
    e["sections"] = [{"startBar": z["startBar"], "startBeat": z.get("startBeat") or 1, **t} for z, t in zip(secs, typed)]
    e["colors"] = colors
    lines = [f"  bar {z['startBar']:>3}: {o:<16} -> {z['type']}{' · ' + z['note'] if z['note'] else ''}"
             for o, z in zip(old, e["sections"])]
    if not dry:
        tmp = path + ".tmp"
        with open(tmp, "w") as f:
            json.dump(e, f, indent=1)
        os.replace(tmp, path)
    return "\n".join([f"{e.get('title')} — {e.get('artist')}  colors {colors or 'default'}"] + lines)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    args = ap.parse_args()
    config.require_drive()
    for path in sorted(glob.glob(os.path.join(config.EDITS_DIR, "*.json"))):
        print(migrate(path, args.dry_run))


if __name__ == "__main__":
    main()
