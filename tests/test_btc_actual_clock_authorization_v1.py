"""Tests for the isolated actual-clock Regtest authorization contract."""

from __future__ import annotations

import copy
import base64
import json
import multiprocessing
from datetime import datetime, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from jsonschema import Draft202012Validator, FormatChecker

from tests.fixtures.btc_payout_engine_v04_crypto import GRANT_SIGNATURE_DOMAIN
from tests.fixtures.btc_payout_engine_v0511_dynamic import PREPARED_GRANT_SIGNATURE_DOMAIN
from tests.fixtures.btc_actual_clock_authorization_v1 import (
    ACTUAL_AUTHORITY_ID,
    ACTUAL_CLOCK_PROFILE,
    ActualAuthorizationError,
    ActualClockAuthorizationStore,
    RealUtcClock,
    DeterministicUtcClock,
    build_authorization_bundle,
    build_reserve_evidence,
    canonical_vector_bytes,
    verify_authorization_bundle,
)


ROOT = Path(__file__).parents[1]
VECTOR_TIME = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
TX_DIGEST = "sha256:050793f6dc683e5bbb36867953757c04a0520824ddf9138bfba0171dece289f9"
UTXO = {"txid": "21207826eac8d4f0326fea09abb5a965cd0fa3072d361e1e66e969b5a4d08251", "vout": 0}
DESTINATION = "bcrt1qua30al0g4drzhensmavmfhqfcr08psppd7852r"
TIP_HASH = "3f88d9e7981bbd166489e3b405597f521e2493465b9f93c0d6d8207bbdf0139f"


def make_bundle(*, clock: DeterministicUtcClock | None = None, tx_digest: str = TX_DIGEST) -> dict:
    current = (clock or DeterministicUtcClock.at(VECTOR_TIME)).now()
    evidence = build_reserve_evidence(
        now=current,
        amount_sat=125000,
        confirmed_reserve_sat=999599154,
        max_fee_buffer_sat=1000,
        tip_height=125,
        tip_hash=TIP_HASH,
    )
    return build_authorization_bundle(
        now=current,
        evidence=evidence,
        destination_address=DESTINATION,
        amount_sat=125000,
        prepared_tx_sha256=tx_digest,
        utxo=UTXO,
        initial_grant_id="initial-grant-actual-clock-vector-0001",
        prepared_grant_id="prepared-grant-actual-clock-vector-0001",
    )


def test_actual_clock_is_real_utc_by_default_and_contract_is_fixture_only(tmp_path: Path):
    store = ActualClockAuthorizationStore(tmp_path / "actual.sqlite3", bootstrap=True)
    try:
        assert isinstance(store.clock, RealUtcClock)
        contract = store.contract()
        assert contract["profile"] == ACTUAL_CLOCK_PROFILE
        assert contract["authority_id"] == ACTUAL_AUTHORITY_ID
        assert contract["clock"] == "real-utc-by-default"
        assert contract["fixture_only"] is True
        assert contract["production_authority"] is False
    finally:
        store.close()


def test_schema_and_actual_clock_vector_are_valid():
    schema = json.loads((ROOT / "docs/schemas/earn-btc-actual-clock-authorization-v1-regtest.json").read_text())
    example = json.loads((ROOT / "docs/examples/earn-btc-actual-clock-authorization-v1-regtest.json").read_text())
    Draft202012Validator.check_schema(schema)
    assert list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(example)) == []


def test_cross_language_vector_contains_canonical_bytes_and_ed25519_verifies():
    bundle = make_bundle()
    vector = json.loads((ROOT / "docs/examples/earn-btc-actual-clock-authorization-v1-vectors.json").read_text())
    for name in ("initial_grant_signed_fields", "prepared_grant_signed_fields"):
        assert canonical_vector_bytes(vector[name]) == vector[f"{name}_canonical_json_hex"]
    assert bundle["initial_grant"]["grant_hash"] == vector["initial_grant_hash"]
    assert bundle["initial_grant"]["grant_signature"] == vector["initial_grant_signature"]
    assert bundle["prepared_grant"]["prepared_grant_hash"] == vector["prepared_grant_hash"]
    assert bundle["prepared_grant"]["prepared_grant_signature"] == vector["prepared_grant_signature"]
    assert bundle["initial_grant"]["server_key_id"] == vector["key_id"]
    verify_authorization_bundle(bundle, now=VECTOR_TIME)


