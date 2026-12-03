"""Dynamic, fixture-only Regtest authorization tests for v0.5.1.1."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from tests.fixtures.btc_payout_engine_v04_crypto import GrantVerificationError, fixture_keyring, verify_execution_grant
from tests.fixtures.btc_payout_engine_v0511_dynamic import (
    DYNAMIC_VERSION,
    FIXTURE_INPUT_SOURCE,
    REGTEST_GENESIS_HASH,
    DynamicAuthorizationError,
    DynamicRegtestAuthorizationFixture,
    InjectedClock,
    MonotonicCheckpointAuthority,
    RegtestEvidence,
    make_regtest_bech32_address,
    sign_lease_status_request,
    verify_prepared_execution_grant,
)


DESTINATION = os.environ.get("THRONOS_REGTEST_DESTINATION_ADDRESS", "bcrt1qua30al0g4drzhensmavmfhqfcr08psppd7852r")
TIP_HASH = "3f88d9e7981bbd166489e3b405597f521e2493465b9f93c0d6d8207bbdf0139f"
SOURCE_EVIDENCE_HASH = "sha256:befd82d012b3a04d4805920383da824f8bc94a7cd5ce37808cac22e7ad2cf687"


def operator_input(**overrides):
    value = {
        "network": "regtest",
        "genesis_hash": REGTEST_GENESIS_HASH,
        "tip_height": 125,
        "tip_hash": TIP_HASH,
        "confirmed_reserve_sat": 999599154,
        "reserve_confirmations": 6,
        "required_confirmations": 6,
        "max_fee_buffer_sat": 1000,
        "observed_at": "2026-12-01T15:00:00Z",
        "valid_until": "2026-12-01T15:30:00Z",
        "source": FIXTURE_INPUT_SOURCE,
        "source_evidence_hash": SOURCE_EVIDENCE_HASH,
    "source_backup_sha256": "5bcc94eb73606343adb987a60a1d79c729d75d15ed7c904bdf562121b88af3ea",
    }
    value.update(overrides)
    return value


def make_fixture(**kwargs) -> DynamicRegtestAuthorizationFixture:
    supplied_input = kwargs.pop("operator_input", None)
    return DynamicRegtestAuthorizationFixture.create(
        supplied_input if supplied_input is not None else operator_input(),
        destination_address=kwargs.pop("destination_address", DESTINATION),
        amount_sat=kwargs.pop("amount_sat", 125000),
        clock=kwargs.pop("clock", InjectedClock.at("2026-12-01T15:00:00Z")),
        **kwargs,
    )


def test_dynamic_flow_binds_current_destination_amount_and_regtest_evidence():
    fixture = make_fixture()
    snapshot = fixture.snapshot()

    assert snapshot["contract_version"] == DYNAMIC_VERSION
    assert snapshot["fixture_only"] is True
    assert snapshot["production_eligible"] is False
    assert snapshot["terms"]["destination_address"] == DESTINATION
    assert snapshot["terms"]["amount_sat"] == 125000
    assert snapshot["terms"]["required_sat"] == 126000
    assert snapshot["evidence"]["tip_height"] == 125
    assert snapshot["evidence"]["confirmed_reserve_sat"] == 999599154
    assert snapshot["evidence"]["source_evidence_hash"] == SOURCE_EVIDENCE_HASH
    assert snapshot["evidence"]["independent_verification"] is False
    assert snapshot["execution_grant"]["terms_hash"] == snapshot["terms"]["terms_hash"]
    assert snapshot["checkpoint_authority_contract"]["operator_override_allowed"] is False


def test_committed_example_and_fresh_snapshot_validate_with_draft202012_and_formats():
    root = Path(__file__).parents[1]
    schema = json.loads((root / "docs/schemas/earn-btc-payout-engine-v0.5.1.1-dynamic-regtest.json").read_text())
    example = json.loads((root / "docs/examples/earn-btc-payout-engine-v0.5.1.1-dynamic-regtest.json").read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    assert list(validator.iter_errors(example)) == []

    fixture = make_fixture()
    live_snapshot = fixture.snapshot()
    live_snapshot["prepared_execution_grant"] = fixture.prepared_execution_authorization("sha256:" + "12" * 32)
    assert list(validator.iter_errors(live_snapshot)) == []


def test_hashes_and_grant_are_generated_from_input_not_hardcoded_state():
    first = make_fixture()
    second = make_fixture(
        operator_input=operator_input(tip_height=126, tip_hash="44" * 32, confirmed_reserve_sat=999700000),
        destination_address=make_regtest_bech32_address(b"\x22" * 20),
        amount_sat=130000,
        cashout_id="cashout-regtest-dynamic-0002",
        authorization_ref="auth-regtest-dynamic-0002",
    )

    assert first.terms["terms_hash"] != second.terms["terms_hash"]
    assert first.evidence.evidence_hash != second.evidence.evidence_hash
    assert first.evidence.reserve_snapshot_hash != second.evidence.reserve_snapshot_hash
    assert first.grant["grant_hash"] != second.grant["grant_hash"]


def test_insufficient_fee_buffer_is_rejected_fail_closed():
    with pytest.raises(DynamicAuthorizationError) as error:
        make_fixture(operator_input=operator_input(confirmed_reserve_sat=125999))
    assert error.value.code == "ATTESTATION_FEE_BUFFER_NOT_COVERED"


def test_caller_supplied_snapshot_mismatch_is_rejected():
    with pytest.raises(DynamicAuthorizationError) as error:
        make_fixture(operator_input=operator_input(source_snapshot_hash="sha256:" + "0" * 64))
    assert error.value.code == "BACKEND_RESERVE_SNAPSHOT_MISMATCH"


def test_matching_caller_snapshot_is_accepted_but_remains_fixture_only():
    evidence = RegtestEvidence.from_mapping(operator_input())
    fixture = make_fixture(operator_input=operator_input(source_snapshot_hash=evidence.reserve_snapshot_hash))
    assert fixture.evidence.source_snapshot_hash == fixture.evidence.reserve_snapshot_hash
    assert fixture.evidence.as_dict()["independent_verification"] is False


def test_legacy_destination_blocker_is_rejected_without_changing_engine():
    with pytest.raises(DynamicAuthorizationError) as error:
        make_fixture(destination_address="tb1qnot-a-regtest-address")
    assert error.value.code == "DESTINATION_NOT_SUPPORTED_BY_LEGACY_ENGINE"


def test_changed_terms_do_not_reuse_a_valid_signature():
    fixture = make_fixture()
    fixture.terms["amount_sat"] = 125001
    with pytest.raises(DynamicAuthorizationError) as error:
        fixture.verify_authorization()
    assert error.value.code == "TERMS_CHANGED"


def test_authenticated_lease_status_binds_lease_and_fence():
    fixture = make_fixture()
    timestamp = str(int(fixture.clock.now().timestamp()))
    nonce = "lease-status-nonce-0001"
    status = fixture.authenticated_lease_status(timestamp=timestamp, nonce=nonce, signature=sign_lease_status_request(timestamp, nonce))
    assert status["lease_id"] == fixture.grant["lease_id"]
    assert status["fence_token"] == fixture.grant["fence_token"]
    assert status["single_executor_id"] == fixture.grant["single_executor_id"]

    with pytest.raises(DynamicAuthorizationError) as replay:
        fixture.authenticated_lease_status(timestamp=timestamp, nonce=nonce, signature=sign_lease_status_request(timestamp, nonce))
    assert replay.value.code == "REQUEST_REPLAY"

    with pytest.raises(DynamicAuthorizationError) as bad_signature:
        fixture.authenticated_lease_status(timestamp=timestamp, nonce="lease-status-nonce-0002", signature="v1=invalid")
    assert bad_signature.value.code == "INVALID_REQUEST_SIGNATURE"


def test_renewal_uses_injected_clock_and_creates_a_new_grant():
    fixture = make_fixture(lease_seconds=120)
    first_id = fixture.grant["grant_id"]
    fixture.clock = fixture.clock.advance(30)
    renewed = fixture.renew()
    assert renewed["execution_grant"]["grant_id"] != first_id
    assert renewed["execution_grant"]["issued_at"] == fixture.clock.now_iso()
    fixture.verify_authorization()


def test_expired_grant_and_expired_lease_are_rejected():
    fixture = make_fixture(lease_seconds=60)
    grant_expiry = fixture.grant["expires_at"]
    fixture.clock = InjectedClock.at(grant_expiry).advance(1)
    with pytest.raises(GrantVerificationError):
        fixture.verify_authorization()

    expired = make_fixture(lease_seconds=60)
    expired.clock = expired.clock.advance(61)
    with pytest.raises(DynamicAuthorizationError) as error:
        expired.renew()
    assert error.value.code == "LEASE_EXPIRED"


def test_invalid_signature_stale_fence_and_wrong_executor_fail_closed():
    fixture = make_fixture()
    tampered = copy.deepcopy(fixture.grant)
    tampered["grant_signature"] = "A" * len(tampered["grant_signature"])
    with pytest.raises(GrantVerificationError):
        fixture.verify_authorization(tampered)

    stale = make_fixture()
    stale.fence_token = 2
    with pytest.raises(GrantVerificationError):
        stale.verify_authorization()

    wrong_executor = make_fixture()
    wrong_executor.single_executor_id = "executor-regtest-other-0001"
    with pytest.raises(GrantVerificationError):
        wrong_executor.verify_authorization()


def test_prepared_transaction_requires_second_signed_execution_authorization():
    fixture = make_fixture()
    prepared_digest = "sha256:" + "12" * 32
    assert "prepared_tx_sha256" not in fixture.grant
    prepared_grant = fixture.prepared_execution_authorization(prepared_digest)
    verify_prepared_execution_grant(
        prepared_grant,
        expected_network="regtest",
        expected_engine_id=fixture.engine_id,
        expected_fence_token=fixture.fence_token,
        expected_executor_id=fixture.single_executor_id,
        expected_terms_hash=fixture.terms["terms_hash"],
        expected_prepared_tx_sha256=prepared_digest,
        now=fixture.clock.now_iso(),
    )
    with pytest.raises(DynamicAuthorizationError) as error:
        fixture.verify_prepared_execution(prepared_grant, "sha256:" + "13" * 32)
    assert error.value.code == "PREPARED_GRANT_TERMS_MISMATCH"


def test_initial_grant_alone_never_counts_as_prepared_execution_authorization():
    fixture = make_fixture()
    with pytest.raises(DynamicAuthorizationError):
        fixture.verify_prepared_execution(fixture.grant, "sha256:" + "12" * 32)


def test_monotonic_checkpoint_authority_rejects_rollback():
    authority = MonotonicCheckpointAuthority("checkpoint-authority-regtest-v1")
    authority.accept(1, "sha256:" + "1" * 64)
    authority.accept(2, "sha256:" + "2" * 64)
    with pytest.raises(DynamicAuthorizationError) as rollback:
        authority.accept(2, "sha256:" + "3" * 64)
    assert rollback.value.code == "CHECKPOINT_ROLLBACK"
    with pytest.raises(DynamicAuthorizationError):
        authority.accept(1, "sha256:" + "1" * 64)


def test_signature_validity_without_authenticated_lease_status_is_insufficient():
    fixture = make_fixture()
    verify_execution_grant(
        fixture.grant,
        keyring=fixture_keyring(),
        expected_network="regtest",
        expected_engine_id=fixture.engine_id,
        current_fence_token=fixture.fence_token,
        expected_executor_id=fixture.single_executor_id,
        now=fixture.clock.now_iso(),
    )
    invalid_status = copy.deepcopy(fixture.lease_status)
    invalid_status["fence_token"] = fixture.fence_token + 1
    with pytest.raises(DynamicAuthorizationError):
        fixture.verify_authorization(lease_status=invalid_status)
