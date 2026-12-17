
"""M2 admission preflight: regtest only, non-executable.

A durable M1 receipt is evidence of proposal persistence.
It is never an execution grant, reservation or signing authority.
"""

from __future__ import annotations

import json
import time

from services.settlement_intent_m1 import (
    M1Error,
    PROPOSAL_DOMAIN,
    INTENT_DOMAIN,
    _canonical,
    _sha256,
    _require_hash,
)

from services.m1_verified_coordinator import (
    VerifiedSettlementCoordinator,
)


ADMISSION_DOMAIN = (
    b"thronos/m2/execution-admission/v1"
    + bytes([10])
)


class M2ExecutionAdmissionController:

    def __init__(self, *, coordinator):

        if type(coordinator) is not VerifiedSettlementCoordinator:
            raise M1Error("M2_VERIFIED_COORDINATOR_REQUIRED")

        if coordinator.policy.network != "regtest":
            raise M1Error("M2_REGTEST_REQUIRED")

        self._coordinator = coordinator

    def prepare_admission(self, proposal_hash):

        _require_hash(
            proposal_hash,
            "M2_PROPOSAL_HASH_INVALID",
        )

        coordinator = self._coordinator

        proposal = coordinator.load_proposal(
            proposal_hash
        )

        local_receipt = coordinator.durable_receipt(
            proposal_hash
        )

        row = coordinator.store.m1_v3_get_outbox(
            proposal_hash
        )

        if row is None or row["receipt_json"] is None:
            raise M1Error("M2_DURABLE_M1_RECEIPT_REQUIRED")

        request = json.loads(row["request_json"])
        payload = proposal.payload

        required = {
            "request_version",
            "policy_identity",
            "proposal_hash",
            "proposal_payload",
            "signed_envelopes",
            "signed_manifest",
            "signed_breaker",
            "expected",
            "target",
        }

        if type(request) is not dict or set(request) != required:
            raise M1Error("M2_REQUEST_SCHEMA_INVALID")

        if (
            type(request["request_version"]) is not int
            or request["request_version"] != 3
            or request["proposal_hash"] != proposal_hash
            or _canonical(request).decode("ascii")
                != row["request_json"]
            or _canonical(request["proposal_payload"])
                != _canonical(payload)
        ):
            raise M1Error("M2_REQUEST_BINDING_MISMATCH")

        if (
            payload.get("schema")
            != "thronos/settlement-intent-proposal/v0.5.6.0-m1"
            or payload.get("proposal_state") != "proposed_only"
            or payload.get("network") != "regtest"
        ):
            raise M1Error("M2_PROPOSAL_SCOPE_INVALID")

        for field in (
            "authorization_grant",
            "reservation",
            "execution",
        ):
            if field not in payload or payload[field] is not None:
                raise M1Error("M2_UNEXPECTED_EXECUTION_AUTHORITY")

        if _sha256(
            PROPOSAL_DOMAIN + _canonical(payload)
        ) != proposal_hash:
            raise M1Error("M2_PROPOSAL_HASH_MISMATCH")

        if _sha256(
            INTENT_DOMAIN + _canonical(payload["intent"])
        ) != payload["intent_hash"]:
            raise M1Error("M2_INTENT_HASH_MISMATCH")

        identity = coordinator._provider.policy_identity()

        if _canonical(identity) != _canonical(
            request["policy_identity"]
        ):
            raise M1Error("M2_POLICY_IDENTITY_MISMATCH")

        request_digest = _sha256(
            b"thronos/m1/evidence-commit-request/v3"
            + bytes([10])
            + _canonical(request)
        )

        if request_digest != row["request_digest"]:
            raise M1Error("M2_REQUEST_DIGEST_MISMATCH")

        # Obtain the exact receipt independently from the Witness.
        # This is historical receipt recovery, not fresh authority.
        remote_receipt = (
            coordinator.witness.submit_commit_request(
                request
            )
        )

        if (
            _canonical(remote_receipt)
                != _canonical(local_receipt)
            or remote_receipt["request_digest"]
                != request_digest
            or remote_receipt["proposal_hash"]
                != proposal_hash
        ):
            raise M1Error("M2_WITNESS_RECEIPT_CONFLICT")

        now = int(time.time())

        registry = coordinator.trust_registry

        registry.require_current(now=now)

        if (
            payload["trust_registry_revision"]
                != registry.revision
            or payload["trust_registry_digest"]
                != registry.manifest_digest
            or payload["trust_root_fingerprint"]
                != registry.root_fingerprint
        ):
            raise M1Error("M2_REGISTRY_CONTEXT_CHANGED")

        expected_registry = {
            "revision": registry.revision,
            "digest": registry.manifest_digest,
            "root_fingerprint": registry.root_fingerprint,
            "previous_digest": registry.previous_digest,
        }

        current_registry = (
            coordinator.witness.read_m1_registry_state()
        )

        if _canonical(current_registry) != _canonical(
            expected_registry
        ):
            raise M1Error("M2_WITNESS_REGISTRY_CONFLICT")

        breaker = (
            coordinator.witness.read_m1_circuit_breaker()
        )

        expected_breaker = {
            "version": payload["circuit_breaker_version"],
            "digest": payload["circuit_breaker_digest"],
            "payload": request["signed_breaker"],
        }

        if _canonical(breaker) != _canonical(
            expected_breaker
        ):
            raise M1Error("M2_BREAKER_CONTEXT_CHANGED")

        breaker_payload = breaker["payload"]

        if (
            breaker_payload.get("state") != "closed"
            or type(breaker_payload.get("expires_at")) is not int
            or type(breaker_payload.get("changed_at")) is not int
            or now < breaker_payload["changed_at"]
            or now >= breaker_payload["expires_at"]
        ):
            raise M1Error("M2_BREAKER_NOT_CURRENT")

        policy = coordinator._provider.resolve(
            **identity
        )

        created = payload["created_at"]

        if (
            type(created) is not int
            or created < 1
            or created > now
            or now - created > policy.max_evidence_age_seconds
        ):
            raise M1Error("M2_PROPOSAL_STALE")

        for envelope in request["signed_envelopes"]:

            if (
                type(envelope["expires_at"]) is not int
                or type(envelope["observed_at"]) is not int
                or envelope["expires_at"] <= now
                or envelope["observed_at"] > now
                or now - envelope["observed_at"]
                    > policy.max_evidence_age_seconds
            ):
                raise M1Error("M2_EVIDENCE_STALE")

        heads = coordinator.witness.read_all_checkpoints()

        for source_id, target in request["target"].items():

            if _canonical(heads.get(source_id)) != _canonical(
                target
            ):
                raise M1Error("M2_PROPOSAL_NOT_AT_CURRENT_HEAD")

        # This record is advisory only. It cannot authorize execution.
        record = {
            "schema": "thronos/m2/execution-admission/v1",
            "network": "regtest",
            "state": "preflight_only",
            "proposal_hash": proposal_hash,
            "intent_hash": payload["intent_hash"],
            "request_digest": request_digest,
            "policy_fingerprint": identity["policy_fingerprint"],
            "registry_digest": registry.manifest_digest,
            "breaker_digest": payload["circuit_breaker_digest"],
            "receipt_digest": _sha256(
                _canonical(remote_receipt)
            ),
            "checked_at": now,
            "authorization_grant": None,
            "reservation": None,
            "signing_enabled": False,
            "broadcast_enabled": False,
            "execution_enabled": False,
        }

        return {
            "admission_hash": _sha256(
                ADMISSION_DOMAIN + _canonical(record)
            ),
            "admission": record,
        }
