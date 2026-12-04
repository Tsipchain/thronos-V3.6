"""Fixture-only Regtest execution authorization contract v0.5.4.5.

This module is a reference implementation for the isolated Debian signer.  It
does not belong to the production Flask application, the payout engine or the
Bitcoin observer.  It never opens Bitcoin RPC/ZMQ, invokes a Bitcoin command,
signs a PSBT or broadcasts a transaction.

The authority private key is deliberately external to the repository.  Grant
issuance requires an explicitly supplied ``AuthorityKey`` (or the local
operator's ``THRONOS_REGTEST_V0545_AUTHORITY_SEED_B64`` environment variable
when using the CLI).  Verification needs only the public key in the trusted
keyring and the signed fixture.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Mapping, Protocol

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

from .btc_actual_clock_authorization_v1 import (
    _iso,
    _parse_time,
    build_reserve_evidence,
    validate_reserve_evidence,
)
from .btc_payout_engine_v04_crypto import canonical_json_v1
from .btc_payout_engine_v0511_dynamic import (
    _BECH32_REV,
    _bech32_hrp_expand,
    _bech32_polymod,
    _convertbits,
    validate_regtest_bech32_address,
)


PROFILE = "earn-btc-regtest-execution-authorization-v0.5.4.5"
SCHEMA_VERSION = 1
NETWORK = "regtest"
AUTHORITY_ID = "earn-regtest-execution-authority-v0545"
KEY_ID = "earn-regtest-execution-authority-key-v0545"
PROTECTED_EARN_RESERVE_SAT = 999_599_154
LOOPBACK_ONLY = True

GRANT_DOMAIN = b"thronos/earn-btc-regtest-execution-grant/v0.5.4.5\n"
GRANT_SIGNATURE_DOMAIN = b"thronos/earn-btc-regtest-execution-grant-signature/v0.5.4.5\n"
TERMS_DOMAIN = b"thronos/earn-btc-regtest-execution-terms/v0.5.4.5\n"
BINDING_DOMAIN = b"thronos/earn-btc-regtest-execution-binding/v0.5.4.5\n"
APPROVAL_DOMAIN = b"thronos/earn-btc-regtest-operator-approval/v0.5.4.5\n"
APPROVAL_SIGNATURE_DOMAIN = b"thronos/earn-btc-regtest-operator-approval-signature/v0.5.4.5\n"
RECEIPT_DOMAIN = b"thronos/earn-btc-regtest-execution-receipt/v0.5.4.5\n"
RECEIPT_SIGNATURE_DOMAIN = b"thronos/earn-btc-regtest-execution-receipt-signature/v0.5.4.5\n"
SETTLEMENT_DOMAIN = b"thronos/earn-btc-regtest-settlement-event/v0.5.4.5\n"
SETTLEMENT_SIGNATURE_DOMAIN = b"thronos/earn-btc-regtest-settlement-event-signature/v0.5.4.5\n"
CHECKPOINT_DOMAIN = b"thronos/earn-btc-regtest-execution-checkpoint/v1\n"
REQUEST_DOMAIN = b"thronos/earn-btc-regtest-execution-request/v1\n"
ZERO_HASH = "sha256:" + "0" * 64
HASH_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
HEX64_RE = re.compile(r"^[0-9a-f]{64}$")

GRANT_SIGNED_FIELDS = (
    "authorization_ref", "authority_id", "authority_key_id", "binding_hash",
    "cashout_id", "change_amount_sat", "change_script_hex", "change_address",
    "destination_script_hex", "engine_id", "expires_at", "fence_token", "fee_policy_id", "fee_sat",
    "grant_id", "grant_profile", "input_amount_sat", "input_outpoint",
    "input_confirmations", "issued_at", "lease_expires_at", "lease_id", "max_fee_sat", "network",
    "operator_approval_hash", "payout_sat", "prepared_psbt_sha256",
    "reserve_domain", "reserve_evidence_hash", "reserve_snapshot_hash",
    "signature_algorithm", "signer_identity", "signer_key_id",
    "single_executor_id", "terms_hash", "unsigned_transaction_sha256",
    "unsigned_txid",
)
RECEIPT_SIGNED_FIELDS = (
    "authority_id", "authority_key_id", "authorization_ref", "binding_hash",
    "cashout_id", "event_id", "event_state", "expires_at", "fence_token",
    "grant_hash", "issued_at", "network", "receipt_id", "receipt_profile",
    "receipt_signer_key_id", "signer_identity", "signer_key_id", "signature_algorithm", "single_executor_id",
    "terms_hash", "txid", "raw_tx_sha256",
)
SETTLEMENT_SIGNED_FIELDS = (
    "authority_id", "authority_key_id", "authorization_ref", "binding_hash",
    "cashout_id", "event_id", "event_state", "event_version", "fence_token",
    "grant_hash", "network", "receipt_id", "settlement_profile",
    "signer_identity", "signature_algorithm", "single_executor_id",
    "txid", "raw_tx_sha256", "observed_at", "block_hash", "block_height", "confirmations",
    "observed_tip_hash", "observed_tip_height",
)

APPROVAL_SIGNED_FIELDS = (
    "approval_id", "operator_id", "operator_key_id", "cashout_id", "authorization_ref", "network", "decision",
    "approved_at", "expires_at", "prepared_psbt_sha256", "unsigned_transaction_sha256", "unsigned_txid", "input_outpoint",
    "destination_address", "destination_script_hex", "change_address", "change_script_hex", "input_amount_sat",
    "input_confirmations", "payout_sat", "change_amount_sat", "fee_sat", "max_fee_sat", "fee_policy_id",
    "reserve_domain", "reserve_evidence_hash", "reserve_snapshot_hash", "engine_id", "single_executor_id",
    "signer_identity", "signer_key_id", "lease_id", "fence_token",
)


class ExecutionAuthorizationError(RuntimeError):
    """Stable fail-closed error for the reference contract."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


class Clock(Protocol):
    def now(self) -> datetime: ...


@dataclass(frozen=True)
class InjectedClock:
    """Test-only clock.  The local signer integration uses real UTC."""

    current: datetime

    @classmethod
    def at(cls, value: str | datetime) -> "InjectedClock":
        parsed = _parse_time(value) if isinstance(value, str) else value
        return cls(parsed.astimezone(timezone.utc))

    def now(self) -> datetime:
        return self.current

    def advance(self, seconds: int) -> "InjectedClock":
        if seconds < 0:
            raise ValueError("fixture clock cannot move backwards")
        return InjectedClock(self.current + timedelta(seconds=seconds))


class RealUtcClock:
    def now(self) -> datetime:
        return datetime.now(timezone.utc)


@dataclass(frozen=True)
class AuthorityKey:
    """A signing key supplied by the local fixture operator, never persisted here."""

    key_id: str
    public_key_b64: str
    private_key: Ed25519PrivateKey | None = None

    @classmethod
    def generate(cls, key_id: str = KEY_ID) -> "AuthorityKey":
        private = Ed25519PrivateKey.generate()
        return cls(key_id, _b64url_encode(private.public_key().public_bytes_raw()), private)

    @classmethod
    def from_seed_b64(cls, seed_b64: str, key_id: str = KEY_ID) -> "AuthorityKey":
        try:
            seed = base64.b64decode(seed_b64, validate=True)
            if len(seed) != 32:
                raise ValueError("Ed25519 seed must be exactly 32 bytes")
            private = Ed25519PrivateKey.from_private_bytes(seed)
        except Exception as exc:
            raise ExecutionAuthorizationError("INVALID_AUTHORITY_KEY", "authority seed is not valid Ed25519 material", 503) from exc
        return cls(key_id, _b64url_encode(private.public_key().public_bytes_raw()), private)

    @classmethod
    def from_environment(cls) -> "AuthorityKey":
        value = os.environ.get("THRONOS_REGTEST_V0545_AUTHORITY_SEED_B64")
        if not value:
            raise ExecutionAuthorizationError(
                "AUTHORITY_PRIVATE_KEY_NOT_CONFIGURED",
                "fixture issuance requires the local authority seed; verification does not",
                503,
            )
        return cls.from_seed_b64(value, os.environ.get("THRONOS_REGTEST_V0545_AUTHORITY_KEY_ID", KEY_ID))

    def sign(self, value: bytes) -> bytes:
        if self.private_key is None:
            raise ExecutionAuthorizationError("AUTHORITY_PRIVATE_KEY_UNAVAILABLE", "verification key cannot issue grants", 503)
        return self.private_key.sign(value)

    def public_record(self, *, status: str = "active") -> dict[str, Any]:
        return {
            "key_id": self.key_id,
            "algorithm": "Ed25519",
            "public_key": self.public_key_b64,
            "environment": NETWORK,
            "not_before": "2026-01-01T00:00:00Z",
            "not_after": "2028-01-01T00:00:00Z",
            "status": status,
        }


