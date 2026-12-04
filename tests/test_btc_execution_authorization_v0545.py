"""Regression tests for the isolated v0.5.4.5 Regtest authorization profile."""

from __future__ import annotations

import copy
import json
import multiprocessing
import shutil
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from jsonschema import Draft202012Validator, FormatChecker

from tests.fixtures.btc_execution_authorization_v0545 import (
    AUTHORITY_ID,
    KEY_ID,
    PROFILE,
    AuthorityKey,
    ExecutionAuthorizationError,
    ExecutionAuthorizationStore,
    InjectedClock,
    _segwit_script_hex,
    _transaction_fields,
    binding_hash_v0545,
    build_execution_bundle,
    build_regtest_evidence_v0545,
    make_execution_receipt,
    make_operator_approval,
    make_settlement_event,
    verify_execution_bundle,
    verify_execution_receipt,
    verify_vector,
)


ROOT = Path(__file__).parents[1]
NOW = datetime(2026, 12, 4, 12, 0, tzinfo=timezone.utc)
TIP_HASH = "2d7106d19a432b5253a7b61d35438fcd41d7c4bbdd017b1d7f37b5df92149ae2"
INPUT_TXID = "8ea4ff9da829b2bafa4c4438db6b91344b8bfc694d6af20ea410fc1e5e3b53b3"
UNSIGNED_TXID = "1422ef74008939b5ab2072814de8ffc78cf508560fe3ac47f95b69514a6897be"
UNSIGNED_DIGEST = "sha256:4262baab602f69b5a7d2f64033c7a2f891540344e41ce242ea942430a99bd0f1"
PSBT_DIGEST = "sha256:f3cf80becf796736a4b5903e893db9e479900b2e8fdc67f22b13635b884a66d8"
DESTINATION = "bcrt1qq3maztre8yu3wj6yn3p4rvwwv8h54ty80gquyw"
CHANGE_ADDRESS = "bcrt1qlxekwxtvrdz7p4ma8n5k94wy4vpsjv0lllj29v"
OPERATOR_KEY_ID = "operator-regtest-v0545-key"


def _transaction(evidence: dict, *, prepared_psbt_sha256: str = PSBT_DIGEST, cashout_id: str = "cashout-regtest-v0545-0001") -> dict:
    return _transaction_fields(
        cashout_id=cashout_id,
        authorization_ref="auth-regtest-v0545-0001",
        destination_address=DESTINATION,
        destination_script_hex=_segwit_script_hex(DESTINATION),
        change_address=CHANGE_ADDRESS,
        change_script_hex=_segwit_script_hex(CHANGE_ADDRESS),
        amount_sat=125000,
        input_amount_sat=1000000,
        change_amount_sat=874500,
        fee_sat=500,
        max_fee_sat=500,
        fee_policy_id="regtest-absolute-fee-cap-500sat-v1",
        prepared_psbt_sha256=prepared_psbt_sha256,
        unsigned_transaction_sha256=UNSIGNED_DIGEST,
        unsigned_txid=UNSIGNED_TXID,
        input_outpoint={"txid": INPUT_TXID, "vout": 0},
        input_confirmations=6,
        signer_identity="debian-regtest-signer-v0545",
        signer_key_id="debian-regtest-signer-key-v0545",
        reserve_domain=evidence["reserve_domain"],
        lease_id="lease-regtest-v0545-0001",
        fence_token=1,
        engine_id="payout-engine-regtest-v0545",
        single_executor_id="executor-regtest-v0545",
        reserve_evidence_hash_value=evidence["evidence_hash"],
        reserve_snapshot_hash_value=evidence["reserve_snapshot_hash"],
    )


def _fixture(tmp_path: Path | None = None):
    clock = InjectedClock.at(NOW)
    key = AuthorityKey.generate(KEY_ID)
    evidence = build_regtest_evidence_v0545(
        now=NOW,
        tip_height=131,
        tip_hash=TIP_HASH,
        confirmed_reserve_sat=1000000,
        payout_sat=125000,
        max_fee_buffer_sat=500,
        protected_earn_reserve_sat=999599154,
    )
    transaction = _transaction(evidence)
    operator_key = AuthorityKey.generate(OPERATOR_KEY_ID)
    signer_key = AuthorityKey.generate(transaction["signer_key_id"])
    keyring = {key.key_id: key.public_record(), operator_key.key_id: operator_key.public_record(), signer_key.key_id: signer_key.public_record()}
    approval = make_operator_approval(
        now=NOW,
        expires_at=NOW.replace(minute=10, microsecond=0),
        operator_id="operator-regtest-v0545",
        approval_id="approval-regtest-v0545-0001",
        transaction=transaction,
        operator_key=operator_key,
    )
    bundle = build_execution_bundle(
        now=NOW,
        evidence=evidence,
        authority_key=key,
        operator_approval=approval,
        operator_keyring=keyring,
        transaction=transaction,
    )
    path = (tmp_path / "v0545.sqlite3") if tmp_path else None
    store = ExecutionAuthorizationStore(path, bootstrap=True, clock=clock) if path else None
    return clock, key, keyring, evidence, transaction, approval, bundle, store, signer_key


