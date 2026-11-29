"""Security and ownership tests for the canonical Music artist upload contract."""

from datetime import datetime, timezone
from io import BytesIO

import pytest
from PIL import Image


ARTIST = "THR" + "a" * 40
OTHER_ARTIST = "THR" + "b" * 40


@pytest.fixture
def music_upload_env(monkeypatch, tmp_path):
    import server

    media_dir = tmp_path / "media"
    media_dir.mkdir()
    monkeypatch.setattr(server, "MUSIC_FILE", str(tmp_path / "music_registry.json"))
    monkeypatch.setattr(server, "MUSIC_UPLOAD_IDEMPOTENCY_FILE", str(tmp_path / "music_upload_idempotency.json"))
    monkeypatch.setattr(server, "MEDIA_DIR", str(media_dir))
    monkeypatch.setattr(server, "READ_ONLY", False)
    monkeypatch.setattr(server, "NODE_ROLE", "master")

    server.save_music_registry({
        "tracks": [],
        "artists": {
            ARTIST: {
                "address": ARTIST,
                "name": "Artist One",
                "bio": "",
                "total_earnings": 0,
            }
        },
        "plays": {},
    })

    def verify_upload(signed, expected_action):
        assert expected_action == "music_upload"
        address = signed.get("canonical_v1_address")
        if address != ARTIST or not signed.get("signature"):
            return False, {"message": "signature invalid"}, None
        return True, {}, address

    monkeypatch.setattr(server, "_verify_walletv1_new_format", verify_upload)

    return {"server": server, "client": server.app.test_client(), "tmp_path": tmp_path}


def _png_bytes():
    buf = BytesIO()
    Image.new("RGB", (2, 2), "#ff6600").save(buf, format="PNG")
    return buf.getvalue()


def _upload_data(**overrides):
    fields = {
        "canonical_v1_address": ARTIST,
        "public_key": "02" + "a" * 64,
        "signature": "a" * 128,
        "signature_format": "secp256k1_compact",
        "action": "music_upload",
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "nonce": "upload-nonce-1",
        "title": "First Signal",
        "genre": "Ambient",
        "description": "A first test release",
        "status": "draft",
        "idempotency_key": "music-upload-001",
        "audio": (BytesIO(b"ID3\x04\x00test-audio"), "first-signal.mp3", "audio/mpeg"),
        "cover": (BytesIO(_png_bytes()), "first-signal.png", "image/png"),
    }
    fields.update(overrides)
    return fields


def test_signed_artist_upload_uses_verified_owner_and_writes_no_ledger(music_upload_env):
    env = music_upload_env
    response = env["client"].post("/api/v1/music/upload", data=_upload_data())

    assert response.status_code == 201
    body = response.get_json()
    assert body["status"] == "success"
    track = body["track"]
    assert track["artist_address"] == ARTIST
    assert track["status"] == "draft"
    assert track["published"] is False
    assert track["audio_url"].endswith(".mp3")
    assert track["cover_url"].endswith(".png")
    assert not (env["tmp_path"] / "ledger.json").exists()


def test_client_supplied_different_artist_is_rejected(music_upload_env):
    env = music_upload_env
    before = env["server"].load_music_registry()

    response = env["client"].post(
        "/api/v1/music/upload",
        data=_upload_data(artist_address=OTHER_ARTIST),
    )

    assert response.status_code == 403
    assert response.get_json()["error"] == "artist_ownership_mismatch"
    assert env["server"].load_music_registry() == before


def test_upload_retry_returns_same_track_without_duplicate_registry_entry(music_upload_env):
    env = music_upload_env
    first = env["client"].post("/api/v1/music/upload", data=_upload_data())
    assert first.status_code == 201
    first_track = first.get_json()["track"]

    # Multipart streams are one-shot, so build a fresh request with the same
    # idempotency key to model a mobile retry.
    replay = env["client"].post("/api/v1/music/upload", data=_upload_data())
    assert replay.status_code == 200
    assert replay.get_json()["idempotent_replay"] is True
    assert replay.get_json()["track"]["id"] == first_track["id"]
    assert len(env["server"].load_music_registry()["tracks"]) == 1


def test_upload_idempotency_conflict_fails_closed(music_upload_env):
    env = music_upload_env
    first = env["client"].post("/api/v1/music/upload", data=_upload_data())
    assert first.status_code == 201

    conflict = env["client"].post(
        "/api/v1/music/upload",
        data=_upload_data(title="Different Signal"),
    )
    assert conflict.status_code == 409
    assert conflict.get_json()["error"] == "idempotency_conflict"
    assert len(env["server"].load_music_registry()["tracks"]) == 1


def test_unsigned_upload_fails_closed(music_upload_env, monkeypatch):
    env = music_upload_env

    monkeypatch.setattr(
        env["server"],
        "_verify_walletv1_new_format",
        lambda _signed, _action: (False, {"message": "missing signature"}, None),
    )
    response = env["client"].post(
        "/api/v1/music/upload",
        data=_upload_data(signature=""),
    )

    assert response.status_code == 403
    assert response.get_json()["error"] == "artist_auth_failed"
    assert env["server"].load_music_registry()["tracks"] == []


@pytest.mark.parametrize(
    "field, filename, content_type, payload",
    [
        ("audio", "first-signal.exe", "application/octet-stream", b"MZ-not-audio"),
        ("audio", "first-signal.mp3", "audio/mpeg", b"not-an-mp3"),
    ],
)
def test_invalid_audio_is_rejected_before_registry_write(
    music_upload_env, field, filename, content_type, payload
):
    env = music_upload_env
    data = _upload_data()
    data[field] = (BytesIO(payload), filename, content_type)

    response = env["client"].post("/api/v1/music/upload", data=data)

    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_audio"
    assert env["server"].load_music_registry()["tracks"] == []


def test_invalid_cover_is_rejected_before_audio_is_saved(music_upload_env):
    env = music_upload_env
    response = env["client"].post(
        "/api/v1/music/upload",
        data=_upload_data(cover=(BytesIO(b"not-an-image"), "cover.png", "image/png")),
    )

    assert response.status_code == 400
    assert response.get_json()["error"] == "invalid_cover"
    assert env["server"].load_music_registry()["tracks"] == []
    assert list((env["tmp_path"] / "media").rglob("*")) == []


def test_stale_signed_upload_fails_closed(music_upload_env):
    env = music_upload_env
    stale = "2020-01-01T00:00:00Z"
    response = env["client"].post(
        "/api/v1/music/upload",
        data=_upload_data(timestamp=stale),
    )

    assert response.status_code == 403
    assert response.get_json()["error"] == "stale_upload_auth"
    assert env["server"].load_music_registry()["tracks"] == []


def test_replica_cannot_accept_artist_upload(music_upload_env, monkeypatch):
    env = music_upload_env
    monkeypatch.setattr(env["server"], "NODE_ROLE", "replica")
    monkeypatch.setattr(env["server"], "READ_ONLY", True)

    response = env["client"].post("/api/v1/music/upload", data=_upload_data())

    assert response.status_code == 403
    assert response.get_json()["error"] == "read_only_node"
    assert env["server"].load_music_registry()["tracks"] == []
