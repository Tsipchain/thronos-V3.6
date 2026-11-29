"""Security tests for Music playlist and offline state writes."""

import json
import sqlite3
from datetime import datetime, timezone

import pytest


ARTIST = "THR" + "a" * 40
OTHER_ARTIST = "THR" + "b" * 40
TRACK_ID = "track-space-001"


@pytest.fixture
def music_playlist_env(monkeypatch, tmp_path):
    import server

    playlists_dir = tmp_path / "playlists"
    playlists_dir.mkdir()
    db_path = tmp_path / "ledger.sqlite3"

    monkeypatch.setattr(server, "MUSIC_FILE", str(tmp_path / "music_registry.json"))
    monkeypatch.setattr(server, "MUSIC_PLAYLISTS_DIR", str(playlists_dir))
    monkeypatch.setattr(server, "LEDGER_DB_FILE", str(db_path))
    monkeypatch.setattr(server, "LEDGER_FILE", str(tmp_path / "ledger.json"))
    monkeypatch.setattr(server, "CHAIN_FILE", str(tmp_path / "chain.json"))
    monkeypatch.setattr(server, "USE_SQLITE_LEDGER", True)
    monkeypatch.setattr(server, "READ_ONLY", False)
    monkeypatch.setattr(server, "NODE_ROLE", "master")

    def connection():
        conn = sqlite3.connect(db_path)
        conn.row_factory = sqlite3.Row
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS balances (
                ledger_type TEXT NOT NULL,
                address TEXT NOT NULL,
                balance REAL NOT NULL DEFAULT 0,
                updated_at INTEGER NOT NULL,
                PRIMARY KEY (ledger_type, address)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS music_playlists (
                id TEXT PRIMARY KEY,
                owner_address TEXT NOT NULL,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS music_playlist_items (
                playlist_id TEXT NOT NULL,
                track_id TEXT NOT NULL,
                position INTEGER NOT NULL DEFAULT 0,
                added_at TEXT NOT NULL,
                PRIMARY KEY (playlist_id, track_id)
            )
            """
        )
        return conn

    monkeypatch.setattr(server, "_get_ledger_db_connection", connection)
    server.save_music_registry(
        {
            "tracks": [
                {
                    "id": TRACK_ID,
                    "title": "Space Signal",
                    "artist_address": ARTIST,
                    "published": True,
                }
            ],
            "artists": {ARTIST: {"address": ARTIST, "name": "Artist One"}},
            "plays": {},
        }
    )
    server.save_json(server.LEDGER_FILE, {ARTIST: 10.0, OTHER_ARTIST: 2.0})
    server.save_json(server.CHAIN_FILE, [])

    def verify_signed_request(signed, expected_action):
        address = signed.get("canonical_v1_address")
        if signed.get("action") != expected_action or not signed.get("signature"):
            return False, {"message": "signature invalid"}, None
        return True, {}, address

    monkeypatch.setattr(server, "_verify_walletv1_new_format", verify_signed_request)
    return {
        "server": server,
        "client": server.app.test_client(),
        "db": connection,
        "tmp_path": tmp_path,
    }


def signed(action, address=ARTIST, nonce="music-test-1"):
    return {
        "canonical_v1_address": address,
        "from": address,
        "public_key": "02" + "a" * 64,
        "bound_key_address": None,
        "signature": "a" * 128,
        "signature_format": "compact_secp256k1_hex",
        "signing_payload_hash": "b" * 64,
        "action": action,
        "payload": {},
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "nonce": nonce,
    }


def playlist_count(env):
    with env["db"]() as conn:
        return conn.execute("SELECT COUNT(*) FROM music_playlists").fetchone()[0]


def test_unsigned_playlist_create_is_rejected_without_db_write(music_playlist_env):
    env = music_playlist_env

    response = env["client"].post(
        "/api/music/playlists",
        json={"address": ARTIST, "title": "Unsigned Playlist"},
    )

    assert response.status_code == 403
    assert response.get_json()["error"] == "artist_auth_failed"
    assert playlist_count(env) == 0


def test_signed_playlist_uses_verified_owner_and_rejects_address_mismatch(music_playlist_env):
    env = music_playlist_env
    body = {
        **signed("music_playlist_create"),
        "address": ARTIST,
        "title": "Space Signals",
        "track_ids": [TRACK_ID],
    }

    created = env["client"].post("/api/music/playlists", json=body)
    assert created.status_code == 201
    playlist = created.get_json()["playlist"]
    assert playlist["owner_address"] == ARTIST
    assert playlist["track_ids"] == [TRACK_ID]

    mismatch = env["client"].post(
        "/api/music/playlists",
        json={**signed("music_playlist_create", nonce="music-test-2"), "address": OTHER_ARTIST, "title": "Nope"},
    )
    assert mismatch.status_code == 403
    assert mismatch.get_json()["error"] == "address_mismatch"
    assert playlist_count(env) == 1


def test_playlist_ownership_is_enforced_for_add_and_delete(music_playlist_env):
    env = music_playlist_env
    created = env["client"].post(
        "/api/music/playlists",
        json={**signed("music_playlist_create"), "address": ARTIST, "title": "Owner Only"},
    )
    playlist_id = created.get_json()["playlist"]["id"]

    add_by_other = env["client"].post(
        "/api/music/playlists/add_track",
        json={
            **signed("music_playlist_add", OTHER_ARTIST, "music-test-2"),
            "address": OTHER_ARTIST,
            "playlist_id": playlist_id,
            "track_id": TRACK_ID,
        },
    )
    assert add_by_other.status_code == 404
    assert add_by_other.get_json()["error"] == "Unauthorized"

    delete_by_other = env["client"].delete(
        f"/api/music/playlists/{OTHER_ARTIST}/{playlist_id}",
        json={**signed("music_playlist_delete", OTHER_ARTIST, "music-test-3"), "address": OTHER_ARTIST},
    )
    assert delete_by_other.status_code == 404
    assert playlist_count(env) == 1


def test_offline_save_is_signed_idempotent_and_does_not_touch_financial_state(music_playlist_env):
    env = music_playlist_env
    ledger_before = env["server"].load_json(env["server"].LEDGER_FILE, {})
    chain_before = env["server"].load_json(env["server"].CHAIN_FILE, [])
    body = {**signed("music_offline_save"), "address": ARTIST, "track_id": TRACK_ID}

    first = env["client"].post("/api/music/offline/save", json=body)
    second = env["client"].post("/api/music/offline/save", json={**body, "nonce": "music-test-2"})

    assert first.status_code == 200
    assert second.status_code == 200
    offline = json.loads((env["tmp_path"] / "playlists" / f"{ARTIST}_offline.json").read_text())
    assert offline["tracks"] == [TRACK_ID]
    assert env["server"].load_json(env["server"].LEDGER_FILE, {}) == ledger_before
    assert env["server"].load_json(env["server"].CHAIN_FILE, []) == chain_before


def test_offline_tip_flag_is_rejected_without_ledger_mutation(music_playlist_env):
    env = music_playlist_env
    ledger_before = env["server"].load_json(env["server"].LEDGER_FILE, {})
    chain_before = env["server"].load_json(env["server"].CHAIN_FILE, [])

    response = env["client"].post(
        "/api/music/offline/save",
        json={**signed("music_offline_save"), "address": ARTIST, "track_id": TRACK_ID, "send_tip": True},
    )

    assert response.status_code == 409
    assert response.get_json()["error"] == "offline_tip_requires_direct_tip"
    assert not (env["tmp_path"] / "playlists" / f"{ARTIST}_offline.json").exists()
    assert env["server"].load_json(env["server"].LEDGER_FILE, {}) == ledger_before
    assert env["server"].load_json(env["server"].CHAIN_FILE, []) == chain_before


def test_replica_rejects_playlist_and_offline_writes(music_playlist_env, monkeypatch):
    env = music_playlist_env
    monkeypatch.setattr(env["server"], "NODE_ROLE", "replica")
    monkeypatch.setattr(env["server"], "READ_ONLY", True)

    playlist = env["client"].post(
        "/api/music/playlists",
        json={**signed("music_playlist_create"), "address": ARTIST, "title": "Replica Must Not Write"},
    )
    offline = env["client"].post(
        "/api/music/offline/save",
        json={**signed("music_offline_save"), "address": ARTIST, "track_id": TRACK_ID},
    )

    assert playlist.status_code == 403
    assert offline.status_code == 403
    assert playlist_count(env) == 0
    assert not (env["tmp_path"] / "playlists" / f"{ARTIST}_offline.json").exists()