def _reserve_process(database: str, bundle: dict, keyring: dict, request_id: str, barrier, result_queue) -> None:
    try:
        store = ExecutionAuthorizationStore(database, clock=InjectedClock.at(NOW))
        try:
            barrier.wait(timeout=30)
            result = store.reserve(
                request_id=request_id,
                bundle=bundle,
                keyring=keyring,
                expected_signer_identity=bundle["binding"]["signer_identity"],
                expected_engine_id=bundle["binding"]["engine_id"],
                expected_executor_id=bundle["binding"]["single_executor_id"],
                current_fence=bundle["binding"]["fence_token"],
            )
            result_queue.put(("ok", request_id, result["replayed"], result["status"]))
        finally:
            store.close()
    except ExecutionAuthorizationError as error:
        result_queue.put(("error", request_id, error.code))
    except Exception as error:  # pragma: no cover - process diagnostics
        result_queue.put(("worker_error", request_id, type(error).__name__, str(error)))


def _claim_process(database: str, bundle: dict, keyring: dict, request_id: str, barrier, result_queue) -> None:
    try:
        store = ExecutionAuthorizationStore(database, clock=InjectedClock.at(NOW))
        try:
            barrier.wait(timeout=30)
            result = store.authorize_for_signing(
                cashout_id=bundle["binding"]["cashout_id"],
                bundle=bundle,
                request_id=request_id,
                keyring=keyring,
                expected_signer_identity=bundle["binding"]["signer_identity"],
                expected_engine_id=bundle["binding"]["engine_id"],
                expected_executor_id=bundle["binding"]["single_executor_id"],
                current_fence=bundle["binding"]["fence_token"],
            )
            result_queue.put(("ok", request_id, result["status"], result["signing_performed"]))
        finally:
            store.close()
    except ExecutionAuthorizationError as error:
        result_queue.put(("error", request_id, error.code))
    except Exception as error:  # pragma: no cover - process diagnostics
        result_queue.put(("worker_error", request_id, type(error).__name__, str(error)))


def test_real_regtest_transaction_fixture_is_bound_exactly():
    _clock, key, keyring, evidence, transaction, _approval, bundle, _store, _signer_key = _fixture()
    verify_execution_bundle(
        bundle,
        keyring=keyring,
        now=NOW,
        expected_signer_identity=transaction["signer_identity"],
        expected_engine_id=transaction["engine_id"],
        expected_executor_id=transaction["single_executor_id"],
        current_fence=1,
    )
    assert bundle["profile"] == PROFILE
    assert bundle["authority_id"] == AUTHORITY_ID
    assert bundle["binding"]["prepared_psbt_sha256"] == PSBT_DIGEST
    assert bundle["binding"]["unsigned_transaction_sha256"] == UNSIGNED_DIGEST
    assert bundle["binding"]["unsigned_txid"] == UNSIGNED_TXID
    assert bundle["binding"]["input_outpoint"] == {"txid": INPUT_TXID, "vout": 0}
    assert bundle["binding"]["destination_address"] == DESTINATION
    assert bundle["binding"]["destination_script_hex"] == _segwit_script_hex(DESTINATION)
    assert bundle["binding"]["change_script_hex"] == _segwit_script_hex(CHANGE_ADDRESS)
    assert bundle["binding"]["payout_sat"] == 125000
    assert bundle["binding"]["change_amount_sat"] == 874500
    assert bundle["binding"]["fee_sat"] == 500
    assert bundle["binding"]["input_confirmations"] == 6
    assert bundle["binding"]["max_fee_sat"] == 500
    assert evidence["confirmed_reserve_sat"] == 1000000
    assert evidence["protected_earn_reserve_sat"] == 999599154
    assert evidence["protected_earn_reserve_delta_sat"] == 0
    assert key.private_key is not None


def test_tampered_transaction_digest_and_outer_binding_fail_closed():
    _clock, _key, keyring, _evidence, transaction, _approval, bundle, _store, _signer_key = _fixture()
    tampered = copy.deepcopy(bundle)
    tampered["binding"]["prepared_psbt_sha256"] = "sha256:" + "1" * 64
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(tampered, keyring=keyring, now=NOW, expected_engine_id=transaction["engine_id"])
    assert error.value.code == "BINDING_HASH_MISMATCH"

    tampered = copy.deepcopy(bundle)
    tampered["execution_grant"]["grant_id"] = "execution-grant-tampered"
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(tampered, keyring=keyring, now=NOW)
    assert error.value.code == "GRANT_HASH_MISMATCH"


