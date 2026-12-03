"""Tests for the isolated fixture-only durable Regtest authority."""

from __future__ import annotations

import copy
import json
import multiprocessing
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from tests.fixtures.btc_durable_authority_v1 import (
    AUTHORITY_ID,
    AUTHORITY_KEY_ID,
    AuthorityClient,
    AuthorityClock,
    AuthorityError,
    AuthorityStore,
    verify_checkpoint_response,
    verify_lease_status_response,
)
from tests.fixtures.btc_payout_engine_v0511_dynamic import (
    DynamicRegtestAuthorizationFixture,
    InjectedClock,
    make_prepared_execution_grant,
)


ROOT = Path(__file__).parents[1]
DIGEST = "sha256:050793f6dc683e5bbb36867953757c04a0520824ddf9138bfba0171dece289f9"
LOCAL_BINDING = "sha256:f08aeb8165f9b408a24817bbb90005f2c188d82e8fae1aaf4e1145ae6fcb7f08"
UTXO = {"txid": "21207826eac8d4f0326fea09abb5a965cd0fa3072d361e1e66e969b5a4d08251", "vout": 0}
FIXTURE_TIME = "2026-12-01T15:00:00Z"


def _operator_input() -> dict:
    return {
        "network": "regtest",
        "genesis_hash": "0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206",
        "tip_height": 125,
        "tip_hash": "3f88d9e7981bbd166489e3b405597f521e2493465b9f93c0d6d8207bbdf0139f",
        "confirmed_reserve_sat": 999599154,
        "reserve_confirmations": 6,
        "required_confirmations": 6,
        "max_fee_buffer_sat": 1000,
        "observed_at": FIXTURE_TIME,
        "valid_until": "2026-12-01T15:30:00Z",
        "source": "fixture-operator-input",
        "source_evidence_hash": "sha256:befd82d012b3a04d4805920383da824f8bc94a7cd5ce37808cac22e7ad2cf687",
        "source_backup_sha256": "5bcc94eb73606343adb987a60a1d79c729d75d15ed7c904bdf562121b88af3ea",
    }


def _clock(value: str = FIXTURE_TIME) -> AuthorityClock:
    return AuthorityClock(datetime.fromisoformat(value.replace("Z", "+00:00")))


def make_binding(clock: str = FIXTURE_TIME) -> dict:
    dynamic = DynamicRegtestAuthorizationFixture.create(
        _operator_input(),
        destination_address="bcrt1qua30al0g4drzhensmavmfhqfcr08psppd7852r",
        amount_sat=125000,
        clock=InjectedClock.at(clock),
    )
    grant = dynamic.prepared_execution_authorization(DIGEST)
    return {
        "cashout_id": grant["cashout_id"],
        "authorization_ref": grant["authorization_ref"],
        "terms_hash": grant["terms_hash"],
        "prepared_grant_hash": grant["prepared_grant_hash"],
        "prepared_tx_sha256": grant["prepared_tx_sha256"],
        "local_binding_sha256": LOCAL_BINDING,
        "utxo": UTXO,
        "current_fence": grant["fence_token"],
        "lease_id": grant["lease_id"],
        "engine_id": grant["engine_id"],
        "single_executor_id": grant["single_executor_id"],
        "grant_id": grant["grant_id"],
        "grant_expires_at": grant["expires_at"],
        "lease_expires_at": grant["lease_expires_at"],
        "prepared_grant": grant,
    }


def register(store: AuthorityStore, binding: dict, request_id: str = "register-0001") -> dict:
    return store.register_authorization(binding, request_id)


