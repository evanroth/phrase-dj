#!/usr/bin/env python3
"""Check local AUTO-MODE eligibility and phrase planning in an isolated library.
Run: phrasing/.venv/bin/python tools/check_autodj_local.py
Uses two short generated WAVs, saved grids and real analysis; no models or personal library.
"""
import atexit
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
TMP = tempfile.TemporaryDirectory()
atexit.register(TMP.cleanup)
HOME = Path(TMP.name)
os.environ["PHRASEDJ_SETTINGS"] = str(HOME / "settings.json")
(HOME / "settings.json").write_text(json.dumps({"djay": {"enabled": False}, "dataRoot": str(HOME / "data")}))

import config
config.WORK_DIR = str(HOME / "work")
config.FEATURE_CACHE = str(HOME / "features")
config.PHRASING_OUT = str(HOME / "phrasing")
import phrasedj_server as server
import own_songs
import phrase_grids
import sidebar
sys.path.insert(0, str(ROOT / "autodj"))
import service
import planner
import numpy as np

A, B, NO_GRID, MISSING, SAVED, EXCLUDED = [x * 32 for x in "abcdef"]


def source(uuid, hz):
    path = HOME / f"{uuid}.wav"
    sr = 22050
    t = np.arange(24 * sr) / sr
    # Four beats per second, 24 bars: section changes every eight bars.
    signal = .25 * np.sin(2 * np.pi * hz * t) * (0.3 + .7 * np.exp(-((t * 4) % 1) * 12))
    signal *= np.where((t // 8) % 2, .5, 1)
    with wave.open(str(path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(sr)
        f.writeframes((signal * 32767).astype("<i2").tobytes())
    return str(path)


paths = {A: source(A, 110), B: source(B, 165)}
paths.update({NO_GRID: paths[A], MISSING: str(HOME / "missing.wav"),
              SAVED: str(HOME / "missing-original.wav"), EXCLUDED: paths[B]})
own_songs.add([{"id": u, "title": f"Song {u[0]}", "artist": f"Artist {u[0]}",
                "duration": 24, "path": p} for u, p in paths.items()])
for u in (A, B):
    phrase_grids.save(u, {"beats": [i / 4 for i in range(96)], "bpm": 240, "beatsPerBar": 4,
                          "firstDownBeatIndex": 0, "model": "test grid"})
stem = HOME / "saved.stem.mp4"
stem.touch()  # Availability only; this song has no grid and is never decoded.
meta = Path(config.STEMS_META, SAVED)
meta.mkdir(parents=True)
(meta / "meta.json").write_text(json.dumps({"uuid": SAVED, "file": str(stem)}))
server.LIB.refresh()
playlist = sidebar.change(server.LIB, {"op": "new-playlist", "name": "Spotify downloads", "tracks": list(paths)})["id"]
server.set_excluded([EXCLUDED], True)


class LocalAuto(unittest.TestCase):
    def test_playlist_contract(self):
        detail = server.playlist_detail(playlist)
        items = {x["uuid"]: x for x in detail["items"]}
        self.assertTrue(items[A]["own"])
        self.assertTrue(items[A]["playable"])
        self.assertIsNone(items[A]["stem"])
        self.assertTrue(items[NO_GRID]["playable"])  # Source availability is not analysis readiness.
        self.assertTrue(items[SAVED]["playable"])
        self.assertFalse(items[MISSING]["playable"])
        summary = {p["id"]: p for p in server.playlists_summary()["playlists"]}
        self.assertEqual(summary[playlist]["playable"], 5)
        self.assertEqual(summary[playlist]["stems"], 1)
        self.assertEqual(summary[server.ALL_MUSIC]["playable"], 5)
        self.assertIn(server.ALL_STEMS, summary)
        hidden = server.playlist_detail(server.ALL_MUSIC, without=[playlist])
        self.assertEqual(hidden["items"], [])
        with patch.object(server.config, "drive_ready", return_value=False):
            items = {x["uuid"]: x for x in server.playlist_detail(playlist)["items"]}
            self.assertTrue(items[A]["playable"])
            self.assertFalse(items[SAVED]["playable"])

    def test_selection_analyzes_local_audio_and_rejects_unready(self):
        with patch.object(server, "autodj", side_effect=service.handle):
            first = server.autodj_next({"playlist": playlist, "params": {"session": "local-check", "open": A}})
            self.assertEqual(first["next"], A)
            self.assertEqual(first["ready"], 1)
            self.assertEqual(first["pending"], 1)
            self.assertEqual(set(first["unready"]), {NO_GRID, SAVED})
            self.assertEqual(first["missing"], [MISSING])
            self.assertEqual(first["candidates"], 5)  # Exclusions still apply. Files are checked on demand.
            second = server.autodj_next({"playlist": playlist, "current": A,
                                         "params": {"session": "local-check", "minAfter": 0}})
            self.assertEqual(second["next"], B)
            self.assertEqual(second["ready"], 2)
            self.assertEqual(second["pending"], 0)
            self.assertEqual(second["plan"]["style"], "C")
            self.assertNotIn("fallback", second["plan"])
            self.assertIn("whole song", second["plan"]["timeline"][0])
            with self.assertRaisesRegex(ValueError, "no available local audio"):
                server.autodj_next({"playlist": playlist, "current": A, "params": {"force": MISSING}})
        track, info = service.get(A)
        self.assertEqual(info["beats"], [i / 4 for i in range(96)])
        self.assertIsNone(track.lev)  # Original-audio features must not masquerade as measured stem levels.
        bad = service.handle({"cmd": "next", "tracks": {NO_GRID: {"paths": [paths[NO_GRID]], "bpm": None}}, "params": {"session": "unready"}})
        self.assertEqual(bad["ready"], 0)
        self.assertEqual(bad["unready"], [NO_GRID])
        self.assertIn("beat grid", bad["error"])
        with patch.object(server, "autodj", return_value={}) as helper:
            server.mashup_next({"instPlaylist": playlist, "vocPlaylist": playlist})
            self.assertEqual(helper.call_args.args[0]["insts"], [SAVED])
            self.assertEqual(helper.call_args.args[0]["vocs"], [SAVED])

    def test_structure_cues_follow_the_grid_and_respect_edits(self):
        # A repeated groove hides a bass break and return inside one section.
        for bpm in (90, 125, 175):
            starts = [i * 240 / bpm for i in range(32)]
            series = {"bass": np.repeat([.9, .1, .9, .9], 8)}
            groove = {"start": 0, "end": 32 * 240 / bpm, "type": "Instrumental", "note": "",
                      "drums": .8, "energy": .8, "bars": 32}
            cues = service.analyze._structure_cues([groove], [0, 8, 16, 32], starts, series, groove["end"], False)
            self.assertEqual([(c["time"], c["name"]) for c in cues],
                             [(0, "Instrumental"), (round(starts[8], 3), "Breakdown"), (round(starts[16], 3), "Drop")])
            pickup = dict(groove, start=60 / bpm, note="Pickup")
            edited = service.analyze._structure_cues([pickup], [0, 8, 16, 32], starts, series, groove["end"], True)
            self.assertEqual(edited, [{"hotcue": 1, "time": 60 / bpm, "name": "Pickup"}])

    def test_phrase_cues_need_an_entrance_on_the_downbeat(self):
        starts = list(range(0, 64, 2))
        groove = dict(start=0, end=64, type="Instrumental", note="", drums=.7, energy=.8, bars=32)
        vocals = np.repeat([0., .9, 0., 0.], 8)
        # Bass arrives one bar late. Midrange alone can't identify a singer.
        series = {"bass": np.r_[np.zeros(9), np.ones(23)], "vocals": vocals}
        args = ([groove], [0, 8, 16, 24, 32], starts, series, 64, False)
        self.assertEqual([c["name"] for c in service.analyze._structure_cues(*args)], ["Instrumental"])
        cues = service.analyze._structure_cues(*args, vocal_stem=vocals)
        self.assertEqual(cues[1], dict(hotcue=2, time=16, name="Vocals"))
        vocals[9:] = 0
        self.assertEqual(len(service.analyze._structure_cues(*args, vocal_stem=vocals)), 1)

    def test_no_vocals_are_not_no_track(self):
        raw = {"uuid": "1" * 32, "title": "Instrumental", "artist": "One", "bpm": 120, "bars": 32,
               "sections": [{"startBar": 1, "bars": 32, "type": "Break", "vocals": None}],
               "phrases": [1, 9, 17, 25], "barVocals": None}
        outgoing = planner.Track(raw)
        incoming = planner.Track({**raw, "uuid": "2" * 32, "title": "Another instrumental", "artist": "Two"})
        self.assertFalse(incoming.phrases)
        for o, i in ((outgoing, incoming), (incoming, outgoing)):
            plan = planner.plan(o, i, {"minAfter": 0})
            self.assertIsNotNone(plan)
            self.assertEqual(plan["style"], "C")
            self.assertIn(plan["startOBar"], o.lines)
            self.assertIn(plan["inEntryBar"], i.lines)
        with patch.object(service, "get", return_value=(incoming, {})):
            got = service.handle({"cmd": "next", "tracks": {incoming.uuid: {**raw, "paths": None}}, "params": {"session": "instrumental"}})
            self.assertEqual(got["next"], incoming.uuid)
            self.assertEqual(got["ready"], 1)

    def test_lazy_selection_searches_beyond_failed_candidates(self):
        raw = {"uuid": "9" * 32, "title": "Outgoing", "artist": "Outgoing artist", "bpm": 120, "bars": 32,
               "sections": [{"startBar": 1, "bars": 32, "type": "Break"}], "phrases": [1, 9, 17, 25]}
        current = planner.Track(raw)
        candidates = {}
        for n in range(12):
            t = planner.Track({**raw, "uuid": f"{n + 100:032x}", "title": f"Candidate {n}", "artist": f"Artist {n}",
                               "bpm": 120 + n / 10})
            candidates[t.uuid] = t
        tried = []
        def resolve(t):
            tried.append(t.uuid)
            return t if int(t.uuid, 16) >= 106 else None
        got = service.choose.choose_next(current, candidates, {"round": 1, "played": {}},
                                        {"minAfter": 0, "artistGap": 0}, resolve=resolve)
        self.assertIsNotNone(got)
        self.assertGreaterEqual(int(got[0].uuid, 16), 106)
        self.assertEqual(len(tried), 11)  # Six failures, then five viable plans, not all twelve decodes.

    def test_opener_skips_unavailable_fresh_song_before_repeating(self):
        tracks = {u: {"title": u, "artist": "", "bpm": 240, "key": None, "paths": [paths[u]]} for u in (A, MISSING)}
        result = service.handle({"cmd": "next", "tracks": tracks, "params": {
            "session": "offline", "setNow": 30, "plays": [{"uuid": A, "at": 0}]}})
        self.assertEqual(result["missing"], [MISSING])
        self.assertEqual(result["next"], A)

    def test_opener_leaves_other_files_unchecked(self):
        tracks = {u: {"title": u, "artist": "", "bpm": 240, "key": None, "paths": [paths[u]]} for u in (A, MISSING)}
        result = service.handle({"cmd": "next", "tracks": tracks, "params": {"session": "shortlist", "open": A}})
        self.assertEqual(result["next"], A)
        self.assertEqual(result["pending"], 1)
        self.assertEqual(result["missing"], [])

    def test_disappearing_audio_is_not_selectable(self):
        original = paths[A]
        moved = original + ".away"
        os.rename(original, moved)
        try:
            self.assertFalse(next(i for i in server.playlist_detail(playlist)["items"] if i["uuid"] == A)["playable"])
            with patch.object(server, "autodj", side_effect=service.handle):
                result = server.autodj_next({"playlist": playlist, "params": {"open": A, "session": "missing"}})
                self.assertNotIn("next", result)
                self.assertIn(A, result["missing"])
                self.assertIn("no available local audio", result["error"])
                result = server.autodj_next({"playlist": playlist, "params": {"session": "missing"}})
                self.assertEqual(result["next"], B)
        finally:
            os.rename(moved, original)


if __name__ == "__main__":
    unittest.main()
