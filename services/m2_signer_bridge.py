
"""Non-executable bridge to the existing Regtest signer contract."""

from __future__ import annotations

import json

from services.settlement_intent_m1 import (
    M1Error,
    PROPOSAL_DOMAIN,
    INTENT_DOMAIN,
    _canonical,
    _sha256,
    _require_hash,
)

from services.m2_execution_admission import (
    M2ExecutionAdmissionController,
    ADMISSION_DOMAIN,
)

from services.m2_execution_lifecycle import (
    M2ExecutionLifecycle,
)

from services.m1_verified_coordinator import (
    VerifiedSettlementCoordinator,
)

from thronos_regtest_settlement.protocol import (
    validate_intent,
    intent_hash as signer_intent_hash,
)

from thronos_regtest_settlement.bitcoin import (
    verify_psbt,
)

from thronos_regtest_settlement.security import (
    ContractError,
    digest_bytes,
)


BRIDGE_DOMAIN = (
    b"thronos/m2/signer-bridge/v1"
    + bytes([10])
)


def verify_signer_intent_evidence(normalized, payload, request, psbt_bytes):
    """Pure binding shared by the coordinator review and independent signer.

    Caller must independently authenticate request, proposal and signer intent.
    """
    if type(psbt_bytes) is not bytes or not 1 <= len(psbt_bytes) <= 1048576:
        raise M1Error("M2_PSBT_BYTES_INVALID")
    m1_intent = payload["intent"]
    mapping = {
        "network": "network",
        "input_outpoint": "input_outpoint",
        "input_amount_sat": "input_amount_sats",
        "payout_sat": "payout_sats",
        "change_amount_sat": "change_sats",
        "fee_sat": "fee_sats",
        "max_fee_sat": "max_fee_sats",
        "destination_script_hex": "destination_script_hex",
        "change_script_hex": "change_script_hex",
        "reserve_domain": "reserve_domain",
    }

    for signer_field, m1_field in mapping.items():

        if _canonical(
            normalized[signer_field]
        ) != _canonical(
            m1_intent[m1_field]
        ):
            raise M1Error(
                "M2_SIGNER_BINDING_MISMATCH:"
                + signer_field
            )

    for field in ("tip_height", "tip_hash"):

        if _canonical(
            normalized[field]
        ) != _canonical(
            payload[field]
        ):
            raise M1Error(
                "M2_SIGNER_TIP_MISMATCH:"
                + field
            )

    envelopes = request["signed_envelopes"]

    if type(envelopes) is not list or len(envelopes) < 2:
        raise M1Error("M2_EVIDENCE_REQUIRED")

    first_snapshot = envelopes[0]["payload"]

    for envelope in envelopes:

        if _canonical(
            envelope["payload"]
        ) != _canonical(first_snapshot):
            raise M1Error("M2_EVIDENCE_CONFLICT")

    outpoint = first_snapshot["outpoint"]
    reserve = first_snapshot["reserve"]

    if (
        type(normalized["input_confirmations"]) is not int
        or type(outpoint["confirmations"]) is not int
        or normalized["input_confirmations"]
            != outpoint["confirmations"]
    ):
        raise M1Error("M2_CONFIRMATION_BINDING_MISMATCH")

    confirmed = reserve["confirmed_sats"]
    reserved = reserve["reserved_sats"]

    if (
        type(confirmed) is not int
        or type(reserved) is not int
        or confirmed < reserved
        or reserved < 0
    ):
        raise M1Error("M2_RESERVE_EVIDENCE_INVALID")

    available = confirmed - reserved

    if (
        type(normalized["reserve_sat"]) is not int
        or normalized["reserve_sat"] != available
    ):
        raise M1Error("M2_RESERVE_BINDING_MISMATCH")

    if (
        normalized["protected_earn_reserve_sat"]
            != 999599154
        or normalized["protected_earn_delta_sat"] != 0
    ):
        raise M1Error("M2_PROTECTED_EARN_ISOLATION_REQUIRED")

    expected_psbt_digest = digest_bytes(
        psbt_bytes
    )

    if normalized["prepared_psbt_sha256"] != expected_psbt_digest:
        raise M1Error("M2_PSBT_DIGEST_MISMATCH")

    try:

        parsed = verify_psbt(
            psbt_bytes,
            normalized,
        )

    except ContractError as exc:

        raise M1Error(
            "M2_PSBT_CONTRACT_REJECTED"
        ) from exc

    return parsed


