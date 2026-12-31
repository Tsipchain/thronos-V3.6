"""Fixture-only cryptographic profile for the Earn BTC payout v0.4 contract.

This module intentionally contains only deterministic regtest material.  It
does not hold a production signing key, access Bitcoin Core, or authorize a
real payout.  A valid signature is necessary but never sufficient to execute
Bitcoin: the caller must also pass the durable lease, fence, executor and
single-use checks owned by the payout engine.
"""

from __future__ import annotations

import base64
import hashlib
import json
import math
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)


GRANT_PROFILE = "ed25519-exec-grant-v1"
RECEIPT_PROFILE = "ed25519-reconciliation-receipt-v1"
SIGNATURE_ALGORITHM = "Ed25519"
SERVER_KEY_ID = "earn-backend-regtest-ed25519-2026-01"
FIXTURE_SEED = bytes(range(32))

GRANT_SIGNED_FIELDS = (
    "authorization_ref",
    "cashout_id",
    "engine_id",
    "expires_at",
    "fence_token",
    "grant_id",
    "grant_profile",
    "issued_at",
    "lease_expires_at",
    "lease_id",
    "network",
    "server_key_id",
    "signature_algorithm",
    "single_executor_id",
    "terms_hash",
)
GRANT_EXCLUDED_FIELDS = ("grant_hash", "grant_signature")

RECEIPT_SIGNED_FIELDS = (
    "approved_at",
    "authorization_ref",
    "canonical_state_hash",
    "case_id",
    "cashout_id",
    "decision",
    "evidence_hash",
    "expires_at",
    "policy_id",
    "receipt_id",
    "received_signers",
    "receipt_profile",
    "required_signers",
    "network",
    "server_key_id",
    "signature_algorithm",
)
RECEIPT_EXCLUDED_FIELDS = ("receipt_hash", "receipt_signature")

GRANT_HASH_DOMAIN = b"thronos/exec-grant/v1\n"
GRANT_SIGNATURE_DOMAIN = b"thronos/exec-grant-signature/v1\n"
RECEIPT_HASH_DOMAIN = b"thronos/reconciliation-receipt/v1\n"
RECEIPT_SIGNATURE_DOMAIN = b"thronos/reconciliation-receipt-signature/v1\n"


class DuplicateKeyError(ValueError):
    """Raised when canonical JSON input contains duplicate object keys."""


class CanonicalJsonError(ValueError):
    """Raised for values outside the canonical-json/v1 profile."""


class GrantVerificationError(ValueError):
    """Raised when an execution grant cannot authorize the requested context."""


class ReceiptVerificationError(ValueError):
    """Raised when a reconciliation receipt is not an approved backend receipt."""


def _normalize(value: Any) -> Any:
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise CanonicalJsonError("object keys must be strings")
            normalized_key = unicodedata.normalize("NFC", key)
            if normalized_key in normalized:
                raise DuplicateKeyError(f"duplicate key after NFC normalization: {normalized_key!r}")
            normalized[normalized_key] = _normalize(item)
        return dict(sorted(normalized.items(), key=lambda pair: pair[0].encode("utf-8")))
    if isinstance(value, bool) or value is None or isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value) or not value.is_integer():
            raise CanonicalJsonError("canonical-json/v1 permits finite integers only")
        return int(value)
    raise CanonicalJsonError(f"unsupported JSON value: {type(value).__name__}")


