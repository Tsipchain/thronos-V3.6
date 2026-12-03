"""Loopback HTTP and durable-store tests for the v0.5.3.0 fixture service."""

from __future__ import annotations

import copy
import json
import shutil
import sqlite3
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from tests.fixtures.btc_actual_clock_authorization_v1 import (
    ActualAuthorizationError,
    DeterministicUtcClock,
    build_reserve_evidence,
)
from tests.fixtures.btc_authorization_service_v053 import (
    AUTHORITY_ID,
    CLIENT_KEY_ID,
    LiveAuthorizationError,
    LiveAuthorizationHttpError,
    LiveAuthorizationHTTPService,
    LiveAuthorizationClient,
    LiveAuthorizationStore,
    SERVICE_PROFILE,
    binding_hash_v2,
    canonical_json_v1,
    response_hash_v1,
    build_v053_bundle,
    verify_signed_response,
)


ROOT = Path(__file__).parents[1]
VECTOR_TIME = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
SECRET = b"regtest-client-secret-v0530-32-bytes!!"
DESTINATION = "bcrt1qua30al0g4drzhensmavmfhqfcr08psppd7852r"
TIP_HASH = "3f88d9e7981bbd166489e3b405597f521e2493465b9f93c0d6d8207bbdf0139f"
TX_DIGEST = "sha256:050793f6dc683e5bbb36867953757c04a0520824ddf9138bfba0171dece289f9"
UTXO = {"txid": "21207826eac8d4f0326fea09abb5a965cd0fa3072d361e1e66e969b5a4d08251", "vout": 0}


def issue_payload(*, request_id: str = "issue-v053-0001", cashout_id: str = "cashout-v053-0001") -> dict:
    evidence = build_reserve_evidence(
        now=VECTOR_TIME,
        amount_sat=125000,
        confirmed_reserve_sat=999599154,
        max_fee_buffer_sat=1000,
        tip_height=125,
        tip_hash=TIP_HASH,
    )
    return {
        "request_id": request_id,
        "cashout_id": cashout_id,
        "authorization_ref": "auth-" + cashout_id,
        "destination_address": DESTINATION,
        "amount_sat": 125000,
        "prepared_tx_sha256": TX_DIGEST,
        "utxo": copy.deepcopy(UTXO),
        "engine_id": "payout-engine-regtest-v0530",
        "single_executor_id": "executor-regtest-v0530",
        "fence_token": 1,
        "lease_id": "lease-" + cashout_id,
        "grant_seconds": 120,
        "lease_seconds": 180,
        "reserve_evidence": evidence,
    }


@pytest.fixture()
def running_service(tmp_path: Path):
    clock = DeterministicUtcClock.at(VECTOR_TIME)
    store = LiveAuthorizationStore(tmp_path / "live.sqlite3", bootstrap=True, clock=clock)
    service = LiveAuthorizationHTTPService(
        store,
        api_keys={CLIENT_KEY_ID: SECRET},
        port=0,
    )
    service.start()
    try:
        yield service, store, LiveAuthorizationClient(service.base_url, secret=SECRET, clock=clock)
    finally:
        service.close()
        store.close()


def test_service_is_loopback_only_and_exposes_no_rpc_forwarding(running_service):
    service, _store, client = running_service
    assert service.httpd.server_address[0] == "127.0.0.1"
    health = urllib.request.urlopen(service.base_url + "/health", timeout=3).read()
    health_payload = json.loads(health)
    assert health_payload["financial_execution"] is False
    assert health_payload["bitcoin_rpc_forwarding"] is False
    with pytest.raises(LiveAuthorizationHttpError) as missing:
        client.request("POST", "/v0.5.3/regtest/rpc", body={})
    assert missing.value.status == 404
    with pytest.raises(LiveAuthorizationError) as public:
        LiveAuthorizationHTTPService(_store, api_keys={CLIENT_KEY_ID: SECRET}, host="0.0.0.0")
    assert public.value.code == "LOOPBACK_ONLY"


