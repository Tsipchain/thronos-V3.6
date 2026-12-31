"""Executable Draft 2020-12 contract tests for Earn BTC payout v0.4."""

from __future__ import annotations

import base64
import copy
import hashlib
import hmac
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker

from tests.fixtures.btc_payout_engine_v04_crypto import (
    GRANT_EXCLUDED_FIELDS,
    GRANT_SIGNED_FIELDS,
    RECEIPT_EXCLUDED_FIELDS,
    RECEIPT_SIGNED_FIELDS,
    DuplicateKeyError,
    GrantExecutionGuard,
    GrantVerificationError,
    canonical_json_v1,
    fixture_keyring,
    fixture_public_key_b64,
    grant_hash,
    grant_signed_bytes,
    receipt_hash,
    receipt_signed_bytes,
    ReceiptVerificationError,
    strict_json_loads,
    verify_execution_grant,
    verify_reconciliation_receipt,
)


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "docs" / "schemas" / "earn-btc-payout-engine-v0.4.json"
EXAMPLES_PATH = ROOT / "docs" / "examples" / "earn-btc-payout-engine-v0.4.json"
DOC_PATH = ROOT / "docs" / "EARN_BTC_PAYOUT_ENGINE_V0_4_CONTRACT.md"
VERSION = "btc-payout-engine/v0.4"


def _load() -> tuple[dict, dict, str]:
    return (
        json.loads(SCHEMA_PATH.read_text(encoding="utf-8")),
        json.loads(EXAMPLES_PATH.read_text(encoding="utf-8")),
        DOC_PATH.read_text(encoding="utf-8"),
    )


def _validator(schema: dict, name: str) -> Draft202012Validator:
    bundle = {"$schema": schema["$schema"], "$id": schema["$id"], "$defs": schema["$defs"], "$ref": f"#/$defs/{name}"}
    validator = Draft202012Validator(bundle, format_checker=FormatChecker())
    Draft202012Validator.check_schema(bundle)
    return validator


def _validate(schema: dict, name: str, instance: dict) -> None:
    errors = sorted(_validator(schema, name).iter_errors(instance), key=lambda error: list(error.path))
    assert not errors, f"{name} invalid: {errors[0].message if errors else ''}"


def _canonical(value: dict) -> bytes:
    return canonical_json_v1(value)


def _domain_hash(domain: str, value: dict) -> str:
    return "sha256:" + hashlib.sha256(f"thronos/{domain}/v1\n".encode() + _canonical(value)).hexdigest()


def test_schema_identity_and_contract_version_are_exact():
    schema, examples, doc = _load()
    assert schema["$id"] == "https://thronoschain.org/schemas/earn-btc-payout-engine-v0.4.json"
    assert schema["$schema"].endswith("draft/2020-12/schema")
    assert examples["contract_version"] == VERSION
    assert examples["schema_id"] == schema["$id"]
    assert f"Version: {VERSION}" in doc


def test_schema_is_valid_and_covers_all_operational_objects():
    schema, _, _ = _load()
    Draft202012Validator.check_schema(schema)
    required = {
        "PayoutJob", "ReserveAttestation", "PollRequest", "PollResponse", "ClaimRequest", "ClaimResponse",
        "RenewalRequest", "RenewalResponse", "JobDetailResponse", "EventRequest", "EventReceiptResponse",
        "PreparedPayload", "SignedPayload", "BroadcastPayload", "ConfirmationPayload", "FailedPayload",
        "ReconciliationPayload", "CancelledPayload", "ObservationRequest", "ReconciliationApprovalRequest",
        "ReconciliationReceipt", "HmacTestVector", "ErrorResponse",
        "ExecutionGrantSignedFields", "ReconciliationReceiptSignedFields", "ExecutionGrantCryptoVector", "ReconciliationReceiptCryptoVector", "TrustedPublicKey",
    }
    assert required.issubset(schema["$defs"])


