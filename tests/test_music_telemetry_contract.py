"""Security and accounting-boundary tests for Music sessions and GPS telemetry."""

import json
from copy import deepcopy
from datetime import datetime, timezone

import pytest


ARTIST = "THR" + "a" * 40
OTHER = "THR" + "b" * 40
TRACK_ID = "track-space-001"


@pytest.fixture
def music_telemetry_env(monkeypatch, tmp_path):
    import server

    monkeypatch.setattr(server, "MUSIC_FILE", str(tmp_path / "music_registry.json"))
    monkeypatch.setattr(server, "MUSIC_SESSIONS_FILE", str(tmp_path / "music_sessions.json"))
    monkeypatch.setattr(server, "MUSIC_GPS_FILE", str(tmp_path / "music_gps_telemetry.json"))
    monkeypatch.setattr(server, "LEDGER_FILE", str(tmp_path / "ledger.json"))
    monkeypatch.setattr(server, "CHAIN_FILE", str(tmp_path / "chain.json"))
    monkeypatch.setattr(server, "USE_SQLITE_LEDGER", False)
    monkeypatch.setattr(server, "READ_ONLY", False)
    monkeypatch.setattr(server, "NODE_ROLE", "master")
    monkeypatch.setattr(server, "_track_music_play", lambda **_kwargs: None)
    monkeypatch.setattr(server, "record_training_contribution", lambda **_kwargs: None)
    monkeypatch.setattr(server, "persist_normalized_tx", lambda _tx: None)
    monkeypatch.setattr(server, "update_last_block", lambda _tx, is_block=False: None)

    def verify_signed_request(signed, expected_action):
        address = signed.get("canonical_v1_address")
        if signed.get("action") != expected_action or not signed.get("signature"):
            return False, {"message": "signature invalid"}, None
        return True, {}, address

    monkeypatch.setattr(server, "_verify_walletv1_new_format", verify_signed_request)
    server.save_music_registry({
        "tracks": [{
            "id": TRACK_ID,
            "title": "Space Signal",
            "artist_address": ARTIST,
            "published": True,
        }],
        "artists": {ARTIST: {"address": ARTIST, "name": "Artist One"}},
        "plays": {},
    })
    server.save_json(server.LEDGER_FILE, {ARTIST: 0.0, OTHER: 0.0, server.AI_WALLET_ADDRESS: 50.0})
    server.save_json(server.CHAIN_FILE, [])

    return {"server": server, "client": server.app.test_client(), "tmp_path": tmp_path}


def signed(action, address=ARTIST, nonce="music-telemetry-1"):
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


def start_body(nonce="start-1", **overrides):
    body = {
        **signed("music_session_start", nonce=nonce),
        "address": ARTIST,
        "tenant_id": "thronos_music",
        "app_id": "thronos_wallet_pwa",
        "device_id": "device-001",
        "source": "pwa",
        "idempotency_key": "session-start-001",
        "track_id": TRACK_ID,
        "artist_address": ARTIST,
    }
    body.update(overrides)
    return body


def gps_body(session_id, event_id="gps-1", **overrides):
    body = {
        **signed("music_gps_telemetry", nonce=f"nonce-{event_id}"),
        "address": ARTIST,
        "tenant_id": "thronos_music",
        "app_id": "thronos_wallet_pwa",
        "device_id": "device-001",
        "source": "pwa",
        "session_id": session_id,
        "event_id": event_id,
        "latitude": 40.6401,
        "longitude": 22.9444,
        "speed": 3.5,
    }
    body.update(overrides)
    return body


def test_unsigned_session_start_is_rejected(music_telemetry_env):
    response = music_telemetry_env["client"].post(
        "/api/music/session/start", json=start_body(signature="")
    )
    assert response.status_code == 403
    assert response.get_json()["error"] == "artist_auth_failed"


def test_session_context_and_idempotency_are_server_bound(music_telemetry_env):
    env = music_telemetry_env
    first = env["client"].post("/api/music/session/start", json=start_body())
    assert first.status_code == 200
    first_body = first.get_json()
    assert first_body["tenant_id"] == "thronos_music"
    assert first_body["source_route_hash"]

    replay = env["client"].post("/api/music/session/start", json=start_body(nonce="start-2"))
    assert replay.status_code == 200
    assert replay.get_json()["session_id"] == first_body["session_id"]
    assert replay.get_json()["idempotent_replay"] is True

    conflict = env["client"].post(
        "/api/music/session/start",
        json=start_body(nonce="start-3", device_id="different-device"),
    )
    assert conflict.status_code == 409
    assert conflict.get_json()["error"] == "session_idempotency_conflict"


