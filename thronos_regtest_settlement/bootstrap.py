"""One-time, dual-signed bootstrap for a never-initialized v0550 Regtest domain."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta
from typing import Any, Mapping

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .registry import (PINNED_V0550_REGISTRY_SHA256, assert_private_matches,
                       assert_registry_role_pins, key_for_role, registry_release)
from .security import (ContractError, JOURNAL_CHECKPOINT_DOMAIN, b64u,
                       canonical_json, digest_object, iso, parse_time, verify_object)
from .witness import WITNESS_PROFILE

FRESH_AUTHORITY_ID = "thronos-earn-regtest-v0550-fresh"
FRESH_BOOTSTRAP_PROFILE = "thronos-regtest-fresh-genesis-authorization-v0.5.5.0"
FRESH_BOOTSTRAP_DOMAIN = b"thronos/regtest/fresh-genesis-authorization/v0.5.5.0\n"
FRESH_GENESIS_PROFILE = "thronos-regtest-v0550-fresh-genesis-v1"
FRESH_BOOTSTRAP_TTL = timedelta(hours=4)
FRESH_STATE_EVIDENCE = {
    "classification": "verified_never_initialized",
    "journal_absent": True,
    "journal_anchor_absent": True,
    "journal_wal_shm_absent": True,
    "artifact_directory_absent": True,
    "witness_state": "uninitialized",
    "authority_rotations": 0,
    "open_reservations": 0,
}
AUTHORIZATION_FIELDS = {
    "profile", "bootstrap_id", "network", "authority_id", "authority_domain_id",
    "epoch", "registry_sha256", "state_evidence", "debian_preflight", "created_at", "expires_at",
    "operator_key_id", "operator_fingerprint", "authority_key_id",
    "authority_fingerprint", "authorization_hash", "operator_signature",
    "authority_signature",
}


def _validate_registry(registry: Mapping[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    if registry_release(registry) != "v0550":
        raise ContractError("FRESH_GENESIS_REGISTRY_INVALID", "fresh genesis requires the current pinned v0550 registry")
    assert_registry_role_pins(registry, "v0550")
    actual = "sha256:" + hashlib.sha256(canonical_json(dict(registry))).hexdigest()
    if actual != PINNED_V0550_REGISTRY_SHA256:
        raise ContractError("FRESH_GENESIS_REGISTRY_PIN_MISMATCH", "fresh genesis registry digest differs from the package pin")
    return key_for_role(registry, "operator"), key_for_role(registry, "authority")


def _signed_fields(authorization: Mapping[str, Any]) -> dict[str, Any]:
    return {key: authorization[key] for key in AUTHORIZATION_FIELDS
            if key not in {"authorization_hash", "operator_signature", "authority_signature"}}


def create_fresh_genesis_authorization(registry: Mapping[str, Any], operator_key: Ed25519PrivateKey,
                                       authority_key: Ed25519PrivateKey, *, now: datetime,
                                       expires_at: datetime, debian_preflight: Mapping[str, Any],
                                       bootstrap_id: str | None = None) -> dict[str, Any]:
    operator, authority = _validate_registry(registry)
    assert_private_matches(operator_key, operator)
    assert_private_matches(authority_key, authority)
    if expires_at <= now or expires_at - now > FRESH_BOOTSTRAP_TTL:
        raise ContractError("FRESH_GENESIS_AUTHORIZATION_TTL_INVALID", "bootstrap authorization must expire within four hours")
    preflight_fields = {"state", "candidate_for_fresh_genesis", "open_reservations", "witness_state"}
    if (set(debian_preflight) != preflight_fields or debian_preflight.get("state") != "verified_never_initialized"
            or debian_preflight.get("candidate_for_fresh_genesis") is not True
            or debian_preflight.get("open_reservations") != 0 or debian_preflight.get("witness_state") != "uninitialized"):
        raise ContractError("FRESH_GENESIS_DEBIAN_PREFLIGHT_INVALID", "bootstrap requires the Debian host's exact never-initialized inspection result")
    fields = {
        "profile": FRESH_BOOTSTRAP_PROFILE,
        "bootstrap_id": bootstrap_id or "fresh-genesis:" + secrets.token_hex(16),
        "network": "regtest", "authority_id": FRESH_AUTHORITY_ID,
        "authority_domain_id": FRESH_AUTHORITY_ID, "epoch": 1,
        "registry_sha256": "sha256:" + hashlib.sha256(canonical_json(dict(registry))).hexdigest(),
        "state_evidence": dict(FRESH_STATE_EVIDENCE),
        "debian_preflight": dict(debian_preflight),
        "created_at": iso(now), "expires_at": iso(expires_at),
        "operator_key_id": operator["key_id"], "operator_fingerprint": operator["fingerprint"],
        "authority_key_id": authority["key_id"], "authority_fingerprint": authority["fingerprint"],
    }
    value_hash = digest_object(FRESH_BOOTSTRAP_DOMAIN, fields)
    message = FRESH_BOOTSTRAP_DOMAIN + value_hash.encode("ascii")
    return {**fields, "authorization_hash": value_hash,
            "operator_signature": b64u(operator_key.sign(message)),
            "authority_signature": b64u(authority_key.sign(message))}


def verify_fresh_genesis_authorization(authorization: Mapping[str, Any], registry: Mapping[str, Any],
                                       *, now: datetime | None = None, allow_expired: bool = False) -> dict[str, Any]:
    if set(authorization) != AUTHORIZATION_FIELDS:
        raise ContractError("FRESH_GENESIS_AUTHORIZATION_FIELDS_INVALID", "fresh genesis approval has an unsupported field set")
    operator, authority = _validate_registry(registry)
    if (authorization.get("profile") != FRESH_BOOTSTRAP_PROFILE or authorization.get("network") != "regtest"
            or authorization.get("authority_id") != FRESH_AUTHORITY_ID
            or authorization.get("authority_domain_id") != FRESH_AUTHORITY_ID or authorization.get("epoch") != 1
            or authorization.get("registry_sha256") != "sha256:" + hashlib.sha256(canonical_json(dict(registry))).hexdigest()
            or authorization.get("state_evidence") != FRESH_STATE_EVIDENCE
            or not isinstance(authorization.get("debian_preflight"), Mapping)
            or set(authorization["debian_preflight"]) != {"state", "candidate_for_fresh_genesis", "open_reservations", "witness_state"}
            or authorization["debian_preflight"].get("state") != "verified_never_initialized"
            or authorization["debian_preflight"].get("candidate_for_fresh_genesis") is not True
            or authorization["debian_preflight"].get("open_reservations") != 0
            or authorization["debian_preflight"].get("witness_state") != "uninitialized"
            or not isinstance(authorization.get("bootstrap_id"), str) or not authorization["bootstrap_id"]):
        raise ContractError("FRESH_GENESIS_AUTHORIZATION_BINDING_MISMATCH", "approval does not bind this fresh v0550 Regtest authority domain and registry")
    if (authorization.get("operator_key_id") != operator["key_id"]
            or authorization.get("operator_fingerprint") != operator["fingerprint"]
            or authorization.get("authority_key_id") != authority["key_id"]
            or authorization.get("authority_fingerprint") != authority["fingerprint"]):
        raise ContractError("FRESH_GENESIS_IDENTITY_MISMATCH", "bootstrap signer identities differ from the pinned v0550 roles")
    created, expiry = parse_time(authorization["created_at"]), parse_time(authorization["expires_at"])
    if expiry <= created or expiry - created > FRESH_BOOTSTRAP_TTL:
        raise ContractError("FRESH_GENESIS_AUTHORIZATION_TTL_INVALID", "bootstrap authorization lifetime is invalid")
    if now is not None and not allow_expired and (created > now or expiry <= now):
        raise ContractError("FRESH_GENESIS_AUTHORIZATION_EXPIRED", "bootstrap authorization is not currently valid")
    fields = _signed_fields(authorization)
    value_hash = digest_object(FRESH_BOOTSTRAP_DOMAIN, fields)
    if value_hash != authorization["authorization_hash"]:
        raise ContractError("FRESH_GENESIS_AUTHORIZATION_HASH_INVALID", "bootstrap authorization digest is invalid")
    verify_object(operator["public_key"], FRESH_BOOTSTRAP_DOMAIN, fields, value_hash, authorization["operator_signature"])
    verify_object(authority["public_key"], FRESH_BOOTSTRAP_DOMAIN, fields, value_hash, authorization["authority_signature"])
    return {"verified": True, "executable": False, "bootstrap_id": authorization["bootstrap_id"],
            "authority_id": FRESH_AUTHORITY_ID, "epoch": 1, "registry_sha256": authorization["registry_sha256"],
            "authorization_hash": value_hash, "expires_at": authorization["expires_at"]}


def fresh_genesis_checkpoint(authorization: Mapping[str, Any], registry: Mapping[str, Any], *, now: datetime | None = None,
                             allow_expired: bool = False) -> dict[str, Any]:
    verified = verify_fresh_genesis_authorization(authorization, registry, now=now, allow_expired=allow_expired)
    zero = "sha256:" + "0" * 64
    body = {
        "profile": WITNESS_PROFILE, "authority_id": FRESH_AUTHORITY_ID,
        "authority_domain_id": FRESH_AUTHORITY_ID, "epoch": 1, "sequence": 0,
        "previous_checkpoint_hash": zero, "event_id": "fresh-genesis:" + verified["bootstrap_id"],
        "journal_hash": verified["authorization_hash"], "status": "initialized",
        "genesis_profile": FRESH_GENESIS_PROFILE,
        "genesis_id": verified["bootstrap_id"],
        "registry_sha256": verified["registry_sha256"],
        "bootstrap_authorization_hash": verified["authorization_hash"],
    }
    return {**body, "checkpoint_hash": digest_object(JOURNAL_CHECKPOINT_DOMAIN, body)}


def fresh_journal_bound_checkpoint(genesis: Mapping[str, Any]) -> dict[str, Any]:
    if (genesis.get("authority_id") != FRESH_AUTHORITY_ID or genesis.get("epoch") != 1
            or genesis.get("genesis_profile") != FRESH_GENESIS_PROFILE or genesis.get("sequence") != 0):
        raise ContractError("FRESH_GENESIS_CHECKPOINT_INVALID", "journal binding requires the exact fresh v0550 genesis checkpoint")
    body = {key: genesis[key] for key in (
        "profile", "authority_id", "authority_domain_id", "epoch", "genesis_profile", "genesis_id",
        "registry_sha256", "bootstrap_authorization_hash")}
    body.update({"sequence": 1, "previous_checkpoint_hash": genesis["checkpoint_hash"],
        "event_id": "fresh-genesis-journal-bound:" + genesis["genesis_id"],
        "journal_hash": digest_object(JOURNAL_CHECKPOINT_DOMAIN, {
            "operation": "fresh_genesis_journal_bind", "genesis_id": genesis["genesis_id"],
            "authorization_hash": genesis["bootstrap_authorization_hash"], "previous": genesis["checkpoint_hash"]}),
        "status": "journal_bound"})
    return {**body, "checkpoint_hash": digest_object(JOURNAL_CHECKPOINT_DOMAIN, body)}
