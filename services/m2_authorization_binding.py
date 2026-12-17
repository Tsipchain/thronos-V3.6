
"""M2 authorization binding, Regtest verification only.

This module does not issue grants, reserve funds, access wallets,
sign transactions or authorize execution.
"""

from __future__ import annotations

import json
from datetime import timedelta

from services.settlement_intent_m1 import (
    M1Error,
    _canonical,
    _sha256,
    _require_hash,
)

from services.m2_signer_bridge import M2SignerBridge

from services.m2_execution_admission import (
    M2ExecutionAdmissionController,
)

from thronos_regtest_settlement.protocol import (
    validate_intent,
    intent_hash,
    verify_bundle,
)

from thronos_regtest_settlement.security import (
    utc_now,
    parse_time,
    ContractError,
)

from thronos_regtest_settlement.registry import (
    key_for_role,
    registry_release,
)

from thronos_regtest_settlement.rotation import (
    registry_sha256,
)

from thronos_regtest_settlement.bootstrap import (
    FRESH_AUTHORITY_ID,
)


DOMAIN = (
    b"thronos/m2/authorization-binding/v1"
    + bytes([10])
)


def build_authorization_context(*, intent, registry, proposal_hash, m1_intent_hash,
                                request_digest, receipt_digest, policy_fingerprint,
                                registry_digest, breaker_digest, historical_admission_hash):
    """Reconstruct the original M2 v1 binding without coordinator state."""
    context = {
        "schema": "thronos/m2/authorization-binding/v1",
        "network": "regtest",
        "authority_domain_id": FRESH_AUTHORITY_ID,
        "signer_registry_sha256": registry_sha256(registry),
        "proposal_hash": proposal_hash,
        "m1_intent_hash": m1_intent_hash,
        "request_digest": request_digest,
        "receipt_digest": receipt_digest,
        "policy_fingerprint": policy_fingerprint,
        "registry_digest": registry_digest,
        "breaker_digest": breaker_digest,
        "historical_admission_hash": historical_admission_hash,
        "signer_intent_fields": {k: v for k, v in intent.items() if k != "authorization_ref"},
    }
    return context, _sha256(DOMAIN + _canonical(context))


