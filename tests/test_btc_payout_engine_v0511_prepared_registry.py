"""Immutable prepared-transaction authorization registry tests.

These tests exercise only the fixture/reference layer.  They do not sign,
broadcast or contact Bitcoin Core.
"""

from __future__ import annotations

import copy
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import pytest

from tests.fixtures.btc_payout_engine_v04_crypto import GrantVerificationError
from tests.fixtures.btc_payout_engine_v0511_dynamic import (
    DynamicAuthorizationError,
    DynamicRegtestAuthorizationFixture,
    InjectedClock,
    prepared_grant_id,
    unsigned_transaction_sha256,
)

from tests.test_btc_payout_engine_v0511_dynamic import operator_input


FIRST_DIGEST = "sha256:" + "12" * 32
SECOND_DIGEST = "sha256:" + "13" * 32


def make_fixture(*, journal_path: Path | None = None, **kwargs) -> DynamicRegtestAuthorizationFixture:
    return DynamicRegtestAuthorizationFixture.create(
        kwargs.pop("operator_input", operator_input()),
        destination_address=kwargs.pop("destination_address", "bcrt1qua30al0g4drzhensmavmfhqfcr08psppd7852r"),
        amount_sat=kwargs.pop("amount_sat", 125000),
        clock=kwargs.pop("clock", InjectedClock.at("2026-12-01T15:00:00Z")),
        journal_path=journal_path,
        **kwargs,
    )


def test_unsigned_transaction_digest_is_decoded_bytes_not_hex_text_or_txid():
    actual = unsigned_transaction_sha256("0102")
    assert actual == "sha256:" + hashlib.sha256(bytes.fromhex("0102")).hexdigest()
    assert actual != "sha256:" + hashlib.sha256(b"0102").hexdigest()
    with pytest.raises(DynamicAuthorizationError) as error:
        unsigned_transaction_sha256("sha256:" + "00" * 32)
    assert error.value.code == "INVALID_UNSIGNED_TRANSACTION_HEX"


def test_prepared_grant_id_is_bound_to_the_complete_transaction_binding():
    fixture = make_fixture()
    base = {
        "cashout_id": fixture.cashout_id,
        "authorization_ref": fixture.authorization_ref,
        "terms_hash": fixture.terms["terms_hash"],
        "lease_id": fixture.lease_id,
        "fence_token": fixture.fence_token,
        "engine_id": fixture.engine_id,
        "single_executor_id": fixture.single_executor_id,
        "prepared_tx_sha256": FIRST_DIGEST,
    }
    changed = {**base, "prepared_tx_sha256": SECOND_DIGEST}
    assert prepared_grant_id(base) != prepared_grant_id(changed)


def test_different_signed_validity_contexts_cannot_reuse_a_grant_id():
    first = make_fixture(clock=InjectedClock.at("2026-12-01T15:00:00Z"))
    second = make_fixture(clock=InjectedClock.at("2026-12-01T15:00:10Z"))
    first_grant = first.prepared_execution_authorization(FIRST_DIGEST)
    second_grant = second.prepared_execution_authorization(FIRST_DIGEST)
    assert first_grant["grant_id"] != second_grant["grant_id"]
    assert first_grant["prepared_grant_hash"] != second_grant["prepared_grant_hash"]


def test_identical_request_replays_the_original_grant_exactly():
    fixture = make_fixture()
    first = fixture.prepared_execution_authorization(FIRST_DIGEST)
    replay = fixture.prepared_execution_authorization(FIRST_DIGEST)
    assert replay == first
    assert fixture.prepared_journal.contract_snapshot(fixture.cashout_id)["grant_id"] == first["grant_id"]


def test_conflicting_digest_for_same_cashout_is_rejected():
    fixture = make_fixture()
    fixture.prepared_execution_authorization(FIRST_DIGEST)
    with pytest.raises(DynamicAuthorizationError) as error:
        fixture.prepared_execution_authorization(SECOND_DIGEST)
    assert error.value.code == "PREPARED_TX_DIGEST_CONFLICT"


def test_fence_advance_and_rollback_cannot_replace_registered_digest():
    fixture = make_fixture()
    fixture.prepared_execution_authorization(FIRST_DIGEST)
    fixture.fence_token = 2
    with pytest.raises(GrantVerificationError):
        fixture.prepared_execution_authorization(SECOND_DIGEST)
    fixture.fence_token = 1
    with pytest.raises(DynamicAuthorizationError) as error:
        fixture.prepared_execution_authorization(SECOND_DIGEST)
    assert error.value.code == "PREPARED_TX_DIGEST_CONFLICT"
    assert fixture.prepared_execution_authorization(FIRST_DIGEST)["prepared_tx_sha256"] == FIRST_DIGEST


