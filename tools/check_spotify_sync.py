"""Check Spotify playlist sync states without accounts, network access, or a music library.
Run: python3 tools/check_spotify_sync.py
"""
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class SyncStatus(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        folder = self.tmp.name
        config = types.SimpleNamespace(SUPPORT_DIR=folder, STEMS_ROOT=folder, STATE_DIR=folder, drive_ready=lambda: True)
        with patch.dict(sys.modules, config=config):
            sys.modules.pop("spotify_sync", None)  # Fresh state even if another test imported it.
            import spotify_sync
            self.sp = spotify_sync
        self.sp.FOLDER = folder
        self.sp.MANIFEST = str(Path(folder) / "manifest.json")
        self.playlists = []
        self.tracks = {}
        self.man = {"tracks": {}, "playlists": {}, "playlistTracks": {}}
        self.account = "account"
        overrides = patch.multiple(self.sp, current=lambda: self.account,
                                   _read_playlists=lambda uid: self.playlists,
                                   tracks=lambda pid, uid=None, fresh=False: self.tracks[pid],
                                   manifest=lambda: self.man)
        overrides.start()
        self.addCleanup(overrides.stop)

    def playlist(self, pid, ids, count=None, legacy=False):
        self.playlists.append(dict(id=pid, name=pid, count=len(ids) if count is None else count))
        self.tracks[pid] = [{"id": sid, "artist": "Artist", "title": sid} for sid in ids]
        k = self.sp.key(pid)
        self.man["playlists" if legacy else "playlistTracks"][k] = "library-id" if legacy else ids
        self.sp.CACHE[("account", pid)] = (0, self.tracks[pid])

    def download(self, sid, uuid=True):
        Path(self.tmp.name, sid).touch()
        self.man["tracks"][sid] = {"file": sid, "uuid": sid if uuid else None}

    def states(self):
        return {p["id"]: (p["syncStatus"], p["synced"]) for p in self.sp.playlists()}

    def test_full_partial_missing_and_truncated(self):
        self.download("a")
        self.playlist("full", ["a", "a"], legacy=True)
        self.playlist("partial", ["a", "b"])
        self.playlist("none", ["b"])
        self.playlist("truncated", ["a"], count=120)
        self.assertEqual(self.states(), {"full": ("full", True), "partial": ("partial", False),
                                        "none": ("none", False), "truncated": ("partial", False)})
        Path(self.tmp.name, "a").unlink()
        self.assertEqual(self.states()["full"], ("none", False))

    def test_unknown_count_and_missing_library_id_are_not_full(self):
        self.download("a", uuid=False)
        self.playlist("missing", ["a"])
        self.playlist("unknown", ["a"])
        self.playlists[-1]["count"] = None
        self.assertFalse(any(synced for _, synced in self.states().values()))

    def test_account_and_disconnected_drive(self):
        self.download("a")
        self.playlist("liked", ["a"])
        self.account = "other"
        self.assertEqual(self.states()["liked"], ("none", False))
        with patch.object(self.sp.config, "drive_ready", lambda: False):
            self.assertEqual(self.states()["liked"], ("unknown", False))

    def test_legacy_playlist_without_track_list_is_unknown(self):
        self.playlist("legacy", ["a"], legacy=True)
        self.sp.CACHE.clear()
        self.assertEqual(self.states()["legacy"], ("unknown", False))

    def test_saved_membership_needs_no_network_after_restart(self):
        self.download("a")
        self.playlist("saved", ["a"])
        self.sp.CACHE.clear()
        def no_network(*args, **kwargs):
            raise AssertionError("Listing must not fetch tracks")
        with patch.object(self.sp, "tracks", no_network):
            self.assertEqual(self.states()["saved"], ("full", True))

    def test_removed_library_song_is_not_full(self):
        self.download("a")
        self.playlist("removed", ["a"])
        result = self.sp.playlists(available=set())[0]
        self.assertEqual((result["syncStatus"], result["synced"]), ("none", False))

    def test_interrupted_sync_keeps_partial_status(self):
        self.playlist("paused", ["a", "b"])
        self.man["playlistTracks"].clear()
        self.sp.LIBRARY.update(add=lambda path: Path(path).name, make=lambda *args: "library-id")
        def download(t, stop):
            if t["id"] == "b":
                raise self.sp.NeedsYouTube("Sign in")
            Path(self.tmp.name, "a").touch()
            return "a", "video"
        with patch.object(self.sp, "download", download):
            result = self.sp._run(dict(pid="paused", uid="account", ids=None, name="Paused"))
        self.assertIn("needsYouTube", result)
        self.assertEqual(self.states()["paused"], ("partial", False))


if __name__ == "__main__":
    unittest.main()