def canonical_json_v1(value: Any) -> bytes:
    """Return deterministic UTF-8 canonical-json/v1 bytes."""

    normalized = _normalize(value)
    return json.dumps(
        normalized,
        ensure_ascii=False,
        sort_keys=False,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def strict_json_loads(data: str | bytes) -> Any:
    """Parse JSON while rejecting duplicate keys, including NFC duplicates."""

    def pairs_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            normalized_key = unicodedata.normalize("NFC", key)
            if normalized_key in result:
                raise DuplicateKeyError(f"duplicate key after NFC normalization: {normalized_key!r}")
            result[normalized_key] = value
        return result

    return json.loads(data, object_pairs_hook=pairs_hook, parse_constant=lambda value: (_ for _ in ()).throw(CanonicalJsonError(value)))


def _domain_hash(domain: bytes, signed_fields: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(domain + canonical_json_v1(dict(signed_fields))).hexdigest()


def _b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    if not value or any(char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-" for char in value):
        raise ValueError("invalid unpadded base64url")
    if len(value) % 4 == 1:
        raise ValueError("invalid base64url length")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _parse_time(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        raise ValueError("timestamp must include an explicit timezone")
    return parsed.astimezone(timezone.utc)


def fixture_private_key() -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(FIXTURE_SEED)


def fixture_public_key_b64() -> str:
    return _b64url_encode(fixture_private_key().public_key().public_bytes_raw())


def fixture_keyring(*, status: str = "active") -> dict[str, dict[str, Any]]:
    return {
        SERVER_KEY_ID: {
            "key_id": SERVER_KEY_ID,
            "algorithm": SIGNATURE_ALGORITHM,
            "public_key": fixture_public_key_b64(),
            "environment": "regtest",
            "not_before": "2026-01-01T00:00:00Z",
            "not_after": "2027-01-01T00:00:00Z",
            "status": status,
        }
    }


def _grant_fields(grant: Mapping[str, Any]) -> dict[str, Any]:
    return {key: grant[key] for key in GRANT_SIGNED_FIELDS}


def _receipt_fields(receipt: Mapping[str, Any]) -> dict[str, Any]:
    return {key: receipt[key] for key in RECEIPT_SIGNED_FIELDS}


def grant_hash(grant: Mapping[str, Any]) -> str:
    return _domain_hash(GRANT_HASH_DOMAIN, _grant_fields(grant))


def grant_signed_bytes(grant: Mapping[str, Any]) -> bytes:
    return GRANT_SIGNATURE_DOMAIN + grant["grant_hash"].encode("ascii")


def receipt_hash(receipt: Mapping[str, Any]) -> str:
    return _domain_hash(RECEIPT_HASH_DOMAIN, _receipt_fields(receipt))


def receipt_signed_bytes(receipt: Mapping[str, Any]) -> bytes:
    return RECEIPT_SIGNATURE_DOMAIN + receipt["receipt_hash"].encode("ascii")


def make_execution_grant(fields: Mapping[str, Any], *, private_key: Ed25519PrivateKey | None = None) -> dict[str, Any]:
    grant = {
        "grant_profile": GRANT_PROFILE,
        "signature_algorithm": SIGNATURE_ALGORITHM,
        **dict(fields),
    }
    missing = [key for key in GRANT_SIGNED_FIELDS if key not in grant]
    if missing:
        raise ValueError(f"missing grant fields: {', '.join(missing)}")
    if _parse_time(grant["expires_at"]) > _parse_time(grant["lease_expires_at"]):
        raise ValueError("grant expiry cannot exceed lease expiry")
    grant["grant_hash"] = grant_hash(grant)
    key = private_key or fixture_private_key()
    grant["grant_signature"] = _b64url_encode(key.sign(grant_signed_bytes(grant)))
    return grant


def make_reconciliation_receipt(fields: Mapping[str, Any], *, private_key: Ed25519PrivateKey | None = None) -> dict[str, Any]:
    receipt = {
        "receipt_profile": RECEIPT_PROFILE,
        "signature_algorithm": SIGNATURE_ALGORITHM,
        **dict(fields),
    }
    missing = [key for key in RECEIPT_SIGNED_FIELDS if key not in receipt]
    if missing:
        raise ValueError(f"missing receipt fields: {', '.join(missing)}")
    if receipt["received_signers"] < receipt["required_signers"]:
        raise ValueError("backend policy requires all required signers")
    receipt["receipt_hash"] = receipt_hash(receipt)
    key = private_key or fixture_private_key()
    receipt["receipt_signature"] = _b64url_encode(key.sign(receipt_signed_bytes(receipt)))
    return receipt


def _key_record(keyring: Mapping[str, Mapping[str, Any]], key_id: str, network: str, now: datetime) -> Ed25519PublicKey:
    record = keyring.get(key_id)
    if not record or record.get("algorithm") != SIGNATURE_ALGORITHM:
        raise GrantVerificationError("unknown or incompatible server key")
    if record.get("status") != "active" or record.get("environment") != network:
        raise GrantVerificationError("server key is revoked, inactive or environment-mismatched")
    if not (_parse_time(record["not_before"]) <= now <= _parse_time(record["not_after"])):
        raise GrantVerificationError("server key is outside its validity period")
    try:
        raw = _b64url_decode(record["public_key"])
        if len(raw) != 32:
            raise ValueError("Ed25519 public keys must be 32 bytes")
        return Ed25519PublicKey.from_public_bytes(raw)
    except Exception as exc:
        raise GrantVerificationError("invalid trusted public key encoding") from exc


def verify_execution_grant(
    grant: Mapping[str, Any],
    *,
    keyring: Mapping[str, Mapping[str, Any]],
    expected_network: str,
    expected_engine_id: str,
    current_fence_token: int,
    expected_executor_id: str,
    now: str,
    revoked_grants: set[str] | None = None,
) -> None:
    current = _parse_time(now)
    if grant.get("grant_profile") != GRANT_PROFILE or grant.get("signature_algorithm") != SIGNATURE_ALGORITHM:
        raise GrantVerificationError("unsupported execution grant profile")
    if grant.get("network") != expected_network or grant.get("engine_id") != expected_engine_id:
        raise GrantVerificationError("grant network or engine binding mismatch")
    if grant.get("single_executor_id") != expected_executor_id:
        raise GrantVerificationError("grant executor binding mismatch")
    if grant.get("fence_token") != current_fence_token:
        raise GrantVerificationError("grant fence is stale")
    if revoked_grants and grant.get("grant_id") in revoked_grants:
        raise GrantVerificationError("grant has been revoked")
    issued = _parse_time(grant["issued_at"])
    expires = _parse_time(grant["expires_at"])
    lease_expires = _parse_time(grant["lease_expires_at"])
    if not issued <= current <= expires:
        raise GrantVerificationError("grant is outside its validity period")
    if expires > lease_expires:
        raise GrantVerificationError("grant outlives its lease")
    if grant.get("grant_hash") != grant_hash(grant):
        raise GrantVerificationError("grant hash mismatch")
    try:
        signature = _b64url_decode(grant["grant_signature"])
        _key_record(keyring, grant["server_key_id"], expected_network, current).verify(signature, grant_signed_bytes(grant))
    except (InvalidSignature, KeyError, ValueError) as exc:
        raise GrantVerificationError("invalid execution grant signature") from exc


def verify_reconciliation_receipt(
    receipt: Mapping[str, Any],
    *,
    keyring: Mapping[str, Mapping[str, Any]],
    expected_network: str,
    now: str,
) -> None:
    current = _parse_time(now)
    if receipt.get("receipt_profile") != RECEIPT_PROFILE or receipt.get("signature_algorithm") != SIGNATURE_ALGORITHM:
        raise ReceiptVerificationError("unsupported reconciliation receipt profile")
    if receipt.get("network") != expected_network:
        raise ReceiptVerificationError("receipt network mismatch")
    if receipt.get("received_signers", 0) < receipt.get("required_signers", 1):
        raise ReceiptVerificationError("receipt does not satisfy backend signer policy")
    if not _parse_time(receipt["approved_at"]) <= current <= _parse_time(receipt["expires_at"]):
        raise ReceiptVerificationError("receipt is outside its validity period")
    if receipt.get("receipt_hash") != receipt_hash(receipt):
        raise ReceiptVerificationError("receipt hash mismatch")
    try:
        signature = _b64url_decode(receipt["receipt_signature"])
        _key_record(keyring, receipt["server_key_id"], expected_network, current).verify(signature, receipt_signed_bytes(receipt))
    except (InvalidSignature, KeyError, ValueError) as exc:
        raise ReceiptVerificationError("invalid reconciliation receipt signature") from exc


@dataclass
class GrantExecutionGuard:
    """Test-only durable-state analogue for one-time execution fencing."""

    consumed: dict[str, str]

    @classmethod
    def empty(cls) -> "GrantExecutionGuard":
        return cls(consumed={})

    def consume(self, grant: Mapping[str, Any], tx_digest: str, **verify_kwargs: Any) -> str:
        verify_execution_grant(grant, **verify_kwargs)
        if not tx_digest.startswith("sha256:"):
            raise GrantVerificationError("transaction digest is required")
        old_digest = self.consumed.get(grant["grant_id"])
        if old_digest is not None:
            if old_digest == tx_digest:
                return "duplicate"
            raise GrantVerificationError("grant already consumed for another transaction")
        self.consumed[grant["grant_id"]] = tx_digest
        return "consumed"
