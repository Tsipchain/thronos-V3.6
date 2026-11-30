"""Contract tests for Music artist plans and quote-only Studio requests."""

from datetime import datetime, timezone

import pytest


ARTIST = "THR" + "a" * 40
OTHER_ARTIST = "THR" + "b" * 40
TRACK_ID = "track-space-001"


@pytest.fixture
def artist_services_env(monkeypatch, tmp_path):
    import server

    monkeypatch.setattr(server, "MUSIC_FILE", str(tmp_path / "music_registry.json"))
    monkeypatch.setattr(server, "MUSIC_ARTIST_SERVICES_FILE", str(tmp_path / "music_artist_services.json"))
    monkeypatch.setattr(server, "READ_ONLY", False)
    monkeypatch.setattr(server, "NODE_ROLE", "master")

    server.save_music_registry({
        "tracks": [{
            "id": TRACK_ID,
            "title": "Space Signal",
            "artist_address": ARTIST,
            "published": True,
        }],
        "artists": {
            ARTIST: {"address": ARTIST, "name": "Artist One", "bio": ""},
            OTHER_ARTIST: {"address": OTHER_ARTIST, "name": "Other Artist", "bio": ""},
        },
        "plays": {},
    })

    def verify_signed_request(signed, expected_action):
        address = signed.get("canonical_v1_address")
        if signed.get("action") != expected_action or not signed.get("signature"):
            return False, {"message": "signature invalid"}, None
        return True, {}, address

    monkeypatch.setattr(server, "_verify_walletv1_new_format", verify_signed_request)
    return {"server": server, "client": server.app.test_client(), "tmp_path": tmp_path}


def signed(action, address=ARTIST, nonce="artist-service-1"):
    return {
        "canonical_v1_address": address,
        "public_key": "02" + "a" * 64,
        "bound_key_address": "",
        "signature": "a" * 128,
        "signature_format": "compact_secp256k1_hex",
        "action": action,
        "timestamp": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "nonce": nonce,
    }


def clip_order_body(**overrides):
    body = {
        **signed("music_clip_order"),
        "artist_address": ARTIST,
        "track_id": TRACK_ID,
        "title": "Space Signal — Official Clip",
        "brief": "A short cosmic journey for the first release.",
        "deliverables": ["16:9", "9:16", "thumbnail"],
        "language": "EN/GR",
        "notes": "Keep the artist identity and cover palette consistent.",
        "idempotency_key": "clip-order-001",
    }
    body.update(overrides)
    return body


def test_plan_catalog_exposes_configured_prices_without_enabling_billing(artist_services_env):
    env = artist_services_env
    response = env["client"].get("/api/v1/music/artist/plans")

    assert response.status_code == 200
    body = response.get_json()
    assert body["billing_enabled"] is False
    assert body["pricing_status"] == "configured_payment_pending"
    assert body["supported_payment_assets"] == ["THR", "USDT", "USDC"]
    assert {plan["plan_id"] for plan in body["plans"]} == {
        "artist_profile_free",
        "artist_services_monthly",
        "artist_services_annual",
        "studio_clip_production",
    }
    assert next(plan for plan in body["plans"] if plan["plan_id"] == "artist_profile_free")["price"]["amount"] == 0
    monthly = next(plan for plan in body["plans"] if plan["plan_id"] == "artist_services_monthly")
    annual = next(plan for plan in body["plans"] if plan["plan_id"] == "artist_services_annual")
    clip = next(plan for plan in body["plans"] if plan["plan_id"] == "studio_clip_production")
    assert monthly["price"]["amount"] == 3
    assert annual["price"]["amount"] == 50
    assert {option["asset"] for option in monthly["payment_options"]} == {"THR", "USDT", "USDC"}
    assert {option["asset"] for option in annual["payment_options"]} == {"THR", "USDT", "USDC"}
    assert monthly["discounts"]["thc_clip_discount_percent"] == 5
    assert annual["discounts"]["thc_clip_discount_percent"] == 5
    assert "fan_loyalty_rewards_boost" in monthly["entitlements"]
    assert monthly["sponsorship"] == "thronosdecent_music"
    assert clip["discounts"]["thc_eligible_subscription_percent"] == 5
    assert not (env["tmp_path"] / "ledger.json").exists()