def checkpoint_request(store: AuthorityStore, binding: dict, *, challenge: str = "challenge-00000001", expected_sequence: int | None = None, expected_hash: str | None = None) -> dict:
    contract = store.authority_contract()
    checkpoint = {key: binding[key] for key in ("cashout_id", "authorization_ref", "terms_hash", "prepared_grant_hash", "prepared_tx_sha256", "local_binding_sha256", "current_fence", "lease_id", "engine_id", "single_executor_id", "grant_id")}
    checkpoint["utxo"] = binding["utxo"]
    return {
        "expected_epoch": contract["epoch"],
        "expected_sequence": contract["checkpoint_sequence"] if expected_sequence is None else expected_sequence,
        "expected_checkpoint_hash": contract["checkpoint_hash"] if expected_hash is None else expected_hash,
        "checkpoint": checkpoint,
        "challenge": challenge,
    }


def test_schema_and_committed_authority_example_validate():
    schema = json.loads((ROOT / "docs/schemas/earn-btc-durable-authority-v1-regtest.json").read_text())
    example = json.loads((ROOT / "docs/examples/earn-btc-durable-authority-v1-regtest.json").read_text())
    Draft202012Validator.check_schema(schema)
    assert list(Draft202012Validator(schema, format_checker=FormatChecker()).iter_errors(example)) == []


def test_missing_storage_requires_explicit_bootstrap_and_restart_persists(tmp_path: Path):
    database = tmp_path / "authority.sqlite3"
    with pytest.raises(AuthorityError) as missing:
        AuthorityStore(database, clock=_clock())
    assert missing.value.code == "AUTHORITY_STORAGE_MISSING"
    first = AuthorityStore(database, bootstrap=True, clock=_clock())
    assert first.authority_contract()["authority_id"] == AUTHORITY_ID
    binding = make_binding()
    register(first, binding)
    first.compare_and_swap_checkpoint(checkpoint_request(first, binding), "cas-0001")
    first.close()
    restarted = AuthorityStore(database, clock=_clock())
    contract = restarted.authority_contract()
    assert contract["checkpoint_sequence"] == 1
    assert contract["authority_key_id"] == AUTHORITY_KEY_ID


def test_checkpoint_response_and_lease_status_are_signed_and_challenge_bound(tmp_path: Path):
    store = AuthorityStore(tmp_path / "authority.sqlite3", bootstrap=True, clock=_clock())
    binding = make_binding()
    register(store, binding)
    response = store.current_checkpoint("fresh-checkpoint-challenge")
    verify_checkpoint_response(response, challenge="fresh-checkpoint-challenge", now=FIXTURE_TIME)
    lease = store.lease_status(binding["cashout_id"], "fresh-lease-challenge")
    verify_lease_status_response(lease, challenge="fresh-lease-challenge", now=FIXTURE_TIME)
    with pytest.raises(AuthorityError) as mismatch:
        verify_checkpoint_response(response, challenge="another-challenge", now=FIXTURE_TIME)
    assert mismatch.value.code == "CHECKPOINT_CHALLENGE_MISMATCH"


def test_lease_status_requires_both_signed_expiries_and_treats_boundaries_as_expired(tmp_path: Path):
    store = AuthorityStore(tmp_path / "authority.sqlite3", bootstrap=True, clock=_clock())
    binding = make_binding()
    register(store, binding)

    store.clock = _clock("2026-12-01T15:01:29Z")
    active = store.lease_status(binding["cashout_id"], "expiry-active-challenge")
    assert active["lease_status"] == "active"
    verify_lease_status_response(active, challenge="expiry-active-challenge", now="2026-12-01T15:01:29Z")

    store.clock = _clock("2026-12-01T15:01:30Z")
    grant_boundary = store.lease_status(binding["cashout_id"], "grant-expiry-boundary")
    assert grant_boundary["lease_status"] == "expired"
    verify_lease_status_response(grant_boundary, challenge="grant-expiry-boundary", now="2026-12-01T15:01:30Z")

    store.clock = _clock("2026-12-01T15:02:00Z")
    lease_boundary = store.lease_status(binding["cashout_id"], "lease-expiry-boundary")
    assert lease_boundary["lease_status"] == "expired"
    verify_lease_status_response(lease_boundary, challenge="lease-expiry-boundary", now="2026-12-01T15:02:00Z")