def test_unsigned_outer_expiry_and_approval_mutations_fail_closed():
    _clock, _key, keyring, _evidence, transaction, _approval, bundle, _store, _signer_key = _fixture()
    tampered = copy.deepcopy(bundle)
    tampered["binding"]["grant_expires_at"] = "2026-12-04T12:05:00Z"
    binding = tampered["binding"]
    transaction_fields = {key: binding[key] for key in (
        "cashout_id", "authorization_ref", "network", "destination_address", "destination_script_hex", "change_address",
        "change_script_hex", "payout_sat", "input_amount_sat", "input_confirmations", "change_amount_sat", "fee_sat",
        "max_fee_sat", "fee_policy_id", "prepared_psbt_sha256", "unsigned_transaction_sha256",
        "unsigned_txid", "input_outpoint", "signer_identity", "signer_key_id", "reserve_domain",
        "lease_id", "fence_token", "engine_id", "single_executor_id", "reserve_evidence_hash",
        "reserve_snapshot_hash",
    )}
    binding["binding_hash"] = binding_hash_v0545(
        transaction_fields,
        terms_hash=binding["terms_hash"],
        approval_hash=binding["operator_approval_hash"],
        grant_expires_at=binding["grant_expires_at"],
        lease_expires_at=binding["lease_expires_at"],
    )
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(tampered, keyring=keyring, now=NOW)
    assert error.value.code == "GRANT_EXPIRY_MISMATCH"

    tampered = copy.deepcopy(bundle)
    tampered["binding"]["lease_expires_at"] = "2026-12-04T12:06:00Z"
    binding = tampered["binding"]
    transaction_fields = {key: binding[key] for key in transaction_fields}
    binding["binding_hash"] = binding_hash_v0545(
        transaction_fields,
        terms_hash=binding["terms_hash"],
        approval_hash=binding["operator_approval_hash"],
        grant_expires_at=binding["grant_expires_at"],
        lease_expires_at=binding["lease_expires_at"],
    )
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(tampered, keyring=keyring, now=NOW)
    assert error.value.code == "LEASE_EXPIRY_MISMATCH"

    tampered = copy.deepcopy(bundle)
    tampered["operator_approval"]["operator_id"] = "different-operator"
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(tampered, keyring=keyring, now=NOW)
    assert error.value.code == "OPERATOR_APPROVAL_HASH_MISMATCH"

    tampered = copy.deepcopy(bundle)
    tampered["execution_grant"]["expires_at"] = "2026-12-04T12:05:00Z"
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(tampered, keyring=keyring, now=NOW)
    assert error.value.code == "GRANT_HASH_MISMATCH"


def test_wrong_key_network_signer_and_fence_are_rejected():
    _clock, _key, keyring, _evidence, transaction, _approval, bundle, _store, _signer_key = _fixture()
    wrong_key = AuthorityKey.generate("wrong-key")
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(bundle, keyring={wrong_key.key_id: wrong_key.public_record()}, now=NOW)
    assert error.value.code == "UNKNOWN_AUTHORITY_KEY"
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(bundle, keyring=keyring, now=NOW, expected_signer_identity="other-signer")
    assert error.value.code == "SIGNER_IDENTITY_MISMATCH"
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(bundle, keyring=keyring, now=NOW, current_fence=2)
    assert error.value.code == "STALE_FENCE"
    wrong_network = copy.deepcopy(bundle)
    wrong_network["network"] = "mainnet"
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(wrong_network, keyring=keyring, now=NOW)
    assert error.value.code == "UNSUPPORTED_EXECUTION_PROFILE"


def test_expiry_boundary_and_revoked_key_are_not_authorized():
    _clock, _key, keyring, _evidence, transaction, _approval, bundle, _store, _signer_key = _fixture()
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(bundle, keyring=keyring, now=datetime(2026, 12, 4, 12, 2, tzinfo=timezone.utc))
    assert error.value.code == "AUTHORIZATION_EXPIRED"
    revoked = dict(keyring)
    revoked[KEY_ID] = dict(keyring[KEY_ID], status="revoked")
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(bundle, keyring=revoked, now=NOW)
    assert error.value.code == "AUTHORITY_KEY_NOT_VALID"
    revoked_signer = dict(keyring)
    revoked_signer[transaction["signer_key_id"]] = dict(keyring[transaction["signer_key_id"]], status="revoked")
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_execution_bundle(bundle, keyring=revoked_signer, now=NOW)
    assert error.value.code == "AUTHORITY_KEY_NOT_VALID"


def test_operator_approval_is_required_and_binds_transaction():
    clock = InjectedClock.at(NOW)
    key = AuthorityKey.generate(KEY_ID)
    evidence = build_regtest_evidence_v0545(now=NOW, tip_height=131, tip_hash=TIP_HASH,
                                            confirmed_reserve_sat=1000000, payout_sat=125000,
                                            max_fee_buffer_sat=500, protected_earn_reserve_sat=999599154)
    transaction = _transaction(evidence)
    operator_key = AuthorityKey.generate(OPERATOR_KEY_ID + "-second")
    keyring = {key.key_id: key.public_record(), operator_key.key_id: operator_key.public_record()}
    with pytest.raises(ExecutionAuthorizationError) as error:
        make_operator_approval(now=NOW, expires_at=NOW, operator_id="operator", approval_id="approval", transaction=transaction, operator_key=operator_key, decision="rejected")
    assert error.value.code == "OPERATOR_APPROVAL_REQUIRED"
    approval = make_operator_approval(now=NOW, expires_at=NOW.replace(minute=10), operator_id="operator", approval_id="approval", transaction=transaction, operator_key=operator_key)
    approval["payout_sat"] = 125001
    with pytest.raises(ExecutionAuthorizationError) as error:
        build_execution_bundle(now=NOW, evidence=evidence, authority_key=key, operator_approval=approval, operator_keyring=keyring, transaction=transaction)
    assert error.value.code == "OPERATOR_APPROVAL_HASH_MISMATCH"
    assert clock.now() == NOW


