import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import server


class MusicPlaylistBoundaryTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = Path(tempfile.mkdtemp(prefix="thronos_music_playlist_"))
        self.db_path = self.temp_dir / "ledger.sqlite3"
        self.registry_path = self.temp_dir / "music_registry.json"
        self.playlists_dir = self.temp_dir / "music" / "playlists"
        self.playlists_dir.mkdir(parents=True)

        self.patches = [
            patch.object(server, "USE_SQLITE_LEDGER", True),
            patch.object(server, "LEDGER_DB_FILE", str(self.db_path)),
            patch.object(server, "MUSIC_FILE", str(self.registry_path)),
            patch.object(server, "MUSIC_PLAYLISTS_DIR", str(self.playlists_dir)),
        ]
        for active_patch in self.patches:
            active_patch.start()

        server._init_ledger_db()
        server.save_music_registry(
            {
                "tracks": [{"id": "track-1", "title": "Test track"}],
                "artists": {},
                "plays": {},
            }
        )
        self.client = server.app.test_client()

    def tearDown(self):
        for active_patch in reversed(self.patches):
            active_patch.stop()
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_playlist_writes_fail_closed_without_owner(self):
        playlist = server._create_music_playlist("THR-owner-a", "Owner A")

        self.assertEqual(
            server._add_track_to_playlist(playlist["id"], "track-1"),
            (False, "Unauthorized"),
        )
        self.assertEqual(
            server._remove_track_from_playlist(playlist["id"], "track-1"),
            (False, "Unauthorized"),
        )
        self.assertEqual(
            server._delete_music_playlist(playlist["id"]),
            (False, "Unauthorized"),
        )
        self.assertEqual(len(server._get_playlist_rows("THR-owner-a")), 1)

    def test_playlist_owner_isolation_preserves_items(self):
        playlist = server._create_music_playlist("THR-owner-a", "Owner A")
        self.assertEqual(
            server._add_track_to_playlist(playlist["id"], "track-1", "THR-owner-a"),
            (True, ""),
        )

        self.assertEqual(
            server._add_track_to_playlist(playlist["id"], "track-1", "THR-owner-b"),
            (False, "Unauthorized"),
        )
        self.assertEqual(
            server._remove_track_from_playlist(playlist["id"], "track-1", "THR-owner-b"),
            (False, "Unauthorized"),
        )
        self.assertEqual(
            server._delete_music_playlist(playlist["id"], "THR-owner-b"),
            (False, "Unauthorized"),
        )
        self.assertEqual(
            server._get_playlist_items([playlist["id"]]),
            {playlist["id"]: ["track-1"]},
        )

    def test_unknown_track_is_not_inserted(self):
        playlist = server._create_music_playlist("THR-owner-a", "Owner A")

        self.assertEqual(
            server._add_track_to_playlist(playlist["id"], "missing-track", "THR-owner-a"),
            (False, "Track not found"),
        )
        self.assertEqual(server._get_playlist_items([playlist["id"]]), {})

    def test_duplicate_add_is_idempotent(self):
        playlist = server._create_music_playlist("THR-owner-a", "Owner A")

        self.assertEqual(
            server._add_track_to_playlist(playlist["id"], "track-1", "THR-owner-a"),
            (True, ""),
        )
        first_updated_at = server._get_playlist_rows("THR-owner-a")[0]["updated_at"]
        self.assertEqual(
            server._add_track_to_playlist(playlist["id"], "track-1", "THR-owner-a"),
            (True, ""),
        )
        self.assertEqual(
            server._get_playlist_items([playlist["id"]]),
            {playlist["id"]: ["track-1"]},
        )
        self.assertEqual(
            server._get_playlist_rows("THR-owner-a")[0]["updated_at"],
            first_updated_at,
        )

    def test_playlist_item_routes_require_owner_address(self):
        playlist = server._create_music_playlist("THR-owner-a", "Owner A")

        add = self.client.post(
            "/api/music/playlists/add_track",
            json={"playlist_id": playlist["id"], "track_id": "track-1"},
        )
        self.assertEqual(add.status_code, 400)

        add_item = self.client.post(
            f"/api/music/playlists/{playlist['id']}/items",
            json={"track_id": "track-1"},
        )
        self.assertEqual(add_item.status_code, 400)

        remove_item = self.client.delete(
            f"/api/music/playlists/{playlist['id']}/items/track-1",
        )
        self.assertEqual(remove_item.status_code, 400)

        self.assertEqual(server._get_playlist_items([playlist["id"]]), {})

    def test_playlist_creation_rejects_unknown_initial_track_without_creating(self):
        response = self.client.post(
            "/api/music/playlists",
            json={
                "address": "THR-owner-a",
                "title": "Owner A",
                "track_ids": ["missing-track"],
            },
        )
        self.assertEqual(response.status_code, 404)
        self.assertEqual(server._get_playlist_rows("THR-owner-a"), [])


if __name__ == "__main__":
    unittest.main()