def test_issue_retrieve_and_signed_lease_checkpoint_responses(running_service):
    service, store, client = running_service
    payload = issue_payload()
    issued = client.issue(payload)
    assert issued["status"] == "issued"
    assert issued["schema_version"] == 2
    assert issued["binding"]["utxo"] == UTXO
    assert issued["binding"]["terms_hash"]
    retrieved = client.get(payload["cashout_id"])
    assert retrieved["binding"]["binding_hash"] == issued["binding"]["binding_hash"]

    lease = client.lease(payload["cashout_id"])
    verify_signed_response(
        lease,
        expected_type="lease",
        expected_challenge=lease["challenge"],
        now=VECTOR_TIME,
    )
    assert lease["status"] == "active"
    checkpoint = client.checkpoint()
    verify_signed_response(
        checkpoint,
        expected_type="checkpoint",
        expected_challenge=checkpoint["challenge"],
        now=VECTOR_TIME,
    )
    assert checkpoint["checkpoint_sequence"] == 0
    assert checkpoint["authority_id"] == AUTHORITY_ID
    assert store.contract()["authorization_binding_version"] == 2


def test_authentication_and_challenge_replay_are_rejected(running_service):
    service, _store, client = running_service
    payload = issue_payload()
    client.issue(payload)
    bad = LiveAuthorizationClient(
        service.base_url,
        secret=b"wrong-secret-which-is-not-valid",
        clock=DeterministicUtcClock.at(VECTOR_TIME),
    )
    with pytest.raises(LiveAuthorizationHttpError) as rejected:
        bad.get(payload["cashout_id"])
    assert rejected.value.status == 401

    challenge = "a" * 32
    first = client.request("GET", "/v0.5.3/regtest/checkpoint", challenge=challenge)
    assert first["challenge"] == challenge
    with pytest.raises(LiveAuthorizationHttpError) as replay:
        client.request("GET", "/v0.5.3/regtest/checkpoint", challenge=challenge)
    assert replay.value.status == 409
    assert replay.value.payload["error"]["code"] == "CHALLENGE_REPLAY"


def test_issue_is_idempotent_and_concurrent_same_cashout_has_one_binding(running_service):
    _service, _store, client = running_service
    payload = issue_payload()
    first = client.issue(payload)
    replay = client.issue(payload)
    assert replay == first

    def request(index: int):
        candidate = copy.deepcopy(payload)
        candidate["request_id"] = f"concurrent-{index}"
        return client.issue(candidate)

    with ThreadPoolExecutor(max_workers=4) as executor:
        results = list(executor.map(request, range(4)))
    assert all(result["binding"]["binding_hash"] == first["binding"]["binding_hash"] for result in results)
    assert sum(result["replayed"] is False for result in results) == 0
    assert all(result["initial_grant"]["grant_hash"] == first["initial_grant"]["grant_hash"] for result in results)


def test_modified_utxo_cannot_replace_immutable_binding(running_service):
    _service, _store, client = running_service
    original = client.issue(issue_payload())
    modified = issue_payload(request_id="modified-utxo", cashout_id=original["binding"]["cashout_id"])
    modified["utxo"]["vout"] = 1
    with pytest.raises(LiveAuthorizationHttpError) as rejected:
        client.issue(modified)
    assert rejected.value.status == 409
    assert rejected.value.payload["error"]["code"] == "IMMUTABLE_BINDING_CONFLICT"