def test_every_published_example_validates_with_draft202012_and_formats():
    schema, examples, _ = _load()
    mapping = {
        "poll_request": "PollRequest", "poll_response": "PollResponse", "claim_request": "ClaimRequest",
        "claim_response": "ClaimResponse", "renewal_request": "RenewalRequest", "renewal_response": "RenewalResponse",
        "job_detail_response": "JobDetailResponse", "prepared_event": "EventRequest", "signed_event": "EventRequest",
        "broadcast_event": "EventRequest", "confirmation_event": "EventRequest", "failed_event": "EventRequest",
        "reconciliation_event": "EventRequest", "cancelled_event": "EventRequest", "reorg_observation": "ObservationRequest",
        "event_receipt": "EventReceiptResponse", "reconciliation_approval_request": "ReconciliationApprovalRequest",
        "reconciliation_receipt": "ReconciliationReceipt", "hmac_test_vector": "HmacTestVector", "error_response": "ErrorResponse",
        "execution_grant_crypto_vector": "ExecutionGrantCryptoVector", "reconciliation_receipt_crypto_vector": "ReconciliationReceiptCryptoVector",
    }
    for example_name, schema_name in mapping.items():
        assert example_name in examples
        _validate(schema, schema_name, examples[example_name])


def test_hashes_are_reproducible_and_transaction_hashes_use_decoded_bytes():
    _, examples, _ = _load()
    job = examples["poll_response"]["jobs"][0]
    terms = {key: job[key] for key in ("cashout_id", "authorization_ref", "destination_address", "amount_sat", "network", "expires_at", "required_confirmations")}
    reserve = {key: value for key, value in job["reserve_attestation"].items() if key != "snapshot_hash"}
    evidence = {"cashout_id": job["cashout_id"], "network": job["network"], "txid": examples["confirmation_event"]["payload"]["txid"], "block_hash": examples["confirmation_event"]["payload"]["block_hash"], "block_height": examples["confirmation_event"]["payload"]["block_height"], "confirmations": examples["confirmation_event"]["payload"]["confirmations"], "canonical": True}
    assert job["terms_hash"] == _domain_hash("terms", terms)
    assert job["reserve_attestation"]["snapshot_hash"] == _domain_hash("reserve-snapshot", reserve)
    assert examples["confirmation_event"]["payload"]["evidence_hash"] == _domain_hash("evidence", evidence)
    assert examples["broadcast_event"]["payload"]["raw_tx_sha256"] == "sha256:" + hashlib.sha256(bytes.fromhex("02000000000100")).hexdigest()
    assert examples["signed_event"]["payload"]["signed_tx_sha256"] == "sha256:" + hashlib.sha256(bytes.fromhex("01000000000100")).hexdigest()


def test_event_payload_is_bound_to_event_type():
    schema, examples, _ = _load()
    invalid = json.loads(json.dumps(examples["broadcast_event"]))
    invalid["payload"] = examples["confirmation_event"]["payload"]
    assert list(_validator(schema, "EventRequest").iter_errors(invalid))


def test_hmac_vector_is_exact_and_retry_safe():
    _, examples, doc = _load()
    vector = examples["hmac_test_vector"]
    secret = bytes.fromhex(vector["secret_hex"])
    expected_body_hash = hashlib.sha256(b"").hexdigest()
    assert vector["secret_encoding"] == "UTF-8"
    assert vector["body_sha256"] == expected_body_hash
    canonical = "\n".join([vector["timestamp"], vector["nonce"], vector["method"], vector["path"], vector["query"], vector["body_sha256"]])
    assert vector["canonical_request"] == canonical
    signature = base64.urlsafe_b64encode(hmac.new(secret, canonical.encode("utf-8"), hashlib.sha256).digest()).decode().rstrip("=")
    assert vector["signature"] == f"v1={signature}"
    assert vector["base64url_padding"] == "omitted"
    assert "new nonce" in vector["retry_rule"]
    assert "never reuse a nonce" in vector["retry_rule"]
    assert "same idempotency" in doc


def test_examples_do_not_contain_signing_secrets_or_placeholder_material():
    serialized = EXAMPLES_PATH.read_text(encoding="utf-8").lower()
    for forbidden in ("private_key", "seed_phrase", "wallet_passphrase", "rpc_password", "hmac_secret", "raw_transaction", "exampleaddress", "..."):
        assert forbidden not in serialized