def test_independent_public_key_verifies_both_published_signature_vectors():
    vector = json.loads((ROOT / "docs/examples/earn-btc-actual-clock-authorization-v1-vectors.json").read_text())
    raw_key = base64.urlsafe_b64decode(vector["public_key"] + "=" * (-len(vector["public_key"]) % 4))
    public_key = Ed25519PublicKey.from_public_bytes(raw_key)
    for hash_field, signature_field, domain in (
        ("initial_grant_hash", "initial_grant_signature", GRANT_SIGNATURE_DOMAIN),
        ("prepared_grant_hash", "prepared_grant_signature", PREPARED_GRANT_SIGNATURE_DOMAIN),
    ):
        signature = base64.urlsafe_b64decode(vector[signature_field] + "=" * (-len(vector[signature_field]) % 4))
        public_key.verify(signature, domain + vector[hash_field].encode("ascii"))


def test_reserve_evidence_requires_explicit_fee_coverage_and_current_utc_window():
    bundle = make_bundle()
    evidence = bundle["reserve_evidence"]
    tampered = copy.deepcopy(evidence)
    tampered["required_sat"] = 125000
    with pytest.raises(ActualAuthorizationError) as coverage:
        build_authorization_bundle(
            now=VECTOR_TIME,
            evidence=tampered,
            destination_address=DESTINATION,
            amount_sat=125000,
            prepared_tx_sha256=TX_DIGEST,
            utxo=UTXO,
        )
    assert coverage.value.code in {"RESERVE_FEE_COVERAGE_MISMATCH", "RESERVE_SNAPSHOT_HASH_MISMATCH"}

    expired = copy.deepcopy(evidence)
    expired["valid_until"] = "2026-12-03T11:59:59Z"
    with pytest.raises(ActualAuthorizationError) as stale:
        build_authorization_bundle(
            now=VECTOR_TIME,
            evidence=expired,
            destination_address=DESTINATION,
            amount_sat=125000,
            prepared_tx_sha256=TX_DIGEST,
            utxo=UTXO,
        )
    assert stale.value.code in {"RESERVE_EVIDENCE_EXPIRED", "RESERVE_EVIDENCE_HASH_MISMATCH"}


def test_signed_initial_and_prepared_grants_bind_digest_engine_fence_executor_and_expiry():
    bundle = make_bundle()
    verify_authorization_bundle(bundle, now=VECTOR_TIME)
    assert bundle["initial_grant"]["grant_hash"]
    assert bundle["prepared_grant"]["prepared_grant_hash"]
    assert bundle["prepared_grant"]["prepared_tx_sha256"] == TX_DIGEST

    for field, value, code in (
        ("prepared_tx_sha256", "sha256:" + "f" * 64, "PREPARED_TX_DIGEST_MISMATCH"),
        ("single_executor_id", "executor-other", "GRANT_EXECUTOR_MISMATCH"),
        ("fence_token", 2, "STALE_FENCE"),
        ("network", "mainnet", "WRONG_NETWORK"),
    ):
        tampered = copy.deepcopy(bundle)
        if field == "prepared_tx_sha256":
            tampered["binding"][field] = value
        else:
            tampered["prepared_grant"][field] = value
        with pytest.raises(ActualAuthorizationError) as rejected:
            verify_authorization_bundle(tampered, now=VECTOR_TIME)
        assert rejected.value.code == code