def test_reserve_evidence_fee_coverage_is_explicit():
    _clock, key, keyring, evidence, transaction, approval, _bundle, _store, _signer_key = _fixture()
    insufficient = dict(evidence, confirmed_reserve_sat=125499)
    insufficient["reserve_snapshot_hash"] = __import__(
        "tests.fixtures.btc_execution_authorization_v0545", fromlist=["reserve_snapshot_hash"]
    ).reserve_snapshot_hash(insufficient)
    insufficient["evidence_hash"] = __import__(
        "tests.fixtures.btc_execution_authorization_v0545", fromlist=["reserve_evidence_hash"]
    ).reserve_evidence_hash(insufficient)
    with pytest.raises(ExecutionAuthorizationError) as error:
        build_execution_bundle(now=NOW, evidence=insufficient, authority_key=key, operator_approval=approval, operator_keyring=keyring, transaction=transaction)
    assert error.value.code == "RESERVE_NOT_COVERED"


def test_atomic_reservation_is_idempotent_and_checkpoint_advances_once(tmp_path: Path):
    _clock, _key, keyring, _evidence, transaction, _approval, bundle, store, _signer_key = _fixture(tmp_path)
    with pytest.raises(ExecutionAuthorizationError) as error:
        store.authorize_for_signing(cashout_id=transaction["cashout_id"], bundle=bundle, keyring=keyring,
                                    request_id="sign-attempt-1",
                                    expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                                    expected_executor_id=transaction["single_executor_id"], current_fence=1)
    assert error.value.code == "RESERVATION_NOT_FOUND"
    first = store.reserve(request_id="reserve-1", bundle=bundle, keyring=keyring,
                          expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                          expected_executor_id=transaction["single_executor_id"], current_fence=1)
    replay = store.reserve(request_id="reserve-1", bundle=bundle, keyring=keyring,
                           expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                           expected_executor_id=transaction["single_executor_id"], current_fence=1)
    assert first["replayed"] is False
    assert replay["replayed"] is True
    conflicting_replay = copy.deepcopy(bundle)
    conflicting_replay["binding"]["prepared_psbt_sha256"] = "sha256:" + "8" * 64
    with pytest.raises(ExecutionAuthorizationError) as error:
        store.reserve(request_id="reserve-1", bundle=conflicting_replay, keyring=keyring,
                      expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                      expected_executor_id=transaction["single_executor_id"], current_fence=1)
    assert error.value.code == "REQUEST_REPLAY_CONFLICT"
    assert store.checkpoint()["checkpoint_sequence"] == 1
    preflight = store.authorize_for_signing(cashout_id=transaction["cashout_id"], bundle=bundle, keyring=keyring,
                                            request_id="sign-attempt-1",
                                            expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                                            expected_executor_id=transaction["single_executor_id"], current_fence=1)
    assert preflight["status"] == "signing_started"
    assert preflight["signing_performed"] is False
    with pytest.raises(ExecutionAuthorizationError) as error:
        store.authorize_for_signing(cashout_id=transaction["cashout_id"], bundle=bundle, keyring=keyring,
                                    request_id="sign-attempt-1",
                                    expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                                    expected_executor_id=transaction["single_executor_id"], current_fence=1)
    assert error.value.code == "SIGNING_ATTEMPT_REPLAYED"
    with pytest.raises(ExecutionAuthorizationError) as error:
        store.authorize_for_signing(cashout_id=transaction["cashout_id"], bundle=bundle, keyring=keyring,
                                    request_id="sign-attempt-2",
                                    expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                                    expected_executor_id=transaction["single_executor_id"], current_fence=1)
    assert error.value.code == "SIGNING_ATTEMPT_ALREADY_CLAIMED"
    assert store.checkpoint()["checkpoint_sequence"] == 2
    store.close()


def test_conflicting_reservations_have_one_winner(tmp_path: Path):
    _clock, key, keyring, evidence, transaction, _approval, first_bundle, store, _signer_key = _fixture(tmp_path)
    second_tx = dict(transaction, cashout_id="cashout-regtest-v0545-0002", authorization_ref="auth-regtest-v0545-0002")
    operator_key = AuthorityKey.generate(OPERATOR_KEY_ID + "-second")
    keyring[operator_key.key_id] = operator_key.public_record()
    second_approval = make_operator_approval(now=NOW, expires_at=NOW.replace(minute=10), operator_id="operator-regtest-v0545", approval_id="approval-regtest-v0545-0002", transaction=second_tx, operator_key=operator_key)
    second_bundle = build_execution_bundle(now=NOW, evidence=evidence, authority_key=key, operator_approval=second_approval, operator_keyring=keyring, transaction=second_tx, grant_id="execution-grant-regtest-v0545-0002")

    def request(candidate, request_id):
        try:
            return ("ok", store.reserve(request_id=request_id, bundle=candidate, keyring=keyring,
                                         expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                                         expected_executor_id=transaction["single_executor_id"], current_fence=1))
        except ExecutionAuthorizationError as error:
            return ("error", error.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda item: request(*item), ((first_bundle, "r-first"), (second_bundle, "r-second"))))
    assert sum(result[0] == "ok" for result in results) == 1
    assert sum(result == ("error", "INPUT_OUTPOINT_ALREADY_RESERVED") for result in results) == 1
    assert store.checkpoint()["checkpoint_sequence"] == 1
    store.close()