def _b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    if not isinstance(value, str) or not value or len(value) % 4 == 1:
        raise ExecutionAuthorizationError("INVALID_BASE64URL", "value must be unpadded base64url")
    if any(char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-" for char in value):
        raise ExecutionAuthorizationError("INVALID_BASE64URL", "value must be unpadded base64url")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except Exception as exc:
        raise ExecutionAuthorizationError("INVALID_BASE64URL", "invalid base64url") from exc


def _hash(domain: bytes, value: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(domain + canonical_json_v1(dict(value))).hexdigest()


def _require_hash(value: Any, field: str) -> str:
    if not isinstance(value, str) or not HASH_RE.fullmatch(value):
        raise ExecutionAuthorizationError("INVALID_HASH", f"{field} must be sha256:<64 lowercase hex>")
    return value


def _require_hex64(value: Any, field: str) -> str:
    if not isinstance(value, str) or not HEX64_RE.fullmatch(value):
        raise ExecutionAuthorizationError("INVALID_HEX", f"{field} must be lowercase 64-character hex")
    return value


def _require_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 160:
        raise ExecutionAuthorizationError("INVALID_ID", f"{field} is invalid")
    return value


def _require_int(value: Any, field: str, minimum: int = 0) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise ExecutionAuthorizationError("INVALID_INTEGER", f"{field} must be an integer >= {minimum}")
    return value


def _require_time_order(now: datetime, issued_at: str, expires_at: str, lease_expires_at: str) -> None:
    issued = _parse_time(issued_at)
    expires = _parse_time(expires_at)
    lease = _parse_time(lease_expires_at)
    if issued > now:
        raise ExecutionAuthorizationError("GRANT_NOT_YET_VALID", "grant is issued in the future", 409)
    if expires <= now or lease <= now:
        raise ExecutionAuthorizationError("AUTHORIZATION_EXPIRED", "grant or lease is expired", 409)
    if expires > lease:
        raise ExecutionAuthorizationError("INVALID_EXPIRY_ORDER", "grant cannot outlive its lease")


def _segwit_script_hex(address: str) -> str:
    """Derive a P2WPKH/P2WSH script from the validated Regtest address."""

    validate_regtest_bech32_address(address)
    separator = address.rfind("1")
    data = [_BECH32_REV[char] for char in address[separator + 1:]]
    if _bech32_polymod(_bech32_hrp_expand("bcrt") + data) != 1 or data[0] != 0:
        raise ExecutionAuthorizationError("UNSUPPORTED_CHANGE_SCRIPT", "fixture requires a Regtest witness-v0 change address")
    program = bytes(_convertbits(data[1:-6], 5, 8, False))
    if len(program) not in (20, 32):
        raise ExecutionAuthorizationError("UNSUPPORTED_CHANGE_SCRIPT", "change witness program length is invalid")
    return "00" + f"{len(program):02x}" + program.hex()


def _validate_utxo(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping) or set(value) != {"txid", "vout"}:
        raise ExecutionAuthorizationError("INVALID_INPUT_OUTPOINT", "input_outpoint must contain txid and vout")
    return {"txid": _require_hex64(value["txid"], "input_outpoint.txid"), "vout": _require_int(value["vout"], "input_outpoint.vout")}


def reserve_snapshot_hash(evidence: Mapping[str, Any]) -> str:
    fields = {key: evidence[key] for key in (
        "network", "reserve_domain", "tip_height", "tip_hash", "confirmed_reserve_sat",
        "required_reserve_sat", "max_fee_buffer_sat", "protected_earn_reserve_sat",
        "protected_earn_reserve_delta_sat", "observed_at", "valid_until",
    )}
    return _hash(b"thronos/earn-btc-regtest-reserve-snapshot/v0.5.4.5\n", fields)


def reserve_evidence_hash(evidence: Mapping[str, Any]) -> str:
    fields = {key: evidence[key] for key in (
        "network", "reserve_domain", "tip_height", "tip_hash", "confirmed_reserve_sat",
        "required_reserve_sat", "max_fee_buffer_sat", "protected_earn_reserve_sat",
        "protected_earn_reserve_delta_sat", "observed_at", "valid_until",
        "reserve_snapshot_hash", "source",
    )}
    return _hash(b"thronos/earn-btc-regtest-reserve-evidence/v0.5.4.5\n", fields)


def build_regtest_evidence_v0545(*, now: datetime, tip_height: int, tip_hash: str,
                                 confirmed_reserve_sat: int, payout_sat: int,
                                 max_fee_buffer_sat: int,
                                 protected_earn_reserve_sat: int = PROTECTED_EARN_RESERVE_SAT,
                                 reserve_domain: str = "debian-regtest-signing-wallet-v0545") -> dict[str, Any]:
    """Build explicit fixture evidence for the supplied local Regtest tip."""

    payload: dict[str, Any] = {
        "network": NETWORK,
        "reserve_domain": _require_id(reserve_domain, "reserve_domain"),
        "tip_height": _require_int(tip_height, "tip_height"),
        "tip_hash": _require_hex64(tip_hash, "tip_hash"),
        "confirmed_reserve_sat": _require_int(confirmed_reserve_sat, "confirmed_reserve_sat"),
        "required_reserve_sat": payout_sat + max_fee_buffer_sat,
        "max_fee_buffer_sat": max_fee_buffer_sat,
        "protected_earn_reserve_sat": _require_int(protected_earn_reserve_sat, "protected_earn_reserve_sat"),
        "protected_earn_reserve_delta_sat": 0,
        "observed_at": _iso(now),
        "valid_until": _iso(now + timedelta(seconds=600)),
        "source": "local-regtest-reserve-input",
        "fixture_only": True,
        "independent_verification": False,
    }
    payload["reserve_snapshot_hash"] = reserve_snapshot_hash(payload)
    payload["evidence_hash"] = reserve_evidence_hash(payload)
    return payload


def validate_reserve_evidence_v0545(evidence: Mapping[str, Any], *, now: datetime, payout_sat: int, max_fee_sat: int) -> dict[str, Any]:
    required = {
        "network", "reserve_domain", "tip_height", "tip_hash", "confirmed_reserve_sat",
        "required_reserve_sat", "max_fee_buffer_sat", "observed_at", "valid_until",
        "protected_earn_reserve_sat", "protected_earn_reserve_delta_sat",
        "reserve_snapshot_hash", "evidence_hash", "source", "fixture_only", "independent_verification",
    }
    missing = sorted(required - set(evidence))
    if missing:
        raise ExecutionAuthorizationError("RESERVE_EVIDENCE_INCOMPLETE", f"missing fields: {missing}")
    if evidence["network"] != NETWORK or evidence["fixture_only"] is not True or evidence["independent_verification"] is not False:
        raise ExecutionAuthorizationError("RESERVE_EVIDENCE_SCOPE_INVALID", "evidence must be Regtest fixture input")
    _require_id(evidence["reserve_domain"], "reserve_domain")
    _require_int(evidence["tip_height"], "tip_height")
    _require_hex64(evidence["tip_hash"], "tip_hash")
    confirmed = _require_int(evidence["confirmed_reserve_sat"], "confirmed_reserve_sat")
    required_sat = _require_int(evidence["required_reserve_sat"], "required_reserve_sat", 1)
    fee_buffer = _require_int(evidence["max_fee_buffer_sat"], "max_fee_buffer_sat")
    _require_int(evidence["protected_earn_reserve_sat"], "protected_earn_reserve_sat")
    if evidence["protected_earn_reserve_sat"] != PROTECTED_EARN_RESERVE_SAT:
        raise ExecutionAuthorizationError("EARN_RESERVE_BASELINE_MISMATCH", "protected Earn reserve must match the supplied immutable baseline")
    if _require_int(evidence["protected_earn_reserve_delta_sat"], "protected_earn_reserve_delta_sat") != 0:
        raise ExecutionAuthorizationError("EARN_RESERVE_MUTATION_FORBIDDEN", "this Regtest execution cannot change the existing Earn reserve")
    if required_sat != payout_sat + max_fee_sat or fee_buffer != max_fee_sat:
        raise ExecutionAuthorizationError("RESERVE_FEE_COVERAGE_MISMATCH", "reserve requirement and fee policy differ")
    if confirmed < required_sat:
        raise ExecutionAuthorizationError("RESERVE_NOT_COVERED", "confirmed reserve does not cover payout and fee buffer")
    observed = _parse_time(evidence["observed_at"])
    valid_until = _parse_time(evidence["valid_until"])
    if observed > now or valid_until <= now:
        raise ExecutionAuthorizationError("RESERVE_EVIDENCE_EXPIRED", "reserve evidence is outside its validity window")
    normalized = dict(evidence)
    _require_hash(normalized["reserve_snapshot_hash"], "reserve_snapshot_hash")
    _require_hash(normalized["evidence_hash"], "evidence_hash")
    if normalized["reserve_snapshot_hash"] != reserve_snapshot_hash(normalized):
        raise ExecutionAuthorizationError("RESERVE_SNAPSHOT_HASH_MISMATCH", "reserve snapshot hash mismatch")
    if normalized["evidence_hash"] != reserve_evidence_hash(normalized):
        raise ExecutionAuthorizationError("RESERVE_EVIDENCE_HASH_MISMATCH", "reserve evidence hash mismatch")
    return normalized


def _transaction_fields(*, cashout_id: str, authorization_ref: str, destination_address: str, change_address: str,
                        change_script_hex: str, destination_script_hex: str, amount_sat: int,
                        input_amount_sat: int, input_confirmations: int, change_amount_sat: int,
                        fee_sat: int, max_fee_sat: int, fee_policy_id: str, prepared_psbt_sha256: str,
                        unsigned_transaction_sha256: str, unsigned_txid: str, input_outpoint: Mapping[str, Any],
                        signer_identity: str, signer_key_id: str, reserve_domain: str, lease_id: str,
                        fence_token: int, engine_id: str, single_executor_id: str,
                        reserve_evidence_hash_value: str, reserve_snapshot_hash_value: str) -> dict[str, Any]:
    return {
        "cashout_id": _require_id(cashout_id, "cashout_id"),
        "authorization_ref": _require_id(authorization_ref, "authorization_ref"),
        "network": NETWORK,
        "destination_address": validate_regtest_bech32_address(destination_address),
        "destination_script_hex": destination_script_hex,
        "change_address": validate_regtest_bech32_address(change_address),
        "change_script_hex": change_script_hex,
        "payout_sat": _require_int(amount_sat, "payout_sat", 1),
        "input_amount_sat": _require_int(input_amount_sat, "input_amount_sat", 1),
        "input_confirmations": _require_int(input_confirmations, "input_confirmations", 6),
        "change_amount_sat": _require_int(change_amount_sat, "change_amount_sat"),
        "fee_sat": _require_int(fee_sat, "fee_sat"),
        "max_fee_sat": _require_int(max_fee_sat, "max_fee_sat"),
        "fee_policy_id": _require_id(fee_policy_id, "fee_policy_id"),
        "prepared_psbt_sha256": _require_hash(prepared_psbt_sha256, "prepared_psbt_sha256"),
        "unsigned_transaction_sha256": _require_hash(unsigned_transaction_sha256, "unsigned_transaction_sha256"),
        "unsigned_txid": _require_hex64(unsigned_txid, "unsigned_txid"),
        "input_outpoint": _validate_utxo(input_outpoint),
        "signer_identity": _require_id(signer_identity, "signer_identity"),
        "signer_key_id": _require_id(signer_key_id, "signer_key_id"),
        "reserve_domain": _require_id(reserve_domain, "reserve_domain"),
        "lease_id": _require_id(lease_id, "lease_id"),
        "fence_token": _require_int(fence_token, "fence_token", 1),
        "engine_id": _require_id(engine_id, "engine_id"),
        "single_executor_id": _require_id(single_executor_id, "single_executor_id"),
        "reserve_evidence_hash": _require_hash(reserve_evidence_hash_value, "reserve_evidence_hash"),
        "reserve_snapshot_hash": _require_hash(reserve_snapshot_hash_value, "reserve_snapshot_hash"),
    }


def operator_approval_hash(approval: Mapping[str, Any]) -> str:
    fields = {key: approval[key] for key in APPROVAL_SIGNED_FIELDS}
    return _hash(APPROVAL_DOMAIN, fields)


def make_operator_approval(*, now: datetime, expires_at: datetime, operator_id: str, approval_id: str,
                           transaction: Mapping[str, Any], operator_key: AuthorityKey,
                           decision: str = "approved") -> dict[str, Any]:
    if decision != "approved":
        raise ExecutionAuthorizationError("OPERATOR_APPROVAL_REQUIRED", "only an explicit approved decision can reserve a fixture")
    approval = {
        "approval_id": _require_id(approval_id, "approval_id"),
        "operator_id": _require_id(operator_id, "operator_id"),
        "operator_key_id": _require_id(operator_key.key_id, "operator_key_id"),
        "cashout_id": transaction["cashout_id"],
        "authorization_ref": transaction["authorization_ref"],
        "network": NETWORK,
        "decision": decision,
        "approved_at": _iso(now),
        "expires_at": _iso(expires_at),
        "prepared_psbt_sha256": transaction["prepared_psbt_sha256"],
        "unsigned_transaction_sha256": transaction["unsigned_transaction_sha256"],
        "unsigned_txid": transaction["unsigned_txid"],
        "input_outpoint": transaction["input_outpoint"],
        "input_amount_sat": transaction["input_amount_sat"],
        "input_confirmations": transaction["input_confirmations"],
        "destination_address": transaction["destination_address"],
        "destination_script_hex": transaction["destination_script_hex"],
        "change_address": transaction["change_address"],
        "change_script_hex": transaction["change_script_hex"],
        "payout_sat": transaction["payout_sat"],
        "change_amount_sat": transaction["change_amount_sat"],
        "fee_sat": transaction["fee_sat"],
        "max_fee_sat": transaction["max_fee_sat"],
        "fee_policy_id": transaction["fee_policy_id"],
        "reserve_domain": transaction["reserve_domain"],
        "reserve_evidence_hash": transaction["reserve_evidence_hash"],
        "reserve_snapshot_hash": transaction["reserve_snapshot_hash"],
        "engine_id": transaction["engine_id"],
        "single_executor_id": transaction["single_executor_id"],
        "signer_identity": transaction["signer_identity"],
        "signer_key_id": transaction["signer_key_id"],
        "lease_id": transaction["lease_id"],
        "fence_token": transaction["fence_token"],
    }
    if _parse_time(approval["approved_at"]) > _parse_time(approval["expires_at"]):
        raise ExecutionAuthorizationError("OPERATOR_APPROVAL_EXPIRED", "operator approval expires before it is issued")
    approval["approval_hash"] = operator_approval_hash(approval)
    approval["approval_signature"] = _b64url_encode(
        operator_key.sign(APPROVAL_SIGNATURE_DOMAIN + approval["approval_hash"].encode("ascii"))
    )
    return approval


def verify_operator_approval(approval: Mapping[str, Any], *, operator_keyring: Mapping[str, Mapping[str, Any]],
                             now: datetime) -> None:
    if approval.get("decision") != "approved":
        raise ExecutionAuthorizationError("OPERATOR_APPROVAL_REQUIRED", "explicit operator approval is required", 403)
    approved_at = _parse_time(approval["approved_at"])
    expires_at = _parse_time(approval["expires_at"])
    if approved_at > now or expires_at <= now or expires_at <= approved_at:
        raise ExecutionAuthorizationError("OPERATOR_APPROVAL_EXPIRED", "operator approval is outside its validity window", 409)
    approval_hash = operator_approval_hash(approval)
    if approval.get("approval_hash") != approval_hash:
        raise ExecutionAuthorizationError("OPERATOR_APPROVAL_HASH_MISMATCH", "operator approval hash mismatch")
    try:
        _trusted_public_key(operator_keyring, approval["operator_key_id"], now).verify(
            _b64url_decode(approval["approval_signature"]),
            APPROVAL_SIGNATURE_DOMAIN + approval_hash.encode("ascii"),
        )
    except (InvalidSignature, ExecutionAuthorizationError) as exc:
        if isinstance(exc, ExecutionAuthorizationError):
            raise
        raise ExecutionAuthorizationError("INVALID_OPERATOR_APPROVAL_SIGNATURE", "operator approval signature is invalid", 403) from exc


def terms_hash_v0545(transaction: Mapping[str, Any], approval_hash: str) -> str:
    return _hash(TERMS_DOMAIN, {"transaction": dict(transaction), "operator_approval_hash": approval_hash})


def binding_hash_v0545(transaction: Mapping[str, Any], *, terms_hash: str, approval_hash: str,
                       grant_expires_at: str, lease_expires_at: str) -> str:
    return _hash(BINDING_DOMAIN, {
        "transaction": dict(transaction),
        "terms_hash": terms_hash,
        "operator_approval_hash": approval_hash,
        "grant_expires_at": grant_expires_at,
        "lease_expires_at": lease_expires_at,
    })


def _grant_hash(grant: Mapping[str, Any]) -> str:
    return _hash(GRANT_DOMAIN, {key: grant[key] for key in GRANT_SIGNED_FIELDS})


def _sign_grant(grant: Mapping[str, Any], authority_key: AuthorityKey) -> dict[str, Any]:
    result = dict(grant)
    result["grant_hash"] = _grant_hash(result)
    result["grant_signature"] = _b64url_encode(authority_key.sign(GRANT_SIGNATURE_DOMAIN + result["grant_hash"].encode("ascii")))
    return result


def build_execution_bundle(*, now: datetime, evidence: Mapping[str, Any], authority_key: AuthorityKey,
                           operator_approval: Mapping[str, Any], operator_keyring: Mapping[str, Mapping[str, Any]],
                           transaction: Mapping[str, Any],
                           lease_seconds: int = 180, grant_seconds: int = 120,
                           grant_id: str = "execution-grant-regtest-v0545-0001") -> dict[str, Any]:
    current = now.astimezone(timezone.utc)
    _require_id(authority_key.key_id, "authority_key_id")
    if lease_seconds <= grant_seconds or grant_seconds <= 0:
        raise ExecutionAuthorizationError("INVALID_EXPIRY_ORDER", "lease must outlive a positive grant")
    tx = dict(transaction)
    if tx["signer_key_id"] == authority_key.key_id or operator_approval.get("operator_key_id") in {authority_key.key_id, tx["signer_key_id"]}:
        raise ExecutionAuthorizationError("KEY_ROLE_REUSE_FORBIDDEN", "authority, operator and signer receipt keys must be distinct")
    if tx.get("destination_script_hex") != _segwit_script_hex(tx["destination_address"]):
        raise ExecutionAuthorizationError("DESTINATION_SCRIPT_MISMATCH", "destination script does not match destination address")
    if tx.get("change_script_hex") != _segwit_script_hex(tx["change_address"]):
        raise ExecutionAuthorizationError("CHANGE_SCRIPT_MISMATCH", "change script does not match change address")
    if tx["input_amount_sat"] != tx["payout_sat"] + tx["change_amount_sat"] + tx["fee_sat"]:
        raise ExecutionAuthorizationError("TRANSACTION_AMOUNT_MISMATCH", "input does not equal outputs plus fee")
    if tx["fee_sat"] > tx["max_fee_sat"]:
        raise ExecutionAuthorizationError("FEE_POLICY_VIOLATION", "fee exceeds the explicit maximum")
    verify_operator_approval(operator_approval, operator_keyring=operator_keyring, now=current)
    for field in ("cashout_id", "authorization_ref", "prepared_psbt_sha256", "unsigned_transaction_sha256", "unsigned_txid", "input_outpoint",
                  "input_amount_sat", "input_confirmations", "destination_address", "destination_script_hex", "change_address",
                  "change_script_hex", "payout_sat", "change_amount_sat", "fee_sat", "max_fee_sat", "fee_policy_id",
                  "reserve_domain", "reserve_evidence_hash", "reserve_snapshot_hash", "engine_id", "single_executor_id",
                  "signer_identity", "signer_key_id", "lease_id", "fence_token"):
        if operator_approval.get(field) != tx.get(field):
            raise ExecutionAuthorizationError("OPERATOR_APPROVAL_BINDING_MISMATCH", f"operator approval does not match {field}")
    normalized_evidence = validate_reserve_evidence_v0545(
        evidence, now=current, payout_sat=tx["payout_sat"], max_fee_sat=tx["max_fee_sat"]
    )
    if normalized_evidence["reserve_domain"] != tx["reserve_domain"]:
        raise ExecutionAuthorizationError("RESERVE_DOMAIN_MISMATCH", "transaction reserve domain differs from evidence")
    if normalized_evidence["evidence_hash"] != tx["reserve_evidence_hash"] or normalized_evidence["reserve_snapshot_hash"] != tx["reserve_snapshot_hash"]:
        raise ExecutionAuthorizationError("RESERVE_BINDING_MISMATCH", "transaction is not bound to reserve evidence")
    grant_expires = _iso(current + timedelta(seconds=grant_seconds))
    lease_expires = _iso(current + timedelta(seconds=lease_seconds))
    if _parse_time(operator_approval["expires_at"]) < _parse_time(grant_expires):
        raise ExecutionAuthorizationError("GRANT_OUTLIVES_OPERATOR_APPROVAL", "execution grant cannot outlive operator approval")
    if _parse_time(grant_expires) > _parse_time(normalized_evidence["valid_until"]):
        raise ExecutionAuthorizationError("GRANT_OUTLIVES_RESERVE_EVIDENCE", "grant cannot outlive reserve evidence")
    approval_hash = operator_approval["approval_hash"]
    terms_hash = terms_hash_v0545(tx, approval_hash)
    binding_hash = binding_hash_v0545(tx, terms_hash=terms_hash, approval_hash=approval_hash,
                                       grant_expires_at=grant_expires, lease_expires_at=lease_expires)
    grant = {
        "authorization_ref": tx["authorization_ref"],
        "authority_id": AUTHORITY_ID,
        "authority_key_id": authority_key.key_id,
        "binding_hash": binding_hash,
        "cashout_id": tx["cashout_id"],
        "change_amount_sat": tx["change_amount_sat"],
        "change_script_hex": tx["change_script_hex"],
        "change_address": tx["change_address"],
        "destination_script_hex": tx["destination_script_hex"],
        "engine_id": tx["engine_id"],
        "expires_at": grant_expires,
        "fence_token": tx["fence_token"],
        "fee_policy_id": tx["fee_policy_id"],
        "fee_sat": tx["fee_sat"],
        "grant_id": _require_id(grant_id, "grant_id"),
        "grant_profile": PROFILE,
        "input_amount_sat": tx["input_amount_sat"],
        "input_outpoint": tx["input_outpoint"],
        "input_confirmations": tx["input_confirmations"],
        "issued_at": _iso(current),
        "lease_expires_at": lease_expires,
        "lease_id": tx["lease_id"],
        "max_fee_sat": tx["max_fee_sat"],
        "network": NETWORK,
        "operator_approval_hash": approval_hash,
        "payout_sat": tx["payout_sat"],
        "prepared_psbt_sha256": tx["prepared_psbt_sha256"],
        "reserve_domain": tx["reserve_domain"],
        "reserve_evidence_hash": tx["reserve_evidence_hash"],
        "reserve_snapshot_hash": tx["reserve_snapshot_hash"],
        "signature_algorithm": "Ed25519",
        "signer_identity": tx["signer_identity"],
        "signer_key_id": tx["signer_key_id"],
        "single_executor_id": tx["single_executor_id"],
        "terms_hash": terms_hash,
        "unsigned_transaction_sha256": tx["unsigned_transaction_sha256"],
        "unsigned_txid": tx["unsigned_txid"],
    }
    signed_grant = _sign_grant(grant, authority_key)
    binding = {
        "binding_version": SCHEMA_VERSION,
        **tx,
        "terms_hash": terms_hash,
        "operator_approval_hash": approval_hash,
        "grant_expires_at": grant_expires,
        "lease_expires_at": lease_expires,
        "grant_hash": signed_grant["grant_hash"],
        "binding_hash": binding_hash,
    }
    return {
        "profile": PROFILE,
        "schema_version": SCHEMA_VERSION,
        "network": NETWORK,
        "authority_id": AUTHORITY_ID,
        "authority_key": authority_key.public_record(),
        "fixture_only": True,
        "production_authority": False,
        "operator_approval": dict(operator_approval),
        "operator_key": dict(operator_keyring[operator_approval["operator_key_id"]]),
        "signer_key": dict(operator_keyring[tx["signer_key_id"]]),
        "reserve_evidence": normalized_evidence,
        "execution_grant": signed_grant,
        "binding": binding,
    }


def _trusted_public_key(keyring: Mapping[str, Mapping[str, Any]], key_id: str, now: datetime) -> Ed25519PublicKey:
    record = keyring.get(key_id)
    if not record or record.get("algorithm") != "Ed25519" or record.get("environment") != NETWORK:
        raise ExecutionAuthorizationError("UNKNOWN_AUTHORITY_KEY", "authority key is unknown or environment-mismatched", 403)
    if record.get("status") != "active" or not (_parse_time(record["not_before"]) <= now < _parse_time(record["not_after"])):
        raise ExecutionAuthorizationError("AUTHORITY_KEY_NOT_VALID", "authority key is revoked or outside validity", 403)
    raw = _b64url_decode(record["public_key"])
    if len(raw) != 32:
        raise ExecutionAuthorizationError("INVALID_AUTHORITY_KEY", "Ed25519 public key must be 32 bytes", 403)
    return Ed25519PublicKey.from_public_bytes(raw)


def _key_record_matches(bundled: Mapping[str, Any], trusted: Mapping[str, Any]) -> bool:
    fields = ("key_id", "algorithm", "public_key", "environment", "not_before", "not_after", "status")
    return all(bundled.get(field) == trusted.get(field) for field in fields)


def verify_execution_bundle(bundle: Mapping[str, Any], *, keyring: Mapping[str, Mapping[str, Any]], now: datetime,
                            operator_keyring: Mapping[str, Mapping[str, Any]] | None = None,
                            expected_signer_identity: str | None = None,
                            expected_engine_id: str | None = None,
                            expected_executor_id: str | None = None,
                            current_fence: int | None = None) -> None:
    if (bundle.get("profile") != PROFILE or bundle.get("schema_version") != SCHEMA_VERSION
            or bundle.get("network") != NETWORK or bundle.get("authority_id") != AUTHORITY_ID):
        raise ExecutionAuthorizationError("UNSUPPORTED_EXECUTION_PROFILE", "bundle is not v0.5.4.5 Regtest")
    if bundle.get("fixture_only") is not True or bundle.get("production_authority") is not False:
        raise ExecutionAuthorizationError("PRODUCTION_SCOPE_REJECTED", "fixture-only authorization required")
    binding = dict(bundle.get("binding") or {})
    grant = dict(bundle.get("execution_grant") or {})
    approval = dict(bundle.get("operator_approval") or {})
    evidence = validate_reserve_evidence_v0545(dict(bundle.get("reserve_evidence") or {}), now=now,
                                                payout_sat=binding.get("payout_sat"), max_fee_sat=binding.get("max_fee_sat"))
    if binding.get("reserve_evidence_hash") != evidence["evidence_hash"] or binding.get("reserve_snapshot_hash") != evidence["reserve_snapshot_hash"]:
        raise ExecutionAuthorizationError("RESERVE_BINDING_MISMATCH", "binding does not match reserve evidence")
    if binding.get("reserve_domain") != evidence["reserve_domain"]:
        raise ExecutionAuthorizationError("RESERVE_DOMAIN_MISMATCH", "binding does not match the reserved funding domain")
    if binding.get("destination_script_hex") != _segwit_script_hex(binding.get("destination_address")):
        raise ExecutionAuthorizationError("DESTINATION_SCRIPT_MISMATCH", "destination script does not match destination address")
    if binding.get("change_script_hex") != _segwit_script_hex(binding.get("change_address")):
        raise ExecutionAuthorizationError("CHANGE_SCRIPT_MISMATCH", "change script does not match address")
    if binding.get("input_amount_sat") != binding.get("payout_sat", 0) + binding.get("change_amount_sat", 0) + binding.get("fee_sat", 0):
        raise ExecutionAuthorizationError("TRANSACTION_AMOUNT_MISMATCH", "input does not equal outputs plus fee")
    if binding.get("fee_sat", 0) > binding.get("max_fee_sat", -1):
        raise ExecutionAuthorizationError("FEE_POLICY_VIOLATION", "prepared fee exceeds the signed fee maximum")
    if binding.get("input_confirmations", 0) < 6:
        raise ExecutionAuthorizationError("INPUT_CONFIRMATION_POLICY_VIOLATION", "input has fewer than six confirmations")
    grant_key_id = grant.get("authority_key_id")
    operator_key_id = approval.get("operator_key_id")
    signer_key_id = binding.get("signer_key_id")
    if len({grant_key_id, operator_key_id, signer_key_id}) != 3:
        raise ExecutionAuthorizationError("KEY_ROLE_REUSE_FORBIDDEN", "authority, operator and signer receipt keys must be distinct", 403)
    expected_binding = binding_hash_v0545(
        {key: binding[key] for key in ("cashout_id", "authorization_ref", "network", "destination_address", "destination_script_hex", "change_address", "change_script_hex", "payout_sat", "input_amount_sat", "input_confirmations", "change_amount_sat", "fee_sat", "max_fee_sat", "fee_policy_id", "prepared_psbt_sha256", "unsigned_transaction_sha256", "unsigned_txid", "input_outpoint", "signer_identity", "signer_key_id", "reserve_domain", "lease_id", "fence_token", "engine_id", "single_executor_id", "reserve_evidence_hash", "reserve_snapshot_hash")},
        terms_hash=binding["terms_hash"], approval_hash=binding["operator_approval_hash"],
        grant_expires_at=binding["grant_expires_at"], lease_expires_at=binding["lease_expires_at"],
    )
    if expected_binding != binding.get("binding_hash"):
        raise ExecutionAuthorizationError("BINDING_HASH_MISMATCH", "immutable transaction binding hash mismatch")
    transaction_fields = {key: binding[key] for key in ("cashout_id", "authorization_ref", "network", "destination_address", "destination_script_hex", "change_address", "change_script_hex", "payout_sat", "input_amount_sat", "input_confirmations", "change_amount_sat", "fee_sat", "max_fee_sat", "fee_policy_id", "prepared_psbt_sha256", "unsigned_transaction_sha256", "unsigned_txid", "input_outpoint", "signer_identity", "signer_key_id", "reserve_domain", "lease_id", "fence_token", "engine_id", "single_executor_id", "reserve_evidence_hash", "reserve_snapshot_hash")}
    if terms_hash_v0545(transaction_fields, binding["operator_approval_hash"]) != binding.get("terms_hash"):
        raise ExecutionAuthorizationError("TERMS_HASH_MISMATCH", "authorization terms hash does not match the immutable transaction")
    if approval.get("approval_hash") != binding.get("operator_approval_hash"):
        raise ExecutionAuthorizationError("OPERATOR_APPROVAL_INVALID", "operator approval is missing or does not bind to the reservation")
    approval_binding_fields = (
        "cashout_id", "authorization_ref", "network", "prepared_psbt_sha256", "unsigned_transaction_sha256", "unsigned_txid",
        "input_outpoint", "input_amount_sat", "input_confirmations", "destination_address", "destination_script_hex",
        "change_address", "change_script_hex", "payout_sat", "change_amount_sat", "fee_sat", "max_fee_sat",
        "fee_policy_id", "reserve_domain", "reserve_evidence_hash", "reserve_snapshot_hash", "engine_id",
        "single_executor_id", "signer_identity", "signer_key_id", "lease_id", "fence_token",
    )
    for field in approval_binding_fields:
        if approval.get(field) != binding.get(field):
            raise ExecutionAuthorizationError("OPERATOR_APPROVAL_BINDING_MISMATCH", f"operator approval does not bind {field}")
    for key in GRANT_SIGNED_FIELDS:
        if key not in grant:
            raise ExecutionAuthorizationError("GRANT_INCOMPLETE", f"signed grant field missing: {key}")
    if grant["grant_profile"] != PROFILE or grant["signature_algorithm"] != "Ed25519":
        raise ExecutionAuthorizationError("GRANT_PROFILE_MISMATCH", "grant profile is not v0.5.4.5")
    if grant["grant_hash"] != _grant_hash(grant):
        raise ExecutionAuthorizationError("GRANT_HASH_MISMATCH", "grant hash mismatch")
    if grant.get("grant_hash") != binding.get("grant_hash"):
        raise ExecutionAuthorizationError("GRANT_BINDING_MISMATCH", "binding does not contain the signed grant hash")
    if grant.get("authority_id") != bundle.get("authority_id"):
        raise ExecutionAuthorizationError("GRANT_AUTHORITY_MISMATCH", "grant authority does not match the bundle authority")
    if grant.get("authority_key_id") != (bundle.get("authority_key") or {}).get("key_id"):
        raise ExecutionAuthorizationError("GRANT_KEY_MISMATCH", "grant key does not match the published authority key")
    try:
        trusted_authority_record = dict(keyring.get(grant["authority_key_id"]) or {})
        bundled_authority_record = dict(bundle.get("authority_key") or {})
        authority_public = _trusted_public_key(keyring, grant["authority_key_id"], now)
        if bundled_authority_record.get("key_id") != grant["authority_key_id"] or not _key_record_matches(bundled_authority_record, trusted_authority_record):
            raise ExecutionAuthorizationError("AUTHORITY_KEY_BINDING_MISMATCH", "bundle authority key differs from the trusted key", 403)
        authority_public.verify(
            _b64url_decode(grant["grant_signature"]),
            GRANT_SIGNATURE_DOMAIN + grant["grant_hash"].encode("ascii"),
        )
    except (InvalidSignature, ExecutionAuthorizationError) as exc:
        if isinstance(exc, ExecutionAuthorizationError):
            raise
        raise ExecutionAuthorizationError("INVALID_GRANT_SIGNATURE", "execution grant signature is invalid", 403) from exc
    bundled_operator_key = dict(bundle.get("operator_key") or {})
    trusted_operator_key = dict((operator_keyring or keyring).get(approval.get("operator_key_id"), {}))
    _trusted_public_key(operator_keyring or keyring, approval.get("operator_key_id"), now)
    if bundled_operator_key.get("key_id") != approval.get("operator_key_id") or not _key_record_matches(bundled_operator_key, trusted_operator_key):
        raise ExecutionAuthorizationError("OPERATOR_KEY_BINDING_MISMATCH", "bundle operator key does not match the trusted approval key", 403)
    bundled_signer_key = dict(bundle.get("signer_key") or {})
    trusted_signer_key = dict(keyring.get(signer_key_id) or {})
    _trusted_public_key(keyring, signer_key_id, now)
    if bundled_signer_key.get("key_id") != signer_key_id or not _key_record_matches(bundled_signer_key, trusted_signer_key):
        raise ExecutionAuthorizationError("SIGNER_KEY_BINDING_MISMATCH", "bundle signer key differs from the trusted signer key", 403)
    if len({bundled_authority_record.get("public_key"), bundled_operator_key.get("public_key"), bundled_signer_key.get("public_key")}) != 3:
        raise ExecutionAuthorizationError("KEY_ROLE_REUSE_FORBIDDEN", "authority, operator and signer receipt keys must be cryptographically distinct", 403)
    verify_operator_approval(approval, operator_keyring=operator_keyring or keyring, now=now)
    _require_time_order(now, grant["issued_at"], grant["expires_at"], grant["lease_expires_at"])
    if _parse_time(grant["expires_at"]) > _parse_time(approval["expires_at"]):
        raise ExecutionAuthorizationError("GRANT_OUTLIVES_OPERATOR_APPROVAL", "execution grant outlives operator approval")
    if _parse_time(grant["expires_at"]) > _parse_time(evidence["valid_until"]):
        raise ExecutionAuthorizationError("GRANT_OUTLIVES_RESERVE_EVIDENCE", "execution grant outlives reserve evidence")
    if grant.get("expires_at") != binding.get("grant_expires_at"):
        raise ExecutionAuthorizationError("GRANT_EXPIRY_MISMATCH", "unsigned outer grant expiry differs from signed grant expiry")
    if grant.get("lease_expires_at") != binding.get("lease_expires_at"):
        raise ExecutionAuthorizationError("LEASE_EXPIRY_MISMATCH", "unsigned outer lease expiry differs from signed grant lease expiry")
    for key in GRANT_SIGNED_FIELDS:
        if key in {"grant_id", "expires_at", "lease_expires_at"}:
            continue
        if key in binding and grant[key] != binding[key]:
            raise ExecutionAuthorizationError("GRANT_BINDING_MISMATCH", f"grant does not match {key}")
    if expected_signer_identity and grant["signer_identity"] != expected_signer_identity:
        raise ExecutionAuthorizationError("SIGNER_IDENTITY_MISMATCH", "signer identity is not the expected local signer")
    if expected_engine_id and grant["engine_id"] != expected_engine_id:
        raise ExecutionAuthorizationError("ENGINE_ID_MISMATCH", "engine identity is not bound")
    if expected_executor_id and grant["single_executor_id"] != expected_executor_id:
        raise ExecutionAuthorizationError("EXECUTOR_ID_MISMATCH", "single executor identity is not bound")
    if current_fence is not None and grant["fence_token"] != current_fence:
        raise ExecutionAuthorizationError("STALE_FENCE", "execution grant fence is stale")


def _signed_receipt_hash(receipt: Mapping[str, Any]) -> str:
    return _hash(RECEIPT_DOMAIN, {key: receipt[key] for key in RECEIPT_SIGNED_FIELDS})


def make_execution_receipt(*, bundle: Mapping[str, Any], event_id: str, receipt_id: str, event_state: str,
                           now: datetime, signer_key: AuthorityKey, txid: str, raw_tx_sha256: str,
                           expires_seconds: int = 300) -> dict[str, Any]:
    grant = bundle["execution_grant"]
    if event_state != "execution_receipt":
        raise ExecutionAuthorizationError("INVALID_RECEIPT_STATE", "receipt event_state must be execution_receipt")
    if signer_key.key_id != grant["signer_key_id"]:
        raise ExecutionAuthorizationError("RECEIPT_SIGNER_KEY_MISMATCH", "receipt signer key does not match the authorized signer")
    if expires_seconds <= 0:
        raise ExecutionAuthorizationError("INVALID_RECEIPT_EXPIRY", "receipt expiration must be positive")
    if txid != grant["unsigned_txid"]:
        raise ExecutionAuthorizationError("SIGNED_TXID_MISMATCH", "Regtest witness signing must preserve the bound unsigned txid")
    _require_hash(raw_tx_sha256, "raw_tx_sha256")
    receipt = {
        "authority_id": AUTHORITY_ID, "authority_key_id": grant["authority_key_id"],
        "authorization_ref": grant["authorization_ref"], "binding_hash": grant["binding_hash"],
        "cashout_id": grant["cashout_id"], "event_id": _require_id(event_id, "event_id"),
        "event_state": event_state, "expires_at": _iso(now + timedelta(seconds=expires_seconds)),
        "fence_token": grant["fence_token"], "grant_hash": grant["grant_hash"],
        "issued_at": _iso(now), "network": NETWORK, "receipt_id": _require_id(receipt_id, "receipt_id"),
        "receipt_profile": "earn-btc-regtest-execution-receipt-v0.5.4.5",
        "receipt_signer_key_id": signer_key.key_id,
        "signer_identity": grant["signer_identity"], "signature_algorithm": "Ed25519",
        "signer_key_id": grant["signer_key_id"], "single_executor_id": grant["single_executor_id"], "terms_hash": grant["terms_hash"],
        "txid": txid, "raw_tx_sha256": raw_tx_sha256,
    }
    _require_hex64(txid, "txid")
    receipt["receipt_hash"] = _signed_receipt_hash(receipt)
    receipt["receipt_signature"] = _b64url_encode(signer_key.sign(RECEIPT_SIGNATURE_DOMAIN + receipt["receipt_hash"].encode("ascii")))
    return receipt


def verify_execution_receipt(receipt: Mapping[str, Any], *, keyring: Mapping[str, Mapping[str, Any]], now: datetime,
                             bundle: Mapping[str, Any], allow_expired: bool = False) -> None:
    if receipt.get("receipt_profile") != "earn-btc-regtest-execution-receipt-v0.5.4.5":
        raise ExecutionAuthorizationError("RECEIPT_PROFILE_MISMATCH", "unsupported execution receipt")
    grant = bundle["execution_grant"]
    if (receipt.get("authority_id") != grant.get("authority_id")
            or receipt.get("authority_key_id") != grant.get("authority_key_id")):
        raise ExecutionAuthorizationError("RECEIPT_AUTHORITY_MISMATCH", "receipt authority differs from the authorization grant")
    for key in ("cashout_id", "authorization_ref", "binding_hash", "grant_hash", "fence_token", "network", "terms_hash", "single_executor_id", "signer_identity", "signer_key_id"):
        if receipt.get(key) != grant.get(key):
            raise ExecutionAuthorizationError("RECEIPT_BINDING_MISMATCH", f"receipt does not match {key}")
    if receipt.get("event_state") != "execution_receipt" or receipt.get("txid") != grant.get("unsigned_txid"):
        raise ExecutionAuthorizationError("RECEIPT_TRANSACTION_MISMATCH", "receipt does not identify the authorized signed transaction")
    if (not allow_expired and _parse_time(receipt["expires_at"]) <= now) or _parse_time(receipt["issued_at"]) > now:
        raise ExecutionAuthorizationError("RECEIPT_EXPIRED", "execution receipt is outside its validity window")
    if receipt.get("receipt_hash") != _signed_receipt_hash(receipt):
        raise ExecutionAuthorizationError("RECEIPT_HASH_MISMATCH", "execution receipt hash mismatch")
    if receipt.get("receipt_signer_key_id") != grant.get("signer_key_id"):
        raise ExecutionAuthorizationError("RECEIPT_SIGNER_KEY_MISMATCH", "receipt signer key does not match the grant", 403)
    try:
        _trusted_public_key(keyring, receipt["receipt_signer_key_id"], now).verify(
            _b64url_decode(receipt["receipt_signature"]),
            RECEIPT_SIGNATURE_DOMAIN + receipt["receipt_hash"].encode("ascii"),
        )
    except InvalidSignature as exc:
        raise ExecutionAuthorizationError("INVALID_RECEIPT_SIGNATURE", "execution receipt signature is invalid", 403) from exc


def _settlement_hash(event: Mapping[str, Any]) -> str:
    return _hash(SETTLEMENT_DOMAIN, {key: event[key] for key in SETTLEMENT_SIGNED_FIELDS})


def make_settlement_event(*, bundle: Mapping[str, Any], event_id: str, receipt_id: str, event_state: str,
                          event_version: int, now: datetime, authority_key: AuthorityKey, txid: str = "",
                          raw_tx_sha256: str = "", block_hash: str = "", block_height: int = 0,
                          confirmations: int = 0, observed_tip_hash: str = "",
                          observed_tip_height: int = 0) -> dict[str, Any]:
    grant = bundle["execution_grant"]
    if authority_key.key_id != grant["authority_key_id"]:
        raise ExecutionAuthorizationError("SETTLEMENT_AUTHORITY_MISMATCH", "settlement must use the grant authority key", 403)
    event = {
        "authority_id": AUTHORITY_ID, "authority_key_id": authority_key.key_id,
        "authorization_ref": grant["authorization_ref"], "binding_hash": grant["binding_hash"],
        "cashout_id": grant["cashout_id"], "event_id": _require_id(event_id, "event_id"),
        "event_state": event_state, "event_version": _require_int(event_version, "event_version", 1),
        "fence_token": grant["fence_token"], "grant_hash": grant["grant_hash"],
        "network": NETWORK, "receipt_id": _require_id(receipt_id, "receipt_id"),
        "settlement_profile": "earn-btc-regtest-settlement-event-v0.5.4.5",
        "signer_identity": grant["signer_identity"], "signature_algorithm": "Ed25519",
        "single_executor_id": grant["single_executor_id"], "txid": txid,
        "raw_tx_sha256": raw_tx_sha256, "observed_at": _iso(now),
        "block_hash": block_hash, "block_height": _require_int(block_height, "block_height"),
        "confirmations": _require_int(confirmations, "confirmations"),
        "observed_tip_hash": observed_tip_hash,
        "observed_tip_height": _require_int(observed_tip_height, "observed_tip_height"),
    }
    if event_state not in {"broadcast", "confirmed", "reconciliation_required"}:
        raise ExecutionAuthorizationError("INVALID_SETTLEMENT_STATE", "unsupported settlement event state")
    if event_state in {"broadcast", "confirmed"}:
        _require_hex64(txid, "txid")
        _require_hash(raw_tx_sha256, "raw_tx_sha256")
        if txid != grant["unsigned_txid"]:
            raise ExecutionAuthorizationError("SETTLEMENT_TXID_MISMATCH", "settlement txid differs from the authorized transaction")
    if event_state == "confirmed":
        _require_hex64(block_hash, "block_hash")
        _require_int(block_height, "block_height", 1)
        _require_int(confirmations, "confirmations", 1)
        _require_hex64(observed_tip_hash, "observed_tip_hash")
        _require_int(observed_tip_height, "observed_tip_height", 1)
        if block_height + confirmations - 1 != observed_tip_height:
            raise ExecutionAuthorizationError("SETTLEMENT_CONFIRMATION_EVIDENCE_INVALID", "confirmation count does not match the observed Regtest tip")
    event["event_hash"] = _settlement_hash(event)
    event["event_signature"] = _b64url_encode(authority_key.sign(SETTLEMENT_SIGNATURE_DOMAIN + event["event_hash"].encode("ascii")))
    return event


class ExecutionAuthorizationStore:
    """Isolated SQLite reservation/journal with a fail-closed rollback anchor."""

    def __init__(self, path: str | Path, *, bootstrap: bool = False, clock: Clock | None = None):
        self.path = Path(path)
        self.anchor_path = self.path.with_suffix(self.path.suffix + ".anchor.json")
        self.clock = clock or RealUtcClock()
        self.lock = threading.RLock()
        if not self.path.exists():
            if not bootstrap:
                raise ExecutionAuthorizationError("AUTHORITY_STORAGE_MISSING", "journal is missing", 503)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._create()
            self._write_anchor(self._state())
        else:
            if not self.anchor_path.exists():
                raise ExecutionAuthorizationError("AUTHORITY_ANCHOR_MISSING", "rollback anchor is missing", 503)
            self._open()
            self._validate()

    def _open(self) -> None:
        self.db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA busy_timeout=30000")

    def _create(self) -> None:
        self._open()
        checkpoint = _hash(CHECKPOINT_DOMAIN, {"authority_id": AUTHORITY_ID, "epoch": 1, "sequence": 0, "previous_checkpoint_hash": ZERO_HASH})
        self.db.executescript("""
          CREATE TABLE authority_state (id INTEGER PRIMARY KEY CHECK(id=1), schema_version INTEGER NOT NULL,
            authority_id TEXT NOT NULL UNIQUE, epoch INTEGER NOT NULL, checkpoint_sequence INTEGER NOT NULL,
            checkpoint_hash TEXT NOT NULL, updated_at TEXT NOT NULL);
          CREATE TABLE reservations (cashout_id TEXT PRIMARY KEY, request_id TEXT NOT NULL UNIQUE,
            request_hash TEXT NOT NULL, binding_hash TEXT NOT NULL UNIQUE, grant_hash TEXT NOT NULL UNIQUE,
            input_outpoint_key TEXT NOT NULL UNIQUE,
            bundle_json TEXT NOT NULL, status TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
            revoked_reason TEXT);
          CREATE TABLE requests (request_id TEXT PRIMARY KEY, operation TEXT NOT NULL, request_hash TEXT NOT NULL,
            response_json TEXT NOT NULL, created_at TEXT NOT NULL);
          CREATE TABLE settlement_events (event_id TEXT PRIMARY KEY, cashout_id TEXT NOT NULL,
            event_state TEXT NOT NULL, event_version INTEGER, event_hash TEXT NOT NULL UNIQUE,
            event_json TEXT NOT NULL, created_at TEXT NOT NULL,
            UNIQUE(cashout_id,event_version),
            FOREIGN KEY(cashout_id) REFERENCES reservations(cashout_id));
        """)
        self.db.execute("INSERT INTO authority_state VALUES(1,?,?,?,?,?,?)", (SCHEMA_VERSION, AUTHORITY_ID, 1, 0, checkpoint, _iso(self.clock.now())))

    def _state(self) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM authority_state WHERE id=1").fetchone()
        if row is None:
            raise ExecutionAuthorizationError("AUTHORITY_STORAGE_INVALID", "authority state is missing", 503)
        return dict(row)

    def _read_anchor(self) -> dict[str, Any]:
        try:
            return json.loads(self.anchor_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ExecutionAuthorizationError("AUTHORITY_ANCHOR_INVALID", "rollback anchor cannot be read", 503) from exc

    def _write_anchor(self, state: Mapping[str, Any]) -> None:
        self.anchor_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {key: state[key] for key in ("authority_id", "epoch", "checkpoint_sequence", "checkpoint_hash")}
        fd, temp = tempfile.mkstemp(prefix=self.anchor_path.name + ".", dir=str(self.anchor_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, sort_keys=True, separators=(",", ":")))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp, self.anchor_path)
            if os.name != "nt":
                directory_fd = os.open(self.anchor_path.parent, os.O_RDONLY)
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)

    def _validate(self) -> None:
        try:
            state = self._state()
            anchor = self._read_anchor()
        except sqlite3.DatabaseError as exc:
            raise ExecutionAuthorizationError("AUTHORITY_STORAGE_INVALID", "journal cannot be read", 503) from exc
        if state["schema_version"] != SCHEMA_VERSION or state["authority_id"] != AUTHORITY_ID:
            raise ExecutionAuthorizationError("AUTHORITY_STORAGE_INVALID", "authority identity or schema is invalid", 503)
        if anchor.get("authority_id") != state["authority_id"] or anchor.get("epoch") != state["epoch"]:
            raise ExecutionAuthorizationError("AUTHORITY_ROLLBACK_DETECTED", "authority identity or epoch differs", 503)
        if anchor.get("checkpoint_sequence") > state["checkpoint_sequence"]:
            raise ExecutionAuthorizationError("AUTHORITY_ROLLBACK_DETECTED", "journal sequence is older than anchor", 503)
        if anchor.get("checkpoint_sequence") < state["checkpoint_sequence"]:
            raise ExecutionAuthorizationError("AUTHORITY_ANCHOR_LAG", "journal advanced beyond the external rollback anchor", 503)
        if anchor.get("checkpoint_hash") != state["checkpoint_hash"]:
            raise ExecutionAuthorizationError("AUTHORITY_ROLLBACK_DETECTED", "journal checkpoint conflicts with anchor", 503)

    def close(self) -> None:
        self.db.close()

    def contract(self) -> dict[str, Any]:
        state = self._state()
        return {"profile": PROFILE, "schema_version": SCHEMA_VERSION, "authority_id": AUTHORITY_ID,
                "epoch": state["epoch"], "checkpoint_sequence": state["checkpoint_sequence"],
                "checkpoint_hash": state["checkpoint_hash"], "network": NETWORK, "fixture_only": True,
                "production_authority": False, "loopback_only": LOOPBACK_ONLY, "bitcoin_rpc_forwarding": False,
                "bitcoin_signing": False, "bitcoin_broadcast": False, "financial_execution": False}

    def _checkpoint_in_transaction(self, *, binding_hash: str, cashout_id: str, status: str, request_id: str) -> dict[str, Any]:
        state = self._state()
        sequence = state["checkpoint_sequence"] + 1
        checkpoint = {"authority_id": AUTHORITY_ID, "epoch": state["epoch"], "sequence": sequence,
                      "previous_checkpoint_hash": state["checkpoint_hash"], "cashout_id": cashout_id,
                      "binding_hash": binding_hash, "status": status, "request_id": request_id}
        checkpoint_hash = _hash(CHECKPOINT_DOMAIN, checkpoint)
        self.db.execute("UPDATE authority_state SET checkpoint_sequence=?,checkpoint_hash=?,updated_at=? WHERE id=1",
                        (sequence, checkpoint_hash, _iso(self.clock.now())))
        return {**checkpoint, "checkpoint_hash": checkpoint_hash}

    def checkpoint(self) -> dict[str, Any]:
        return self._state()

    def reserve(self, *, request_id: str, bundle: Mapping[str, Any], keyring: Mapping[str, Mapping[str, Any]],
                operator_keyring: Mapping[str, Mapping[str, Any]] | None = None,
                expected_signer_identity: str, expected_engine_id: str, expected_executor_id: str,
                current_fence: int) -> dict[str, Any]:
        _require_id(request_id, "request_id")
        request_hash = _hash(REQUEST_DOMAIN, {"operation": "reserve", "request_id": request_id, "bundle": dict(bundle)})
        with self.lock:
            self._validate()
            previous = self.db.execute("SELECT request_hash,response_json FROM requests WHERE request_id=?", (request_id,)).fetchone()
            if previous and previous["request_hash"] != request_hash:
                raise ExecutionAuthorizationError("REQUEST_REPLAY_CONFLICT", "request id was reused with a different bundle", 409)
            verify_execution_bundle(bundle, keyring=keyring, operator_keyring=operator_keyring or keyring, now=self.clock.now(), expected_signer_identity=expected_signer_identity,
                                    expected_engine_id=expected_engine_id, expected_executor_id=expected_executor_id, current_fence=current_fence)
            if previous:
                current = self.db.execute("SELECT status FROM reservations WHERE cashout_id=?", (bundle["binding"]["cashout_id"],)).fetchone()
                if current is not None and current["status"] == "revoked":
                    raise ExecutionAuthorizationError("AUTHORIZATION_REVOKED", "authorization has been revoked", 409)
                cached = json.loads(previous["response_json"])
                if current is not None:
                    cached["status"] = current["status"]
                return {**cached, "replayed": True}
            self.db.execute("BEGIN IMMEDIATE")
            try:
                existing_request = self.db.execute("SELECT request_hash,response_json FROM requests WHERE request_id=?", (request_id,)).fetchone()
                if existing_request:
                    if existing_request["request_hash"] != request_hash:
                        raise ExecutionAuthorizationError("REQUEST_REPLAY_CONFLICT", "request id was reused with a different bundle", 409)
                    self.db.execute("COMMIT")
                    return {**json.loads(existing_request["response_json"]), "replayed": True}
                cashout_id = bundle["binding"]["cashout_id"]
                input_outpoint = bundle["binding"]["input_outpoint"]
                input_outpoint_key = f"{input_outpoint['txid']}:{input_outpoint['vout']}"
                conflicting_input = self.db.execute(
                    "SELECT cashout_id,binding_hash,grant_hash FROM reservations WHERE input_outpoint_key=?",
                    (input_outpoint_key,),
                ).fetchone()
                if conflicting_input and conflicting_input["cashout_id"] != cashout_id:
                    raise ExecutionAuthorizationError("INPUT_OUTPOINT_ALREADY_RESERVED", "input outpoint is already reserved", 409)
                existing = self.db.execute("SELECT * FROM reservations WHERE cashout_id=?", (cashout_id,)).fetchone()
                if existing:
                    if existing["status"] == "revoked":
                        raise ExecutionAuthorizationError("AUTHORIZATION_REVOKED", "authorization has been revoked", 409)
                    if existing["binding_hash"] != bundle["binding"]["binding_hash"] or existing["grant_hash"] != bundle["execution_grant"]["grant_hash"]:
                        raise ExecutionAuthorizationError("IMMUTABLE_RESERVATION_CONFLICT", "cashout already has another transaction authorization", 409)
                    response = {
                        "status": existing["status"], "cashout_id": cashout_id,
                        "binding_hash": existing["binding_hash"], "grant_hash": existing["grant_hash"],
                        "checkpoint": self._state(), "bundle": json.loads(existing["bundle_json"]), "replayed": True,
                    }
                    self.db.execute("INSERT INTO requests VALUES(?,?,?,?,?)", (request_id, "reserve", request_hash, json.dumps(response, sort_keys=True), _iso(self.clock.now())))
                    self.db.execute("COMMIT")
                    return {**response, "replayed": True}
                checkpoint = self._checkpoint_in_transaction(binding_hash=bundle["binding"]["binding_hash"], cashout_id=cashout_id, status="reserved", request_id=request_id)
                response = {"status": "reserved", "cashout_id": cashout_id, "binding_hash": bundle["binding"]["binding_hash"],
                            "grant_hash": bundle["execution_grant"]["grant_hash"], "checkpoint": checkpoint, "bundle": dict(bundle), "replayed": False}
                now = _iso(self.clock.now())
                self.db.execute("INSERT INTO reservations VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                                (cashout_id, request_id, request_hash, bundle["binding"]["binding_hash"], bundle["execution_grant"]["grant_hash"],
                                 input_outpoint_key, json.dumps(dict(bundle), sort_keys=True), "reserved", now, now, None))
                self.db.execute("INSERT INTO requests VALUES(?,?,?,?,?)", (request_id, "reserve", request_hash, json.dumps(response, sort_keys=True), now))
                self.db.execute("COMMIT")
            except Exception:
                try:
                    self.db.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            self._write_anchor(self._state())
            return response

    def authorize_for_signing(self, *, cashout_id: str, bundle: Mapping[str, Any],
                              request_id: str,
                              keyring: Mapping[str, Mapping[str, Any]],
                              operator_keyring: Mapping[str, Mapping[str, Any]] | None = None,
                              expected_signer_identity: str, expected_engine_id: str,
                              expected_executor_id: str, current_fence: int) -> dict[str, Any]:
        """Durably claim the one signing attempt for a currently reserved bundle.

        The intent is committed before the caller can sign. This method does
        not sign, invoke Bitcoin Core or broadcast. Its request ID is a durable
        idempotency key; the local signer must separately persist and consume
        the returned attempt ID exactly once.
        """

        _require_id(request_id, "request_id")
        request_hash = _hash(REQUEST_DOMAIN, {
            "operation": "begin_signing", "request_id": request_id, "cashout_id": cashout_id,
            "binding_hash": bundle.get("binding", {}).get("binding_hash"),
            "grant_hash": bundle.get("execution_grant", {}).get("grant_hash"),
        })
        with self.lock:
            self._validate()
            verify_execution_bundle(
                bundle, keyring=keyring, operator_keyring=operator_keyring or keyring, now=self.clock.now(),
                expected_signer_identity=expected_signer_identity, expected_engine_id=expected_engine_id,
                expected_executor_id=expected_executor_id, current_fence=current_fence,
            )
            previous = self.db.execute("SELECT request_hash,response_json FROM requests WHERE request_id=?", (request_id,)).fetchone()
            if previous:
                if previous["request_hash"] != request_hash:
                    raise ExecutionAuthorizationError("REQUEST_REPLAY_CONFLICT", "signing request id was reused with different terms", 409)
                raise ExecutionAuthorizationError("SIGNING_ATTEMPT_REPLAYED", "signing attempt was already durably claimed", 409)
            self.db.execute("BEGIN IMMEDIATE")
            try:
                previous = self.db.execute("SELECT request_hash,response_json FROM requests WHERE request_id=?", (request_id,)).fetchone()
                if previous:
                    if previous["request_hash"] != request_hash:
                        raise ExecutionAuthorizationError("REQUEST_REPLAY_CONFLICT", "signing request id was reused with different terms", 409)
                    raise ExecutionAuthorizationError("SIGNING_ATTEMPT_REPLAYED", "signing attempt was already durably claimed", 409)
                reservation = self.db.execute("SELECT * FROM reservations WHERE cashout_id=?", (cashout_id,)).fetchone()
                if reservation is None:
                    raise ExecutionAuthorizationError("RESERVATION_NOT_FOUND", "reservation does not exist", 404)
                if reservation["status"] == "revoked":
                    raise ExecutionAuthorizationError("AUTHORIZATION_REVOKED", "authorization has been revoked", 409)
                if reservation["binding_hash"] != bundle["binding"]["binding_hash"] or reservation["grant_hash"] != bundle["execution_grant"]["grant_hash"]:
                    raise ExecutionAuthorizationError("RESERVATION_BUNDLE_MISMATCH", "durable reservation is for a different authorization", 409)
                if reservation["status"] != "reserved":
                    raise ExecutionAuthorizationError("SIGNING_ATTEMPT_ALREADY_CLAIMED", "a signing attempt is already durable; recover it or reconcile", 409)
                checkpoint = self._checkpoint_in_transaction(binding_hash=reservation["binding_hash"], cashout_id=cashout_id,
                                                             status="signing_started", request_id=request_id)
                self.db.execute("UPDATE reservations SET status='signing_started',updated_at=? WHERE cashout_id=?",
                                (_iso(self.clock.now()), cashout_id))
                response = {
                    "status": "signing_started", "cashout_id": cashout_id,
                    "signing_attempt_id": request_id, "binding_hash": reservation["binding_hash"],
                    "grant_hash": reservation["grant_hash"], "checkpoint": checkpoint,
                    "signing_performed": False, "replayed": False,
                }
                self.db.execute("INSERT INTO requests VALUES(?,?,?,?,?)", (
                    request_id, "begin_signing", request_hash, json.dumps(response, sort_keys=True), _iso(self.clock.now()),
                ))
                self.db.execute("COMMIT")
            except Exception:
                try:
                    self.db.execute("ROLLBACK")
                except sqlite3.Error:
                    pass
                raise
            self._write_anchor(self._state())
            return response

    def get_reservation(self, cashout_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM reservations WHERE cashout_id=?", (cashout_id,)).fetchone()
        if row is None:
            raise ExecutionAuthorizationError("RESERVATION_NOT_FOUND", "reservation does not exist", 404)
        return {**dict(row), "bundle": json.loads(row["bundle_json"])}

    def revoke(self, *, cashout_id: str, request_id: str, reason: str) -> dict[str, Any]:
        with self.lock:
            self._validate()
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute("SELECT * FROM reservations WHERE cashout_id=?", (cashout_id,)).fetchone()
                if row is None:
                    raise ExecutionAuthorizationError("RESERVATION_NOT_FOUND", "reservation does not exist", 404)
                if row["status"] == "revoked":
                    response = {"cashout_id": cashout_id, "status": "revoked", "reason": row["revoked_reason"], "replayed": True}
                else:
                    if row["status"] != "reserved":
                        raise ExecutionAuthorizationError("REVOKE_AFTER_EXECUTION_REQUIRES_RECONCILIATION", "a post-signing reservation cannot be safely revoked", 409)
                    checkpoint = self._checkpoint_in_transaction(binding_hash=row["binding_hash"], cashout_id=cashout_id, status="revoked", request_id=request_id)
                    self.db.execute("UPDATE reservations SET status='revoked',revoked_reason=?,updated_at=? WHERE cashout_id=?", (reason, _iso(self.clock.now()), cashout_id))
                    response = {"cashout_id": cashout_id, "status": "revoked", "reason": reason, "checkpoint": checkpoint, "replayed": False}
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
            self._write_anchor(self._state())
            return response

    def append_settlement_event(self, event: Mapping[str, Any], *, keyring: Mapping[str, Mapping[str, Any]], bundle: Mapping[str, Any]) -> dict[str, Any]:
        if event.get("receipt_profile"):
            with self.lock:
                self._validate()
                existing_receipt = self.db.execute("SELECT * FROM settlement_events WHERE event_id=?", (event.get("event_id"),)).fetchone()
            if existing_receipt and existing_receipt["event_hash"] != event.get("receipt_hash"):
                raise ExecutionAuthorizationError("SETTLEMENT_REPLAY_CONFLICT", "event id was reused with different evidence", 409)
            verify_execution_receipt(event, keyring=keyring, now=self.clock.now(), bundle=bundle,
                                     allow_expired=existing_receipt is not None)
            if existing_receipt:
                return {**json.loads(existing_receipt["event_json"]), "replayed": True}
            event_hash = event["receipt_hash"]
        elif event.get("settlement_profile"):
            event_hash = event.get("event_hash", "")
            if _parse_time(event["observed_at"]) > self.clock.now():
                raise ExecutionAuthorizationError("SETTLEMENT_EVENT_FROM_FUTURE", "settlement event time is in the future")
        else:
            raise ExecutionAuthorizationError("UNKNOWN_SETTLEMENT_EVENT", "settlement event profile is required")
        if event.get("settlement_profile"):
            if event_hash != _settlement_hash(event):
                raise ExecutionAuthorizationError("SETTLEMENT_EVENT_HASH_MISMATCH", "settlement event hash mismatch")
            grant = bundle["execution_grant"]
            if (event.get("authority_id") != grant.get("authority_id")
                    or event.get("authority_key_id") != grant.get("authority_key_id")):
                raise ExecutionAuthorizationError("SETTLEMENT_AUTHORITY_MISMATCH", "settlement signer differs from the grant authority", 403)
            try:
                _trusted_public_key(keyring, event["authority_key_id"], self.clock.now()).verify(_b64url_decode(event["event_signature"]), SETTLEMENT_SIGNATURE_DOMAIN + event["event_hash"].encode("ascii"))
            except Exception as exc:
                raise ExecutionAuthorizationError("INVALID_SETTLEMENT_SIGNATURE", "settlement event signature is invalid", 403) from exc
        reservation = self.get_reservation(event["cashout_id"])
        for key in ("cashout_id", "binding_hash", "grant_hash", "fence_token", "network", "single_executor_id"):
            expected = bundle["execution_grant"].get(key) if key != "network" else NETWORK
            if event.get(key) != expected:
                raise ExecutionAuthorizationError("SETTLEMENT_BINDING_MISMATCH", f"event does not match {key}")
        with self.lock:
            self._validate()
            self.db.execute("BEGIN IMMEDIATE")
            try:
                existing = self.db.execute("SELECT * FROM settlement_events WHERE event_id=?", (event["event_id"],)).fetchone()
                if existing:
                    if existing["event_hash"] != event_hash:
                        raise ExecutionAuthorizationError("SETTLEMENT_REPLAY_CONFLICT", "event id was reused with different evidence", 409)
                    self.db.execute("COMMIT")
                    return {**json.loads(existing["event_json"]), "replayed": True}
                reservation = self.db.execute("SELECT * FROM reservations WHERE cashout_id=?", (event["cashout_id"],)).fetchone()
                if reservation is None:
                    raise ExecutionAuthorizationError("RESERVATION_NOT_FOUND", "reservation does not exist", 404)
                status = reservation["status"]
                event_state = event["event_state"]
                if event.get("settlement_profile") and event_state in {"broadcast", "confirmed"}:
                    receipt_row = self.db.execute(
                        "SELECT event_json FROM settlement_events WHERE cashout_id=? AND event_state='execution_receipt' ORDER BY created_at DESC LIMIT 1",
                        (event["cashout_id"],),
                    ).fetchone()
                    if receipt_row is None or json.loads(receipt_row["event_json"]).get("receipt_id") != event.get("receipt_id"):
                        raise ExecutionAuthorizationError("SETTLEMENT_RECEIPT_MISMATCH", "settlement event must cite the accepted signer receipt", 409)
                    accepted_receipt = json.loads(receipt_row["event_json"])
                    if (event.get("txid") != accepted_receipt.get("txid")
                            or event.get("raw_tx_sha256") != accepted_receipt.get("raw_tx_sha256")):
                        raise ExecutionAuthorizationError("SETTLEMENT_TRANSACTION_MISMATCH", "settlement transaction differs from accepted signer receipt", 409)
                    if event_state == "confirmed":
                        _require_hex64(event["block_hash"], "block_hash")
                        _require_hex64(event["observed_tip_hash"], "observed_tip_hash")
                        if event["block_height"] + event["confirmations"] - 1 != event["observed_tip_height"]:
                            raise ExecutionAuthorizationError("SETTLEMENT_CONFIRMATION_EVIDENCE_INVALID", "confirmation count does not match the observed Regtest tip", 409)
                allowed = {"reserved": {"reconciliation_required"},
                           "signing_started": {"execution_receipt", "reconciliation_required"},
                           "execution_receipt": {"broadcast", "reconciliation_required"},
                           "broadcast": {"confirmed", "reconciliation_required"},
                           "confirmed": {"reconciliation_required"},
                           "reconciliation_required": {"reconciliation_required"}}
                if event_state not in allowed.get(status, set()):
                    raise ExecutionAuthorizationError("INVALID_SETTLEMENT_TRANSITION", f"cannot move {status} to {event_state}", 409)
                if event.get("settlement_profile"):
                    latest = self.db.execute(
                        "SELECT MAX(event_version) AS version FROM settlement_events WHERE cashout_id=? AND event_version IS NOT NULL",
                        (event["cashout_id"],),
                    ).fetchone()["version"]
                    expected_version = (latest or 0) + 1
                    if event.get("event_version") != expected_version:
                        raise ExecutionAuthorizationError("SETTLEMENT_VERSION_CONFLICT", "event_version must be the next durable sequence", 409)
                checkpoint = self._checkpoint_in_transaction(binding_hash=reservation["binding_hash"], cashout_id=event["cashout_id"], status=event_state, request_id=event["event_id"])
                self.db.execute("INSERT INTO settlement_events VALUES(?,?,?,?,?,?,?)", (event["event_id"], event["cashout_id"], event_state, event.get("event_version"), event_hash, json.dumps(dict(event), sort_keys=True), _iso(self.clock.now())))
                self.db.execute("UPDATE reservations SET status=?,updated_at=? WHERE cashout_id=?", (event_state, _iso(self.clock.now()), event["cashout_id"]))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise
            self._write_anchor(self._state())
            return {"status": event_state, "event_id": event["event_id"], "checkpoint": checkpoint, "replayed": False}


def load_vector(path: str | Path) -> dict[str, Any]:
    def reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        result: dict[str, Any] = {}
        for key, value in pairs:
            if key in result:
                raise ExecutionAuthorizationError("VECTOR_DUPLICATE_KEY", f"duplicate JSON object key: {key}")
            result[key] = value
        return result

    return json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=reject_duplicate_keys)