def test_grant_and_lease_expiry_are_strict_and_equality_is_expired():
    bundle = make_bundle()
    grant_boundary = DeterministicUtcClock.at(bundle["binding"]["grant_expires_at"])
    with pytest.raises(ActualAuthorizationError) as expired:
        verify_authorization_bundle(bundle, now=grant_boundary.now())
    assert expired.value.code in {"AUTHORIZATION_EXPIRED", "INVALID_GRANT"}

    lease_boundary = DeterministicUtcClock.at(bundle["binding"]["lease_expires_at"])
    with pytest.raises(ActualAuthorizationError) as lease_expired:
        verify_authorization_bundle(bundle, now=lease_boundary.now())
    assert lease_expired.value.code in {"AUTHORIZATION_EXPIRED", "INVALID_GRANT"}


def test_sqlite_restart_replay_revocation_and_immutable_digest(tmp_path: Path):
    database = tmp_path / "actual.sqlite3"
    store = ActualClockAuthorizationStore(database, bootstrap=True, clock=DeterministicUtcClock.at(VECTOR_TIME))
    bundle = make_bundle()
    first = store.register(bundle, "register-actual-0001")
    replay = store.register(bundle, "register-actual-0001")
    assert first == replay
    store.close()

    restarted = ActualClockAuthorizationStore(database, clock=DeterministicUtcClock.at(VECTOR_TIME))
    try:
        assert restarted.contract()["authority_id"] == ACTUAL_AUTHORITY_ID
        assert restarted.status(bundle["binding"]["cashout_id"])["status"] == "active"
        conflict = make_bundle(tx_digest="sha256:" + "e" * 64)
        with pytest.raises(ActualAuthorizationError) as immutable:
            restarted.register(conflict, "register-conflicting-digest")
        assert immutable.value.code == "IMMUTABLE_BINDING_CONFLICT"
        restarted.revoke(bundle["binding"]["cashout_id"], "fixture revocation")
        assert restarted.status(bundle["binding"]["cashout_id"])["status"] == "revoked"
        with pytest.raises(ActualAuthorizationError) as revoked:
            restarted.register(bundle, "register-after-revoke")
        assert revoked.value.code == "AUTHORIZATION_REVOKED"
    finally:
        restarted.close()


def test_checkpoint_rollback_and_stale_authorization_are_rejected(tmp_path: Path):
    database = tmp_path / "actual.sqlite3"
    clock = DeterministicUtcClock.at(VECTOR_TIME)
    store = ActualClockAuthorizationStore(database, bootstrap=True, clock=clock)
    bundle = make_bundle(clock=clock)
    store.register(bundle, "register-cas-0001")
    contract = store.contract()
    first = store.checkpoint_cas(bundle["binding"]["binding_hash"], expected_sequence=0, expected_checkpoint_hash=contract["checkpoint_hash"], request_id="cas-actual-0001")
    assert first["sequence"] == 1
    with pytest.raises(ActualAuthorizationError) as rollback:
        store.checkpoint_cas(bundle["binding"]["binding_hash"], expected_sequence=0, expected_checkpoint_hash=contract["checkpoint_hash"], request_id="cas-rollback-0001")
    assert rollback.value.code == "STALE_CHECKPOINT"
    store.clock = clock.advance(121)
    assert store.status(bundle["binding"]["cashout_id"])["status"] == "expired"
    with pytest.raises(ActualAuthorizationError) as stale:
        store.checkpoint_cas(bundle["binding"]["binding_hash"], expected_sequence=1, expected_checkpoint_hash=first["checkpoint_hash"], request_id="cas-expired-0001")
    assert stale.value.code == "AUTHORIZATION_EXPIRED"
    store.close()


