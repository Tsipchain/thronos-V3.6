"""Fixture-only dynamic Regtest authorization for payout-engine v0.5.1.1.

This module is deliberately not a payout engine.  It accepts operator-supplied
Regtest evidence, validates its shape and arithmetic, derives fresh hashes and
Ed25519 authorizations, and exposes a small authenticated lease-status fixture.
It never talks to Bitcoin Core, signs a real transaction, or broadcasts one.

The operator evidence is explicitly marked as fixture input.  It is not an
independent production attestation and must never be promoted to production
reserve evidence merely because this reference verifier accepts it.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import tempfile
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from .btc_payout_engine_v04_crypto import (
    GrantVerificationError,
    SERVER_KEY_ID,
    SIGNATURE_ALGORITHM,
    canonical_json_v1,
    fixture_keyring,
    fixture_private_key,
    make_execution_grant,
    verify_execution_grant,
)


DYNAMIC_VERSION = "btc-payout-engine/v0.5.1.1-dynamic-regtest"
REGTEST_GENESIS_HASH = "0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206"
DEFAULT_REGTEST_DESTINATION = "bcrt1qua30al0g4drzhensmavmfhqfcr08psppd7852r"
FIXTURE_INPUT_SOURCE = "fixture-operator-input"
FIXTURE_SCOPE = "regtest-reference-only"
LEASE_STATUS_PROFILE = "ed25519-lease-status-v1"
PREPARED_GRANT_PROFILE = "ed25519-prepared-exec-grant-v1"
LEASE_STATUS_HASH_DOMAIN = b"thronos/lease-status/v1\n"
LEASE_STATUS_SIGNATURE_DOMAIN = b"thronos/lease-status-signature/v1\n"
PREPARED_GRANT_HASH_DOMAIN = b"thronos/prepared-exec-grant/v1\n"
PREPARED_GRANT_SIGNATURE_DOMAIN = b"thronos/prepared-exec-grant-signature/v1\n"
PREPARED_GRANT_ID_DOMAIN = b"thronos/prepared-exec-grant-id/v1\n"
LEASE_STATUS_PATH = "/fixture/v0.5.1.1/lease-status"
FIXTURE_AUTH_SECRET = b"thronos-v0511-dynamic-regtest-fixture-only"
PREPARED_AUTHORIZATION_REGISTRY_PROFILE = "immutable-prepared-authorization-registry-v1"
PREPARED_AUTHORIZATION_JOURNAL_VERSION = 1

HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

_BECH32_CHARSET = "qpzry9x8gf2tvdw0s3jn54khce6mua7l"
_BECH32_REV = {char: index for index, char in enumerate(_BECH32_CHARSET)}

LEASE_STATUS_SIGNED_FIELDS = (
    "authorization_ref",
    "cashout_id",
    "engine_id",
    "expires_at",
    "fence_token",
    "lease_expires_at",
    "lease_id",
    "lease_status",
    "lease_status_profile",
    "network",
    "observed_at",
    "server_key_id",
    "signature_algorithm",
    "single_executor_id",
    "terms_hash",
)

PREPARED_GRANT_SIGNED_FIELDS = (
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
    "prepared_tx_sha256",
    "server_key_id",
    "signature_algorithm",
    "single_executor_id",
    "terms_hash",
)


class DynamicAuthorizationError(ValueError):
    """A fixture validation failure with a stable diagnostic code."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def _b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    if not value or any(char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-" for char in value):
        raise ValueError("invalid unpadded base64url")
    if len(value) % 4 == 1:
        raise ValueError("invalid base64url length")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _parse_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise DynamicAuthorizationError("INVALID_TIMESTAMP", "timestamp must be ISO-8601") from exc
    if parsed.tzinfo is None:
        raise DynamicAuthorizationError("INVALID_TIMESTAMP", "timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _hash(domain: bytes, value: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(domain + canonical_json_v1(dict(value))).hexdigest()


def _require_hash(value: str, field: str) -> str:
    if not isinstance(value, str) or not HASH_RE.fullmatch(value):
        raise DynamicAuthorizationError("INVALID_HASH", f"{field} must be a lowercase sha256 hash")
    return value


def _require_hex64(value: str, field: str) -> str:
    if not isinstance(value, str) or not HEX64_RE.fullmatch(value):
        raise DynamicAuthorizationError("INVALID_HEX", f"{field} must be 64 lowercase hex characters")
    return value


def unsigned_transaction_sha256(unsigned_tx_hex: str) -> str:
    """Hash the decoded unsigned transaction bytes exactly once.

    This helper intentionally accepts only a compact lowercase hexadecimal
    unsigned transaction serialization.  It does not hash the UTF-8 hex
    text, a TXID, or a complete PSBT.  The resulting value is the digest
    format used by the prepared-authorization registry.
    """

    if not isinstance(unsigned_tx_hex, str) or not re.fullmatch(r"[0-9a-f]+", unsigned_tx_hex) or len(unsigned_tx_hex) % 2:
        raise DynamicAuthorizationError(
            "INVALID_UNSIGNED_TRANSACTION_HEX",
            "unsigned transaction must be non-empty, lowercase, even-length hexadecimal",
        )
    return "sha256:" + hashlib.sha256(bytes.fromhex(unsigned_tx_hex)).hexdigest()


def _bech32_polymod(values: list[int]) -> int:
    generator = (0x3B6A57B2, 0x26508E6D, 0x1EA119FA, 0x3D4233DD, 0x2A1462B3)
    accumulator = 1
    for value in values:
        top = accumulator >> 25
        accumulator = ((accumulator & 0x1FFFFFF) << 5) ^ value
        for index, item in enumerate(generator):
            if (top >> index) & 1:
                accumulator ^= item
    return accumulator


def _bech32_hrp_expand(hrp: str) -> list[int]:
    return [ord(char) >> 5 for char in hrp] + [0] + [ord(char) & 31 for char in hrp]


def _convertbits(data: list[int] | bytes, from_bits: int, to_bits: int, pad: bool) -> list[int]:
    accumulator = 0
    bits = 0
    result: list[int] = []
    max_value = (1 << to_bits) - 1
    for value in data:
        if value < 0 or value >> from_bits:
            raise DynamicAuthorizationError("INVALID_DESTINATION", "invalid Bech32 data value")
        accumulator = (accumulator << from_bits) | value
        bits += from_bits
        while bits >= to_bits:
            bits -= to_bits
            result.append((accumulator >> bits) & max_value)
    if pad:
        if bits:
            result.append((accumulator << (to_bits - bits)) & max_value)
    elif bits >= from_bits or ((accumulator << (to_bits - bits)) & max_value):
        raise DynamicAuthorizationError("INVALID_DESTINATION", "invalid Bech32 padding")
    return result


def make_regtest_bech32_address(program: bytes = b"\x11" * 20, witness_version: int = 0) -> str:
    """Create a deterministic valid fixture Bech32 address."""

    if witness_version < 0 or witness_version > 16 or len(program) not in range(2, 41):
        raise ValueError("invalid SegWit fixture program")
    data = [witness_version] + _convertbits(program, 8, 5, True)
    values = _bech32_hrp_expand("bcrt") + data + [0] * 6
    constant = 1 if witness_version == 0 else 0x2BC830A3
    polymod = _bech32_polymod(values) ^ constant
    checksum = [(polymod >> 5 * (5 - index)) & 31 for index in range(6)]
    return "bcrt1" + "".join(_BECH32_CHARSET[value] for value in data + checksum)


def validate_regtest_bech32_address(address: str) -> str:
    """Validate the network, checksum and witness program of a Regtest address."""

    if not isinstance(address, str) or address.lower() != address or len(address) > 90:
        raise DynamicAuthorizationError("DESTINATION_NOT_SUPPORTED_BY_LEGACY_ENGINE", "destination must be lowercase Regtest Bech32")
    separator = address.rfind("1")
    if separator < 1 or address[:separator] != "bcrt":
        raise DynamicAuthorizationError("DESTINATION_NOT_SUPPORTED_BY_LEGACY_ENGINE", "destination is not a Regtest Bech32 address")
    try:
        data = [_BECH32_REV[char] for char in address[separator + 1:]]
    except KeyError as exc:
        raise DynamicAuthorizationError("DESTINATION_NOT_SUPPORTED_BY_LEGACY_ENGINE", "destination contains invalid Bech32 characters") from exc
    if len(data) < 7 or _bech32_polymod(_bech32_hrp_expand("bcrt") + data) not in (1, 0x2BC830A3):
        raise DynamicAuthorizationError("DESTINATION_NOT_SUPPORTED_BY_LEGACY_ENGINE", "destination checksum is invalid")
    witness_version = data[0]
    if witness_version > 16:
        raise DynamicAuthorizationError("DESTINATION_NOT_SUPPORTED_BY_LEGACY_ENGINE", "invalid witness version")
    try:
        program = bytes(_convertbits(data[1:-6], 5, 8, False))
    except DynamicAuthorizationError as exc:
        raise DynamicAuthorizationError("DESTINATION_NOT_SUPPORTED_BY_LEGACY_ENGINE", str(exc)) from exc
    if len(program) not in range(2, 41) or (witness_version == 0 and len(program) not in (20, 32)):
        raise DynamicAuthorizationError("DESTINATION_NOT_SUPPORTED_BY_LEGACY_ENGINE", "invalid witness program length")
    if witness_version == 0 and _bech32_polymod(_bech32_hrp_expand("bcrt") + data) != 1:
        raise DynamicAuthorizationError("DESTINATION_NOT_SUPPORTED_BY_LEGACY_ENGINE", "witness v0 requires Bech32 checksum")
    if witness_version > 0 and _bech32_polymod(_bech32_hrp_expand("bcrt") + data) != 0x2BC830A3:
        raise DynamicAuthorizationError("DESTINATION_NOT_SUPPORTED_BY_LEGACY_ENGINE", "witness v1+ requires Bech32m checksum")
    return address


@dataclass(frozen=True)
class InjectedClock:
    """Deterministic clock used by the fixture and its tests."""

    current: datetime

    @classmethod
    def at(cls, value: str | datetime) -> "InjectedClock":
        return cls(_parse_time(value) if isinstance(value, str) else value.astimezone(timezone.utc))

    def now(self) -> datetime:
        return self.current

    def now_iso(self) -> str:
        return _iso(self.current)

    def advance(self, seconds: int) -> "InjectedClock":
        if seconds < 0:
            raise ValueError("fixture clock cannot move backwards")
        return InjectedClock(self.current + timedelta(seconds=seconds))


@dataclass(frozen=True)
class RegtestEvidence:
    network: str
    genesis_hash: str
    tip_height: int
    tip_hash: str
    confirmed_reserve_sat: int
    reserve_confirmations: int
    required_confirmations: int
    max_fee_buffer_sat: int
    observed_at: str
    valid_until: str
    source: str = FIXTURE_INPUT_SOURCE
    source_evidence_hash: str | None = None
    source_snapshot_hash: str | None = None
    source_backup_sha256: str | None = None

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "RegtestEvidence":
        allowed = {
            "network", "genesis_hash", "tip_height", "tip_hash", "confirmed_reserve_sat",
            "reserve_confirmations", "required_confirmations", "max_fee_buffer_sat", "observed_at",
            "valid_until", "source", "source_evidence_hash", "source_snapshot_hash", "source_backup_sha256",
        }
        unexpected = set(value) - allowed
        if unexpected:
            raise DynamicAuthorizationError("INVALID_EVIDENCE_STRUCTURE", f"unsupported evidence fields: {sorted(unexpected)}")
        required = {
            "network", "genesis_hash", "tip_height", "tip_hash", "confirmed_reserve_sat",
            "reserve_confirmations", "required_confirmations", "max_fee_buffer_sat",
            "observed_at", "valid_until",
        }
        missing = sorted(required - set(value))
        if missing:
            raise DynamicAuthorizationError("INVALID_EVIDENCE_STRUCTURE", f"missing evidence fields: {missing}")
        evidence = cls(**{key: value[key] for key in value if key in allowed})
        if evidence.network != "regtest" or evidence.source != FIXTURE_INPUT_SOURCE:
            raise DynamicAuthorizationError("EVIDENCE_NOT_FIXTURE_SCOPED", "only fixture-operator Regtest evidence is accepted")
        if evidence.genesis_hash != REGTEST_GENESIS_HASH:
            raise DynamicAuthorizationError("WRONG_REGTEST_GENESIS", "evidence is not for the configured Regtest genesis")
        _require_hex64(evidence.genesis_hash, "genesis_hash")
        _require_hex64(evidence.tip_hash, "tip_hash")
        if not isinstance(evidence.tip_height, int) or evidence.tip_height < 0:
            raise DynamicAuthorizationError("INVALID_EVIDENCE_STRUCTURE", "tip_height must be a non-negative integer")
        if not isinstance(evidence.confirmed_reserve_sat, int) or evidence.confirmed_reserve_sat < 0:
            raise DynamicAuthorizationError("INVALID_EVIDENCE_STRUCTURE", "confirmed_reserve_sat must be non-negative")
        if not isinstance(evidence.reserve_confirmations, int) or evidence.reserve_confirmations < 0:
            raise DynamicAuthorizationError("INVALID_EVIDENCE_STRUCTURE", "reserve_confirmations must be non-negative")
        if not isinstance(evidence.required_confirmations, int) or not 1 <= evidence.required_confirmations <= 100:
            raise DynamicAuthorizationError("INVALID_EVIDENCE_STRUCTURE", "required_confirmations is outside policy bounds")
        if evidence.reserve_confirmations < evidence.required_confirmations:
            raise DynamicAuthorizationError("INSUFFICIENT_RESERVE_CONFIRMATIONS", "reserve confirmation depth is insufficient")
        if not isinstance(evidence.max_fee_buffer_sat, int) or evidence.max_fee_buffer_sat < 0:
            raise DynamicAuthorizationError("INVALID_EVIDENCE_STRUCTURE", "max_fee_buffer_sat must be non-negative")
        if _parse_time(evidence.valid_until) <= _parse_time(evidence.observed_at):
            raise DynamicAuthorizationError("INVALID_EVIDENCE_STRUCTURE", "valid_until must be after observed_at")
        for field_name, claimed in (("source_evidence_hash", evidence.source_evidence_hash), ("source_snapshot_hash", evidence.source_snapshot_hash)):
            if claimed is not None:
                _require_hash(claimed, field_name)
        if evidence.source_backup_sha256 is not None:
            _require_hex64(evidence.source_backup_sha256.lower(), "source_backup_sha256")
        return evidence

    def evidence_fields(self) -> dict[str, Any]:
        return {
            "network": self.network,
            "genesis_hash": self.genesis_hash,
            "tip_height": self.tip_height,
            "tip_hash": self.tip_hash,
            "confirmed_reserve_sat": self.confirmed_reserve_sat,
            "reserve_confirmations": self.reserve_confirmations,
            "required_confirmations": self.required_confirmations,
            "max_fee_buffer_sat": self.max_fee_buffer_sat,
            "observed_at": self.observed_at,
            "valid_until": self.valid_until,
            "source_backup_sha256": self.source_backup_sha256.lower() if self.source_backup_sha256 else None,
        }

    def reserve_snapshot_fields(self) -> dict[str, Any]:
        return {
            "network": self.network,
            "genesis_hash": self.genesis_hash,
            "tip_height": self.tip_height,
            "tip_hash": self.tip_hash,
            "confirmed_reserve_sat": self.confirmed_reserve_sat,
            "reserve_confirmations": self.reserve_confirmations,
            "required_confirmations": self.required_confirmations,
            "max_fee_buffer_sat": self.max_fee_buffer_sat,
            "valid_until": self.valid_until,
        }

    @property
    def evidence_hash(self) -> str:
        return _hash(b"thronos/regtest-evidence/v1\n", self.evidence_fields())

    @property
    def reserve_snapshot_hash(self) -> str:
        return _hash(b"thronos/reserve-snapshot/v1\n", self.reserve_snapshot_fields())

    def as_dict(self) -> dict[str, Any]:
        return {
            **self.evidence_fields(),
            "source": self.source,
            "fixture_scope": FIXTURE_SCOPE,
            "independent_verification": False,
            "source_evidence_hash": self.source_evidence_hash,
            "source_snapshot_hash": self.source_snapshot_hash,
            "source_backup_sha256": self.source_backup_sha256.lower() if self.source_backup_sha256 else None,
            "evidence_hash": self.evidence_hash,
            "reserve_snapshot_hash": self.reserve_snapshot_hash,
        }


def build_authorization_terms(
    evidence: RegtestEvidence,
    *,
    cashout_id: str,
    authorization_ref: str,
    destination_address: str,
    amount_sat: int,
) -> dict[str, Any]:
    validate_regtest_bech32_address(destination_address)
    if not isinstance(amount_sat, int) or amount_sat <= 0:
        raise DynamicAuthorizationError("INVALID_PAYOUT_AMOUNT", "amount_sat must be positive")
    required_sat = amount_sat + evidence.max_fee_buffer_sat
    if evidence.confirmed_reserve_sat < required_sat:
        raise DynamicAuthorizationError("ATTESTATION_FEE_BUFFER_NOT_COVERED", "confirmed reserve does not cover payout plus fee buffer")
    terms_fields = {
        "cashout_id": cashout_id,
        "authorization_ref": authorization_ref,
        "destination_address": destination_address,
        "amount_sat": amount_sat,
        "network": evidence.network,
        "required_confirmations": evidence.required_confirmations,
        "max_fee_buffer_sat": evidence.max_fee_buffer_sat,
        "required_sat": required_sat,
        "tip_height": evidence.tip_height,
        "tip_hash": evidence.tip_hash,
        "evidence_hash": evidence.evidence_hash,
        "reserve_snapshot_hash": evidence.reserve_snapshot_hash,
    }
    return {
        **terms_fields,
        "terms_hash": _hash(b"thronos/earn-btc-cashout-terms/v1\n", terms_fields),
        "fixture_scope": FIXTURE_SCOPE,
    }


def _trusted_public_key(keyring: Mapping[str, Mapping[str, Any]], key_id: str, network: str, now: datetime) -> Ed25519PublicKey:
    record = keyring.get(key_id)
    if not record or record.get("algorithm") != SIGNATURE_ALGORITHM or record.get("environment") != network or record.get("status") != "active":
        raise DynamicAuthorizationError("UNKNOWN_OR_INACTIVE_KEY", "trusted fixture key is unavailable")
    if not (_parse_time(record["not_before"]) <= now <= _parse_time(record["not_after"])):
        raise DynamicAuthorizationError("KEY_OUTSIDE_VALIDITY", "trusted fixture key is outside its validity window")
    raw = _b64url_decode(record["public_key"])
    if len(raw) != 32:
        raise DynamicAuthorizationError("INVALID_TRUSTED_KEY", "Ed25519 public key must be 32 bytes")
    return Ed25519PublicKey.from_public_bytes(raw)


def _signed_status_bytes(status_hash: str) -> bytes:
    return LEASE_STATUS_SIGNATURE_DOMAIN + status_hash.encode("ascii")


def make_lease_status(fields: Mapping[str, Any]) -> dict[str, Any]:
    status = {"lease_status_profile": LEASE_STATUS_PROFILE, "signature_algorithm": SIGNATURE_ALGORITHM, **dict(fields)}
    missing = [key for key in LEASE_STATUS_SIGNED_FIELDS if key not in status]
    if missing:
        raise ValueError(f"missing lease status fields: {', '.join(missing)}")
    status["lease_status_hash"] = _hash(LEASE_STATUS_HASH_DOMAIN, {key: status[key] for key in LEASE_STATUS_SIGNED_FIELDS})
    status["lease_status_signature"] = _b64url_encode(fixture_private_key().sign(_signed_status_bytes(status["lease_status_hash"])))
    return status


def verify_lease_status(status: Mapping[str, Any], *, expected_network: str, expected_engine_id: str, now: str, keyring: Mapping[str, Mapping[str, Any]] | None = None) -> None:
    current = _parse_time(now)
    if status.get("lease_status_profile") != LEASE_STATUS_PROFILE or status.get("signature_algorithm") != SIGNATURE_ALGORITHM:
        raise DynamicAuthorizationError("INVALID_LEASE_STATUS", "unsupported lease-status profile")
    if status.get("network") != expected_network or status.get("engine_id") != expected_engine_id:
        raise DynamicAuthorizationError("LEASE_STATUS_BINDING_MISMATCH", "lease-status network or engine mismatch")
    if status.get("lease_status") != "active":
        raise DynamicAuthorizationError("LEASE_NOT_ACTIVE", "lease status is not active")
    if not _parse_time(status["observed_at"]) <= current <= _parse_time(status["expires_at"]):
        raise DynamicAuthorizationError("LEASE_STATUS_EXPIRED", "lease-status is outside its validity period")
    fields = {key: status[key] for key in LEASE_STATUS_SIGNED_FIELDS}
    if status.get("lease_status_hash") != _hash(LEASE_STATUS_HASH_DOMAIN, fields):
        raise DynamicAuthorizationError("LEASE_STATUS_HASH_MISMATCH", "lease-status hash mismatch")
    try:
        signature = _b64url_decode(status["lease_status_signature"])
        _trusted_public_key(keyring or fixture_keyring(), status["server_key_id"], expected_network, current).verify(signature, _signed_status_bytes(status["lease_status_hash"]))
    except (InvalidSignature, KeyError, ValueError) as exc:
        raise DynamicAuthorizationError("INVALID_LEASE_STATUS_SIGNATURE", "lease-status signature is invalid") from exc


def _prepared_signed_bytes(prepared_hash: str) -> bytes:
    return PREPARED_GRANT_SIGNATURE_DOMAIN + prepared_hash.encode("ascii")


def make_prepared_execution_grant(fields: Mapping[str, Any]) -> dict[str, Any]:
    grant = {"grant_profile": PREPARED_GRANT_PROFILE, "signature_algorithm": SIGNATURE_ALGORITHM, **dict(fields)}
    missing = [key for key in PREPARED_GRANT_SIGNED_FIELDS if key not in grant]
    if missing:
        raise ValueError(f"missing prepared grant fields: {', '.join(missing)}")
    if _parse_time(grant["expires_at"]) > _parse_time(grant["lease_expires_at"]):
        raise ValueError("prepared grant expiry cannot exceed lease expiry")
    grant["prepared_grant_hash"] = _hash(PREPARED_GRANT_HASH_DOMAIN, {key: grant[key] for key in PREPARED_GRANT_SIGNED_FIELDS})
    grant["prepared_grant_signature"] = _b64url_encode(fixture_private_key().sign(_prepared_signed_bytes(grant["prepared_grant_hash"])))
    return grant


def verify_prepared_execution_grant(grant: Mapping[str, Any], *, expected_network: str, expected_engine_id: str, expected_fence_token: int, expected_executor_id: str, expected_terms_hash: str, expected_prepared_tx_sha256: str, now: str, keyring: Mapping[str, Mapping[str, Any]] | None = None) -> None:
    current = _parse_time(now)
    if grant.get("grant_profile") != PREPARED_GRANT_PROFILE or grant.get("signature_algorithm") != SIGNATURE_ALGORITHM:
        raise DynamicAuthorizationError("INVALID_PREPARED_GRANT", "unsupported prepared-grant profile")
    if grant.get("network") != expected_network or grant.get("engine_id") != expected_engine_id:
        raise DynamicAuthorizationError("PREPARED_GRANT_BINDING_MISMATCH", "prepared grant network or engine mismatch")
    if grant.get("fence_token") != expected_fence_token or grant.get("single_executor_id") != expected_executor_id:
        raise DynamicAuthorizationError("PREPARED_GRANT_STALE_FENCE", "prepared grant fence or executor is stale")
    if grant.get("terms_hash") != expected_terms_hash or grant.get("prepared_tx_sha256") != expected_prepared_tx_sha256:
        raise DynamicAuthorizationError("PREPARED_GRANT_TERMS_MISMATCH", "prepared grant is not bound to the requested terms or digest")
    issued = _parse_time(grant["issued_at"])
    expires = _parse_time(grant["expires_at"])
    if not issued <= current <= expires:
        raise DynamicAuthorizationError("PREPARED_GRANT_EXPIRED", "prepared grant is outside its validity period")
    fields = {key: grant[key] for key in PREPARED_GRANT_SIGNED_FIELDS}
    if grant.get("prepared_grant_hash") != _hash(PREPARED_GRANT_HASH_DOMAIN, fields):
        raise DynamicAuthorizationError("PREPARED_GRANT_HASH_MISMATCH", "prepared grant hash mismatch")
    try:
        signature = _b64url_decode(grant["prepared_grant_signature"])
        _trusted_public_key(keyring or fixture_keyring(), grant["server_key_id"], expected_network, current).verify(signature, _prepared_signed_bytes(grant["prepared_grant_hash"]))
    except (InvalidSignature, KeyError, ValueError) as exc:
        raise DynamicAuthorizationError("INVALID_PREPARED_GRANT_SIGNATURE", "prepared grant signature is invalid") from exc


def _fixture_request_bytes(timestamp: str, nonce: str) -> bytes:
    body_hash = hashlib.sha256(b"").hexdigest()
    return "\n".join([timestamp, nonce, "GET", LEASE_STATUS_PATH, "", body_hash]).encode("utf-8")


def sign_lease_status_request(timestamp: str, nonce: str) -> str:
    digest = hmac.new(FIXTURE_AUTH_SECRET, _fixture_request_bytes(timestamp, nonce), hashlib.sha256).digest()
    return "v1=" + _b64url_encode(digest)


@dataclass
class MonotonicCheckpointAuthority:
    """Durable-authority contract analogue; it is not local SQLite state."""

    authority_id: str
    last_sequence: int = -1
    last_checkpoint_hash: str | None = None

    def contract(self) -> dict[str, Any]:
        """Describe the future independent durable checkpoint authority."""

        return {
            "authority_id": self.authority_id,
            "authority_type": "independent-monotonic-checkpoint",
            "durable_required": True,
            "independent_required": True,
            "operator_override_allowed": False,
            "local_fixture_implementation": True,
            "last_sequence": self.last_sequence,
            "last_checkpoint_hash": self.last_checkpoint_hash,
        }

    def accept(self, sequence: int, checkpoint_hash: str) -> None:
        _require_hash(checkpoint_hash, "checkpoint_hash")
        if sequence <= self.last_sequence:
            raise DynamicAuthorizationError("CHECKPOINT_ROLLBACK", "checkpoint sequence is not strictly monotonic")
        self.last_sequence = sequence
        self.last_checkpoint_hash = checkpoint_hash


@dataclass
class FixturePreparedAuthorizationJournal:
    """Fixture-only immutable registry for prepared transaction grants.

    The journal is intentionally small and explicit: one cashout can bind to
    one exact prepared transaction digest for the lifetime of this fixture.
    A JSON file is written with an atomic replace so restart and lost-response
    tests exercise persistence.  The lock protects concurrent callers in one
    process only; this is not a production checkpoint authority or a
    substitute for a transactional backend database.
    """

    path: Path | None = None
    records: dict[str, dict[str, Any]] = field(default_factory=dict)
    _lock: RLock = field(default_factory=RLock, init=False, repr=False)

    def __post_init__(self) -> None:
        if self.path is not None:
            self.path = Path(self.path)
            self._load()

    def _load(self) -> None:
        assert self.path is not None
        if not self.path.exists():
            return
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise DynamicAuthorizationError("FIXTURE_JOURNAL_CORRUPT", "prepared authorization journal cannot be read") from exc
        if (
            not isinstance(payload, dict)
            or payload.get("journal_version") != PREPARED_AUTHORIZATION_JOURNAL_VERSION
            or payload.get("registry_profile") != PREPARED_AUTHORIZATION_REGISTRY_PROFILE
            or not isinstance(payload.get("records"), dict)
        ):
            raise DynamicAuthorizationError("FIXTURE_JOURNAL_CORRUPT", "prepared authorization journal profile or version is invalid")
        self.records = payload["records"]

    def _persist(self) -> None:
        if self.path is None:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "journal_version": PREPARED_AUTHORIZATION_JOURNAL_VERSION,
            "registry_profile": PREPARED_AUTHORIZATION_REGISTRY_PROFILE,
            "records": self.records,
        }
        temporary_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.path.parent,
                prefix=f".{self.path.name}.",
                suffix=".tmp",
                delete=False,
            ) as handle:
                temporary_path = handle.name
                handle.write(json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary_path, self.path)
        except OSError as exc:
            if temporary_path:
                try:
                    os.unlink(temporary_path)
                except OSError:
                    pass
            raise DynamicAuthorizationError("FIXTURE_JOURNAL_WRITE_FAILED", "prepared authorization journal could not be persisted") from exc

    @staticmethod
    def _binding_fields(binding: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "cashout_id": binding["cashout_id"],
            "authorization_ref": binding["authorization_ref"],
            "terms_hash": binding["terms_hash"],
            "lease_id": binding["lease_id"],
            "fence_token": binding["fence_token"],
            "engine_id": binding["engine_id"],
            "single_executor_id": binding["single_executor_id"],
            "prepared_tx_sha256": binding["prepared_tx_sha256"],
        }

    def get(self, cashout_id: str) -> dict[str, Any] | None:
        with self._lock:
            record = self.records.get(cashout_id)
            return json.loads(json.dumps(record)) if record is not None else None

    def bind(self, binding: Mapping[str, Any], grant: Mapping[str, Any]) -> dict[str, Any]:
        """Insert once, replay exactly, or reject every conflicting bind."""

        normalized_binding = self._binding_fields(binding)
        cashout_id = normalized_binding["cashout_id"]
        with self._lock:
            existing = self.records.get(cashout_id)
            if existing is not None:
                if existing.get("status") == "revoked":
                    raise DynamicAuthorizationError("PREPARED_AUTHORIZATION_REVOKED", "prepared authorization has been revoked")
                old_binding = self._binding_fields(existing.get("binding", {}))
                if old_binding["prepared_tx_sha256"] != normalized_binding["prepared_tx_sha256"]:
                    raise DynamicAuthorizationError("PREPARED_TX_DIGEST_CONFLICT", "cashout is already immutably bound to another transaction digest")
                if old_binding != normalized_binding:
                    raise DynamicAuthorizationError("PREPARED_AUTHORIZATION_CONFLICT", "prepared authorization binding differs from the immutable registry")
                return json.loads(json.dumps(existing["grant"]))

            record = {
                "status": "active",
                "binding": normalized_binding,
                "grant": dict(grant),
            }
            self.records[cashout_id] = record
            try:
                self._persist()
            except Exception:
                self.records.pop(cashout_id, None)
                raise
            return dict(grant)

    def revoke(self, cashout_id: str, reason: str) -> None:
        with self._lock:
            record = self.records.get(cashout_id)
            if record is None:
                raise DynamicAuthorizationError("PREPARED_AUTHORIZATION_NOT_FOUND", "prepared authorization is not registered")
            record["status"] = "revoked"
            record["revoked_reason"] = reason
            self._persist()

    def contract_snapshot(self, cashout_id: str) -> dict[str, Any]:
        with self._lock:
            record = self.records.get(cashout_id)
            snapshot: dict[str, Any] = {
                "registry_profile": PREPARED_AUTHORIZATION_REGISTRY_PROFILE,
                "journal_version": PREPARED_AUTHORIZATION_JOURNAL_VERSION,
                "journal_scope": "fixture-only",
                "production_authority": False,
                "independent_checkpoint_authority": False,
                "cashout_id": cashout_id,
                "bound": record is not None,
                "status": record.get("status", "unbound") if record else "unbound",
            }
            if record:
                snapshot.update({
                    "grant_id": record["grant"]["grant_id"],
                    "prepared_tx_sha256": record["binding"]["prepared_tx_sha256"],
                })
            else:
                snapshot.update({"grant_id": None, "prepared_tx_sha256": None})
            return snapshot