def test_checkpoint_cas_fence_and_rollback_rejection(running_service, tmp_path: Path):
    service, store, client = running_service
    issued = client.issue(issue_payload())
    current = client.checkpoint()
    old_db = tmp_path / "old.sqlite3"
    old_anchor = tmp_path / "old.anchor.json"
    destination = sqlite3.connect(old_db)
    store.db.backup(destination)
    destination.close()
    shutil.copy2(store.anchor_path, old_anchor)
    cas_payload = {
        "request_id": "cas-v053-0001",
        "cashout_id": issued["binding"]["cashout_id"],
        "binding_hash": issued["binding"]["binding_hash"],
        "fence_token": 1,
        "expected_sequence": current["checkpoint_sequence"],
        "expected_checkpoint_hash": current["checkpoint_hash"],
    }
    accepted = client.checkpoint_cas(cas_payload)
    verify_signed_response(
        accepted,
        expected_type="checkpoint",
        expected_challenge=accepted["challenge"],
        now=VECTOR_TIME,
    )
    assert accepted["sequence"] == 1
    with pytest.raises(LiveAuthorizationHttpError) as challenge_replay:
        client.request(
            "POST",
            "/v0.5.3/regtest/checkpoint/cas",
            body=dict(cas_payload, request_id="cas-challenge-replay"),
            challenge=accepted["challenge"],
        )
    assert challenge_replay.value.status == 409
    assert challenge_replay.value.payload["error"]["code"] == "CHALLENGE_REPLAY"
    assert client.checkpoint()["checkpoint_sequence"] == 1
    replay = client.checkpoint_cas(cas_payload)
    assert replay["checkpoint_hash"] == accepted["checkpoint_hash"]
    stale = dict(cas_payload, request_id="cas-stale", expected_sequence=0)
    with pytest.raises(LiveAuthorizationHttpError) as rejected:
        client.checkpoint_cas(stale)
    assert rejected.value.status == 409
    assert rejected.value.payload["error"]["code"] == "STALE_CHECKPOINT"

    service.close()
    store.close()
    current_db = tmp_path / "live.sqlite3"
    current_anchor = tmp_path / "live.sqlite3.anchor.json"
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(current_db) + suffix)
        if candidate.exists():
            candidate.unlink()
    shutil.copy2(old_db, current_db)
    # Keep the newer current anchor in place.  Restoring the older database
    # must fail closed instead of silently lowering the checkpoint sequence.
    with pytest.raises(LiveAuthorizationError) as rollback:
        LiveAuthorizationStore(current_db, clock=DeterministicUtcClock.at(VECTOR_TIME))
    assert rollback.value.code == "AUTHORITY_ROLLBACK_DETECTED"


def test_revoked_and_expired_grants_never_reach_checkpoint(tmp_path: Path):
    clock = DeterministicUtcClock.at(VECTOR_TIME)
    store = LiveAuthorizationStore(tmp_path / "state.sqlite3", bootstrap=True, clock=clock)
    service = LiveAuthorizationHTTPService(store, api_keys={CLIENT_KEY_ID: SECRET}, port=0)
    service.start()
    client = LiveAuthorizationClient(service.base_url, secret=SECRET, clock=clock)
    payload = issue_payload()
    try:
        client.issue(payload)
        client.revoke(payload["cashout_id"], "revoke-v053-0001", "fixture test")
        status = client.lease(payload["cashout_id"])
        verify_signed_response(status, expected_type="lease", expected_challenge=status["challenge"], now=VECTOR_TIME)
        assert status["status"] == "revoked"
        with pytest.raises(LiveAuthorizationHttpError) as revoked:
            client.checkpoint_cas(
                {
                    "request_id": "cas-revoked",
                    "cashout_id": payload["cashout_id"],
                    "binding_hash": client.get(payload["cashout_id"])["binding"]["binding_hash"],
                    "fence_token": 1,
                    "expected_sequence": 0,
                    "expected_checkpoint_hash": client.checkpoint()["checkpoint_hash"],
                }
            )
        assert revoked.value.status == 409
        assert revoked.value.payload["error"]["code"] == "AUTHORIZATION_NOT_ACTIVE"

        payload2 = issue_payload(request_id="expired-issue", cashout_id="cashout-expired-v053")
        # A separate service/database with an injected test clock represents
        # expiry; the executable service itself has no historical clock flag.
        store2 = LiveAuthorizationStore(tmp_path / "expired.sqlite3", bootstrap=True, clock=clock)
        service2 = LiveAuthorizationHTTPService(store2, api_keys={CLIENT_KEY_ID: SECRET}, port=0)
        service2.start()
        client2 = LiveAuthorizationClient(service2.base_url, secret=SECRET, clock=clock)
        try:
            client2.issue(payload2)
            store2.clock = clock.advance(121)
            expired = client2.get(payload2["cashout_id"])
            assert expired["status"] == "expired"
        finally:
            service2.close()
            store2.close()
    finally:
        if service.thread.is_alive():
            service.close()
        store.close()