def test_revoked_status_wins_over_expiry_and_remains_signed(tmp_path: Path):
    store = AuthorityStore(tmp_path / "authority.sqlite3", bootstrap=True, clock=_clock())
    binding = make_binding()
    register(store, binding)
    store.revoke_authorization(binding["cashout_id"], "fixture revocation")
    store.clock = _clock("2026-12-01T15:02:00Z")
    status = store.lease_status(binding["cashout_id"], "revoked-after-expiry")
    assert status["lease_status"] == "revoked"
    verify_lease_status_response(status, challenge="revoked-after-expiry", now="2026-12-01T15:02:00Z")


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("grant_expires_at", "2026-12-01T15:01:29Z"),
        ("grant_expires_at", "2026-12-01T15:01:31Z"),
        ("lease_expires_at", "2026-12-01T15:01:59Z"),
        ("lease_expires_at", "2026-12-01T15:03:00Z"),
    ],
)
def test_unsigned_expiry_fields_cannot_be_manipulated(tmp_path: Path, field: str, value: str):
    store = AuthorityStore(tmp_path / "authority.sqlite3", bootstrap=True, clock=_clock())
    binding = make_binding()
    manipulated = copy.deepcopy(binding)
    manipulated[field] = value
    with pytest.raises(AuthorityError) as mismatch:
        register(store, manipulated, f"expiry-manipulation-{field}-{value}")
    assert mismatch.value.code in {"AUTHORIZATION_EXPIRY_MISMATCH", "INVALID_AUTHORIZATION"}


def test_compare_and_swap_binds_all_values_and_rejects_stale_local_restore(tmp_path: Path):
    store = AuthorityStore(tmp_path / "authority.sqlite3", bootstrap=True, clock=_clock())
    binding = make_binding()
    register(store, binding)
    request = checkpoint_request(store, binding)
    response = store.compare_and_swap_checkpoint(request, "cas-0001")
    assert response["checkpoint_state"]["prepared_tx_sha256"] == DIGEST
    assert response["checkpoint_state"]["local_binding_sha256"] == LOCAL_BINDING
    with pytest.raises(AuthorityError) as stale:
        store.compare_and_swap_checkpoint(request, "cas-restored-old-journal")
    assert stale.value.code == "STALE_CHECKPOINT"


def test_lost_response_replay_is_exact_and_restart_safe(tmp_path: Path):
    database = tmp_path / "authority.sqlite3"
    store = AuthorityStore(database, bootstrap=True, clock=_clock())
    binding = make_binding()
    register(store, binding)
    request = checkpoint_request(store, binding, challenge="lost-response-challenge")
    first = store.compare_and_swap_checkpoint(request, "cas-lost-response")
    replay = store.compare_and_swap_checkpoint(request, "cas-lost-response")
    assert replay == first
    store.close()
    restarted = AuthorityStore(database, clock=_clock())
    assert restarted.compare_and_swap_checkpoint(request, "cas-lost-response") == first


def test_lost_response_replay_is_not_fresh_execution_authorization(tmp_path: Path):
    store = AuthorityStore(tmp_path / "authority.sqlite3", bootstrap=True, clock=_clock())
    binding = make_binding()
    register(store, binding)
    request = checkpoint_request(store, binding, challenge="replay-not-fresh-challenge")
    first = store.compare_and_swap_checkpoint(request, "cas-replay-not-fresh")
    store.clock = _clock("2026-12-01T15:02:01Z")
    replay = store.compare_and_swap_checkpoint(request, "cas-replay-not-fresh")
    assert replay == first
    assert replay["issued_at"] == first["issued_at"]
    assert store.authority_contract()["checkpoint_sequence"] == 1
    with pytest.raises(AuthorityError) as expired_response:
        verify_checkpoint_response(replay, challenge="replay-not-fresh-challenge", now="2026-12-01T15:02:01Z")
    assert expired_response.value.code == "CHECKPOINT_RESPONSE_EXPIRED"


