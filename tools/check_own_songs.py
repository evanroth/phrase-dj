#!/usr/bin/env python3
"""Songs dropped into Phrase DJ: their ids, what djay_export answers for them, what a drop becomes. Standard library only;
everything here is in a temporary folder. Run: python3 tools/check_own_songs.py"""
import json
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["PHRASEDJ_SETTINGS"] = os.path.join(tmp, "settings.json")
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import own_songs  # noqa: E402
import sidebar  # noqa: E402

fails = 0


def ok(name, v):
    global fails
    print(("ok   " if v else "FAIL ") + name)
    fails += not v


ok("list and playlists are beside the test's settings", own_songs.FILE.startswith(tmp) and sidebar.FILE.startswith(tmp))
# (ids and tags from djay's own library)
ok("djay's id: a title, artist and rounded length", own_songs.song_id("Just Because I'm a Woman", "Dolly Parton", 184.2155) == "000f4fd45143b9e864dee5e53c53c600")
ok("djay's id: rounds up too", own_songs.song_id("Wifey Riddim 4", "AJ Tracey", 183.9949) == "003405847d4a86afe0683c74a5d8ae2a")
ok("nothing yet", own_songs.songs() == {} and own_songs.record("mediaItems", "a" * 32) is None)
U = own_songs.song_id("Tïtle", "", 61.2)
own_songs.add([{"id": U, "title": "Tïtle", "artist": "", "duration": 61.2, "path": "/x/y z.mp3"}])
item = own_songs.record("mediaItems", U)
ok("shaped like djay's record", item["title"] == "Tïtle" and item["titleID"]["artist"] == "" and item["duration"] == 61.2)
ok("its file", own_songs.record("localMediaItemLocations", U)["sourceURIs"] == ["/x/y z.mp3"])
ok("nothing else is claimed", own_songs.record("mediaItemUserData", U) is None and own_songs.record("mediaItemAnalyzedData", U) is None)
open(os.path.join(tmp, "a.MP3"), "w").close()
open(os.path.join(tmp, "b.txt"), "w").close()
open(os.path.join(tmp, "c.stem.mp4"), "w").close()
os.makedirs(os.path.join(tmp, "dir", ".hidden"))
open(os.path.join(tmp, "dir", "d.flac"), "w").close()
open(os.path.join(tmp, "dir", "e.txt"), "w").close()
open(os.path.join(tmp, "dir", ".hidden", "f.mp3"), "w").close()
files, skipped = own_songs.expand([os.path.join(tmp, n) for n in ("a.MP3", "b.txt", "c.stem.mp4", "dir", "gone.mp3")])
ok("audio files, and a folder's", [os.path.basename(f) for f in files] == ["a.MP3", "d.flac"])
ok("the rest say why", len(skipped) == 3 and all(s["why"] for s in skipped))
d = sidebar._read()
d["playlists"]["P"] = {"name": "p", "tracks": [U, "b" * 32, "c" * 32]}
sidebar._write(d)
sidebar.replace_song(U, "c" * 32)
ok("a new id in our playlists, without a repeat", sidebar._read()["playlists"]["P"]["tracks"] == ["c" * 32, "b" * 32])
sidebar.replace_song("b" * 32, None)
ok("a song gone leaves them", sidebar._read()["playlists"]["P"]["tracks"] == ["c" * 32])
own_songs.remove([U])
ok("removed", own_songs.songs() == {})
print("all passed" if not fails else f"{fails} FAILED")
sys.exit(bool(fails))