def test_end_requires_owner_context_and_never_settles_tip(music_telemetry_env):
    env = music_telemetry_env
    started = env["client"].post("/api/music/session/start", json=start_body()).get_json()
    session_id = started["session_id"]
    before_ledger = deepcopy(env["server"].load_json(env["server"].LEDGER_FILE, {}))

    foreign = {
        **signed("music_session_end", OTHER, "end-foreign"),
        "address": OTHER,
        "tenant_id": "thronos_music",
        "app_id": "thronos_wallet_pwa",
        "device_id": "device-001",
        "source": "pwa",
        "session_id": session_id,
        "idempotency_key": "end-foreign",
    }
    rejected = env["client"].post("/api/music/session/end", json=foreign)
    assert rejected.status_code == 403
    assert rejected.get_json()["error"] == "session_owner_mismatch"

    ended = env["client"].post(
        "/api/music/session/end",
        json={
            **signed("music_session_end", nonce="end-1"),
            "address": ARTIST,
            "tenant_id": "thronos_music",
            "app_id": "thronos_wallet_pwa",
            "device_id": "device-001",
            "source": "pwa",
            "session_id": session_id,
            "idempotency_key": "end-001",
            "reason": "stop",
            "tip_amount": 0,
        },
    )
    assert ended.status_code == 200
    assert env["server"].load_json(env["server"].LEDGER_FILE, {}) == before_ledger

    replay = env["client"].post(
        "/api/music/session/end",
        json={
            **signed("music_session_end", nonce="end-2"),
            "address": ARTIST,
            "tenant_id": "thronos_music",
            "app_id": "thronos_wallet_pwa",
            "device_id": "device-001",
            "source": "pwa",
            "session_id": session_id,
            "idempotency_key": "end-001",
            "reason": "stop",
            "tip_amount": 0,
        },
    )
    assert replay.status_code == 200
    assert replay.get_json()["idempotent_replay"] is True


def test_gps_telemetry_is_idempotent_and_never_pays_artist(music_telemetry_env):
    env = music_telemetry_env
    session_id = env["client"].post("/api/music/session/start", json=start_body()).get_json()["session_id"]
    before_ledger = deepcopy(env["server"].load_json(env["server"].LEDGER_FILE, {}))

    first = env["client"].post("/api/music/gps_telemetry", json=gps_body(session_id))
    assert first.status_code == 200
    assert first.get_json()["artist_reward_paid"] == 0.0

    replay = env["client"].post("/api/music/gps_telemetry", json=gps_body(session_id))
    assert replay.status_code == 200
    assert replay.get_json()["idempotent_replay"] is True
    assert replay.get_json()["entry_id"] == first.get_json()["entry_id"]

    conflict = env["client"].post(
        "/api/music/gps_telemetry", json=gps_body(session_id, latitude=41.0)
    )
    assert conflict.status_code == 409
    assert conflict.get_json()["error"] == "telemetry_event_conflict"

    # Ten distinct points must still remain evidence-only; they cannot mint a
    # royalty from the listener-controlled telemetry endpoint.
    for index in range(2, 12):
        point = env["client"].post(
            "/api/music/gps_telemetry",
            json=gps_body(session_id, event_id=f"gps-{index}", latitude=40.64 + index / 10000),
        )
        assert point.status_code == 200
        assert point.get_json()["artist_reward_paid"] == 0.0

    assert env["server"].load_json(env["server"].LEDGER_FILE, {}) == before_ledger
    chain = env["server"].load_json(env["server"].CHAIN_FILE, [])
    assert len(chain) == 11
    assert all(tx["amount"] == 0 for tx in chain)
    assert all(tx["kind"] == "music_gps_telemetry" for tx in chain)


def test_gps_cannot_spoof_track_or_cross_context(music_telemetry_env):
    env = music_telemetry_env
    session_id = env["client"].post("/api/music/session/start", json=start_body()).get_json()["session_id"]

    spoofed = gps_body(session_id, track_id="attacker-track", artist_address=OTHER)
    response = env["client"].post("/api/music/gps_telemetry", json=spoofed)
    assert response.status_code == 200
    saved = env["server"].load_json(env["server"].MUSIC_GPS_FILE, [])[0]
    assert saved["track_id"] == TRACK_ID
    assert saved["address"] == ARTIST

    wrong_device = gps_body(session_id, event_id="gps-wrong-device", device_id="other-device")
    response = env["client"].post("/api/music/gps_telemetry", json=wrong_device)
    assert response.status_code == 403
    assert response.get_json()["error"] == "session_context_mismatch"


def test_gps_after_session_end_is_rejected(music_telemetry_env):
    env = music_telemetry_env
    session_id = env["client"].post("/api/music/session/start", json=start_body()).get_json()["session_id"]
    ended = {
        **signed("music_session_end", nonce="end-final"),
        "address": ARTIST,
        "tenant_id": "thronos_music",
        "app_id": "thronos_wallet_pwa",
        "device_id": "device-001",
        "source": "pwa",
        "session_id": session_id,
        "idempotency_key": "end-final",
    }
    assert env["client"].post("/api/music/session/end", json=ended).status_code == 200
    response = env["client"].post(
        "/api/music/gps_telemetry", json=gps_body(session_id, event_id="after-end")
    )
    assert response.status_code == 409
    assert response.get_json()["error"] == "session_ended"