def test_independent_process_reservation_race_has_one_outpoint_winner(tmp_path: Path):
    context = multiprocessing.get_context("spawn")
    for iteration in range(5):
        trial_dir = tmp_path / f"reservation-race-{iteration}"
        _clock, authority_key, keyring, evidence, transaction, _approval, first_bundle, store, _signer_key = _fixture(trial_dir)
        second_tx = _transaction(evidence, cashout_id=f"cashout-regtest-v0545-conflict-{iteration}")
        second_tx["authorization_ref"] = f"auth-regtest-v0545-conflict-{iteration}"
        second_operator_key = AuthorityKey.generate(f"operator-regtest-v0545-conflict-{iteration}")
        competing_keyring = dict(keyring)
        competing_keyring[second_operator_key.key_id] = second_operator_key.public_record()
        second_approval = make_operator_approval(
            now=NOW,
            expires_at=NOW.replace(minute=10),
            operator_id=f"operator-regtest-v0545-conflict-{iteration}",
            approval_id=f"approval-regtest-v0545-conflict-{iteration}",
            transaction=second_tx,
            operator_key=second_operator_key,
        )
        second_bundle = build_execution_bundle(
            now=NOW,
            evidence=evidence,
            authority_key=authority_key,
            operator_approval=second_approval,
            operator_keyring=competing_keyring,
            transaction=second_tx,
            grant_id=f"execution-grant-regtest-v0545-conflict-{iteration}",
        )
        database = str(store.path)
        store.close()

        queue = context.Queue()
        barrier = context.Barrier(3)
        candidates = (first_bundle, second_bundle)
        processes = [
            context.Process(
                target=_reserve_process,
                args=(database, candidates[worker], competing_keyring, f"reserve-process-{iteration}-{worker}", barrier, queue),
            )
            for worker in range(2)
        ]
        started = []
        try:
            for process in processes:
                process.start()
                started.append(process)
            barrier.wait(timeout=30)
            results = [queue.get(timeout=45) for _ in processes]
            for process in started:
                process.join(timeout=45)
            assert all(process.exitcode == 0 for process in started), results
            winners = [result for result in results if result[0] == "ok"]
            rejects = [result for result in results if result[0] == "error"]
            assert len(winners) == 1, results
            assert winners[0][2:] == (False, "reserved"), results
            assert len(rejects) == 1, results
            assert rejects[0][2] in {"INPUT_OUTPOINT_ALREADY_RESERVED", "AUTHORITY_ANCHOR_LAG"}, results

            persisted = ExecutionAuthorizationStore(database, clock=InjectedClock.at(NOW))
            try:
                assert persisted.checkpoint()["checkpoint_sequence"] == 1
                assert persisted.db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0] == 1
                assert persisted.db.execute("SELECT COUNT(*) FROM requests WHERE operation='reserve'").fetchone()[0] == 1
            finally:
                persisted.close()
        finally:
            for process in processes:
                if process.pid is not None:
                    if process.is_alive():
                        process.terminate()
                    process.join(timeout=10)
            queue.close()
            queue.join_thread()


def test_independent_process_signing_claim_has_one_durable_winner(tmp_path: Path):
    context = multiprocessing.get_context("spawn")
    for iteration in range(5):
        trial_dir = tmp_path / f"signing-claim-race-{iteration}"
        _clock, _key, keyring, _evidence, transaction, _approval, bundle, store, _signer_key = _fixture(trial_dir)
        store.reserve(
            request_id=f"reserve-for-claim-race-{iteration}",
            bundle=bundle,
            keyring=keyring,
            expected_signer_identity=transaction["signer_identity"],
            expected_engine_id=transaction["engine_id"],
            expected_executor_id=transaction["single_executor_id"],
            current_fence=1,
        )
        database = str(store.path)
        store.close()

        queue = context.Queue()
        barrier = context.Barrier(3)
        processes = [
            context.Process(
                target=_claim_process,
                args=(database, bundle, keyring, f"sign-process-{iteration}-{worker}", barrier, queue),
            )
            for worker in range(2)
        ]
        started = []
        try:
            for process in processes:
                process.start()
                started.append(process)
            barrier.wait(timeout=30)
            results = [queue.get(timeout=45) for _ in processes]
            for process in started:
                process.join(timeout=45)
            assert all(process.exitcode == 0 for process in started), results
            winners = [result for result in results if result[0] == "ok"]
            rejects = [result for result in results if result[0] == "error"]
            assert len(winners) == 1, results
            assert winners[0][2:] == ("signing_started", False), results
            assert len(rejects) == 1, results
            assert rejects[0][2] in {"SIGNING_ATTEMPT_ALREADY_CLAIMED", "AUTHORITY_ANCHOR_LAG"}, results

            persisted = ExecutionAuthorizationStore(database, clock=InjectedClock.at(NOW))
            try:
                assert persisted.checkpoint()["checkpoint_sequence"] == 2
                reservation = persisted.get_reservation(transaction["cashout_id"])
                assert reservation["status"] == "signing_started"
                assert persisted.db.execute("SELECT COUNT(*) FROM requests WHERE operation='begin_signing'").fetchone()[0] == 1
            finally:
                persisted.close()
        finally:
            for process in processes:
                if process.pid is not None:
                    if process.is_alive():
                        process.terminate()
                    process.join(timeout=10)
            queue.close()
            queue.join_thread()