def _cas_worker(database: str, binding_hash: str, expected_hash: str, request_id: str, barrier, queue) -> None:
    try:
        store = ActualClockAuthorizationStore(database, clock=DeterministicUtcClock.at(VECTOR_TIME))
        try:
            barrier.wait(timeout=20)
            result = store.checkpoint_cas(binding_hash, expected_sequence=0, expected_checkpoint_hash=expected_hash, request_id=request_id)
            queue.put(("ok", request_id, result["sequence"]))
        finally:
            store.close()
    except ActualAuthorizationError as exc:
        queue.put(("error", request_id, exc.code))
    except Exception as exc:  # pragma: no cover - process diagnostics
        queue.put(("worker_error", request_id, type(exc).__name__, str(exc)))


def test_independent_process_concurrency_has_one_checkpoint_winner(tmp_path: Path):
    context = multiprocessing.get_context("spawn")
    for iteration in range(10):
        database = tmp_path / f"actual-concurrent-{iteration}.sqlite3"
        clock = DeterministicUtcClock.at(VECTOR_TIME)
        store = ActualClockAuthorizationStore(database, bootstrap=True, clock=clock)
        bundle = make_bundle(clock=clock)
        store.register(bundle, f"register-concurrent-{iteration}")
        expected_hash = store.contract()["checkpoint_hash"]
        store.close()

        queue = context.Queue()
        barrier = context.Barrier(3)
        request_ids = [f"cas-worker-{iteration}-{worker}" for worker in range(2)]
        processes = [
            context.Process(
                target=_cas_worker,
                args=(str(database), bundle["binding"]["binding_hash"], expected_hash, request_ids[worker], barrier, queue),
            )
            for worker in range(2)
        ]
        try:
            for process in processes:
                process.start()
            barrier.wait(timeout=20)
            results = [queue.get(timeout=30) for _ in processes]
            for process in processes:
                process.join(timeout=30)
            assert all(process.exitcode == 0 for process in processes), results
            assert sum(result[0] == "ok" for result in results) == 1, results
            assert sum(result[0] == "error" and result[2] == "STALE_CHECKPOINT" for result in results) == 1, results
            persisted = ActualClockAuthorizationStore(database, clock=clock)
            try:
                assert persisted.contract()["checkpoint_sequence"] == 1
                assert persisted.db.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] == 1
            finally:
                persisted.close()
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                process.join(timeout=10)
            queue.close()
            queue.join_thread()


def test_identical_request_id_replay_returns_two_successes_but_commits_once(tmp_path: Path):
    database = tmp_path / "actual-replay-concurrent.sqlite3"
    clock = DeterministicUtcClock.at(VECTOR_TIME)
    store = ActualClockAuthorizationStore(database, bootstrap=True, clock=clock)
    bundle = make_bundle(clock=clock)
    store.register(bundle, "register-replay-concurrent-0001")
    expected_hash = store.contract()["checkpoint_hash"]
    store.close()

    context = multiprocessing.get_context("spawn")
    queue = context.Queue()
    barrier = context.Barrier(3)
    duplicate_request_id = "cas-worker-deliberate-idempotent-replay"
    processes = [
        context.Process(
            target=_cas_worker,
            args=(str(database), bundle["binding"]["binding_hash"], expected_hash, duplicate_request_id, barrier, queue),
        )
        for _ in range(2)
    ]
    try:
        for process in processes:
            process.start()
        barrier.wait(timeout=20)
        results = [queue.get(timeout=30) for _ in processes]
        for process in processes:
            process.join(timeout=30)
        assert all(process.exitcode == 0 for process in processes), results
        assert sum(result[0] == "ok" for result in results) == 2, results
        assert {result[2] for result in results if result[0] == "ok"} == {1}
        persisted = ActualClockAuthorizationStore(database, clock=clock)
        try:
            assert persisted.contract()["checkpoint_sequence"] == 1
            assert persisted.db.execute("SELECT COUNT(*) FROM checkpoints").fetchone()[0] == 1
            assert persisted.db.execute("SELECT COUNT(*) FROM requests WHERE operation='checkpoint_cas'").fetchone()[0] == 1
        finally:
            persisted.close()
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
            process.join(timeout=10)
        queue.close()
        queue.join_thread()