def test_artist_services_report_preview_and_quote_required(artist_services_env):
    env = artist_services_env
    response = env["client"].get(f"/api/v1/music/artist/{ARTIST}/services")

    assert response.status_code == 200
    services = response.get_json()["services"]
    assert services["billing_enabled"] is False
    assert services["profile"]["access_status"] == "free"
    assert services["profile"]["upload_enabled"] is True
    assert services["studio"]["clip_production"] == "subscription_required"
    assert services["studio"]["promotion"] == "subscription_required"
    assert services["studio"]["event_nft_tickets"] == "planned"
    assert services["studio"]["rig_dispatch"] == "payment_required"


def test_clip_order_is_signed_owned_idempotent_and_non_financial(artist_services_env):
    env = artist_services_env
    first = env["client"].post("/api/v1/music/artist/clip-orders", json=clip_order_body())

    assert first.status_code == 201
    first_body = first.get_json()
    assert first_body["billing_mutated"] is False
    assert first_body["rig_dispatched"] is False
    assert first_body["order"]["production_status"] == "awaiting_quote"
    assert first_body["order"]["billing_status"] == "quote_required"
    assert first_body["order"]["payment_status"] == "subscription_required"

    replay = env["client"].post("/api/v1/music/artist/clip-orders", json=clip_order_body(nonce="retry"))
    assert replay.status_code == 200
    assert replay.get_json()["idempotent_replay"] is True
    assert replay.get_json()["order"]["order_id"] == first_body["order"]["order_id"]

    conflict = env["client"].post(
        "/api/v1/music/artist/clip-orders",
        json=clip_order_body(brief="different brief"),
    )
    assert conflict.status_code == 409
    assert conflict.get_json()["error"] == "idempotency_conflict"
    assert not (env["tmp_path"] / "ledger.json").exists()


def test_clip_order_cannot_use_another_artists_track(artist_services_env):
    env = artist_services_env
    response = env["client"].post(
        "/api/v1/music/artist/clip-orders",
        json=clip_order_body(track_id="missing-or-foreign-track"),
    )

    assert response.status_code == 404
    assert response.get_json()["error"] == "track_not_found"


def test_clip_order_status_is_signed_owner_only_and_hides_private_brief(artist_services_env):
    env = artist_services_env
    created = env["client"].post("/api/v1/music/artist/clip-orders", json=clip_order_body())
    assert created.status_code == 201

    status = env["client"].post(
        "/api/v1/music/artist/clip-orders/status",
        json=signed("music_clip_order_status"),
    )
    assert status.status_code == 200
    orders = status.get_json()["orders"]
    assert len(orders) == 1
    assert orders[0]["production_status"] == "awaiting_quote"
    assert orders[0]["billing_status"] == "quote_required"
    assert "brief" not in orders[0]
    assert "notes" not in orders[0]

    foreign = env["client"].post(
        "/api/v1/music/artist/clip-orders/status",
        json={**signed("music_clip_order_status", address=OTHER_ARTIST), "artist_address": ARTIST},
    )
    assert foreign.status_code == 403


def test_unsigned_or_replica_clip_order_fails_closed(artist_services_env, monkeypatch):
    env = artist_services_env
    unsigned = env["client"].post(
        "/api/v1/music/artist/clip-orders",
        json=clip_order_body(signature=""),
    )
    assert unsigned.status_code == 403
    assert unsigned.get_json()["error"] == "artist_auth_failed"

    monkeypatch.setattr(env["server"], "READ_ONLY", True)
    replica = env["client"].post(
        "/api/v1/music/artist/clip-orders",
        json=clip_order_body(idempotency_key="clip-order-replica"),
    )
    assert replica.status_code == 403
    assert replica.get_json()["error"] == "read_only_node"