def test_restart_persistence_lost_response_and_old_journal_rollback(tmp_path: Path):
    _clock, _key, keyring, _evidence, transaction, _approval, bundle, store, _signer_key = _fixture(tmp_path)
    backup = tmp_path / "before-reservation.sqlite3"
    destination = sqlite3.connect(backup)
    store.db.backup(destination)
    destination.close()
    store.reserve(request_id="lost-response", bundle=bundle, keyring=keyring,
                  expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                  expected_executor_id=transaction["single_executor_id"], current_fence=1)
    store.close()
    restarted = ExecutionAuthorizationStore(tmp_path / "v0545.sqlite3", clock=InjectedClock.at(NOW))
    replay = restarted.reserve(request_id="lost-response", bundle=bundle, keyring=keyring,
                               expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                               expected_executor_id=transaction["single_executor_id"], current_fence=1)
    assert replay["replayed"] is True
    restarted.close()
    current = tmp_path / "v0545.sqlite3"
    for suffix in ("", "-wal", "-shm"):
        candidate = Path(str(current) + suffix)
        if candidate.exists():
            candidate.unlink()
    shutil.copy2(backup, current)
    with pytest.raises(ExecutionAuthorizationError) as error:
        ExecutionAuthorizationStore(current, clock=InjectedClock.at(NOW))
    assert error.value.code == "AUTHORITY_ROLLBACK_DETECTED"


def test_revocation_blocks_receipts_and_settlement(tmp_path: Path):
    _clock, _key, keyring, _evidence, transaction, _approval, bundle, store, signer_key = _fixture(tmp_path)
    store.reserve(request_id="reserve-revoke", bundle=bundle, keyring=keyring,
                  expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                  expected_executor_id=transaction["single_executor_id"], current_fence=1)
    store.revoke(cashout_id=transaction["cashout_id"], request_id="revoke-1", reason="operator review")
    with pytest.raises(ExecutionAuthorizationError) as error:
        store.reserve(request_id="reserve-revoke", bundle=bundle, keyring=keyring,
                      expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                      expected_executor_id=transaction["single_executor_id"], current_fence=1)
    assert error.value.code == "AUTHORIZATION_REVOKED"
    receipt = make_execution_receipt(bundle=bundle, event_id="receipt-revoked", receipt_id="receipt-revoked", event_state="execution_receipt", now=NOW, signer_key=signer_key, txid=UNSIGNED_TXID, raw_tx_sha256="sha256:" + "3" * 64)
    with pytest.raises(ExecutionAuthorizationError) as error:
        store.append_settlement_event(receipt, keyring=keyring, bundle=bundle)
    assert error.value.code == "INVALID_SETTLEMENT_TRANSITION"
    store.close()


def test_signed_receipt_and_settlement_replay_are_idempotent(tmp_path: Path):
    _clock, key, keyring, _evidence, transaction, _approval, bundle, store, signer_key = _fixture(tmp_path)
    store.reserve(request_id="reserve-settle", bundle=bundle, keyring=keyring,
                  expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                  expected_executor_id=transaction["single_executor_id"], current_fence=1)
    store.authorize_for_signing(cashout_id=transaction["cashout_id"], bundle=bundle, keyring=keyring,
                                request_id="sign-settle", expected_signer_identity=transaction["signer_identity"],
                                expected_engine_id=transaction["engine_id"], expected_executor_id=transaction["single_executor_id"],
                                current_fence=1)
    receipt = make_execution_receipt(bundle=bundle, event_id="receipt-1", receipt_id="receipt-1", event_state="execution_receipt", now=NOW, signer_key=signer_key, txid=UNSIGNED_TXID, raw_tx_sha256="sha256:" + "3" * 64)
    verify_execution_receipt(receipt, keyring=keyring, now=NOW, bundle=bundle)
    first = store.append_settlement_event(receipt, keyring=keyring, bundle=bundle)
    replay = store.append_settlement_event(receipt, keyring=keyring, bundle=bundle)
    assert first["status"] == "execution_receipt"
    assert replay["replayed"] is True
    event = make_settlement_event(bundle=bundle, event_id="settlement-1", receipt_id="receipt-1", event_state="broadcast", event_version=1, now=NOW, authority_key=key, txid=UNSIGNED_TXID, raw_tx_sha256="sha256:" + "3" * 64)
    broadcast = store.append_settlement_event(event, keyring=keyring, bundle=bundle)
    assert broadcast["status"] == "broadcast"
    conflicted_event = make_settlement_event(bundle=bundle, event_id="settlement-1", receipt_id="other-receipt", event_state="broadcast", event_version=1, now=NOW, authority_key=key, txid=UNSIGNED_TXID, raw_tx_sha256="sha256:" + "3" * 64)
    with pytest.raises(ExecutionAuthorizationError) as error:
        store.append_settlement_event(conflicted_event, keyring=keyring, bundle=bundle)
    assert error.value.code == "SETTLEMENT_REPLAY_CONFLICT"
    wrong_version = make_settlement_event(bundle=bundle, event_id="settlement-version-conflict", receipt_id="receipt-1", event_state="confirmed", event_version=1, now=NOW, authority_key=key, txid=UNSIGNED_TXID, raw_tx_sha256="sha256:" + "3" * 64, block_hash="4" * 64, block_height=126, confirmations=6, observed_tip_hash=TIP_HASH, observed_tip_height=131)
    with pytest.raises(ExecutionAuthorizationError) as error:
        store.append_settlement_event(wrong_version, keyring=keyring, bundle=bundle)
    assert error.value.code == "SETTLEMENT_VERSION_CONFLICT"
    confirmed = make_settlement_event(bundle=bundle, event_id="settlement-2", receipt_id="receipt-1", event_state="confirmed", event_version=2, now=NOW, authority_key=key, txid=UNSIGNED_TXID, raw_tx_sha256="sha256:" + "3" * 64, block_hash="4" * 64, block_height=126, confirmations=6, observed_tip_hash=TIP_HASH, observed_tip_height=131)
    assert store.append_settlement_event(confirmed, keyring=keyring, bundle=bundle)["status"] == "confirmed"
    assert store.checkpoint()["checkpoint_sequence"] == 5
    store.close()