def test_stale_sequence_conflicting_binding_fence_and_revocation_fail_closed(tmp_path: Path):
    store = AuthorityStore(tmp_path / "authority.sqlite3", bootstrap=True, clock=_clock())
    binding = make_binding()
    register(store, binding)
    store.compare_and_swap_checkpoint(checkpoint_request(store, binding), "cas-0001")
    with pytest.raises(AuthorityError) as stale:
        store.compare_and_swap_checkpoint(checkpoint_request(store, binding, expected_sequence=0, expected_hash=store.authority_contract()["previous_checkpoint_hash"]), "cas-stale")
    assert stale.value.code == "STALE_CHECKPOINT"
    store.advance_fixture_fence(binding["cashout_id"], 2, "lease-regtest-fence-2")
    with pytest.raises(AuthorityError) as fence:
        store.compare_and_swap_checkpoint(checkpoint_request(store, binding), "cas-old-fence")
    assert fence.value.code in {"STALE_CHECKPOINT", "STALE_FENCE", "CHECKPOINT_BINDING_CONFLICT"}
    store.revoke_authorization(binding["cashout_id"], "fixture revocation")
    revoked_status = store.lease_status(binding["cashout_id"], "revoked-challenge")
    assert revoked_status["lease_status"] == "revoked"
    with pytest.raises(AuthorityError) as revoked_checkpoint:
        store.compare_and_swap_checkpoint(checkpoint_request(store, binding, challenge="revoked-cas-challenge"), "cas-revoked")
    assert revoked_checkpoint.value.code == "AUTHORIZATION_REVOKED"


def test_expired_authorization_is_not_refreshed_automatically_and_explicit_reauth_preserves_digest(tmp_path: Path):
    store = AuthorityStore(tmp_path / "authority.sqlite3", bootstrap=True, clock=_clock())
    binding = make_binding()
    register(store, binding)
    store.clock = _clock("2026-12-01T15:02:00Z")
    with pytest.raises(AuthorityError) as expired:
        register(store, binding, "auto-refresh-must-fail")
    assert expired.value.code == "AUTHORIZATION_EXPIRED"

    new_grant = make_prepared_execution_grant({
        "grant_id": "prepared-grant-regtest-reauthorization-0002",
        "cashout_id": binding["cashout_id"],
        "authorization_ref": binding["authorization_ref"],
        "terms_hash": binding["terms_hash"],
        "network": "regtest",
        "fence_token": 2,
        "engine_id": binding["engine_id"],
        "single_executor_id": binding["single_executor_id"],
        "lease_id": "lease-regtest-reauthorization-0002",
        "issued_at": "2026-12-01T15:02:00Z",
        "lease_expires_at": "2026-12-01T15:04:00Z",
        "expires_at": "2026-12-01T15:03:30Z",
        "prepared_tx_sha256": binding["prepared_tx_sha256"],
        "server_key_id": "earn-backend-regtest-ed25519-2026-01",
    })
    reauth = copy.deepcopy(binding)
    reauth.update({
        "prepared_grant": new_grant,
        "prepared_grant_hash": new_grant["prepared_grant_hash"],
        "current_fence": 2,
        "lease_id": new_grant["lease_id"],
        "grant_id": new_grant["grant_id"],
        "grant_expires_at": new_grant["expires_at"],
        "lease_expires_at": new_grant["lease_expires_at"],
        "mode": "reauthorize",
        "prior_grant_id": binding["grant_id"],
        "reauthorization_ref": "reauth-regtest-0002",
    })
    result = store.register_authorization(reauth, "explicit-reauthorization")
    assert result["current_fence"] == 2
    assert result["prepared_tx_sha256"] == DIGEST


