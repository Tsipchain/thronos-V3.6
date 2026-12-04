"""Persistent authorization primitives for Wallet V1 key operations.

This module deliberately contains no private-key generation, seed handling or
balance mutation.  It is the small authority layer used by the Wallet V1
repair/re-key endpoints.  The JSON binding file remains a compatibility
projection; new bindings are committed to SQLite first and can never replace
an existing key.

Cryptographic profile (wallet-v1-auth-v1):

* canonical JSON is UTF-8, NFC-normalized, sorted by Unicode code point,
  compact (``separators=(',', ':')``), with duplicate keys and non-finite
  numbers rejected;
* challenge signatures are secp256k1 ECDSA over SHA256(domain || NUL ||
  canonical_json), DER encoded as lower-case hex;
* financial signed requests use the historical compact ``r || s`` signature,
  but now verify it cryptographically over the exact legacy signing payload;
* all challenges and ownership sessions are persisted and consumed atomically.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import sqlite3
import unicodedata
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Callable

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.asymmetric.utils import (
    Prehashed,
    decode_dss_signature,
    encode_dss_signature,
)
from cryptography.exceptions import InvalidSignature

from wallet_v1_address_derivation import derive_thronos_address, validate_thronos_address


AUTH_VERSION = "wallet-v1-auth-v1"
AUTH_DOMAIN = b"THRONOS_WALLET_V1_AUTH_V1\x00"
FINANCIAL_DOMAIN = b"THRONOS_WALLET_V1_FINANCIAL_V1\x00"


class WalletV1AuthorizationError(Exception):
    """An expected, fail-closed authorization failure."""

    def __init__(self, code: str, status: int = 403, detail: str | None = None):
        super().__init__(detail or code)
        self.code = code
        self.status = status
        self.detail = detail or code


def utc_now() -> datetime:
    return datetime.now(UTC)


def isoformat(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise WalletV1AuthorizationError("invalid_expiry", 400) from exc
    if parsed.tzinfo is None:
        raise WalletV1AuthorizationError("expiry_must_be_utc", 400)
    return parsed.astimezone(UTC)


def _normalize(value: Any) -> Any:
    if isinstance(value, str):
        return unicodedata.normalize("NFC", value)
    if isinstance(value, list):
        return [_normalize(item) for item in value]
    if isinstance(value, tuple):
        return [_normalize(item) for item in value]
    if isinstance(value, dict):
        normalized: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise WalletV1AuthorizationError("non_string_json_key", 400)
            normalized[unicodedata.normalize("NFC", key)] = _normalize(item)
        return normalized
    return value


def _reject_duplicate_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        normalized_key = unicodedata.normalize("NFC", key)
        if normalized_key in result:
            raise WalletV1AuthorizationError("duplicate_json_key", 400)
        result[normalized_key] = value
    return result


def parse_json_v1(raw: str) -> Any:
    """Parse JSON for the profile while rejecting duplicate keys."""

    try:
        parsed = json.loads(raw, object_pairs_hook=_reject_duplicate_pairs)
    except WalletV1AuthorizationError:
        raise
    except (TypeError, ValueError) as exc:
        raise WalletV1AuthorizationError("invalid_json", 400) from exc
    return _normalize(parsed)


def canonical_json_v1(value: Any) -> str:
    """Return deterministic profile JSON (never accepts NaN or Infinity)."""

    normalized = _normalize(value)
    try:
        return json.dumps(
            normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise WalletV1AuthorizationError("non_canonical_json_value", 400) from exc


def challenge_bytes(challenge: dict[str, Any]) -> bytes:
    """Bytes signed by a new key for proof-of-possession."""

    return AUTH_DOMAIN + canonical_json_v1(challenge).encode("utf-8")


def challenge_hash(challenge: dict[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(challenge_bytes(challenge)).hexdigest()


def _public_key(public_key_hex: str):
    value = str(public_key_hex or "").strip().lower()
    if len(value) != 66 or not value.startswith(("02", "03")):
        raise WalletV1AuthorizationError("invalid_public_key", 400)
    try:
        return ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256K1(), bytes.fromhex(value))
    except (ValueError, TypeError) as exc:
        raise WalletV1AuthorizationError("invalid_public_key", 400) from exc


def derived_address(public_key_hex: str) -> str:
    _public_key(public_key_hex)
    try:
        value = derive_thronos_address(str(public_key_hex).strip().lower())
    except ValueError as exc:
        raise WalletV1AuthorizationError("invalid_public_key", 400) from exc
    if not validate_thronos_address(value):
        raise WalletV1AuthorizationError("invalid_derived_address", 400)
    return value


def _digest(payload: bytes, domain: bytes) -> bytes:
    return hashlib.sha256(domain + payload).digest()


def verify_der_signature(public_key_hex: str, signature_hex: str, payload: bytes, *, domain: bytes = AUTH_DOMAIN) -> bool:
    """Verify a DER ECDSA signature where the signed message is prehashed."""

    try:
        pub = _public_key(public_key_hex)
        signature = bytes.fromhex(str(signature_hex or ""))
        pub.verify(signature, _digest(payload, domain), ec.ECDSA(Prehashed(hashes.SHA256())))
        return True
    except (ValueError, TypeError, InvalidSignature, WalletV1AuthorizationError):
        return False


def verify_compact_signature(public_key_hex: str, signature_hex: str, payload: bytes, *, domain: bytes = FINANCIAL_DOMAIN) -> bool:
    """Verify the historical 64-byte compact ``r || s`` signature."""

    try:
        raw = bytes.fromhex(str(signature_hex or ""))
        if len(raw) != 64:
            return False
        der = encode_dss_signature(int.from_bytes(raw[:32], "big"), int.from_bytes(raw[32:], "big"))
        pub = _public_key(public_key_hex)
        pub.verify(der, _digest(payload, domain), ec.ECDSA(Prehashed(hashes.SHA256())))
        return True
    except (ValueError, TypeError, InvalidSignature, WalletV1AuthorizationError):
        return False


def repair_token_result(request) -> tuple[bool, str, int]:
    """Return an explicit result; missing configuration is never permissive."""

    required = os.environ.get("WALLET_V1_REPAIR_TOKEN", "").strip()
    if not required:
        return False, "repair_token_not_configured", 503
    supplied = (
        request.headers.get("X-Wallet-V1-Repair-Token")
        or request.headers.get("X-Repair-Token")
        or request.headers.get("X-Admin-Token")
        or request.headers.get("Authorization", "").removeprefix("Bearer ").strip()
    )
    if not supplied:
        return False, "repair_token_required", 401
    if not secrets.compare_digest(supplied, required):
        return False, "invalid_repair_token", 403
    return True, "", 200


class WalletV1AuthorizationStore:
    """SQLite authority for challenges, sessions and first-binding-wins keys."""

    def __init__(self, path: str | os.PathLike[str], *, clock: Callable[[], datetime] = utc_now):
        self.path = str(path)
        self.clock = clock
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    @classmethod
    def from_environment(cls, binding_file: str | os.PathLike[str] | None = None):
        configured = os.environ.get("WALLET_V1_AUTH_DB", "").strip()
        if configured:
            return cls(configured)
        if binding_file:
            return cls(Path(binding_file).with_name("wallet_v1_authorization.sqlite3"))
        data_dir = os.environ.get("DATA_DIR", "data")
        return cls(Path(data_dir) / "wallet_v1_authorization.sqlite3")

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA busy_timeout=15000")
        return con

    def _initialize(self) -> None:
        with self._connect() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS wallet_v1_challenges (
                    challenge_id TEXT PRIMARY KEY,
                    canonical_v1_address TEXT NOT NULL,
                    purpose TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    consumed_at TEXT
                );
                CREATE TABLE IF NOT EXISTS wallet_v1_ownership_sessions (
                    verification_id TEXT PRIMARY KEY,
                    canonical_v1_address TEXT NOT NULL,
                    legacy_address TEXT,
                    recovery_source TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    consumed_at TEXT,
                    challenge_id TEXT
                );
                CREATE TABLE IF NOT EXISTS wallet_v1_bindings (
                    canonical_v1_address TEXT PRIMARY KEY,
                    public_key TEXT NOT NULL,
                    public_key_address TEXT NOT NULL,
                    credential_lookup_address TEXT NOT NULL,
                    bound_at TEXT NOT NULL,
                    proof_hash TEXT NOT NULL,
                    ownership_verification_id TEXT,
                    recovery_source TEXT
                );
                CREATE TABLE IF NOT EXISTS wallet_v1_authorization_events (
                    event_id TEXT PRIMARY KEY,
                    canonical_v1_address TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )

    @contextmanager
    def _transaction(self):
        con = self._connect()
        try:
            con.execute("BEGIN IMMEDIATE")
            yield con
            con.execute("COMMIT")
        except Exception:
            con.execute("ROLLBACK")
            raise
        finally:
            con.close()

    def create_challenge(self, canonical: str, purpose: str, ttl_seconds: int = 900) -> dict[str, Any]:
        now = self.clock()
        expires = now + timedelta(seconds=int(ttl_seconds))
        challenge = {
            "version": AUTH_VERSION,
            "type": "wallet_v1_authorization_challenge",
            "challenge_id": secrets.token_urlsafe(24),
            "nonce": secrets.token_urlsafe(32),
            "canonical_v1_address": str(canonical).strip().upper(),
            "purpose": str(purpose),
            "timestamp": isoformat(now),
            "expires_at": isoformat(expires),
        }
        with self._transaction() as con:
            con.execute(
                "INSERT INTO wallet_v1_challenges VALUES (?, ?, ?, ?, ?, ?, NULL)",
                (challenge["challenge_id"], challenge["canonical_v1_address"], challenge["purpose"], canonical_json_v1(challenge), challenge["timestamp"], challenge["expires_at"]),
            )
        return challenge

    def get_challenge(self, challenge_id: str) -> dict[str, Any] | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM wallet_v1_challenges WHERE challenge_id=?", (challenge_id,)).fetchone()
        if not row:
            return None
        challenge = json.loads(row["payload_json"])
        challenge["consumed_at"] = row["consumed_at"]
        return challenge

    def consume_challenge(self, challenge_id: str, now: datetime | None = None) -> dict[str, Any]:
        current = now or self.clock()
        with self._transaction() as con:
            row = con.execute("SELECT * FROM wallet_v1_challenges WHERE challenge_id=?", (challenge_id,)).fetchone()
            if not row:
                raise WalletV1AuthorizationError("challenge_not_found", 403)
            if row["consumed_at"]:
                raise WalletV1AuthorizationError("challenge_replayed", 409)
            if current >= parse_time(row["expires_at"]):
                raise WalletV1AuthorizationError("challenge_expired", 403)
            con.execute("UPDATE wallet_v1_challenges SET consumed_at=? WHERE challenge_id=?", (isoformat(current), challenge_id))
            return json.loads(row["payload_json"])

    def create_ownership_session(self, canonical: str, legacy: str | None, source: str, ttl_seconds: int = 900, challenge_id: str | None = None) -> dict[str, Any]:
        now = self.clock()
        expires = now + timedelta(seconds=int(ttl_seconds))
        session = {
            "verification_id": secrets.token_urlsafe(24),
            "canonical_v1_address": canonical.strip().upper(),
            "legacy_address": (legacy or "").strip().upper() or None,
            "recovery_source": source,
            "created_at": isoformat(now),
            "expires_at": isoformat(expires),
            "challenge_id": challenge_id,
        }
        with self._transaction() as con:
            con.execute(
                "INSERT INTO wallet_v1_ownership_sessions VALUES (?, ?, ?, ?, ?, ?, NULL, ?)",
                (session["verification_id"], session["canonical_v1_address"], session["legacy_address"], session["recovery_source"], session["created_at"], session["expires_at"], challenge_id),
            )
        return session

    def get_session(self, verification_id: str) -> dict[str, Any] | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM wallet_v1_ownership_sessions WHERE verification_id=?", (verification_id,)).fetchone()
        if not row:
            return None
        return dict(row)

    def consume_session(self, verification_id: str, canonical: str, now: datetime | None = None) -> dict[str, Any]:
        current = now or self.clock()
        with self._transaction() as con:
            row = con.execute("SELECT * FROM wallet_v1_ownership_sessions WHERE verification_id=?", (verification_id,)).fetchone()
            if not row:
                raise WalletV1AuthorizationError("ownership_verification_expired_or_invalid", 403)
            if row["canonical_v1_address"].upper() != canonical.upper():
                raise WalletV1AuthorizationError("ownership_verification_address_mismatch", 403)
            if row["consumed_at"]:
                raise WalletV1AuthorizationError("ownership_verification_replayed", 409)
            if current >= parse_time(row["expires_at"]):
                raise WalletV1AuthorizationError("ownership_verification_expired_or_invalid", 403)
            con.execute("UPDATE wallet_v1_ownership_sessions SET consumed_at=? WHERE verification_id=?", (isoformat(current), verification_id))
            return dict(row)

    def get_binding(self, canonical: str) -> dict[str, Any] | None:
        with self._connect() as con:
            row = con.execute("SELECT * FROM wallet_v1_bindings WHERE canonical_v1_address=?", (canonical.upper(),)).fetchone()
        if not row:
            return None
        item = dict(row)
        item.pop("canonical_v1_address", None)
        item["address"] = canonical.upper()
        return item

    def register_binding(self, canonical: str, binding: dict[str, Any]) -> tuple[dict[str, Any], bool]:
        canonical = canonical.upper()
        with self._transaction() as con:
            row = con.execute("SELECT * FROM wallet_v1_bindings WHERE canonical_v1_address=?", (canonical,)).fetchone()
            if row:
                existing = dict(row)
                if existing["public_key"].lower() == str(binding["public_key"]).lower() and existing["public_key_address"].upper() == str(binding["public_key_address"]).upper():
                    existing.pop("canonical_v1_address", None)
                    existing["address"] = canonical
                    return existing, True
                raise WalletV1AuthorizationError("binding_already_exists", 409)
            con.execute(
                "INSERT INTO wallet_v1_bindings VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (canonical, binding["public_key"], binding["public_key_address"], binding["credential_lookup_address"], binding["bound_at"], binding["proof_hash"], binding.get("ownership_verification_id"), binding.get("recovery_source")),
            )
        result = dict(binding)
        result["address"] = canonical
        return result, False

    def record_event(self, canonical: str, event_type: str, payload: dict[str, Any]) -> str:
        event_id = f"wallet-v1:{secrets.token_urlsafe(18)}"
        with self._transaction() as con:
            con.execute("INSERT INTO wallet_v1_authorization_events VALUES (?, ?, ?, ?, ?)", (event_id, canonical.upper(), event_type, canonical_json_v1(payload), isoformat(self.clock())))
        return event_id


def validate_challenge_proof(store: WalletV1AuthorizationStore, challenge_id: str, canonical: str, public_key: str, signature: str, supplied_address: str) -> tuple[dict[str, Any], str]:
    challenge = store.get_challenge(challenge_id)
    if not challenge:
        raise WalletV1AuthorizationError("challenge_not_found", 403)
    if challenge.get("canonical_v1_address", "").upper() != canonical.upper():
        raise WalletV1AuthorizationError("challenge_address_mismatch", 403)
    expected = derived_address(public_key)
    if supplied_address.upper() != expected.upper():
        raise WalletV1AuthorizationError("new_key_address_mismatch", 400)
    signed_challenge = {k: v for k, v in challenge.items() if k != "consumed_at"}
    if not verify_der_signature(public_key, signature, canonical_json_v1(signed_challenge).encode("utf-8")):
        raise WalletV1AuthorizationError("invalid_proof_of_possession", 403)
    consumed = store.consume_challenge(challenge_id)
    return consumed, challenge_hash(consumed)