def test_canonical_json_v1_normalizes_nfc_and_rejects_duplicate_keys():
    assert canonical_json_v1({"e\u0301": "Cafe\u0301"}) == '{"é":"Café"}'.encode("utf-8")
    with pytest.raises(DuplicateKeyError):
        strict_json_loads('{"\u00e9":1,"e\\u0301":2}')
    with pytest.raises(ValueError):
        canonical_json_v1({"value": 1.5})


def test_execution_grant_vector_is_exact_and_verifies():
    _, examples, _ = _load()
    vector = examples["execution_grant_crypto_vector"]
    grant = examples["claim_response"]["execution_grant"]
    signed_fields = {key: grant[key] for key in GRANT_SIGNED_FIELDS}
    assert vector["public_key"] == fixture_public_key_b64()
    assert vector["signed_fields"] == signed_fields
    assert vector["excluded_fields"] == list(GRANT_EXCLUDED_FIELDS)
    assert vector["canonical_json"].encode() == canonical_json_v1(signed_fields)
    assert vector["grant_hash"] == grant_hash(grant) == grant["grant_hash"]
    assert vector["signed_bytes_hex"] == grant_signed_bytes(grant).hex()
    assert vector["grant_signature"] == grant["grant_signature"]
    verify_execution_grant(grant, keyring=fixture_keyring(), expected_network="regtest", expected_engine_id="payout-engine-regtest-01", current_fence_token=1, expected_executor_id="executor-regtest-0001", now="2026-12-01T15:01:00Z")


def test_reconciliation_receipt_vector_is_exact_and_verifies():
    _, examples, _ = _load()
    vector = examples["reconciliation_receipt_crypto_vector"]
    receipt = examples["reconciliation_receipt"]
    signed_fields = {key: receipt[key] for key in RECEIPT_SIGNED_FIELDS}
    assert vector["public_key"] == fixture_public_key_b64()
    assert vector["signed_fields"] == signed_fields
    assert vector["excluded_fields"] == list(RECEIPT_EXCLUDED_FIELDS)
    assert vector["canonical_json"].encode() == canonical_json_v1(signed_fields)
    assert vector["receipt_hash"] == receipt_hash(receipt) == receipt["receipt_hash"]
    assert vector["signed_bytes_hex"] == receipt_signed_bytes(receipt).hex()
    assert vector["receipt_signature"] == receipt["receipt_signature"]
    verify_reconciliation_receipt(receipt, keyring=fixture_keyring(), expected_network="regtest", now="2026-12-01T16:30:00Z")


@pytest.mark.parametrize("field,value", [
    ("decision", "cancel"),
    ("evidence_hash", "sha256:" + "f" * 64),
    ("canonical_state_hash", "sha256:" + "e" * 64),
    ("received_signers", 1),
    ("expires_at", "2026-12-01T17:10:01Z"),
    ("receipt_profile", "ed25519-exec-grant-v1"),
])
def test_tampered_reconciliation_receipt_is_rejected(field, value):
    _, examples, _ = _load()
    receipt = copy.deepcopy(examples["reconciliation_receipt"])
    receipt[field] = value
    with pytest.raises(ReceiptVerificationError):
        verify_reconciliation_receipt(receipt, keyring=fixture_keyring(), expected_network="regtest", now="2026-12-01T16:30:00Z")


def test_reconciliation_receipt_cannot_be_verified_as_an_execution_grant():
    _, examples, _ = _load()
    receipt = examples["reconciliation_receipt"]
    with pytest.raises(GrantVerificationError):
        verify_execution_grant(receipt, keyring=fixture_keyring(), expected_network="regtest", expected_engine_id="payout-engine-regtest-01", current_fence_token=1, expected_executor_id="executor-regtest-0001", now="2026-12-01T16:30:00Z")