def test_interrupted_commit_rolls_back_without_advancing_checkpoint(tmp_path: Path):
    store = AuthorityStore(tmp_path / "authority.sqlite3", bootstrap=True, clock=_clock())
    binding = make_binding()
    register(store, binding)
    original_key = store._key
    store._key = lambda: (_ for _ in ()).throw(AuthorityError("SIMULATED_INTERRUPTION", "fixture interruption"))
    with pytest.raises(AuthorityError) as interrupted:
        store.compare_and_swap_checkpoint(checkpoint_request(store, binding), "cas-interrupted")
    assert interrupted.value.code == "SIMULATED_INTERRUPTION"
    store._key = original_key
    assert store.authority_contract()["checkpoint_sequence"] == 0


def _independent_cas_worker(database: str, request: dict, request_id: str, start_event, queue) -> None:
    try:
        # The event is created by the same spawn context as the child processes.
        # This keeps the race real while avoiding fork-only state inheritance.
        if not start_event.wait(timeout=10):
            raise RuntimeError("concurrency start barrier timed out")
        store = AuthorityStore(database, clock=_clock())
        try:
            result = store.compare_and_swap_checkpoint(request, request_id)
        finally:
            store.close()
        queue.put((request_id, "ok", result["checkpoint_sequence"]))
    except AuthorityError as exc:
        queue.put((request_id, "error", exc.code))
    except Exception as exc:  # surface worker failures without hiding them in exit status
        queue.put((request_id, "worker_error", type(exc).__name__, str(exc)))


def _stop_processes(processes) -> None:
    for process in processes:
        if process.is_alive():
            process.terminate()
    for process in processes:
        process.join(timeout=10)


def _close_queue(queue) -> None:
    queue.close()
    queue.join_thread()


def test_concurrent_independent_processes_have_one_cas_winner(tmp_path: Path):
    database = tmp_path / "authority.sqlite3"
    store = AuthorityStore(database, bootstrap=True, clock=_clock())
    binding = make_binding()
    register(store, binding)
    request = checkpoint_request(store, binding, challenge="concurrent-cas-challenge")
    store.close()
    context = multiprocessing.get_context("spawn")
    start_event = context.Event()
    queue = context.Queue()
    processes = [
        context.Process(
            target=_independent_cas_worker,
            args=(str(database), request, f"cas-process-{index}", start_event, queue),
            name=f"durable-authority-cas-{index}",
        )
        for index in (1, 2)
    ]
    try:
        for process in processes:
            process.start()
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not all(process.is_alive() for process in processes):
            time.sleep(0.01)
        assert all(process.is_alive() for process in processes), "both CAS workers must be running before release"
        start_event.set()

        results = []
        for _ in processes:
            remaining = max(0.1, deadline - time.monotonic())
            results.append(queue.get(timeout=remaining))

        for process in processes:
            process.join(timeout=max(0.1, deadline - time.monotonic()))
        assert all(process.exitcode == 0 for process in processes), [process.exitcode for process in processes]
        assert len(results) == 2
        assert sum(result[1] == "ok" for result in results) == 1
        assert sum(result[1] == "error" and result[2] == "STALE_CHECKPOINT" for result in results) == 1
        assert all(result[1] in {"ok", "error"} for result in results)

        persisted = AuthorityStore(database, clock=_clock())
        try:
            assert persisted.authority_contract()["checkpoint_sequence"] == 1
        finally:
            persisted.close()
    finally:
        _stop_processes(processes)
        _close_queue(queue)


def test_revoked_authority_key_blocks_signed_responses(tmp_path: Path):
    store = AuthorityStore(tmp_path / "authority.sqlite3", bootstrap=True, clock=_clock())
    store.revoke_key(AUTHORITY_KEY_ID, "fixture rotation test")
    with pytest.raises(AuthorityError) as revoked:
        store.current_checkpoint("revoked-key-challenge")
    assert revoked.value.code == "UNKNOWN_OR_REVOKED_AUTHORITY_KEY"


