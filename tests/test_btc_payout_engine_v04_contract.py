"""Executable Draft 2020-12 contract tests for Earn BTC payout v0.4."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator, FormatChecker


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
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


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