class M2SignerBridge:

    def __init__(self, *, coordinator):

        if type(coordinator) is not VerifiedSettlementCoordinator:
            raise M1Error("M2_VERIFIED_COORDINATOR_REQUIRED")

        if coordinator.policy.network != "regtest":
            raise M1Error("M2_REGTEST_REQUIRED")

        self._coordinator = coordinator

        self._lifecycle = M2ExecutionLifecycle(
            coordinator=coordinator
        )

        self._admission = M2ExecutionAdmissionController(
            coordinator=coordinator
        )

    def prepare_signer_review(
        self, *,
        proposal_hash,
        candidate_intent,
        psbt_bytes,
    ):

        _require_hash(
            proposal_hash,
            "M2_PROPOSAL_HASH_INVALID",
        )

        if type(candidate_intent) is not dict:
            raise M1Error("M2_SIGNER_INTENT_INVALID")

        if (
            type(psbt_bytes) is not bytes
            or not psbt_bytes
            or len(psbt_bytes) > 1048576
        ):
            raise M1Error("M2_PSBT_BYTES_INVALID")

        candidate_intent = json.loads(
            _canonical(candidate_intent)
        )

        coordinator = self._coordinator

        proposal = coordinator.load_proposal(
            proposal_hash
        )

        payload = json.loads(
            _canonical(proposal.payload)
        )

        if _sha256(
            PROPOSAL_DOMAIN + _canonical(payload)
        ) != proposal_hash:
            raise M1Error("M2_PROPOSAL_HASH_MISMATCH")

        if (
            payload["network"] != "regtest"
            or payload["proposal_state"] != "proposed_only"
        ):
            raise M1Error("M2_PROPOSAL_SCOPE_INVALID")

        for key in (
            "authorization_grant",
            "reservation",
            "execution",
        ):
            if key not in payload or payload[key] is not None:
                raise M1Error("M2_AUTHORITY_FORBIDDEN")

        m1_intent = payload["intent"]

        if _sha256(
            INTENT_DOMAIN + _canonical(m1_intent)
        ) != payload["intent_hash"]:
            raise M1Error("M2_INTENT_HASH_MISMATCH")

        try:

            normalized = validate_intent(
                candidate_intent
            )

        except ContractError as exc:

            raise M1Error(
                "M2_SIGNER_CONTRACT_REJECTED"
            ) from exc

        row = coordinator.store.m1_v3_get_outbox(
            proposal_hash
        )

        if row is None or row["receipt_json"] is None:
            raise M1Error("M2_DURABLE_M1_RECEIPT_REQUIRED")

        request = json.loads(
            row["request_json"]
        )

        if (
            request["request_version"] != 3
            or request["proposal_hash"] != proposal_hash
            or _canonical(request["proposal_payload"])
                != _canonical(payload)
        ):
            raise M1Error("M2_REQUEST_BINDING_MISMATCH")

        request_digest = _sha256(
            b"thronos/m1/evidence-commit-request/v3"
            + bytes([10])
            + _canonical(request)
        )

        if request_digest != row["request_digest"]:
            raise M1Error("M2_REQUEST_DIGEST_MISMATCH")

        parsed = verify_signer_intent_evidence(
            normalized, payload, request, psbt_bytes,
        )
        expected_psbt_digest = digest_bytes(psbt_bytes)

        historical = self._lifecycle.record_preflight(
            proposal_hash
        )

        if (
            historical["historical_only"] is not True
            or historical["execution_enabled"] is not False
        ):
            raise M1Error("M2_PREFLIGHT_SCOPE_INVALID")

        # Historical persistence alone is never sufficient.
        current = self._admission.prepare_admission(
            proposal_hash
        )

        admission = current["admission"]

        if (
            current["admission_hash"]
            != _sha256(
                ADMISSION_DOMAIN
                + _canonical(admission)
            )
        ):
            raise M1Error("M2_ADMISSION_HASH_MISMATCH")

        if (
            admission["proposal_hash"] != proposal_hash
            or admission["request_digest"] != request_digest
            or admission["execution_enabled"] is not False
            or admission["signing_enabled"] is not False
            or admission["broadcast_enabled"] is not False
        ):
            raise M1Error("M2_CURRENT_ADMISSION_CONFLICT")

        record = {
            "schema": "thronos/m2/signer-bridge/v1",
            "network": "regtest",
            "state": "unsigned_review_only",
            "proposal_hash": proposal_hash,
            "m1_intent_hash": payload["intent_hash"],
            "request_digest": request_digest,
            "policy_fingerprint": admission["policy_fingerprint"],
            "historical_admission_hash": historical["admission_hash"],
            "current_admission_hash": current["admission_hash"],
            "signer_intent_hash": signer_intent_hash(normalized),
            "prepared_psbt_sha256": expected_psbt_digest,
            "unsigned_transaction_sha256":
                parsed["unsigned_transaction_sha256"],
            "unsigned_txid": parsed["unsigned_txid"],
            "authorization_grant": None,
            "reservation": None,
            "operator_approval": None,
            "signing_enabled": False,
            "broadcast_enabled": False,
            "execution_enabled": False,
        }

        return {
            "bridge_hash": _sha256(
                BRIDGE_DOMAIN + _canonical(record)
            ),
            "bridge": record,
        }