def test_fixture_key_rotation_advances_epoch_and_keeps_overlap_verifiable(tmp_path: Path):
    store = AuthorityStore(tmp_path / "authority.sqlite3", bootstrap=True, clock=_clock())
    rotated = store.rotate_fixture_key("earn-regtest-checkpoint-authority-ed25519-2026-02")
    assert rotated["epoch"] == 2
    assert rotated["authority_key_id"].endswith("2026-02")
    response = store.current_checkpoint("rotated-key-challenge")
    verify_checkpoint_response(response, challenge="rotated-key-challenge", now=FIXTURE_TIME, keyring=store.trusted_keyring())
    store.revoke_key(AUTHORITY_KEY_ID, "fixture overlap ended")
    assert store.authority_contract()["authority_key_id"].endswith("2026-02")


def _start_service(database: Path, *, fixture_clock: bool = True):
    command = [sys.executable, "-m", "tests.fixtures.btc_durable_authority_v1", "--db", str(database), "--port", "0"]
    if fixture_clock:
        command.extend(["--fixture-clock", FIXTURE_TIME])
    process = subprocess.Popen(command + ["--bootstrap"], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    line = process.stdout.readline().strip()
    assert line.startswith("AUTHORITY_READY "), process.stderr.read()
    details = json.loads(line.split(" ", 1)[1])
    return process, AuthorityClient(f"http://127.0.0.1:{details['port']}", clock=_clock(FIXTURE_TIME) if fixture_clock else AuthorityClock())


def test_http_service_is_a_separate_process_and_restarts_without_rebootstrap(tmp_path: Path):
    database = tmp_path / "authority-http.sqlite3"
    process, client = _start_service(database)
    try:
        health = client.request("GET", "/health", request_id="health-0001")
        assert health["authority_id"] == AUTHORITY_ID
        assert health["fixture_only"] is True
        binding = make_binding()
        client.request("POST", "/v1/authorizations/register", body=binding, request_id="http-register-0001")
        current = client.request("GET", "/v1/checkpoints/current", query={"challenge": "http-checkpoint-challenge"}, request_id="http-current-0001")
        verify_checkpoint_response(current, challenge="http-checkpoint-challenge", now=FIXTURE_TIME)
        lease = client.request("GET", f"/v1/leases/status/{binding['cashout_id']}", query={"challenge": "http-lease-challenge"}, request_id="http-lease-0001")
        verify_lease_status_response(lease, challenge="http-lease-challenge", now=FIXTURE_TIME)
        checkpoint_store = AuthorityStore(database, clock=_clock())
        try:
            body = checkpoint_request(checkpoint_store, binding, challenge="http-cas-challenge")
        finally:
            checkpoint_store.close()
        response = client.request("POST", "/v1/checkpoints/cas", body=body, request_id="http-cas-0001")
        assert response["checkpoint_sequence"] == 1
    finally:
        process.terminate()
        process.wait(timeout=10)

    restarted = subprocess.Popen([sys.executable, "-m", "tests.fixtures.btc_durable_authority_v1", "--db", str(database), "--port", "0", "--fixture-clock", FIXTURE_TIME], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = restarted.stdout.readline().strip()
        assert line.startswith("AUTHORITY_READY ")
    finally:
        restarted.terminate()
        restarted.wait(timeout=10)


def test_actual_clock_mode_is_explicitly_separate_from_fixture_clock(tmp_path: Path):
    database = tmp_path / "authority-actual-clock.sqlite3"
    process = subprocess.Popen([sys.executable, "-m", "tests.fixtures.btc_durable_authority_v1", "--db", str(database), "--port", "0", "--bootstrap"], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        line = process.stdout.readline().strip()
        assert line.startswith("AUTHORITY_READY ")
    finally:
        process.terminate()
        process.wait(timeout=10)