def prepared_grant_id(binding: Mapping[str, Any]) -> str:
    """Derive an identifier from every supplied non-derived grant field.

    The registry supplies the immutable binding fields.  The authorization
    method also supplies all remaining signed fields, including validity
    timestamps, so an identifier cannot point at two different signed
    payloads even when an ephemeral journal is used.
    """

    identity = {key: value for key, value in binding.items() if key not in {"grant_id", "prepared_grant_hash", "prepared_grant_signature"}}
    digest = _hash(PREPARED_GRANT_ID_DOMAIN, identity)
    return "prepared-grant-regtest-" + digest.removeprefix("sha256:")


@dataclass
class DynamicRegtestAuthorizationFixture:
    """Dynamic reference authorization flow for the v0.5.1.1 verifier."""

    evidence: RegtestEvidence
    terms: dict[str, Any]
    clock: InjectedClock
    engine_id: str
    lease_seconds: int
    cashout_id: str
    authorization_ref: str
    destination_address: str
    amount_sat: int
    fence_token: int = 1
    lease_id: str = "lease-regtest-dynamic-0001"
    single_executor_id: str = "executor-regtest-dynamic-0001"
    grant_counter: int = 1
    nonce_history: set[str] = field(default_factory=set)
    checkpoint_authority: MonotonicCheckpointAuthority = field(default_factory=lambda: MonotonicCheckpointAuthority("checkpoint-authority-regtest-v1"))
    prepared_journal: FixturePreparedAuthorizationJournal = field(default_factory=FixturePreparedAuthorizationJournal)

    @classmethod
    def create(cls, operator_input: Mapping[str, Any], *, destination_address: str, amount_sat: int, cashout_id: str = "cashout-regtest-dynamic-0001", authorization_ref: str = "auth-regtest-dynamic-0001", engine_id: str = "payout-engine-regtest-01", clock: InjectedClock | None = None, lease_seconds: int = 120, journal_path: str | Path | None = None) -> "DynamicRegtestAuthorizationFixture":
        evidence = RegtestEvidence.from_mapping(operator_input)
        active_clock = clock or InjectedClock.at("2026-12-01T15:00:00Z")
        if _parse_time(evidence.valid_until) <= active_clock.now():
            raise DynamicAuthorizationError("EVIDENCE_EXPIRED", "Regtest evidence is no longer valid")
        terms = build_authorization_terms(evidence, cashout_id=cashout_id, authorization_ref=authorization_ref, destination_address=destination_address, amount_sat=amount_sat)
        fixture = cls(evidence=evidence, terms=terms, clock=active_clock, engine_id=engine_id, lease_seconds=lease_seconds, cashout_id=cashout_id, authorization_ref=authorization_ref, destination_address=destination_address, amount_sat=amount_sat, prepared_journal=FixturePreparedAuthorizationJournal(Path(journal_path) if journal_path is not None else None))
        fixture._check_claimed_snapshot()
        # Materialize the initial authorization at creation time.  This keeps
        # the lease start fixed even when a test advances its injected clock
        # before first reading the grant.
        fixture._grant = fixture._make_grant("grant-regtest-dynamic-0001")
        fixture._status = fixture._make_lease_status()
        return fixture

    def _check_claimed_snapshot(self) -> None:
        if self.evidence.source_snapshot_hash is not None and self.evidence.source_snapshot_hash != self.evidence.reserve_snapshot_hash:
            raise DynamicAuthorizationError("BACKEND_RESERVE_SNAPSHOT_MISMATCH", "operator snapshot hash does not match the dynamic reserve snapshot")

    def _lease_expires_at(self) -> str:
        return _iso(self.clock.now() + timedelta(seconds=self.lease_seconds))

    def _grant_expires_at(self, lease_expires_at: str) -> str:
        return _iso(min(_parse_time(lease_expires_at), self.clock.now() + timedelta(seconds=max(1, self.lease_seconds - 30))))

    def _make_grant(self, grant_id: str) -> dict[str, Any]:
        lease_expires_at = self._lease_expires_at()
        return make_execution_grant({
            "grant_id": grant_id,
            "cashout_id": self.cashout_id,
            "authorization_ref": self.authorization_ref,
            "terms_hash": self.terms["terms_hash"],
            "network": "regtest",
            "fence_token": self.fence_token,
            "engine_id": self.engine_id,
            "single_executor_id": self.single_executor_id,
            "lease_id": self.lease_id,
            "issued_at": self.clock.now_iso(),
            "lease_expires_at": lease_expires_at,
            "expires_at": self._grant_expires_at(lease_expires_at),
            "server_key_id": SERVER_KEY_ID,
        })

    def _make_lease_status(self) -> dict[str, Any]:
        lease_expires_at = self.current_lease_expires_at
        return make_lease_status({
            "cashout_id": self.cashout_id,
            "authorization_ref": self.authorization_ref,
            "engine_id": self.engine_id,
            "fence_token": self.fence_token,
            "lease_id": self.lease_id,
            "lease_status": "active",
            "lease_expires_at": lease_expires_at,
            "expires_at": lease_expires_at,
            "observed_at": self.clock.now_iso(),
            "single_executor_id": self.single_executor_id,
            "terms_hash": self.terms["terms_hash"],
            "network": "regtest",
            "server_key_id": SERVER_KEY_ID,
        })

    @property
    def current_lease_expires_at(self) -> str:
        cached_grant = self.__dict__.get("_grant")
        return cached_grant["lease_expires_at"] if cached_grant is not None else self._lease_expires_at()

    @property
    def grant(self) -> dict[str, Any]:
        if not hasattr(self, "_grant"):
            self._grant = self._make_grant(f"grant-regtest-dynamic-{self.grant_counter:04d}")
        return self._grant

    @property
    def lease_status(self) -> dict[str, Any]:
        if not hasattr(self, "_status"):
            self._status = self._make_lease_status()
        return self._status

    def _validate_terms(self) -> None:
        expected = build_authorization_terms(self.evidence, cashout_id=self.cashout_id, authorization_ref=self.authorization_ref, destination_address=self.destination_address, amount_sat=self.amount_sat)
        if expected != self.terms:
            raise DynamicAuthorizationError("TERMS_CHANGED", "dynamic authorization terms no longer match the original terms")

    def verify_authorization(self, grant: Mapping[str, Any] | None = None, lease_status: Mapping[str, Any] | None = None) -> None:
        self._validate_terms()
        self._check_claimed_snapshot()
        selected_grant = grant or self.grant
        selected_status = lease_status or self.lease_status
        verify_execution_grant(selected_grant, keyring=fixture_keyring(), expected_network="regtest", expected_engine_id=self.engine_id, current_fence_token=self.fence_token, expected_executor_id=self.single_executor_id, now=self.clock.now_iso())
        verify_lease_status(selected_status, expected_network="regtest", expected_engine_id=self.engine_id, now=self.clock.now_iso())
        if selected_grant["terms_hash"] != self.terms["terms_hash"] or selected_status["terms_hash"] != self.terms["terms_hash"]:
            raise DynamicAuthorizationError("TERMS_CHANGED", "grant or lease status is bound to different terms")
        expected_bindings = {
            "cashout_id": self.cashout_id,
            "authorization_ref": self.authorization_ref,
            "engine_id": self.engine_id,
            "single_executor_id": self.single_executor_id,
            "lease_id": self.lease_id,
            "fence_token": self.fence_token,
        }
        if any(selected_grant.get(key) != expected for key, expected in expected_bindings.items()):
            raise DynamicAuthorizationError("GRANT_BINDING_MISMATCH", "execution grant is not bound to this fixture")
        if any(selected_status.get(key) != expected for key, expected in expected_bindings.items()):
            raise DynamicAuthorizationError("LEASE_STATUS_BINDING_MISMATCH", "lease status is not bound to this fixture")
        if selected_grant["lease_id"] != selected_status["lease_id"] or selected_grant["fence_token"] != selected_status["fence_token"]:
            raise DynamicAuthorizationError("LEASE_FENCE_MISMATCH", "grant and authenticated lease status disagree")

    def renew(self, lease_seconds: int | None = None) -> dict[str, Any]:
        if not _parse_time(self.current_lease_expires_at) > self.clock.now():
            raise DynamicAuthorizationError("LEASE_EXPIRED", "expired leases cannot be renewed")
        self.verify_authorization()
        self.lease_seconds = lease_seconds or self.lease_seconds
        self.grant_counter += 1
        self._grant = self._make_grant(f"grant-regtest-dynamic-{self.grant_counter:04d}")
        self._status = self._make_lease_status()
        return {"execution_grant": self.grant, "lease_status": self.lease_status}

    def authenticated_lease_status(self, *, timestamp: str, nonce: str, signature: str) -> dict[str, Any]:
        if nonce in self.nonce_history:
            raise DynamicAuthorizationError("REQUEST_REPLAY", "lease-status nonce was already used")
        try:
            request_time = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
        except (TypeError, ValueError) as exc:
            raise DynamicAuthorizationError("INVALID_REQUEST_TIMESTAMP", "lease-status request timestamp is invalid") from exc
        if abs((self.clock.now() - request_time).total_seconds()) > 300:
            raise DynamicAuthorizationError("REQUEST_EXPIRED", "lease-status request is outside the clock window")
        expected = sign_lease_status_request(timestamp, nonce)
        if not hmac.compare_digest(expected, signature):
            raise DynamicAuthorizationError("INVALID_REQUEST_SIGNATURE", "lease-status request authentication failed")
        self.nonce_history.add(nonce)
        verify_lease_status(self.lease_status, expected_network="regtest", expected_engine_id=self.engine_id, now=self.clock.now_iso())
        return dict(self.lease_status)

    def prepared_execution_authorization(self, prepared_tx_sha256: str) -> dict[str, Any]:
        _require_hash(prepared_tx_sha256, "prepared_tx_sha256")
        self.verify_authorization()
        lease_expires_at = self.current_lease_expires_at
        binding = {
            "cashout_id": self.cashout_id,
            "authorization_ref": self.authorization_ref,
            "terms_hash": self.terms["terms_hash"],
            "lease_id": self.lease_id,
            "fence_token": self.fence_token,
            "engine_id": self.engine_id,
            "single_executor_id": self.single_executor_id,
            "prepared_tx_sha256": prepared_tx_sha256,
        }
        existing = self.prepared_journal.get(self.cashout_id)
        if existing is not None and existing.get("status") == "revoked":
            raise DynamicAuthorizationError("PREPARED_AUTHORIZATION_REVOKED", "prepared authorization has been revoked")
        if existing is not None:
            old_binding = FixturePreparedAuthorizationJournal._binding_fields(existing["binding"])
            if old_binding["prepared_tx_sha256"] != binding["prepared_tx_sha256"]:
                raise DynamicAuthorizationError("PREPARED_TX_DIGEST_CONFLICT", "cashout is already immutably bound to another transaction digest")
            if old_binding != binding:
                raise DynamicAuthorizationError("PREPARED_AUTHORIZATION_CONFLICT", "prepared authorization binding differs from the immutable registry")
        grant_fields = {
            **binding,
            "network": "regtest",
            "issued_at": self.clock.now_iso(),
            "lease_expires_at": lease_expires_at,
            "expires_at": self._grant_expires_at(lease_expires_at),
            "server_key_id": SERVER_KEY_ID,
            "grant_profile": PREPARED_GRANT_PROFILE,
            "signature_algorithm": SIGNATURE_ALGORITHM,
        }
        grant = make_prepared_execution_grant({
            "grant_id": prepared_grant_id(grant_fields),
            **grant_fields,
        })
        if existing is not None:
            # The registry is authoritative for idempotent replay.  Verify the
            # stored grant before returning it so an expired or corrupted
            # journal cannot silently authorize execution.
            verify_prepared_execution_grant(existing["grant"], expected_network="regtest", expected_engine_id=self.engine_id, expected_fence_token=self.fence_token, expected_executor_id=self.single_executor_id, expected_terms_hash=self.terms["terms_hash"], expected_prepared_tx_sha256=prepared_tx_sha256, now=self.clock.now_iso(), keyring=fixture_keyring())
        return self.prepared_journal.bind(binding, grant)

    def revoke_prepared_execution_authorization(self, reason: str = "fixture-test-revocation") -> None:
        self.prepared_journal.revoke(self.cashout_id, reason)

    def verify_prepared_execution(self, prepared_grant: Mapping[str, Any], prepared_tx_sha256: str) -> None:
        self.verify_authorization()
        record = self.prepared_journal.get(self.cashout_id)
        if record is None or record.get("status") != "active":
            raise DynamicAuthorizationError("PREPARED_AUTHORIZATION_REQUIRED", "prepared transaction is not actively registered")
        verify_prepared_execution_grant(prepared_grant, expected_network="regtest", expected_engine_id=self.engine_id, expected_fence_token=self.fence_token, expected_executor_id=self.single_executor_id, expected_terms_hash=self.terms["terms_hash"], expected_prepared_tx_sha256=prepared_tx_sha256, now=self.clock.now_iso())
        expected_binding = {
            "cashout_id": self.cashout_id,
            "authorization_ref": self.authorization_ref,
            "terms_hash": self.terms["terms_hash"],
            "lease_id": self.lease_id,
            "fence_token": self.fence_token,
            "engine_id": self.engine_id,
            "single_executor_id": self.single_executor_id,
            "prepared_tx_sha256": prepared_tx_sha256,
        }
        if record["binding"] != expected_binding or dict(prepared_grant) != record["grant"]:
            raise DynamicAuthorizationError("PREPARED_AUTHORIZATION_NOT_REGISTERED", "prepared grant is not the immutable registered authorization")

    def snapshot(self) -> dict[str, Any]:
        self.verify_authorization()
        return {
            "contract_version": DYNAMIC_VERSION,
            "fixture_only": True,
            "production_eligible": False,
            "network": "regtest",
            "evidence": self.evidence.as_dict(),
            "terms": self.terms,
            "execution_grant": self.grant,
            "lease_status": self.lease_status,
            "prepared_execution_authorization_required": True,
            "prepared_authorization_registry": self.prepared_journal.contract_snapshot(self.cashout_id),
            "checkpoint_authority_contract": self.checkpoint_authority.contract(),
        }


