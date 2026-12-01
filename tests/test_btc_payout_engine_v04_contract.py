"""Static contract tests for the v0.4 payout-engine boundary."""

from __future__ import annotations

import json
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = ROOT / "docs" / "schemas" / "earn-btc-payout-engine-v0.4.json"
EXAMPLES_PATH = ROOT / "docs" / "examples" / "earn-btc-payout-engine-v0.4.json"
DOC_PATH = ROOT / "docs" / "EARN_BTC_PAYOUT_ENGINE_V0_4_CONTRACT.md"


def test_v04_contract_assets_are_present_and_versioned():
    schema = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))
    examples = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))
    doc = DOC_PATH.read_text(encoding="utf-8")

    assert schema["$id"].endswith("earn-btc-payout-engine-v0.4.json")
    assert schema["properties"]["contract_version"]["const"] == "btc-payout-engine/v0.4"
    assert examples["contract_version"] == "btc-payout-engine/v0.4"
    assert "Version: btc-payout-engine/v0.4" in doc


def test_v04_schema_covers_required_operational_objects():
    defs = json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))["$defs"]
    required = {
        "PayoutJob",
        "ReserveAttestation",
        "ClaimRequest",
        "EventRequest",
        "BroadcastPayload",
        "ConfirmationPayload",
        "ReconciliationPayload",
        "ReconciliationApprovalRequest",
        "ErrorResponse",
    }
    assert required.issubset(defs)


def test_v04_examples_have_fencing_and_immutable_terms():
    examples = json.loads(EXAMPLES_PATH.read_text(encoding="utf-8"))
    for name in ("broadcast_event", "confirmation_event", "reconciliation_event"):
        event = examples[name]
        assert event["contract_version"] == "btc-payout-engine/v0.4"
        assert event["cashout_id"]
        assert event["authorization_ref"]
        assert event["lease_id"]
        assert event["fence_token"] > 0
        assert event["terms_hash"].startswith("sha256:")


def test_v04_examples_never_carry_signing_secrets():
    serialized = EXAMPLES_PATH.read_text(encoding="utf-8").lower()
    for forbidden in (
        "private_key",
        "seed_phrase",
        "wallet_passphrase",
        "rpc_password",
        "hmac_secret",
        "raw_transaction"
    ):
        assert forbidden not in serialized