def test_crash_after_reservation_commit_before_anchor_fails_closed(tmp_path: Path):
    _clock, _key, keyring, _evidence, transaction, _approval, bundle, store, _signer_key = _fixture(tmp_path)
    store._write_anchor = lambda _state: (_ for _ in ()).throw(OSError("simulated crash before anchor replace"))
    with pytest.raises(OSError):
        store.reserve(request_id="anchor-crash", bundle=bundle, keyring=keyring,
                      expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                      expected_executor_id=transaction["single_executor_id"], current_fence=1)
    store.close()
    with pytest.raises(ExecutionAuthorizationError) as error:
        ExecutionAuthorizationStore(tmp_path / "v0545.sqlite3", clock=InjectedClock.at(NOW))
    assert error.value.code == "AUTHORITY_ANCHOR_LAG"


def test_signing_intent_survives_restart_and_cannot_be_claimed_twice(tmp_path: Path):
    _clock, _key, keyring, _evidence, transaction, _approval, bundle, store, _signer_key = _fixture(tmp_path)
    store.reserve(request_id="reserve-sign-restart", bundle=bundle, keyring=keyring,
                  expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                  expected_executor_id=transaction["single_executor_id"], current_fence=1)
    attempt = store.authorize_for_signing(cashout_id=transaction["cashout_id"], bundle=bundle, keyring=keyring,
                                          request_id="sign-intent-1", expected_signer_identity=transaction["signer_identity"],
                                          expected_engine_id=transaction["engine_id"], expected_executor_id=transaction["single_executor_id"],
                                          current_fence=1)
    assert attempt["status"] == "signing_started"
    store.close()
    restarted = ExecutionAuthorizationStore(tmp_path / "v0545.sqlite3", clock=InjectedClock.at(NOW))
    assert restarted.get_reservation(transaction["cashout_id"])["status"] == "signing_started"
    with pytest.raises(ExecutionAuthorizationError) as error:
        restarted.authorize_for_signing(cashout_id=transaction["cashout_id"], bundle=bundle, keyring=keyring,
                                        request_id="sign-intent-1", expected_signer_identity=transaction["signer_identity"],
                                        expected_engine_id=transaction["engine_id"], expected_executor_id=transaction["single_executor_id"],
                                        current_fence=1)
    assert error.value.code == "SIGNING_ATTEMPT_REPLAYED"
    with pytest.raises(ExecutionAuthorizationError) as error:
        restarted.authorize_for_signing(cashout_id=transaction["cashout_id"], bundle=bundle, keyring=keyring,
                                        request_id="sign-intent-2", expected_signer_identity=transaction["signer_identity"],
                                        expected_engine_id=transaction["engine_id"], expected_executor_id=transaction["single_executor_id"],
                                        current_fence=1)
    assert error.value.code == "SIGNING_ATTEMPT_ALREADY_CLAIMED"
    restarted.close()


def test_expired_cached_reservation_cannot_be_replayed_for_execution(tmp_path: Path):
    clock, _key, keyring, _evidence, transaction, _approval, bundle, store, _signer_key = _fixture(tmp_path)
    store.reserve(request_id="reserve-expiry", bundle=bundle, keyring=keyring,
                  expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                  expected_executor_id=transaction["single_executor_id"], current_fence=1)
    clock = clock.advance(120)
    store.clock = clock
    with pytest.raises(ExecutionAuthorizationError) as error:
        store.reserve(request_id="reserve-expiry", bundle=bundle, keyring=keyring,
                      expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                      expected_executor_id=transaction["single_executor_id"], current_fence=1)
    assert error.value.code == "AUTHORIZATION_EXPIRED"
    store.close()