def test_closed_route_evidence_is_coordinate_free_and_amount_zero(music_telemetry_env):
    env = music_telemetry_env
    session_id = env["client"].post(
        "/api/music/session/start", json=start_body()
    ).get_json()["session_id"]

    for index in (1, 2):
        response = env["client"].post(
            "/api/music/gps_telemetry",
            json=gps_body(
                session_id,
                event_id=f"route-{index}",
                latitude=40.6401 + index / 10000,
                longitude=22.9444 + index / 10000,
            ),
        )
        assert response.status_code == 200
        assert response.get_json()["artist_reward_paid"] == 0.0

    ended = env["client"].post(
        "/api/music/session/end",
        json={
            **signed("music_session_end", nonce="end-route"),
            "address": ARTIST,
            "tenant_id": "thronos_music",
            "app_id": "thronos_wallet_pwa",
            "device_id": "device-001",
            "source": "pwa",
            "session_id": session_id,
            "idempotency_key": "end-route",
            "reason": "stop",
            "tip_amount": 0,
        },
    )
    assert ended.status_code == 200
    route = ended.get_json()["route_evidence"]
    assert route["point_count"] == 2
    assert route["amount"] == 0
    assert route["reward_settlement"] is False

    chain = env["server"].load_json(env["server"].CHAIN_FILE, [])
    route_tx = next(item for item in chain if item["kind"] == "music_route_evidence")
    gps_tx = next(item for item in chain if item["kind"] == "music_gps_telemetry")
    assert route_tx["route_digest"] == route["route_digest"]
    assert route_tx["amount"] == 0
    assert "lat" not in gps_tx["meta"]
    assert "lng" not in gps_tx["meta"]

    serialized_chain = json.dumps(chain, sort_keys=True)
    assert "40.6402" not in serialized_chain
    assert "22.9445" not in serialized_chain


def test_route_evidence_replay_recovers_after_chain_write_failure(music_telemetry_env, monkeypatch):
    env = music_telemetry_env
    session_id = env["client"].post(
        "/api/music/session/start", json=start_body()
    ).get_json()["session_id"]
    assert env["client"].post(
        "/api/music/gps_telemetry", json=gps_body(session_id)
    ).status_code == 200

    original_save_json = env["server"].save_json

    def fail_chain_write(path, value):
        if path == env["server"].CHAIN_FILE:
            raise OSError("simulated chain storage outage")
        return original_save_json(path, value)

    monkeypatch.setattr(env["server"], "save_json", fail_chain_write)
    first = env["client"].post(
        "/api/music/session/end",
        json={
            **signed("music_session_end", nonce="end-failure"),
            "address": ARTIST,
            "tenant_id": "thronos_music",
            "app_id": "thronos_wallet_pwa",
            "device_id": "device-001",
            "source": "pwa",
            "session_id": session_id,
            "idempotency_key": "end-failure",
            "reason": "stop",
            "tip_amount": 0,
        },
    )
    assert first.status_code == 200
    assert first.get_json()["route_evidence"] is None

    monkeypatch.setattr(env["server"], "save_json", original_save_json)
    replay = env["client"].post(
        "/api/music/session/end",
        json={
            **signed("music_session_end", nonce="end-failure-replay"),
            "address": ARTIST,
            "tenant_id": "thronos_music",
            "app_id": "thronos_wallet_pwa",
            "device_id": "device-001",
            "source": "pwa",
            "session_id": session_id,
            "idempotency_key": "end-failure",
            "reason": "stop",
            "tip_amount": 0,
        },
    )
    assert replay.status_code == 200
    assert replay.get_json()["idempotent_replay"] is True
    assert replay.get_json()["route_evidence"]["idempotent_replay"] is False


def test_route_evidence_ignores_foreign_context_points(music_telemetry_env):
    env = music_telemetry_env
    session_id = env["client"].post(
        "/api/music/session/start", json=start_body()
    ).get_json()["session_id"]
    assert env["client"].post(
        "/api/music/gps_telemetry", json=gps_body(session_id)
    ).status_code == 200

    gps_data = env["server"].load_json(env["server"].MUSIC_GPS_FILE, [])
    gps_data.append({
        "session_id": session_id,
        "address": ARTIST,
        "tenant_id": "thronos_music",
        "app_id": "another_app",
        "device_id": "device-001",
        "source": "pwa",
        "event_id": "foreign-context",
        "telemetry_hash": "foreign-hash",
        "server_timestamp": "9999-01-01T00:00:00Z",
    })
    env["server"].save_json(env["server"].MUSIC_GPS_FILE, gps_data)

    ended = env["client"].post(
        "/api/music/session/end",
        json={
            **signed("music_session_end", nonce="end-context"),
            "address": ARTIST,
            "tenant_id": "thronos_music",
            "app_id": "thronos_wallet_pwa",
            "device_id": "device-001",
            "source": "pwa",
            "session_id": session_id,
            "idempotency_key": "end-context",
            "reason": "stop",
            "tip_amount": 0,
        },
    )
    assert ended.status_code == 200
    assert ended.get_json()["route_evidence"]["point_count"] == 1
