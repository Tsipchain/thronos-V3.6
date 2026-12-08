"""Fail-closed v0.5.5.0 signer identity recovery contracts.

This module only inspects local signer state and verifies signed recovery evidence.
It never talks to Bitcoin Core or signs/broadcasts a transaction.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Mapping

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .registry import (
    V0549_AUTHORITY_FINGERPRINT, V0550_OPERATOR_FINGERPRINT,
    V0550_RECEIPT_FINGERPRINT, assert_private_matches,
    assert_registry_role_pins, key_for_role, key_fingerprint,
    registry_release,
)
from .rotation import registry_sha256, verify_quiescence_attestation
from .security import (
    ContractError, JOURNAL_CHECKPOINT_DOMAIN, b64u, b64u_decode,
    canonical_json, digest_object, parse_time, public_key_bytes,
    verify_signature,
)
from .witness import WITNESS_PROFILE

RECOVERY_DOMAIN = b"thronos/regtest-authority-operator-recovery/v0.5.5.0\n"
RECOVERY_PROFILE = "thronos-regtest-initialized-state-recovery-v0.5.5.0"
RECOVERY_TTL = timedelta(hours=24)
# Deliberately unset in this candidate.  A fingerprint supplied beside a
# recovery certificate is not an independent trust pin.  A later reviewed
# release may set this only after the external governance/recovery authority
# has been established out of band.
PINNED_RECOVERY_ANCHOR_FINGERPRINT: str | None = None
OPEN_STATES = ("reserved", "signing_started", "signed", "broadcast", "reconciliation_required")
RECOVERY_FIELDS = {
    "profile", "recovery_id", "created_at", "expires_at", "network", "authority_id",
    "source_epoch", "target_epoch", "source_checkpoint", "source_registry_sha256",
    "target_registry_sha256", "source_authority_key_id", "source_authority_fingerprint",
    "source_operator_key_id", "source_operator_fingerprint", "target_authority_key_id",
    "target_authority_fingerprint", "target_operator_key_id", "target_operator_fingerprint",
    "receipt_key_id", "receipt_fingerprint", "retired_grant_policy", "recovery_anchor_key_id",
    "recovery_anchor_fingerprint", "quiescence_hash",
}
RECOVERY_SIGNATURES = {"recovery_anchor_signature", "authority_ack_signature", "operator_approval_signature"}


def _role(registry: Mapping[str, Any], role: str) -> dict[str, Any]:
    rows = [dict(row) for row in registry.get("keys", []) if row.get("role") == role]
    if len(rows) != 1:
        raise ContractError("REGISTRY_ROLE_MISSING", f"expected one {role} role")
    return rows[0]


def _local_checkpoint(db: sqlite3.Connection) -> tuple[dict[str, Any], int]:
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"state", "checkpoints", "reservations"}.issubset(tables):
        raise ContractError("RECOVERY_JOURNAL_SCHEMA_UNKNOWN", "journal is present but is not a recognized integrated settlement journal")
    row = db.execute("SELECT * FROM state WHERE id=1").fetchone()
    if row is None:
        raise ContractError("RECOVERY_JOURNAL_STATE_MISSING", "journal state row is absent")
    names = [item[0] for item in db.execute("SELECT * FROM state LIMIT 0").description]
    state = dict(zip(names, row))
    checkpoint = {
        "profile": WITNESS_PROFILE,
        "authority_id": state["authority_id"], "epoch": int(state["epoch"]),
        "sequence": int(state["sequence"]), "checkpoint_hash": state["checkpoint_hash"],
        "previous_checkpoint_hash": state["previous_checkpoint_hash"],
        "event_id": state["event_id"], "journal_hash": state["journal_hash"],
        "status": state["status"],
    }
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "genesis_identity" in tables:
        identity = db.execute("SELECT genesis_profile,genesis_id,authority_domain_id,registry_sha256,bootstrap_authorization_hash FROM genesis_identity WHERE id=1").fetchone()
        if identity is None:
            raise ContractError("RECOVERY_GENESIS_IDENTITY_MISSING", "fresh genesis identity record is absent")
        checkpoint.update(dict(zip(("genesis_profile", "genesis_id", "authority_domain_id", "registry_sha256", "bootstrap_authorization_hash"), identity)))
        if checkpoint["authority_id"] != checkpoint["authority_domain_id"] or checkpoint["epoch"] != 1:
            raise ContractError("RECOVERY_GENESIS_DOMAIN_INVALID", "fresh genesis marker does not match the durable authority identity")
    checkpoint_row = db.execute("SELECT * FROM checkpoints WHERE sequence=?", (checkpoint["sequence"],)).fetchone()
    if checkpoint_row is None or checkpoint_row["checkpoint_hash"] != checkpoint["checkpoint_hash"]:
        raise ContractError("RECOVERY_CHECKPOINT_ROW_MISMATCH", "journal checkpoint row does not match the state table")
    if checkpoint["sequence"] > 0:
        fields = {key: value for key, value in checkpoint.items() if key != "checkpoint_hash"}
        if digest_object(JOURNAL_CHECKPOINT_DOMAIN, fields) != checkpoint["checkpoint_hash"]:
            raise ContractError("RECOVERY_CHECKPOINT_HASH_INVALID", "journal checkpoint hash is invalid")
    anchor = None
    open_count = db.execute(
        "SELECT COUNT(*) FROM reservations WHERE status IN (" + ",".join("?" for _ in OPEN_STATES) + ")", OPEN_STATES
    ).fetchone()[0]
    return checkpoint, int(open_count)


def inspect_recovery_state(journal_path: str | Path, artifact_dir: str | Path, witness) -> dict[str, Any]:
    """Classify only the exact integrated journal, its anchor/artifacts, and independent witness.

    Never-initialized is returned only when all local durable paths are absent and
    the separately administered witness explicitly reports WITNESS_NOT_INITIALIZED.
    Any missing, stale, unavailable, or inconsistent component is ambiguous/unsafe.
    """
    journal = Path(journal_path)
    anchor = Path(str(journal) + ".anchor.json")
    local_candidates = [journal, Path(str(journal) + "-wal"), Path(str(journal) + "-shm"), anchor]
    artifacts = Path(artifact_dir)
    local_present = any(path.exists() for path in local_candidates)
    artifact_present = artifacts.exists()  # even an empty pre-existing artifact directory is ambiguous
    try:
        remote = witness.read()
        witness_uninitialized = isinstance(remote, Mapping) and remote.get("state") == "uninitialized" and remote.get("checkpoint") is None
    except ContractError as exc:
        if exc.code != "WITNESS_NOT_INITIALIZED":
            return {"state": "unsafe_or_unknown", "recovery_allowed": False, "reason": exc.code}
        remote, witness_uninitialized = {"state": "uninitialized", "checkpoint": None}, True
    if not local_present and not artifact_present and witness_uninitialized:
        return {"state": "verified_never_initialized", "recovery_allowed": False,
                "checkpoint": None, "open_reservations": 0,
                "witness_state": "uninitialized",
                "candidate_for_fresh_genesis": True, "executable": False,
                "proof": "journal, anchor, WAL/SHM and signed artifact directory absent; independent witness explicitly uninitialized"}
    if not journal.is_file():
        return {"state": "unsafe_or_unknown", "recovery_allowed": False,
                "reason": "partial_local_state_or_missing_journal", "witness_state": "uninitialized" if witness_uninitialized else "initialized_or_unavailable"}
    try:
        uri = journal.resolve().as_uri() + "?mode=ro"
        db = sqlite3.connect(uri, uri=True, timeout=1)
        db.row_factory = sqlite3.Row
        try:
            checkpoint, open_count = _local_checkpoint(db)
        finally:
            db.close()
        anchor_value = json.loads(anchor.read_text(encoding="utf-8"))
        expected_anchor = {key: checkpoint[key] for key in ("authority_id", "epoch", "sequence", "checkpoint_hash", "previous_checkpoint_hash")}
        expected_anchor.update({key: checkpoint[key] for key in ("authority_domain_id", "genesis_profile", "genesis_id", "registry_sha256", "bootstrap_authorization_hash") if key in checkpoint})
        if anchor_value != expected_anchor:
            raise ContractError("RECOVERY_LOCAL_ANCHOR_MISMATCH", "local anchor differs from journal checkpoint")
        if witness_uninitialized or dict(remote) != checkpoint:
            raise ContractError("RECOVERY_WITNESS_MISMATCH", "independent witness differs from the exact journal checkpoint")
        return {"state": "initialized_synchronized", "recovery_allowed": False,
                "checkpoint": checkpoint, "open_reservations": open_count,
                "candidate_for_external_recovery_review": True, "executable": False,
                "ready_for_authorized_recovery": open_count == 0 and checkpoint["epoch"] == 1 and checkpoint["status"] == "rotation_quiesced"}
    except Exception as exc:
        code = exc.code if isinstance(exc, ContractError) else "RECOVERY_STATE_UNREADABLE"
        return {"state": "unsafe_or_unknown", "recovery_allowed": False, "reason": code,
                "witness_state": "uninitialized" if witness_uninitialized else "initialized_or_unavailable"}


def recovery_target_checkpoint(source: Mapping[str, Any], recovery_id: str, certificate_hash: str) -> dict[str, Any]:
    if source.get("epoch") != 1 or source.get("status") != "rotation_quiesced":
        raise ContractError("RECOVERY_SOURCE_NOT_QUIESCENT", "only a synchronized epoch-1 zero-open quiescence checkpoint can migrate")
    journal_hash = digest_object(JOURNAL_CHECKPOINT_DOMAIN, {
        "operation": "authority_operator_recovery", "recovery_id": recovery_id,
        "certificate_hash": certificate_hash, "previous": source["checkpoint_hash"],
    })
    fields = {
        "profile": WITNESS_PROFILE, "authority_id": source["authority_id"], "epoch": 2,
        "sequence": int(source["sequence"]) + 1, "previous_checkpoint_hash": source["checkpoint_hash"],
        "event_id": "authority-operator-recovery:" + recovery_id,
        "journal_hash": journal_hash, "status": "recovered",
    }
    return {**fields, "checkpoint_hash": digest_object(JOURNAL_CHECKPOINT_DOMAIN, fields)}


def create_recovery_authorization(source_registry: Mapping[str, Any], target_registry: Mapping[str, Any],
                                  checkpoint: Mapping[str, Any], quiescence: Mapping[str, Any],
                                  authority_key: Ed25519PrivateKey, operator_key: Ed25519PrivateKey,
                                  recovery_anchor_key: Ed25519PrivateKey, recovery_anchor_record: Mapping[str, Any],
                                  *, recovery_id: str, now: datetime, expires_at: datetime) -> dict[str, Any]:
    """Create a three-party authorization locally; no key loading or I/O is performed here."""
    assert_registry_role_pins(source_registry, "v0547")
    assert_registry_role_pins(target_registry, "v0550")
    if registry_release(source_registry) != "v0547" or registry_release(target_registry) != "v0550":
        raise ContractError("RECOVERY_REGISTRY_PAIR_INVALID", "recovery must bridge pinned v0547 source state to pinned v0550 target registry")
    if not recovery_id or len(recovery_id) > 128:
        raise ContractError("RECOVERY_ID_INVALID", "recovery ID must be a non-empty bounded value")
    if expires_at <= now or expires_at - now > RECOVERY_TTL:
        raise ContractError("RECOVERY_EXPIRY_INVALID", "recovery authorization lifetime must be at most 24 hours")
    if dict(quiescence).get("checkpoint_hash") != checkpoint.get("checkpoint_hash"):
        raise ContractError("RECOVERY_QUIESCENCE_BINDING_MISMATCH", "quiescence does not bind supplied source checkpoint")
    verify_quiescence_attestation(quiescence, source_registry, checkpoint, rotation_id=recovery_id)
    source_authority, source_operator = _role(source_registry, "authority"), _role(source_registry, "operator")
    target_authority, target_operator, receipt = (_role(target_registry, role) for role in ("authority", "operator", "receipt"))
    anchor_key_id = recovery_anchor_record.get("key_id")
    anchor_fp = recovery_anchor_record.get("fingerprint")
    if (recovery_anchor_record.get("role") != "independent_recovery" or recovery_anchor_record.get("algorithm") != "Ed25519"
            or recovery_anchor_record.get("status") != "active" or not anchor_key_id or not anchor_fp
            or key_fingerprint(recovery_anchor_record.get("public_key", "")) != anchor_fp):
        raise ContractError("INDEPENDENT_RECOVERY_ANCHOR_INVALID", "recovery anchor must be a separately administered active Ed25519 identity")
    assert_private_matches(authority_key, target_authority)
    assert_private_matches(operator_key, target_operator)
    anchor_public = b64u(public_key_bytes(recovery_anchor_key.public_key()))
    if anchor_public != recovery_anchor_record.get("public_key"):
        raise ContractError("INDEPENDENT_RECOVERY_ANCHOR_KEY_MISMATCH", "recovery signing key does not match its public anchor")
    if checkpoint.get("epoch") != 1 or checkpoint.get("authority_id") != "thronos-earn-regtest-v0548":
        raise ContractError("RECOVERY_SOURCE_CHECKPOINT_INVALID", "only the verified v0548 epoch-1 authority domain is supported")
    fields = {
        "profile": RECOVERY_PROFILE, "recovery_id": recovery_id, "created_at": now.isoformat().replace("+00:00", "Z"),
        "expires_at": expires_at.isoformat().replace("+00:00", "Z"), "network": "regtest",
        "authority_id": checkpoint["authority_id"], "source_epoch": 1, "target_epoch": 2,
        "source_checkpoint": dict(checkpoint), "source_registry_sha256": registry_sha256(source_registry),
        "target_registry_sha256": registry_sha256(target_registry),
        "source_authority_key_id": source_authority["key_id"], "source_authority_fingerprint": source_authority["fingerprint"],
        "source_operator_key_id": source_operator["key_id"], "source_operator_fingerprint": source_operator["fingerprint"],
        "target_authority_key_id": target_authority["key_id"], "target_authority_fingerprint": target_authority["fingerprint"],
        "target_operator_key_id": target_operator["key_id"], "target_operator_fingerprint": target_operator["fingerprint"],
        "receipt_key_id": receipt["key_id"], "receipt_fingerprint": receipt["fingerprint"],
        "retired_grant_policy": "historical-verification-only-no-active-execution",
        "recovery_anchor_key_id": anchor_key_id, "recovery_anchor_fingerprint": anchor_fp,
        "quiescence_hash": quiescence["quiescence_hash"],
    }
    digest = digest_object(RECOVERY_DOMAIN, fields)
    message = RECOVERY_DOMAIN + digest.encode("ascii")
    return {**fields, "authorization_hash": digest,
            "recovery_anchor_signature": b64u(recovery_anchor_key.sign(message)),
            "authority_ack_signature": b64u(authority_key.sign(message)),
            "operator_approval_signature": b64u(operator_key.sign(message)),
            "quiescence": dict(quiescence)}


def verify_recovery_authorization(authorization: Mapping[str, Any], source_registry: Mapping[str, Any],
                                  target_registry: Mapping[str, Any], source_checkpoint: Mapping[str, Any],
                                  recovery_anchor_record: Mapping[str, Any] | None,
                                  expected_recovery_anchor_fingerprint: str | None,
                                  *, now: datetime) -> dict[str, Any]:
    if PINNED_RECOVERY_ANCHOR_FINGERPRINT is None:
        raise ContractError("INDEPENDENT_RECOVERY_ANCHOR_NOT_PINNED", "initialized-state recovery is disabled until an independent recovery fingerprint is pinned through the external trust process")
    if recovery_anchor_record is None or not expected_recovery_anchor_fingerprint:
        raise ContractError("INDEPENDENT_RECOVERY_ANCHOR_REQUIRED", "initialized signer state is blocked until an independently administered recovery anchor is pinned")
    if expected_recovery_anchor_fingerprint != PINNED_RECOVERY_ANCHOR_FINGERPRINT:
        raise ContractError("INDEPENDENT_RECOVERY_ANCHOR_PIN_MISMATCH", "caller-supplied recovery fingerprint differs from the package pin")
    if set(authorization) != RECOVERY_FIELDS | RECOVERY_SIGNATURES | {"authorization_hash", "quiescence"}:
        raise ContractError("RECOVERY_AUTHORIZATION_SHAPE_INVALID", "recovery authorization has missing or unrecognized fields")
    fields = {key: authorization[key] for key in RECOVERY_FIELDS}
    if fields["profile"] != RECOVERY_PROFILE or fields["network"] != "regtest":
        raise ContractError("RECOVERY_SCOPE_INVALID", "authorization is not scoped to the v0550 Regtest recovery profile")
    assert_registry_role_pins(source_registry, "v0547")
    assert_registry_role_pins(target_registry, "v0550")
    if registry_release(source_registry) != "v0547" or registry_release(target_registry) != "v0550":
        raise ContractError("RECOVERY_REGISTRY_PAIR_INVALID", "recovery must use pinned v0547 source and v0550 target registries")
    if dict(fields["source_checkpoint"]) != dict(source_checkpoint):
        raise ContractError("RECOVERY_CHECKPOINT_BINDING_MISMATCH", "authorization does not bind the exact current journal and witness checkpoint")
    if (fields["source_epoch"], fields["target_epoch"], fields["authority_id"]) != (1, 2, "thronos-earn-regtest-v0548"):
        raise ContractError("RECOVERY_EPOCH_INVALID", "only the v0548 epoch-1 to v0550 epoch-2 migration is supported")
    if source_checkpoint.get("epoch") != 1 or source_checkpoint.get("status") != "rotation_quiesced":
        raise ContractError("RECOVERY_SOURCE_NOT_QUIESCENT", "source must be a zero-open, witnessed epoch-1 quiescence checkpoint")
    if fields["source_registry_sha256"] != registry_sha256(source_registry) or fields["target_registry_sha256"] != registry_sha256(target_registry):
        raise ContractError("RECOVERY_REGISTRY_HASH_MISMATCH", "authorization does not bind the package-pinned source and target registries")
    old_authority, old_operator = _role(source_registry, "authority"), _role(source_registry, "operator")
    authority, operator, receipt = (_role(target_registry, role) for role in ("authority", "operator", "receipt"))
    expected_roles = {
        "source_authority_key_id": old_authority["key_id"], "source_authority_fingerprint": old_authority["fingerprint"],
        "source_operator_key_id": old_operator["key_id"], "source_operator_fingerprint": old_operator["fingerprint"],
        "target_authority_key_id": authority["key_id"], "target_authority_fingerprint": V0549_AUTHORITY_FINGERPRINT,
        "target_operator_key_id": operator["key_id"], "target_operator_fingerprint": V0550_OPERATOR_FINGERPRINT,
        "receipt_key_id": receipt["key_id"], "receipt_fingerprint": V0550_RECEIPT_FINGERPRINT,
        "retired_grant_policy": "historical-verification-only-no-active-execution",
    }
    if any(fields.get(key) != value for key, value in expected_roles.items()):
        raise ContractError("RECOVERY_IDENTITY_BINDING_MISMATCH", "retired, active or preserved identities differ from the pinned registry")
    created, expires = parse_time(fields["created_at"]), parse_time(fields["expires_at"])
    if expires <= created or expires - created > RECOVERY_TTL or now < created or now >= expires:
        raise ContractError("RECOVERY_AUTHORIZATION_EXPIRED", "recovery authorization is expired, future-dated, or exceeds its 24-hour lifetime")
    anchor = recovery_anchor_record
    anchor_fp = anchor.get("fingerprint")
    if (anchor.get("role") != "independent_recovery" or anchor.get("algorithm") != "Ed25519"
            or anchor.get("status") != "active" or anchor_fp != expected_recovery_anchor_fingerprint
            or fields["recovery_anchor_fingerprint"] != expected_recovery_anchor_fingerprint
            or key_fingerprint(anchor.get("public_key", "")) != anchor_fp
            or anchor.get("key_id") != fields["recovery_anchor_key_id"]):
        raise ContractError("INDEPENDENT_RECOVERY_ANCHOR_MISMATCH", "recovery anchor is not the separately pinned, active trust identity")
    role_fingerprints = {row["fingerprint"] for reg in (source_registry, target_registry) for row in reg["keys"]}
    if anchor_fp in role_fingerprints:
        raise ContractError("RECOVERY_ANCHOR_NOT_INDEPENDENT", "recovery anchor must be distinct from all current and historical role keys")
    quiescence = authorization["quiescence"]
    if quiescence.get("quiescence_hash") != fields["quiescence_hash"]:
        raise ContractError("RECOVERY_QUIESCENCE_BINDING_MISMATCH", "authorization does not bind the Receipt-signed quiescence evidence")
    verify_quiescence_attestation(quiescence, source_registry, source_checkpoint, rotation_id=fields["recovery_id"])
    digest = digest_object(RECOVERY_DOMAIN, fields)
    if digest != authorization["authorization_hash"]:
        raise ContractError("RECOVERY_AUTHORIZATION_HASH_INVALID", "recovery authorization digest does not match its canonical payload")
    message = RECOVERY_DOMAIN + digest.encode("ascii")
    verify_signature(anchor["public_key"], message, authorization["recovery_anchor_signature"])
    verify_signature(authority["public_key"], message, authorization["authority_ack_signature"])
    verify_signature(operator["public_key"], message, authorization["operator_approval_signature"])
    target = recovery_target_checkpoint(source_checkpoint, fields["recovery_id"], digest)
    return {"verified": True, "executable": False, "recovery_id": fields["recovery_id"],
            "authorization_hash": digest, "source_checkpoint": dict(source_checkpoint),
            "target_checkpoint": target, "requires_operator_commit": True}