def operator_input_from_args(args: argparse.Namespace) -> dict[str, Any]:
    return {
        "network": "regtest",
        "genesis_hash": args.genesis_hash,
        "tip_height": args.tip_height,
        "tip_hash": args.tip_hash,
        "confirmed_reserve_sat": args.confirmed_reserve_sat,
        "reserve_confirmations": args.reserve_confirmations,
        "required_confirmations": args.required_confirmations,
        "max_fee_buffer_sat": args.max_fee_buffer_sat,
        "observed_at": args.observed_at,
        "valid_until": args.valid_until,
        "source": FIXTURE_INPUT_SOURCE,
        "source_evidence_hash": args.source_evidence_hash,
        "source_backup_sha256": args.source_backup_sha256,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Generate a fixture-only dynamic v0.5.1.1 Regtest authorization.")
    parser.add_argument("--destination", default=os.environ.get("THRONOS_REGTEST_DESTINATION_ADDRESS") or DEFAULT_REGTEST_DESTINATION)
    parser.add_argument("--amount-sat", type=int, default=125000)
    parser.add_argument("--cashout-id", default="cashout-regtest-dynamic-0001")
    parser.add_argument("--authorization-ref", default="auth-regtest-dynamic-0001")
    parser.add_argument("--genesis-hash", default=REGTEST_GENESIS_HASH)
    parser.add_argument("--tip-height", type=int, default=125)
    parser.add_argument("--tip-hash", default="3f88d9e7981bbd166489e3b405597f521e2493465b9f93c0d6d8207bbdf0139f")
    parser.add_argument("--confirmed-reserve-sat", type=int, default=999599154)
    parser.add_argument("--reserve-confirmations", type=int, default=6)
    parser.add_argument("--required-confirmations", type=int, default=6)
    parser.add_argument("--max-fee-buffer-sat", type=int, default=1000)
    parser.add_argument("--observed-at", default="2026-12-01T15:00:00Z")
    parser.add_argument("--valid-until", default="2026-12-01T15:30:00Z")
    parser.add_argument("--source-evidence-hash", default="sha256:befd82d012b3a04d4805920383da824f8bc94a7cd5ce37808cac22e7ad2cf687")
    parser.add_argument("--source-backup-sha256", default="5bcc94eb73606343adb987a60a1d79c729d75d15ed7c904bdf562121b88af3ea")
    parser.add_argument("--prepared-tx-sha256", help="fixture-only prepared unsigned transaction digest")
    parser.add_argument("--journal-path", type=Path, help="fixture-only immutable prepared-authorization journal")
    parser.add_argument("--prepared-grant-only", action="store_true", help="print only the prepared grant JSON")
    args = parser.parse_args(argv)
    if args.prepared_grant_only and not args.prepared_tx_sha256:
        parser.error("--prepared-grant-only requires --prepared-tx-sha256")
    fixture = DynamicRegtestAuthorizationFixture.create(operator_input_from_args(args), destination_address=args.destination, amount_sat=args.amount_sat, cashout_id=args.cashout_id, authorization_ref=args.authorization_ref, clock=InjectedClock.at(args.observed_at), journal_path=args.journal_path)
    if args.prepared_tx_sha256:
        prepared_grant = fixture.prepared_execution_authorization(args.prepared_tx_sha256)
        output = prepared_grant if args.prepared_grant_only else {**fixture.snapshot(), "prepared_execution_grant": prepared_grant}
    else:
        output = fixture.snapshot()
    print(json.dumps(output, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