def test_v053_schema_and_deterministic_bundle_vector_are_valid():
    schema_path = ROOT / "docs/schemas/earn-btc-authorization-service-v0.5.3.0-regtest.json"
    http_schema_path = ROOT / "docs/schemas/earn-btc-authorization-service-v0.5.3.0-http.json"
    example_path = ROOT / "docs/examples/earn-btc-authorization-service-v0.5.3.0-regtest.json"
    vector_path = ROOT / "docs/examples/earn-btc-authorization-service-v0.5.3.0-vectors.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    http_schema = json.loads(http_schema_path.read_text(encoding="utf-8"))
    example = json.loads(example_path.read_text(encoding="utf-8"))
    vector = json.loads(vector_path.read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    Draft202012Validator.check_schema(http_schema)
    assert list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(example)) == []
    assert example["binding"]["binding_version"] == 2
    assert "utxo" in example["binding"]
    assert example["binding"]["binding_hash"].startswith("sha256:")

    assert canonical_json_v1(vector["binding_signed_fields"]).hex() == vector["binding_canonical_json_hex"]
    assert binding_hash_v2({**vector["binding_signed_fields"], "binding_hash": vector["binding_hash"]}) == vector["binding_hash"]
    assert canonical_json_v1(vector["lease_response_signed_fields"]).hex() == vector["lease_response_canonical_json_hex"]
    assert response_hash_v1(vector["lease_response_signed_fields"]) == vector["lease_response_hash"]
    lease_response = {
        **vector["lease_response_signed_fields"],
        "response_hash": vector["lease_response_hash"],
        "response_signature": vector["lease_response_signature"],
    }
    verify_signed_response(
        lease_response,
        expected_type="lease",
        expected_challenge=vector["lease_response_signed_fields"]["challenge"],
        now=VECTOR_TIME,
    )


def test_historical_v1_binding_remains_distinct_from_v2():
    from tests.fixtures.btc_actual_clock_authorization_v1 import authorization_binding_hash

    evidence = build_reserve_evidence(
        now=VECTOR_TIME,
        amount_sat=125000,
        confirmed_reserve_sat=999599154,
        max_fee_buffer_sat=1000,
        tip_height=125,
        tip_hash=TIP_HASH,
    )
    v2 = build_v053_bundle(
        now=VECTOR_TIME,
        evidence=evidence,
        destination_address=DESTINATION,
        amount_sat=125000,
        prepared_tx_sha256=TX_DIGEST,
        utxo=UTXO,
        cashout_id="v2-cashout",
        authorization_ref="v2-auth",
        engine_id="v2-engine",
        single_executor_id="v2-executor",
        current_fence=1,
        lease_id="v2-lease",
        initial_grant_id="v2-initial",
        prepared_grant_id="v2-prepared",
    )
    assert v2["binding"]["binding_version"] == 2
    assert v2["binding"]["utxo"] == UTXO
    assert v2["binding"]["binding_hash"] != authorization_binding_hash(
        {
            "cashout_id": "v2-cashout",
            "authorization_ref": "v2-auth",
            "terms_hash": v2["binding"]["terms_hash"],
            "prepared_tx_sha256": TX_DIGEST,
            "engine_id": "v2-engine",
            "single_executor_id": "v2-executor",
            "lease_id": "v2-lease",
            "current_fence": 1,
            "grant_expires_at": v2["binding"]["grant_expires_at"],
            "lease_expires_at": v2["binding"]["lease_expires_at"],
            "initial_grant_hash": v2["binding"]["initial_grant_hash"],
            "prepared_grant_hash": v2["binding"]["prepared_grant_hash"],
            "reserve_evidence_hash": v2["binding"]["reserve_evidence_hash"],
            "reserve_snapshot_hash": v2["binding"]["reserve_snapshot_hash"],
        }
    )
