"""Forward-only Regtest authority rotation and audit-only retired-key verification."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Mapping

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .registry import (
    PINNED_REGISTRY_SHA256, PINNED_V0549_REGISTRY_SHA256, V0549_AUTHORITY_FINGERPRINT, assert_private_matches,
    assert_registry_role_pins, key_for_role, registry_release,
)
from .security import (
    ContractError, JOURNAL_CHECKPOINT_DOMAIN, b64u, canonical_json,
    digest_object, iso, parse_time, verify_object,
)

ROTATION_DOMAIN = b"thronos/regtest-authority-rotation/v0.5.4.9\n"
QUIESCENCE_DOMAIN = b"thronos/regtest-authority-rotation-quiescence/v0.5.4.9\n"
MIGRATION_DOMAIN = b"thronos/regtest-authority-rotation-migration-attestation/v0.5.4.9\n"
OPEN_EXECUTION_STATES = ("reserved", "signing_started", "signed", "broadcast", "reconciliation_required")
CERTIFICATE_FIELDS = {
    "profile", "rotation_id", "created_at", "authority_id", "from_epoch", "to_epoch",
    "from_checkpoint", "old_registry_sha256", "new_registry_sha256",
    "old_authority_key_id", "old_authority_fingerprint", "new_authority_key_id",
    "new_authority_fingerprint", "operator_key_id", "operator_fingerprint",
    "receipt_key_id", "receipt_fingerprint", "retired_grant_policy", "quiescence_hash",
}
QUIESCENCE_FIELDS = {
    "profile", "rotation_id", "created_at", "authority_id", "epoch", "sequence",
    "checkpoint_hash", "registry_sha256", "receipt_key_id", "receipt_fingerprint",
    "pending_count", "pending_digest",
}
MIGRATION_FIELDS = {"profile", "rotation_id", "created_at", "authority_id", "epoch", "sequence",
                    "checkpoint_hash", "previous_checkpoint_hash", "certificate_hash",
                    "registry_sha256", "receipt_key_id", "receipt_fingerprint"}


def registry_sha256(registry: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(canonical_json(dict(registry))).hexdigest()


def _role(registry: Mapping[str, Any], role: str) -> dict[str, Any]:
    rows = [dict(row) for row in registry.get("keys", []) if row.get("role") == role]
    if len(rows) != 1:
        raise ContractError("REGISTRY_ROLE_MISSING", f"expected one {role} role")
    return rows[0]


def _assert_registry_pair(old_registry: Mapping[str, Any], new_registry: Mapping[str, Any]) -> tuple[dict[str, Any], ...]:
    if registry_release(old_registry) != "v0547" or registry_release(new_registry) != "v0549":
        raise ContractError("REGISTRY_ROTATION_VERSION_INVALID", "rotation must advance from v0547 to v0549")
    assert_registry_role_pins(old_registry, "v0547")
    assert_registry_role_pins(new_registry, "v0549")
    if registry_sha256(old_registry) != PINNED_REGISTRY_SHA256:
        raise ContractError("HISTORICAL_REGISTRY_HASH_MISMATCH", "rotation history registry is not the pinned v0547 registry")
    if not PINNED_V0549_REGISTRY_SHA256 or registry_sha256(new_registry) != PINNED_V0549_REGISTRY_SHA256:
        raise ContractError("CURRENT_REGISTRY_HASH_MISMATCH", "new registry is not the package-pinned v0549 registry")
    authority_old = _role(old_registry, "authority")
    authority_new = _role(new_registry, "authority")
    operator_old, operator_new = _role(old_registry, "operator"), _role(new_registry, "operator")
    receipt_old, receipt_new = _role(old_registry, "receipt"), _role(new_registry, "receipt")
    if authority_new["fingerprint"] != V0549_AUTHORITY_FINGERPRINT or authority_new["key_id"] != "thronos-regtest-authority-v0549":
        raise ContractError("AUTHORITY_ROTATION_PIN_MISMATCH", "new Authority must match the v0549 out-of-band key ID and fingerprint")
    for role, old, new in (("operator", operator_old, operator_new), ("receipt", receipt_old, receipt_new)):
        for field in ("key_id", "identity", "public_key", "fingerprint"):
            if old.get(field) != new.get(field):
                raise ContractError("PRESERVED_ROLE_IDENTITY_MISMATCH", f"rotation changed the existing {role} {field}")
    if authority_old["key_id"] == authority_new["key_id"] or authority_old["fingerprint"] == authority_new["fingerprint"]:
        raise ContractError("AUTHORITY_ROTATION_NOT_NEW", "new Authority must have a distinct key ID and public key")
    return authority_old, authority_new, operator_old, operator_new, receipt_old, receipt_new


def _pending_reservations(journal) -> list[dict[str, str]]:
    rows = journal.db.execute(
        "SELECT authorization_ref,status FROM reservations WHERE status IN (" + ",".join("?" for _ in OPEN_EXECUTION_STATES) + ") ORDER BY authorization_ref",
        OPEN_EXECUTION_STATES,
    ).fetchall()
    return [{"authorization_ref": row["authorization_ref"], "status": row["status"]} for row in rows]


def create_quiescence_attestation(journal, old_registry: Mapping[str, Any], receipt_key: Ed25519PrivateKey,
                                  *, rotation_id: str, now: datetime) -> dict[str, Any]:
    receipt = key_for_role(old_registry, "receipt", now)
    assert_private_matches(receipt_key, receipt)
    checkpoint = journal.quiesce_for_authority_rotation(rotation_id)
    pending = _pending_reservations(journal)
    if pending:
        raise ContractError("ROTATION_PENDING_AUTHORIZATIONS", "revoke unclaimed grants and reconcile all other open executions before rotation")
    if checkpoint["epoch"] != 1:
        raise ContractError("ROTATION_SOURCE_EPOCH_INVALID", "v0549 migration expects the v0548 checkpoint epoch 1")
    fields = {
        "profile": "thronos-regtest-rotation-quiescence-v0.5.4.9",
        "rotation_id": rotation_id, "created_at": iso(now), "authority_id": checkpoint["authority_id"],
        "epoch": checkpoint["epoch"], "sequence": checkpoint["sequence"],
        "checkpoint_hash": checkpoint["checkpoint_hash"], "registry_sha256": registry_sha256(old_registry),
        "receipt_key_id": receipt["key_id"], "receipt_fingerprint": receipt["fingerprint"],
        "pending_count": 0, "pending_digest": digest_object(QUIESCENCE_DOMAIN, {"pending": pending}),
    }
    value_hash = digest_object(QUIESCENCE_DOMAIN, fields)
    return {**fields, "quiescence_hash": value_hash,
            "receipt_signature": b64u(receipt_key.sign(QUIESCENCE_DOMAIN + value_hash.encode("ascii")))}


def verify_quiescence_attestation(attestation: Mapping[str, Any], old_registry: Mapping[str, Any],
                                  expected_checkpoint: Mapping[str, Any], *, rotation_id: str) -> None:
    fields = {k: v for k, v in attestation.items() if k not in {"quiescence_hash", "receipt_signature"}}
    if set(fields) != QUIESCENCE_FIELDS or attestation.get("profile") != "thronos-regtest-rotation-quiescence-v0.5.4.9":
        raise ContractError("ROTATION_QUIESCENCE_INVALID", "quiescence attestation has an unsupported shape")
    if (attestation.get("rotation_id") != rotation_id or attestation.get("authority_id") != expected_checkpoint["authority_id"]
            or attestation.get("epoch") != expected_checkpoint["epoch"] or attestation.get("sequence") != expected_checkpoint["sequence"]
            or attestation.get("checkpoint_hash") != expected_checkpoint["checkpoint_hash"]
            or attestation.get("registry_sha256") != registry_sha256(old_registry) or attestation.get("pending_count") != 0):
        raise ContractError("ROTATION_QUIESCENCE_BINDING_MISMATCH", "quiescence does not bind the exact old checkpoint and registry")
    if attestation.get("pending_digest") != digest_object(QUIESCENCE_DOMAIN, {"pending": []}):
        raise ContractError("ROTATION_QUIESCENCE_PENDING_DIGEST_INVALID", "zero-open-reservation digest is not the canonical empty-set digest")
    record = key_for_role(old_registry, "receipt", parse_time(attestation["created_at"]))
    if record["key_id"] != attestation.get("receipt_key_id") or record["fingerprint"] != attestation.get("receipt_fingerprint"):
        raise ContractError("ROTATION_RECEIPT_IDENTITY_MISMATCH", "quiescence signer is not the preserved Receipt identity")
    verify_object(record["public_key"], QUIESCENCE_DOMAIN, fields, attestation["quiescence_hash"], attestation["receipt_signature"])


def create_rotation_certificate(old_registry: Mapping[str, Any], new_registry: Mapping[str, Any],
                                checkpoint: Mapping[str, Any], quiescence: Mapping[str, Any],
                                operator_key: Ed25519PrivateKey, new_authority_key: Ed25519PrivateKey,
                                *, rotation_id: str, now: datetime) -> dict[str, Any]:
    old_authority, new_authority, operator_old, operator_new, receipt_old, receipt_new = _assert_registry_pair(old_registry, new_registry)
    if checkpoint.get("epoch") != 1 or checkpoint.get("authority_id") != "thronos-earn-regtest-v0548":
        raise ContractError("ROTATION_SOURCE_CHECKPOINT_INVALID", "rotation is bound to the existing authority ID and epoch 1")
    verify_quiescence_attestation(quiescence, old_registry, checkpoint, rotation_id=rotation_id)
    if parse_time(quiescence["created_at"]) > now:
        raise ContractError("ROTATION_QUIESCENCE_TIME_INVALID", "quiescence attestation cannot be created after the rotation certificate")
    assert_private_matches(operator_key, operator_new)
    assert_private_matches(new_authority_key, new_authority)
    key_for_role(new_registry, "authority", now)
    key_for_role(new_registry, "operator", now)
    old_hash, new_hash = registry_sha256(old_registry), registry_sha256(new_registry)
    fields = {
        "profile": "thronos-regtest-authority-rotation-certificate-v0.5.4.9",
        "rotation_id": rotation_id, "created_at": iso(now), "authority_id": checkpoint["authority_id"],
        "from_epoch": 1, "to_epoch": 2, "from_checkpoint": dict(checkpoint),
        "old_registry_sha256": old_hash, "new_registry_sha256": new_hash,
        "old_authority_key_id": old_authority["key_id"], "old_authority_fingerprint": old_authority["fingerprint"],
        "new_authority_key_id": new_authority["key_id"], "new_authority_fingerprint": new_authority["fingerprint"],
        "operator_key_id": operator_new["key_id"], "operator_fingerprint": operator_new["fingerprint"],
        "receipt_key_id": receipt_new["key_id"], "receipt_fingerprint": receipt_new["fingerprint"],
        "retired_grant_policy": "historical-verification-only-no-execution",
        "quiescence_hash": quiescence["quiescence_hash"],
    }
    value_hash = digest_object(ROTATION_DOMAIN, fields)
    return {**fields, "certificate_hash": value_hash,
            "operator_signature": b64u(operator_key.sign(ROTATION_DOMAIN + value_hash.encode("ascii"))),
            "new_authority_signature": b64u(new_authority_key.sign(ROTATION_DOMAIN + value_hash.encode("ascii"))),
            "quiescence": dict(quiescence)}


def verify_rotation_certificate(certificate: Mapping[str, Any], old_registry: Mapping[str, Any],
                                new_registry: Mapping[str, Any]) -> dict[str, Any]:
    old_authority, new_authority, operator_old, operator_new, receipt_old, receipt_new = _assert_registry_pair(old_registry, new_registry)
    fields = {k: v for k, v in certificate.items() if k not in {"certificate_hash", "operator_signature", "new_authority_signature", "quiescence"}}
    if set(fields) != CERTIFICATE_FIELDS or set(certificate) != CERTIFICATE_FIELDS | {"certificate_hash", "operator_signature", "new_authority_signature", "quiescence"} or certificate.get("profile") != "thronos-regtest-authority-rotation-certificate-v0.5.4.9":
        raise ContractError("ROTATION_CERTIFICATE_INVALID", "certificate has an unsupported shape")
    if (fields["from_epoch"], fields["to_epoch"]) != (1, 2) or fields["authority_id"] != "thronos-earn-regtest-v0548":
        raise ContractError("ROTATION_EPOCH_INVALID", "only the single v0548 epoch 1 to v0549 epoch 2 transition is accepted")
    if fields["old_registry_sha256"] != registry_sha256(old_registry) or fields["new_registry_sha256"] != registry_sha256(new_registry):
        raise ContractError("ROTATION_REGISTRY_HASH_MISMATCH", "certificate does not bind the exact pinned registries")
    expected_roles = {
        "old_authority_key_id": old_authority["key_id"], "old_authority_fingerprint": old_authority["fingerprint"],
        "new_authority_key_id": new_authority["key_id"], "new_authority_fingerprint": V0549_AUTHORITY_FINGERPRINT,
        "operator_key_id": operator_new["key_id"], "operator_fingerprint": operator_new["fingerprint"],
        "receipt_key_id": receipt_new["key_id"], "receipt_fingerprint": receipt_new["fingerprint"],
        "retired_grant_policy": "historical-verification-only-no-execution",
    }
    if any(fields.get(k) != v for k, v in expected_roles.items()):
        raise ContractError("ROTATION_IDENTITY_MISMATCH", "certificate role identities or retired-grant policy differ from the pin")
    checkpoint = fields["from_checkpoint"]
    if checkpoint.get("epoch") != fields["from_epoch"] or checkpoint.get("authority_id") != fields["authority_id"]:
        raise ContractError("ROTATION_CHECKPOINT_BINDING_MISMATCH", "certificate does not bind the current epoch-1 checkpoint")
    if (checkpoint.get("profile") != "thronos-independent-regtest-rollback-witness-v0.5.4.8"
            or checkpoint.get("sequence", -1) < 1 or checkpoint.get("status") != "rotation_quiesced"
            or checkpoint.get("event_id") != "authority-rotation-quiesce:" + fields["rotation_id"]):
        raise ContractError("ROTATION_CHECKPOINT_INVALID", "source checkpoint is not the exact durable quiescence state")
    checkpoint_fields = {k: v for k, v in checkpoint.items() if k != "checkpoint_hash"}
    if digest_object(JOURNAL_CHECKPOINT_DOMAIN, checkpoint_fields) != checkpoint.get("checkpoint_hash"):
        raise ContractError("ROTATION_CHECKPOINT_HASH_INVALID", "source checkpoint hash does not verify")
    verify_quiescence_attestation(certificate["quiescence"], old_registry, checkpoint, rotation_id=fields["rotation_id"])
    if certificate["quiescence"].get("quiescence_hash") != fields["quiescence_hash"]:
        raise ContractError("ROTATION_QUIESCENCE_BINDING_MISMATCH", "certificate quiescence digest differs")
    value_hash = digest_object(ROTATION_DOMAIN, fields)
    if value_hash != certificate.get("certificate_hash"):
        raise ContractError("ROTATION_CERTIFICATE_HASH_MISMATCH", "rotation certificate hash is invalid")
    signed_at = parse_time(fields["created_at"])
    operator_at_time = key_for_role(old_registry, "operator", signed_at)
    authority_at_time = key_for_role(new_registry, "authority", signed_at)
    verify_object(operator_at_time["public_key"], ROTATION_DOMAIN, fields, value_hash, certificate["operator_signature"])
    verify_object(authority_at_time["public_key"], ROTATION_DOMAIN, fields, value_hash, certificate["new_authority_signature"])
    return dict(fields)


def rotation_checkpoint(previous: Mapping[str, Any], certificate: Mapping[str, Any]) -> dict[str, Any]:
    if previous != certificate.get("from_checkpoint"):
        raise ContractError("ROTATION_CHECKPOINT_STALE", "checkpoint is not the exact checkpoint authorized by this rotation")
    journal_hash = digest_object(JOURNAL_CHECKPOINT_DOMAIN, {
        "operation": "authority_rotation", "rotation_hash": certificate["certificate_hash"],
        "previous": previous["checkpoint_hash"],
    })
    fields = {
        "profile": previous["profile"], "authority_id": previous["authority_id"], "epoch": 2,
        "sequence": previous["sequence"] + 1, "previous_checkpoint_hash": previous["checkpoint_hash"],
        "event_id": f"authority-rotation:{certificate['rotation_id']}", "journal_hash": journal_hash,
        "status": "authority_rotated",
    }
    fields["checkpoint_hash"] = digest_object(JOURNAL_CHECKPOINT_DOMAIN, fields)
    return fields


def create_migration_attestation(certificate: Mapping[str, Any], old_registry: Mapping[str, Any],
                                 new_registry: Mapping[str, Any],
                                 checkpoint: Mapping[str, Any], receipt_key: Ed25519PrivateKey,
                                 *, now: datetime) -> dict[str, Any]:
    verify_rotation_certificate(certificate, old_registry, new_registry)
    target = rotation_checkpoint(certificate["from_checkpoint"], certificate)
    if dict(checkpoint) != target:
        raise ContractError("ROTATION_MIGRATION_CHECKPOINT_MISMATCH", "migration receipt must bind the deterministic epoch-2 checkpoint")
    receipt = key_for_role(new_registry, "receipt", now)
    assert_private_matches(receipt_key, receipt)
    fields = {
        "profile": "thronos-regtest-authority-rotation-migration-attestation-v0.5.4.9",
        "rotation_id": certificate["rotation_id"], "created_at": iso(now),
        "authority_id": target["authority_id"], "epoch": target["epoch"], "sequence": target["sequence"],
        "checkpoint_hash": target["checkpoint_hash"], "previous_checkpoint_hash": target["previous_checkpoint_hash"],
        "certificate_hash": certificate["certificate_hash"], "registry_sha256": registry_sha256(new_registry),
        "receipt_key_id": receipt["key_id"], "receipt_fingerprint": receipt["fingerprint"],
    }
    value_hash = digest_object(MIGRATION_DOMAIN, fields)
    return {**fields, "attestation_hash": value_hash,
            "receipt_signature": b64u(receipt_key.sign(MIGRATION_DOMAIN + value_hash.encode("ascii")))}


def verify_migration_attestation(attestation: Mapping[str, Any], certificate: Mapping[str, Any],
                                 old_registry: Mapping[str, Any], new_registry: Mapping[str, Any]) -> dict[str, Any]:
    verify_rotation_certificate(certificate, old_registry, new_registry)
    fields = {k: v for k, v in attestation.items() if k not in {"attestation_hash", "receipt_signature"}}
    if set(fields) != MIGRATION_FIELDS or set(attestation) != MIGRATION_FIELDS | {"attestation_hash", "receipt_signature"}:
        raise ContractError("ROTATION_MIGRATION_ATTESTATION_INVALID", "migration attestation has an unsupported shape")
    target = rotation_checkpoint(certificate["from_checkpoint"], certificate)
    expected = {
        "profile": "thronos-regtest-authority-rotation-migration-attestation-v0.5.4.9",
        "rotation_id": certificate["rotation_id"], "authority_id": target["authority_id"],
        "epoch": target["epoch"], "sequence": target["sequence"], "checkpoint_hash": target["checkpoint_hash"],
        "previous_checkpoint_hash": target["previous_checkpoint_hash"], "certificate_hash": certificate["certificate_hash"],
        "registry_sha256": registry_sha256(new_registry),
    }
    if any(fields.get(k) != v for k, v in expected.items()):
        raise ContractError("ROTATION_MIGRATION_BINDING_MISMATCH", "migration receipt does not bind the certified epoch-2 checkpoint and registry")
    receipt = key_for_role(new_registry, "receipt", parse_time(fields["created_at"]))
    if fields.get("receipt_key_id") != receipt["key_id"] or fields.get("receipt_fingerprint") != receipt["fingerprint"]:
        raise ContractError("ROTATION_RECEIPT_IDENTITY_MISMATCH", "migration receipt is not signed by preserved Receipt identity")
    value_hash = digest_object(MIGRATION_DOMAIN, fields)
    if value_hash != attestation.get("attestation_hash"):
        raise ContractError("ROTATION_MIGRATION_HASH_INVALID", "migration receipt hash is invalid")
    verify_object(receipt["public_key"], MIGRATION_DOMAIN, fields, value_hash, attestation["receipt_signature"])
    return target


def verify_retired_bundle_for_audit(bundle: Mapping[str, Any], old_registry: Mapping[str, Any]) -> dict[str, Any]:
    from .protocol import verify_bundle
    from .security import utc_now
    intent = verify_bundle(bundle, old_registry, now=utc_now(), allow_expired=True)
    if bundle["grant"].get("authority_key_id") != _role(old_registry, "authority")["key_id"]:
        raise ContractError("RETIRED_AUTHORITY_ID_MISMATCH", "historical grant is not signed by the retired Authority")
    return {"verified": True, "executable": False, "audit_only": True, "intent": intent,
            "grant_hash": bundle["grant"]["grant_hash"]}


def verify_retired_evidence_for_audit(bundle: Mapping[str, Any], receipt: Mapping[str, Any],
                                      events: list[Mapping[str, Any]], old_registry: Mapping[str, Any]) -> dict[str, Any]:
    from .protocol import verify_settlement_event, verify_signed_receipt
    result = verify_retired_bundle_for_audit(bundle, old_registry)
    verify_signed_receipt(receipt, old_registry, bundle, historical=True)
    checked_events = []
    for event in events:
        verify_settlement_event(event, old_registry, historical=True)
        if event.get("grant_hash") != bundle["grant"]["grant_hash"] or event.get("receipt_hash") != receipt.get("receipt_hash"):
            raise ContractError("HISTORICAL_EVENT_BINDING_MISMATCH", "historical event is not bound to this grant and receipt")
        checked_events.append(event.get("event_hash"))
    return {**result, "receipt_hash": receipt["receipt_hash"], "verified_event_hashes": checked_events}