def test_renewal_never_rebinds_or_replaces_a_live_prepared_grant():
    fixture = make_fixture(lease_seconds=120)
    original = fixture.prepared_execution_authorization(FIRST_DIGEST)
    fixture.clock = fixture.clock.advance(10)
    renewed = fixture.renew()
    assert renewed["execution_grant"]["grant_id"] != original.get("grant_id")
    assert fixture.prepared_execution_authorization(FIRST_DIGEST) == original
    with pytest.raises(DynamicAuthorizationError) as error:
        fixture.prepared_execution_authorization(SECOND_DIGEST)
    assert error.value.code == "PREPARED_TX_DIGEST_CONFLICT"


def test_expired_prepared_authorization_is_not_reissued():
    fixture = make_fixture(lease_seconds=60)
    fixture.prepared_execution_authorization(FIRST_DIGEST)
    fixture.clock = fixture.clock.advance(31)
    with pytest.raises((GrantVerificationError, DynamicAuthorizationError)):
        fixture.prepared_execution_authorization(FIRST_DIGEST)


def test_revoked_prepared_authorization_is_fail_closed():
    fixture = make_fixture()
    fixture.prepared_execution_authorization(FIRST_DIGEST)
    fixture.revoke_prepared_execution_authorization("fixture-revocation-test")
    with pytest.raises(DynamicAuthorizationError) as error:
        fixture.prepared_execution_authorization(FIRST_DIGEST)
    assert error.value.code == "PREPARED_AUTHORIZATION_REVOKED"
    assert fixture.prepared_journal.contract_snapshot(fixture.cashout_id)["status"] == "revoked"


def test_journal_survives_fixture_restart_and_lost_response_replay(tmp_path: Path):
    journal = tmp_path / "prepared-authorization-journal.json"
    first_fixture = make_fixture(journal_path=journal)
    original = first_fixture.prepared_execution_authorization(FIRST_DIGEST)
    assert journal.exists()

    restarted_fixture = make_fixture(
        journal_path=journal,
        clock=InjectedClock.at("2026-12-01T15:00:10Z"),
    )
    replay = restarted_fixture.prepared_execution_authorization(FIRST_DIGEST)
    assert replay == original
    with pytest.raises(DynamicAuthorizationError) as error:
        restarted_fixture.prepared_execution_authorization(SECOND_DIGEST)
    assert error.value.code == "PREPARED_TX_DIGEST_CONFLICT"


def test_concurrent_conflicting_requests_have_one_winner(tmp_path: Path):
    fixture = make_fixture(journal_path=tmp_path / "concurrent-journal.json")

    def request(digest: str):
        try:
            return ("ok", fixture.prepared_execution_authorization(digest))
        except DynamicAuthorizationError as error:
            return ("error", error.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [future.result() for future in as_completed([pool.submit(request, digest) for digest in (FIRST_DIGEST, SECOND_DIGEST)])]

    assert sum(result[0] == "ok" for result in results) == 1
    assert sum(result[0] == "error" and result[1] == "PREPARED_TX_DIGEST_CONFLICT" for result in results) == 1
    assert fixture.prepared_journal.contract_snapshot(fixture.cashout_id)["bound"] is True


def test_registered_grant_is_required_for_prepared_execution():
    fixture = make_fixture()
    prepared = fixture.prepared_execution_authorization(FIRST_DIGEST)
    fixture.verify_prepared_execution(prepared, FIRST_DIGEST)

    tampered = copy.deepcopy(prepared)
    tampered["grant_id"] = "prepared-grant-tampered"
    with pytest.raises(DynamicAuthorizationError):
        fixture.verify_prepared_execution(tampered, FIRST_DIGEST)


def test_real_unsigned_regtest_digest_generates_a_separate_prepared_grant(tmp_path: Path):
    root = Path(__file__).parents[1]
    evidence = json.loads((root / "tests/fixtures/btc_payout_engine_v0511_real_regtest.json").read_text())
    fixture = make_fixture(
        operator_input={
            **operator_input(),
            "source_backup_sha256": evidence["source_backup_sha256"],
        },
        journal_path=tmp_path / "real-regtest-test-journal.json",
    )
    assert fixture.terms["terms_hash"] == evidence["terms_hash"]
    grant = fixture.prepared_execution_authorization(evidence["prepared_tx_sha256"])
    assert grant["prepared_tx_sha256"] == evidence["prepared_tx_sha256"]
    assert grant["prepared_tx_sha256"] != "sha256:" + evidence["psbt_binary_sha256"]
    assert grant["grant_id"].startswith("prepared-grant-regtest-")
    assert fixture.prepared_journal.contract_snapshot(fixture.cashout_id)["prepared_tx_sha256"] == evidence["prepared_tx_sha256"]