def test_accepted_receipt_can_be_replayed_after_receipt_expiry(tmp_path: Path):
    clock, _key, keyring, _evidence, transaction, _approval, bundle, store, signer_key = _fixture(tmp_path)
    store.reserve(request_id="reserve-receipt-expiry", bundle=bundle, keyring=keyring,
                  expected_signer_identity=transaction["signer_identity"], expected_engine_id=transaction["engine_id"],
                  expected_executor_id=transaction["single_executor_id"], current_fence=1)
    store.authorize_for_signing(cashout_id=transaction["cashout_id"], bundle=bundle, keyring=keyring,
                                request_id="sign-receipt-expiry", expected_signer_identity=transaction["signer_identity"],
                                expected_engine_id=transaction["engine_id"], expected_executor_id=transaction["single_executor_id"],
                                current_fence=1)
    receipt = make_execution_receipt(bundle=bundle, event_id="receipt-expiring", receipt_id="receipt-expiring",
                                     event_state="execution_receipt", now=NOW, signer_key=signer_key,
                                     txid=UNSIGNED_TXID, raw_tx_sha256="sha256:" + "3" * 64, expires_seconds=1)
    assert store.append_settlement_event(receipt, keyring=keyring, bundle=bundle)["status"] == "execution_receipt"
    store.clock = clock.advance(2)
    replay = store.append_settlement_event(receipt, keyring=keyring, bundle=bundle)
    assert replay["replayed"] is True
    store.close()


def test_operator_signature_and_immutable_earn_reserve_baseline_are_checked():
    _clock, key, keyring, evidence, transaction, approval, _bundle, _store, _signer_key = _fixture()
    bad_approval = copy.deepcopy(approval)
    bad_approval["approval_signature"] = "A" * len(bad_approval["approval_signature"])
    with pytest.raises(ExecutionAuthorizationError) as error:
        build_execution_bundle(now=NOW, evidence=evidence, authority_key=key, operator_approval=bad_approval,
                               operator_keyring=keyring, transaction=transaction)
    assert error.value.code == "INVALID_OPERATOR_APPROVAL_SIGNATURE"
    bad_evidence = dict(evidence, protected_earn_reserve_sat=999599153)
    with pytest.raises(ExecutionAuthorizationError) as error:
        build_execution_bundle(now=NOW, evidence=bad_evidence, authority_key=key, operator_approval=approval,
                               operator_keyring=keyring, transaction=transaction)
    assert error.value.code == "EARN_RESERVE_BASELINE_MISMATCH"


def test_historical_contracts_are_untouched():
    old_schema = json.loads((ROOT / "docs/schemas/earn-btc-authorization-service-v0.5.3.0-regtest.json").read_text())
    assert old_schema["properties"]["profile"]["const"] == "earn-btc-authorization-service-v0.5.3.0-regtest"
    assert not (ROOT / "tests/fixtures/btc_authorization_service_v053.py").read_text().count("v0.5.4.5")


def test_schema_and_published_vector_verify_with_format_checker():
    schema_path = ROOT / "docs/schemas/earn-btc-execution-authorization-v0.5.4.5-regtest.json"
    vector_path = ROOT / "docs/examples/earn-btc-execution-authorization-v0.5.4.5-vectors.json"
    example_path = ROOT / "docs/examples/earn-btc-execution-authorization-v0.5.4.5-regtest.json"
    schema = json.loads(schema_path.read_text())
    Draft202012Validator.check_schema(schema)
    example = json.loads(example_path.read_text())
    assert list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(example)) == []
    verify_vector(vector_path)


def test_published_vector_duplicate_json_keys_are_rejected(tmp_path: Path):
    vector_path = tmp_path / "duplicate-vector.json"
    vector_path.write_text('{"profile":"one","profile":"two"}', encoding="utf-8")
    with pytest.raises(ExecutionAuthorizationError) as error:
        verify_vector(vector_path)
    assert error.value.code == "VECTOR_DUPLICATE_KEY"


def test_receipt_and_settlement_schemas_validate_signed_events():
    _clock, key, keyring, _evidence, transaction, _approval, bundle, _store, signer_key = _fixture()
    receipt = make_execution_receipt(bundle=bundle, event_id="schema-receipt", receipt_id="schema-receipt", event_state="execution_receipt", now=NOW, signer_key=signer_key, txid=UNSIGNED_TXID, raw_tx_sha256="sha256:" + "3" * 64)
    settlement = make_settlement_event(bundle=bundle, event_id="schema-broadcast", receipt_id="schema-receipt", event_state="broadcast", event_version=1, now=NOW, authority_key=key, txid=UNSIGNED_TXID, raw_tx_sha256="sha256:" + "3" * 64)
    for filename, payload in (
        ("earn-btc-execution-receipt-v0.5.4.5-regtest.json", receipt),
        ("earn-btc-settlement-event-v0.5.4.5-regtest.json", settlement),
    ):
        schema = json.loads((ROOT / "docs/schemas" / filename).read_text())
        Draft202012Validator.check_schema(schema)
        assert list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(payload)) == []


def test_reference_module_has_no_bitcoin_rpc_or_signing_command_path():
    source = (ROOT / "tests/fixtures/btc_execution_authorization_v0545.py").read_text()
    assert "bitcoin-cli" not in source
    assert "subprocess" not in source
    assert "sendrawtransaction" not in source
    assert "walletpassphrase" not in source
