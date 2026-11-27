"""Makes the demo songs a new copy of Phrase DJ comes with (demo_songs.py adds them on its first start), from this Mac's
library: each song's mix (track 0 of its STEM file, copied, not re-encoded) and STEM file, its stem records (peaks,
bars), djay's beat grid and key, your named hot cues and your phrase sections.

demo/songs.json (the songs' details: committed) and demo/files/ (the audio and records: not in git) are written;
tools/package.sh puts both in the app. Run it again after changing a demo song's cues or phrases. Needs djay's library,
the data drive and ffmpeg:  python3 tools/make_demo.py"""
import json
import os
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
import config  # noqa: E402
import djay_export as dx  # noqa: E402
import phrase_cues  # noqa: E402

PLAYLIST = "Rotary Farm"
SONGS = ["f7159deee03ef31500b5d124f01bca29",   # Oh the Flutes (81.5 BPM): deck 1
         "97156ee5c3c03ea8904fb05baff4cfe8"]   # Tripple Tea (82.5 BPM): deck 2
OUT = os.path.join(HERE, "demo")
FILES = os.path.join(OUT, "files")


def main():
    if not config.drive_ready():
        raise SystemExit(f"{config.drive_label()} isn't connected")
    db, tmp = dx.open_db()
    shutil.rmtree(FILES, ignore_errors=True)
    songs = []
    try:
        for n, u in enumerate(SONGS, 1):
            item = dx.get(db, "mediaItems", u, mine=False) or {}
            tid = item.get("titleID") or {}
            title, artist, duration = item.get("title") or tid.get("title"), tid.get("artist"), item.get("duration")
            grid = dx.effective_beat_grid(db, u)
            meta = json.load(open(os.path.join(config.STEMS_META, u, "meta.json")))
            edits = json.load(open(os.path.join(config.EDITS_DIR, f"{u}.json")))
            cues = phrase_cues.get(u)
            if not (title and grid.get("beats") and cues):
                raise SystemExit(f"{u}: no title, djay grid or hot cues here")
            name = f"{n:02d} {artist} - {title}"
            d = os.path.join(FILES, u)
            os.makedirs(d)
            shutil.copyfile(meta["file"], os.path.join(d, name + ".stem.mp4"))
            subprocess.run(["ffmpeg", "-v", "error", "-i", meta["file"], "-map", "0:0", "-c", "copy", "-map_metadata", "0",
                            "-metadata", f"title={title}", "-metadata", f"artist={artist}", os.path.join(d, name + ".m4a")], check=True)
            for f in ("peaks.json", "bars.npz"):
                shutil.copyfile(os.path.join(config.STEMS_META, u, f), os.path.join(d, f))
            key = item.get("musicalKeySignatureIndex")
            songs.append({
                "uuid": u, "title": title, "artist": artist, "duration": duration, "name": name,
                "grid": {"beats": grid["beats"], "firstDownBeatIndex": grid.get("firstDownBeatIndex") or 0,
                         "beatsPerBar": grid.get("beatsPerBar") or 4, "bpm": grid.get("bpm"), "key": key,
                         "keyMargin": None, "phaseShare": None, "barsClean": None, "model": "djay Pro (demo)", "trusted": True},
                "cues": cues,
                "phrasing": {k: v for k, v in edits.items() if k != "updated"},
                "stemMeta": {k: v for k, v in meta.items() if k not in ("file", "source", "sourceMtime", "sourceSize")},
            })
            print(f"{name}: {len(grid['beats'])} beats at {grid.get('bpm')} BPM, key {key}, {len(cues)} hot cues, "
                  f"{len(edits.get('sections') or [])} sections")
    finally:
        db.close()
        shutil.rmtree(tmp, ignore_errors=True)
    with open(os.path.join(OUT, "songs.json"), "w") as f:
        json.dump({"version": 1, "playlist": PLAYLIST, "songs": songs}, f, indent=1)
    print(f"wrote {os.path.relpath(OUT, HERE)}/songs.json and files/")


if __name__ == "__main__":
    main()