@pytest.mark.parametrize("field,value", [
    ("cashout_id", "cashout_regtest_tampered"),
    ("authorization_ref", "auth_regtest_tampered"),
    ("terms_hash", "sha256:" + "f" * 64),
    ("network", "mainnet"),
    ("engine_id", "other-engine"),
    ("fence_token", 2),
    ("single_executor_id", "executor-regtest-other"),
    ("grant_id", "grant-regtest-tampered"),
    ("expires_at", "2026-12-01T15:01:31Z"),
])
def test_tampered_grant_fields_are_rejected(field, value):
    _, examples, _ = _load()
    grant = copy.deepcopy(examples["claim_response"]["execution_grant"])
    grant[field] = value
    with pytest.raises(GrantVerificationError):
        verify_execution_grant(grant, keyring=fixture_keyring(), expected_network="regtest", expected_engine_id="payout-engine-regtest-01", current_fence_token=1, expected_executor_id="executor-regtest-0001", now="2026-12-01T15:01:00Z")


def test_wrong_key_bad_signature_unknown_key_expiry_and_revocation_fail_closed():
    _, examples, _ = _load()
    grant = copy.deepcopy(examples["claim_response"]["execution_grant"])
    bad_signature = copy.deepcopy(grant)
    bad_signature["grant_signature"] = "A" * len(grant["grant_signature"])
    with pytest.raises(GrantVerificationError):
        verify_execution_grant(bad_signature, keyring=fixture_keyring(), expected_network="regtest", expected_engine_id="payout-engine-regtest-01", current_fence_token=1, expected_executor_id="executor-regtest-0001", now="2026-12-01T15:01:00Z")
    unknown_key = copy.deepcopy(grant)
    unknown_key["server_key_id"] = "unknown-regtest-key-01"
    with pytest.raises(GrantVerificationError):
        verify_execution_grant(unknown_key, keyring=fixture_keyring(), expected_network="regtest", expected_engine_id="payout-engine-regtest-01", current_fence_token=1, expected_executor_id="executor-regtest-0001", now="2026-12-01T15:01:00Z")
    wrong_keyring = fixture_keyring()
    wrong_keyring[next(iter(wrong_keyring))]["public_key"] = "A" * 43
    with pytest.raises(GrantVerificationError):
        verify_execution_grant(grant, keyring=wrong_keyring, expected_network="regtest", expected_engine_id="payout-engine-regtest-01", current_fence_token=1, expected_executor_id="executor-regtest-0001", now="2026-12-01T15:01:00Z")
    expired = copy.deepcopy(grant)
    with pytest.raises(GrantVerificationError):
        verify_execution_grant(expired, keyring=fixture_keyring(), expected_network="regtest", expected_engine_id="payout-engine-regtest-01", current_fence_token=1, expected_executor_id="executor-regtest-0001", now="2026-12-01T15:02:01Z")
    with pytest.raises(GrantVerificationError):
        verify_execution_grant(grant, keyring=fixture_keyring(status="revoked"), expected_network="regtest", expected_engine_id="payout-engine-regtest-01", current_fence_token=1, expected_executor_id="executor-regtest-0001", now="2026-12-01T15:01:00Z")


def test_grant_hash_excludes_only_derived_fields_and_guard_blocks_replay():
    _, examples, _ = _load()
    grant = copy.deepcopy(examples["claim_response"]["execution_grant"])
    with_derived_fields = copy.deepcopy(grant)
    with_derived_fields["grant_hash"] = "sha256:" + "0" * 64
    with_derived_fields["grant_signature"] = "different"
    assert grant_hash(with_derived_fields) == grant_hash(grant)
    guard = GrantExecutionGuard.empty()
    kwargs = dict(keyring=fixture_keyring(), expected_network="regtest", expected_engine_id="payout-engine-regtest-01", current_fence_token=1, expected_executor_id="executor-regtest-0001", now="2026-12-01T15:01:00Z")
    assert guard.consume(grant, "sha256:" + "1" * 64, **kwargs) == "consumed"
    assert guard.consume(grant, "sha256:" + "1" * 64, **kwargs) == "duplicate"
    with pytest.raises(GrantVerificationError):
        guard.consume(grant, "sha256:" + "2" * 64, **kwargs)
    with pytest.raises(GrantVerificationError):
        verify_execution_grant(grant, keyring=fixture_keyring(), expected_network="regtest", expected_engine_id="payout-engine-regtest-01", current_fence_token=2, expected_executor_id="executor-regtest-0001", now="2026-12-01T15:01:00Z")
