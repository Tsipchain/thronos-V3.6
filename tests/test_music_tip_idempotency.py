"""Focused financial-safety tests for the canonical Music tip flow."""

from copy import deepcopy

import pytest


@pytest.fixture
def music_tip_env(monkeypatch, tmp_path):
    import server

    paths = {
        "LEDGER_FILE": tmp_path / "ledger.json",
        "WBTC_LEDGER_FILE": tmp_path / "wbtc_ledger.json",
        "MUSIC_FILE": tmp_path / "music_registry.json",
        "CHAIN_FILE": tmp_path / "chain.json",
        "MUSIC_TIP_IDEMPOTENCY_FILE": tmp_path / "music_tip_idempotency.json",
    }
    for name, path in paths.items():
        monkeypatch.setattr(server, name, str(path))

    # Keep this fixture on the same JSON-ledger mode as the direct-tip route's
    # existing fallback path; no production state is touched by the tests.
    monkeypatch.setattr(server, "USE_SQLITE_LEDGER", False)
    monkeypatch.setattr(server, "READ_ONLY", False)
    monkeypatch.setattr(server, "NODE_ROLE", "master")
    monkeypatch.setattr(server, "validate_effective_auth", lambda *_args: (True, {}, None))

    fee_calls = []
    monkeypatch.setattr(
        server,
        "split_and_credit_fee",
        lambda fee, source="": fee_calls.append((fee, source)) or {
            "fee_total": fee,
            "agent_share": round(fee * server.FEE_AGENT_SHARE, 6),
            "burn_share": round(fee * server.FEE_BURN_SHARE, 6),
            "source": source,
        },
    )

    # These helpers are intentionally outside this direct-tip slice.  Stubbing
    # them keeps assertions focused on the existing ledger/history boundary.
    monkeypatch.setattr(server, "persist_normalized_tx", lambda _tx: None)
    monkeypatch.setattr(server, "update_last_block", lambda _tx, is_block=False: None)
    monkeypatch.setattr(server, "_track_music_play", lambda **_kwargs: None)
    monkeypatch.setattr(server, "record_training_contribution", lambda **_kwargs: None)

    emitted_events = []

    def emit_event(event_type, payload, status="PENDING"):
        event = {
            "event_id": f"evt-{len(emitted_events) + 1}",
            "type": event_type,
            "status": status,
            "payload": payload,
        }
        emitted_events.append(event)
        return event

    monkeypatch.setattr(server, "emit_crosschain_event", emit_event)

    sender = "THR-SENDER"
    artist = "THR-ARTIST"
    server.save_json(server.LEDGER_FILE, {sender: 10.0, artist: 0.0})
    server.save_json(server.WBTC_LEDGER_FILE, {})
    server.save_json(server.CHAIN_FILE, [])
    server.save_json(server.MUSIC_FILE, {
        "tracks": [{
            "id": "track-1",
            "title": "First Signal",
            "artist_address": artist,
            "artist_name": "Artist One",
        }],
        "artists": {
            artist: {"token_earnings": {}, "total_earnings": 0.0},
        },
        "plays": {},
    })

    return {
        "server": server,
        "client": server.app.test_client(),
        "sender": sender,
        "artist": artist,
        "fee_calls": fee_calls,
        "emitted_events": emitted_events,
    }


def _tip_payload(env, **overrides):
    payload = {
        "track_id": "track-1",
        "from_address": env["sender"],
        "token_symbol": "THR",
        "amount": "1.000000",
        "auth_secret": "test-secret",
        "idempotency_key": "music-tip-001",
    }
    payload.update(overrides)
    return payload


def _state_snapshot(env):
    server = env["server"]
    return {
        "ledger": deepcopy(server.load_json(server.LEDGER_FILE, {})),
        "music": deepcopy(server.load_json(server.MUSIC_FILE, {})),
        "chain": deepcopy(server.load_json(server.CHAIN_FILE, [])),
        "events": deepcopy(env["emitted_events"]),
        "fee_calls": list(env["fee_calls"]),
    }


def test_music_tip_success_preserves_artist_ledger_history_and_event(music_tip_env):
    env = music_tip_env
    response = env["client"].post("/api/v1/music/tip", json=_tip_payload(env))

    assert response.status_code == 200
    body = response.get_json()
    assert body["status"] == "success"
    assert body["idempotent_replay"] is False
    assert body["amount"] == 1.0
    assert body["artist_amount"] == 1.0
    assert body["network_fee"] == 0.005

    ledger = env["server"].load_json(env["server"].LEDGER_FILE, {})
    assert ledger[env["sender"]] == 8.995
    assert ledger[env["artist"]] == 1.0

    music = env["server"].load_json(env["server"].MUSIC_FILE, {})
    track = music["tracks"][0]
    assert track["tips_total"] == 1.0
    assert track["tips_by_token"]["THR"] == 1.0
    assert music["artists"][env["artist"]]["total_earnings"] == 1.0

    chain = env["server"].load_json(env["server"].CHAIN_FILE, [])
    assert len(chain) == 1
    assert chain[0]["category"] == "music_tip"
    assert chain[0]["idempotency_key"] == "music-tip-001"
    assert chain[0]["to"] == env["artist"]
    assert env["emitted_events"][0]["type"] == "MUSIC_TIP"
    assert env["emitted_events"][0]["payload"]["tx_id"] == body["tx_id"]
    assert len(env["fee_calls"]) == 1

    idem = env["server"].load_json(env["server"].MUSIC_TIP_IDEMPOTENCY_FILE, {})
    records = idem["records"]
    assert len(records) == 1
    assert next(iter(records.values()))["status"] == "confirmed"