def verify_vector(path: str | Path) -> None:
    vector = load_vector(path)
    try:
        authority_public = Ed25519PublicKey.from_public_bytes(_b64url_decode(vector["authority_key"]["public_key"]))
        operator_public = Ed25519PublicKey.from_public_bytes(_b64url_decode(vector["operator_key"]["public_key"]))
        signer_public = Ed25519PublicKey.from_public_bytes(_b64url_decode(vector["signer_key"]["public_key"]))
        if canonical_json_v1(vector["grant_signed_fields"]).hex() != vector["grant_canonical_json_hex"]:
            raise ExecutionAuthorizationError("VECTOR_CANONICALIZATION_MISMATCH", "grant canonical bytes differ")
        if _hash(GRANT_DOMAIN, vector["grant_signed_fields"]) != vector["grant_hash"]:
            raise ExecutionAuthorizationError("VECTOR_GRANT_HASH_MISMATCH", "grant hash differs")
        authority_public.verify(_b64url_decode(vector["grant_signature"]), GRANT_SIGNATURE_DOMAIN + vector["grant_hash"].encode("ascii"))
        if canonical_json_v1(vector["approval_signed_fields"]).hex() != vector["approval_canonical_json_hex"]:
            raise ExecutionAuthorizationError("VECTOR_APPROVAL_CANONICALIZATION_MISMATCH", "operator approval canonical bytes differ")
        approval_hash = _hash(APPROVAL_DOMAIN, vector["approval_signed_fields"])
        if approval_hash != vector["approval_hash"]:
            raise ExecutionAuthorizationError("VECTOR_APPROVAL_HASH_MISMATCH", "operator approval hash differs")
        operator_public.verify(_b64url_decode(vector["approval_signature"]), APPROVAL_SIGNATURE_DOMAIN + approval_hash.encode("ascii"))
        if canonical_json_v1(vector["receipt_signed_fields"]).hex() != vector["receipt_canonical_json_hex"]:
            raise ExecutionAuthorizationError("VECTOR_RECEIPT_CANONICALIZATION_MISMATCH", "receipt canonical bytes differ")
        receipt_hash = _hash(RECEIPT_DOMAIN, vector["receipt_signed_fields"])
        if receipt_hash != vector["receipt_hash"]:
            raise ExecutionAuthorizationError("VECTOR_RECEIPT_HASH_MISMATCH", "receipt hash differs")
        signer_public.verify(_b64url_decode(vector["receipt_signature"]), RECEIPT_SIGNATURE_DOMAIN + receipt_hash.encode("ascii"))
    except InvalidSignature as exc:
        raise ExecutionAuthorizationError("VECTOR_SIGNATURE_INVALID", "published vector signature is invalid") from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify the fixture-only v0.5.4.5 authorization vector")
    parser.add_argument("--verify-vector", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        verify_vector(args.verify_vector)
    except ExecutionAuthorizationError as exc:
        print(f"VERIFY_FAILED {exc.code}: {exc}", flush=True)
        return 2
    print(json.dumps({"profile": PROFILE, "verified": True, "signing": False, "broadcast": False}, sort_keys=True), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