class M2AuthorizationBinding:

    def __init__(self, *, coordinator):

        self._coordinator = coordinator

        self._bridge = M2SignerBridge(
            coordinator=coordinator
        )

        self._admission = M2ExecutionAdmissionController(
            coordinator=coordinator
        )

    @staticmethod
    def _bind_roles(intent, registry, now):

        if registry_release(registry) != "v0550":
            raise M1Error("M2_FRESH_REGISTRY_REQUIRED")

        operator = key_for_role(registry, "operator", now)
        authority = key_for_role(registry, "authority", now)
        receipt = key_for_role(registry, "receipt", now)

        expected = {
            "operator_identity": operator["identity"],
            "operator_key_id": operator["key_id"],
            "authority_key_id": authority["key_id"],
            "signer_identity": receipt["identity"],
            "signer_key_id": receipt["key_id"],
            "receipt_key_id": receipt["key_id"],
        }

        for key, value in expected.items():
            if intent[key] != value:
                raise M1Error("M2_SIGNER_ROLE_MISMATCH:" + key)

        if len({
            operator["key_id"],
            authority["key_id"],
            receipt["key_id"],
        }) != 3:
            raise M1Error("M2_SIGNER_ROLE_REUSE")

    def prepare_context(
        self, *,
        proposal_hash,
        candidate_intent,
        psbt_bytes,
        registry,
        expected_executor_id,
        expected_fence,
    ):

        _require_hash(
            proposal_hash,
            "M2_PROPOSAL_HASH_INVALID",
        )

        if type(candidate_intent) is not dict:
            raise M1Error("M2_SIGNER_INTENT_INVALID")

        if type(registry) is not dict:
            raise M1Error("M2_SIGNER_REGISTRY_INVALID")

        if (
            type(expected_executor_id) is not str
            or not expected_executor_id
            or type(expected_fence) is not int
            or expected_fence < 1
        ):
            raise M1Error("M2_EXECUTOR_CONTEXT_INVALID")

        intent = json.loads(_canonical(candidate_intent))
        registry = json.loads(_canonical(registry))

        if (
            intent["single_executor_id"] != expected_executor_id
            or type(intent["fence_token"]) is not int
            or intent["fence_token"] != expected_fence
        ):
            raise M1Error("M2_EXECUTOR_BINDING_MISMATCH")

        now = utc_now()

        self._bind_roles(intent, registry, now)

        if parse_time(intent["lease_expires_at"]) <= now:
            raise M1Error("M2_LEASE_EXPIRED")

        # Use a placeholder only during review.
        # The final authorization reference is derived below.
        intent["authorization_ref"] = "m2:unsigned-review"

        try:
            validate_intent(intent)
        except ContractError as exc:
            raise M1Error("M2_SIGNER_INTENT_REJECTED") from exc

        review_result = self._bridge.prepare_signer_review(
            proposal_hash=proposal_hash,
            candidate_intent=intent,
            psbt_bytes=psbt_bytes,
        )

        review = review_result["bridge"]

        current = self._admission.prepare_admission(
            proposal_hash
        )["admission"]

        if (
            current["request_digest"] != review["request_digest"]
            or current["policy_fingerprint"] != review["policy_fingerprint"]
            or current["execution_enabled"] is not False
        ):
            raise M1Error("M2_AUTHORIZATION_CONTEXT_CONFLICT")

        context, context_hash = build_authorization_context(
            intent=intent, registry=registry, proposal_hash=proposal_hash,
            m1_intent_hash=review["m1_intent_hash"], request_digest=review["request_digest"],
            receipt_digest=current["receipt_digest"], policy_fingerprint=current["policy_fingerprint"],
            registry_digest=current["registry_digest"], breaker_digest=current["breaker_digest"],
            historical_admission_hash=review["historical_admission_hash"],
        )

        intent["authorization_ref"] = "m2:" + context_hash

        try:
            validate_intent(intent)
        except ContractError as exc:
            raise M1Error("M2_SIGNER_INTENT_REJECTED") from exc

        return {
            "context_hash": context_hash,
            "context": context,
            "candidate_intent": intent,
            "signer_intent_hash": intent_hash(intent),
            "state": "awaiting_independent_approval",
            "execution_enabled": False,
        }

    def export_signer_handoff(self, proposal_hash):
        """Export public signed evidence and existing durable preflight only.

        Never export TLS keys, registry pins, local settings or execution keys.
        The receiver must independently verify every field.
        """
        _require_hash(proposal_hash, "M2_PROPOSAL_HASH_INVALID")
        historical = self._bridge._lifecycle.get_record(proposal_hash)
        row = self._coordinator.store.m1_v3_get_outbox(proposal_hash)
        if historical is None or row is None or row["receipt_json"] is None:
            raise M1Error("M2_DURABLE_HANDOFF_REQUIRED")
        request = json.loads(row["request_json"])
        receipt = json.loads(row["receipt_json"])
        record = historical["admission"]
        if (request["proposal_hash"] != proposal_hash
                or record["request_digest"] != row["request_digest"]
                or record["receipt_digest"] != _sha256(_canonical(receipt))):
            raise M1Error("M2_HANDOFF_CONFLICT")
        return {
            "schema": "thronos/m2/signer-handoff/v1",
            "network": "regtest",
            "request": request,
            "receipt": receipt,
            "historical_admission": record,
        }

    def verify_authorization(
        self, *,
        proposal_hash,
        bundle,
        psbt_bytes,
        registry,
        expected_executor_id,
        expected_fence,
    ):

        if type(bundle) is not dict:
            raise M1Error("M2_AUTHORIZATION_BUNDLE_INVALID")

        bundle = json.loads(_canonical(bundle))
        registry = json.loads(_canonical(registry))

        prepared = self.prepare_context(
            proposal_hash=proposal_hash,
            candidate_intent=bundle["intent"],
            psbt_bytes=psbt_bytes,
            registry=registry,
            expected_executor_id=expected_executor_id,
            expected_fence=expected_fence,
        )

        if _canonical(bundle["intent"]) != _canonical(
            prepared["candidate_intent"]
        ):
            raise M1Error("M2_SIGNED_CONTEXT_MISMATCH")

        now = utc_now()

        try:

            verified = verify_bundle(
                bundle,
                registry,
                now=now,
                expected_executor_id=expected_executor_id,
                expected_fence=expected_fence,
                allow_expired=False,
                expected_authority_domain_id=FRESH_AUTHORITY_ID,
            )

        except ContractError as exc:
            raise M1Error("M2_SIGNED_BUNDLE_REJECTED") from exc

        grant = bundle["grant"]
        approval = bundle["operator_approval"]

        if _canonical(verified) != _canonical(
            prepared["candidate_intent"]
        ):
            raise M1Error("M2_VERIFIED_INTENT_MISMATCH")

        if _canonical(approval["binding"]) != _canonical(verified):
            raise M1Error("M2_APPROVAL_BINDING_MISMATCH")

        if grant["binding_hash"] != intent_hash(verified):
            raise M1Error("M2_GRANT_BINDING_MISMATCH")

        for key in (
            "lease_id",
            "lease_expires_at",
            "fence_token",
            "single_executor_id",
            "reserve_domain",
            "signer_identity",
            "signer_key_id",
            "receipt_key_id",
        ):

            if _canonical(grant[key]) != _canonical(verified[key]):
                raise M1Error("M2_GRANT_FIELD_MISMATCH:" + key)

        issued = parse_time(grant["issued_at"])
        expires = parse_time(grant["expires_at"])
        approved = parse_time(approval["approved_at"])
        lease_end = parse_time(grant["lease_expires_at"])

        if not (
            approved <= issued <= now < expires < lease_end
            and expires - issued <= timedelta(seconds=120)
        ):
            raise M1Error("M2_GRANT_TIME_INVALID")

        # Revalidate current M1 context after signature checks.
        latest = self._admission.prepare_admission(
            proposal_hash
        )["admission"]

        context = prepared["context"]

        for key in (
            "proposal_hash",
            "request_digest",
            "receipt_digest",
            "policy_fingerprint",
            "registry_digest",
            "breaker_digest",
        ):
            if latest[key] != context[key]:
                raise M1Error("M2_GOVERNANCE_CONTEXT_CHANGED")

        final_now = utc_now()

        if final_now < now or final_now >= expires:
            raise M1Error("M2_GRANT_NO_LONGER_CURRENT")

        return {
            "state": "authorization_verified_only",
            "network": "regtest",
            "context_hash": prepared["context_hash"],
            "authorization_ref": verified["authorization_ref"],
            "proposal_hash": proposal_hash,
            "grant_hash": grant["grant_hash"],
            "grant_expires_at": grant["expires_at"],
            "signer_intent_hash": intent_hash(verified),
            "reservation": None,
            "signing_enabled": False,
            "broadcast_enabled": False,
            "execution_enabled": False,
        }