def test_music_tip_exact_replay_returns_original_identity_without_second_credit(music_tip_env):
    env = music_tip_env
    first = env["client"].post("/api/v1/music/tip", json=_tip_payload(env)).get_json()
    before_replay = _state_snapshot(env)

    second_response = env["client"].post("/api/v1/music/tip", json=_tip_payload(env))
    second = second_response.get_json()

    assert second_response.status_code == 200
    assert second["idempotent_replay"] is True
    assert second["tx_id"] == first["tx_id"]
    assert second["event_id"] == first["event_id"]
    assert _state_snapshot(env) == before_replay


def test_music_tip_conflicting_replay_fails_closed_without_second_debit(music_tip_env):
    env = music_tip_env
    env["client"].post("/api/v1/music/tip", json=_tip_payload(env))
    before_conflict = _state_snapshot(env)

    response = env["client"].post(
        "/api/v1/music/tip",
        json=_tip_payload(env, amount="2.000000"),
    )

    assert response.status_code == 409
    assert response.get_json()["error"] == "idempotency_conflict"
    assert _state_snapshot(env) == before_conflict


def test_music_tip_wrong_account_or_auth_does_not_reserve_or_mutate(music_tip_env, monkeypatch):
    env = music_tip_env
    monkeypatch.setattr(env["server"], "validate_effective_auth", lambda *_args: (False, {}, "invalid_auth"))

    response = env["client"].post(
        "/api/v1/music/tip",
        json=_tip_payload(env, from_address="THR-WRONG-ACCOUNT"),
    )

    assert response.status_code == 403
    assert response.get_json()["message"] == "Invalid auth"
    assert _state_snapshot(env)["ledger"][env["sender"]] == 10.0
    assert env["server"].load_json(env["server"].MUSIC_TIP_IDEMPOTENCY_FILE, {}) == {}


def test_music_tip_unsupported_asset_fails_before_reservation(music_tip_env, monkeypatch):
    env = music_tip_env
    monkeypatch.setattr(env["server"], "get_all_tokens", lambda: [])

    response = env["client"].post(
        "/api/v1/music/tip",
        json=_tip_payload(env, token_symbol="UNSUPPORTED"),
    )

    assert response.status_code == 400
    assert "Unknown token" in response.get_json()["message"]
    assert env["server"].load_json(env["server"].LEDGER_FILE, {})[env["sender"]] == 10.0
    assert env["server"].load_json(env["server"].MUSIC_TIP_IDEMPOTENCY_FILE, {}) == {}


@pytest.mark.parametrize("path", ["/api/v1/music/tip", "/api/music/tip", "/tip"])
def test_all_music_tip_aliases_share_required_key_guard(music_tip_env, path):
    env = music_tip_env
    payload = _tip_payload(env)
    payload.pop("idempotency_key")

    response = env["client"].post(path, json=payload)

    assert response.status_code == 400
    assert response.get_json()["error"] == "idempotency_key_required"
    assert env["server"].load_json(env["server"].LEDGER_FILE, {})[env["sender"]] == 10.0


def test_music_tip_source_event_id_is_safe_compatibility_alias(music_tip_env):
    env = music_tip_env
    payload = _tip_payload(env)
    payload.pop("idempotency_key")
    payload["source_event_id"] = "music-source-001"

    response = env["client"].post("/api/v1/music/tip", json=payload)

    assert response.status_code == 200
    assert response.get_json()["idempotency_key"] == "music-source-001"


def test_music_tip_replica_cannot_write_or_reserve(music_tip_env, monkeypatch):
    env = music_tip_env
    monkeypatch.setattr(env["server"], "READ_ONLY", True)
    monkeypatch.setattr(env["server"], "NODE_ROLE", "replica")

    response = env["client"].post("/api/v1/music/tip", json=_tip_payload(env))

    assert response.status_code == 403
    assert response.get_json()["error"] == "read_only_node"
    assert env["server"].load_json(env["server"].LEDGER_FILE, {})[env["sender"]] == 10.0
    assert env["server"].load_json(env["server"].MUSIC_TIP_IDEMPOTENCY_FILE, {}) == {}
