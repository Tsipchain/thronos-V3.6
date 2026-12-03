"""Fixture-only durable Regtest checkpoint and lease authority.

This module is an isolated reference service for the Earn payout contract.  It
is deliberately separate from the payout engine and from ``server.py``.  It
uses SQLite transactions, signed responses and an authenticated HTTP surface,
but it cannot sign or broadcast Bitcoin transactions and is not production
authority software.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import secrets
import sqlite3
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from .btc_payout_engine_v04_crypto import (
    SIGNATURE_ALGORITHM,
    canonical_json_v1,
    fixture_keyring,
    strict_json_loads,
)
from .btc_payout_engine_v0511_dynamic import verify_prepared_execution_grant


AUTHORITY_PROFILE = "durable-regtest-checkpoint-lease-authority-v1"
AUTHORITY_ID = "earn-regtest-checkpoint-authority-v1"
AUTHORITY_KEY_ID = "earn-regtest-checkpoint-authority-ed25519-2026-01"
AUTHORITY_CLIENT_ID = "payout-engine-regtest-client-01"
AUTHORITY_SCHEMA_VERSION = 1
AUTHORITY_EPOCH = 1
AUTHORITY_FIXTURE_SEED = hashlib.sha256(b"thronos/durable-authority/fixture-key/v1").digest()
AUTHORITY_CLIENT_SECRET = b"thronos-durable-authority-regtest-client-fixture-only"
ZERO_HASH = "sha256:" + "0" * 64

REQUEST_DOMAIN = b"thronos/durable-authority-request/v1\n"
BOOTSTRAP_DOMAIN = b"thronos/durable-authority-bootstrap/v1\n"
BINDING_DOMAIN = b"thronos/durable-authority-binding/v1\n"
CHECKPOINT_DOMAIN = b"thronos/durable-checkpoint-state/v1\n"
CHECKPOINT_RESPONSE_DOMAIN = b"thronos/durable-checkpoint-response/v1\n"
CHECKPOINT_SIGNATURE_DOMAIN = b"thronos/durable-checkpoint-signature/v1\n"
LEASE_STATUS_DOMAIN = b"thronos/durable-lease-status/v1\n"
LEASE_SIGNATURE_DOMAIN = b"thronos/durable-lease-signature/v1\n"
AUTHORITY_CLIENTS = {AUTHORITY_CLIENT_ID: AUTHORITY_CLIENT_SECRET}


class AuthorityError(RuntimeError):
    """Stable fail-closed authority diagnostic."""

    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.status = status


def _b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    if not value or any(char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-" for char in value):
        raise ValueError("invalid base64url")
    if len(value) % 4 == 1:
        raise ValueError("invalid base64url length")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def _hash(domain: bytes, value: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(domain + canonical_json_v1(dict(value))).hexdigest()


def _parse_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise AuthorityError("INVALID_TIMESTAMP", "timestamp must be ISO-8601", 400) from exc
    if parsed.tzinfo is None:
        raise AuthorityError("INVALID_TIMESTAMP", "timestamp must include a timezone", 400)
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _require_hash(value: Any, field: str) -> str:
    if not isinstance(value, str) or not value.startswith("sha256:") or len(value) != 71:
        raise AuthorityError("INVALID_HASH", f"{field} must be sha256:<64 lowercase hex>", 400)
    if any(char not in "0123456789abcdef" for char in value[7:]):
        raise AuthorityError("INVALID_HASH", f"{field} must be sha256:<64 lowercase hex>", 400)
    return value


def _require_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 160:
        raise AuthorityError("INVALID_ID", f"{field} is invalid", 400)
    return value


def _require_nonnegative_int(value: Any, field: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
        raise AuthorityError("INVALID_INTEGER", f"{field} must be a non-negative integer", 400)
    return value


def fixture_private_key(key_id: str = AUTHORITY_KEY_ID) -> Ed25519PrivateKey:
    """Return deterministic fixture key material; never use this in production."""

    seed = hashlib.sha256(AUTHORITY_FIXTURE_SEED + key_id.encode("utf-8")).digest()
    return Ed25519PrivateKey.from_private_bytes(seed)


def public_key_b64(key_id: str = AUTHORITY_KEY_ID) -> str:
    return _b64url_encode(fixture_private_key(key_id).public_key().public_bytes_raw())


def authority_keyring(key_id: str = AUTHORITY_KEY_ID, *, status: str = "active") -> dict[str, dict[str, Any]]:
    return {
        key_id: {
            "key_id": key_id,
            "algorithm": SIGNATURE_ALGORITHM,
            "public_key": public_key_b64(key_id),
            "environment": "regtest",
            "not_before": "2026-01-01T00:00:00Z",
            "not_after": "2027-01-01T00:00:00Z",
            "status": status,
        }
    }


def checkpoint_binding_hash(binding: Mapping[str, Any]) -> str:
    return _hash(BINDING_DOMAIN, binding)


def _query_pairs(query: str) -> list[list[str]]:
    pairs = urllib.parse.parse_qsl(query, keep_blank_values=True)
    return [[key, value] for key, value in sorted(pairs)]


def request_signature(*, method: str, path: str, query: str, body: bytes, timestamp: str, nonce: str, client_id: str, request_id: str, secret: bytes = AUTHORITY_CLIENT_SECRET) -> str:
    fields = {
        "body_sha256": hashlib.sha256(body).hexdigest(),
        "client_id": client_id,
        "method": method.upper(),
        "nonce": nonce,
        "path": path,
        "query": _query_pairs(query),
        "request_id": request_id,
        "timestamp": timestamp,
    }
    digest = hmac.new(secret, REQUEST_DOMAIN + canonical_json_v1(fields), hashlib.sha256).digest()
    return "v1=" + _b64url_encode(digest)


def _response_hash(response: Mapping[str, Any]) -> str:
    signed = {key: value for key, value in response.items() if key not in {"response_hash", "response_signature"}}
    return _hash(CHECKPOINT_RESPONSE_DOMAIN, signed)


def _sign_response(response: dict[str, Any], key_id: str) -> dict[str, Any]:
    response["response_hash"] = _response_hash(response)
    response["response_signature"] = _b64url_encode(
        fixture_private_key(key_id).sign(CHECKPOINT_SIGNATURE_DOMAIN + response["response_hash"].encode("ascii"))
    )
    return response


def _lease_hash(status: Mapping[str, Any]) -> str:
    signed = {key: value for key, value in status.items() if key not in {"lease_status_hash", "lease_status_signature"}}
    return _hash(LEASE_STATUS_DOMAIN, signed)


def _sign_lease_status(status: dict[str, Any], key_id: str) -> dict[str, Any]:
    status["lease_status_hash"] = _lease_hash(status)
    status["lease_status_signature"] = _b64url_encode(
        fixture_private_key(key_id).sign(LEASE_SIGNATURE_DOMAIN + status["lease_status_hash"].encode("ascii"))
    )
    return status


def verify_checkpoint_response(response: Mapping[str, Any], *, challenge: str, now: str, keyring: Mapping[str, Mapping[str, Any]] | None = None) -> None:
    """Verify a signed checkpoint response without granting execution rights."""

    if response.get("response_profile") != AUTHORITY_PROFILE or response.get("signature_algorithm") != SIGNATURE_ALGORITHM:
        raise AuthorityError("INVALID_CHECKPOINT_RESPONSE", "unsupported checkpoint response profile")
    if response.get("challenge") != challenge:
        raise AuthorityError("CHECKPOINT_CHALLENGE_MISMATCH", "checkpoint response is bound to another challenge")
    if not _parse_time(response["issued_at"]) <= _parse_time(now) <= _parse_time(response["valid_until"]):
        raise AuthorityError("CHECKPOINT_RESPONSE_EXPIRED", "checkpoint response is outside its validity window")
    if response.get("response_hash") != _response_hash({key: value for key, value in response.items() if key not in {"response_hash", "response_signature"}}):
        raise AuthorityError("CHECKPOINT_RESPONSE_HASH_MISMATCH", "checkpoint response hash mismatch")
    record = (keyring or authority_keyring()).get(response.get("authority_key_id"))
    if not record or record.get("status") != "active":
        raise AuthorityError("UNKNOWN_OR_REVOKED_AUTHORITY_KEY", "checkpoint signing key is not trusted")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        public = Ed25519PublicKey.from_public_bytes(_b64url_decode(record["public_key"]))
        public.verify(_b64url_decode(response["response_signature"]), CHECKPOINT_SIGNATURE_DOMAIN + response["response_hash"].encode("ascii"))
    except (InvalidSignature, ValueError, KeyError) as exc:
        raise AuthorityError("INVALID_CHECKPOINT_SIGNATURE", "checkpoint response signature is invalid") from exc


def verify_lease_status_response(response: Mapping[str, Any], *, challenge: str, now: str, keyring: Mapping[str, Mapping[str, Any]] | None = None) -> None:
    if response.get("lease_status_profile") != "durable-lease-status-v1" or response.get("signature_algorithm") != SIGNATURE_ALGORITHM:
        raise AuthorityError("INVALID_LEASE_STATUS", "unsupported lease status profile")
    if response.get("challenge") != challenge:
        raise AuthorityError("LEASE_CHALLENGE_MISMATCH", "lease response is bound to another challenge")
    if not _parse_time(response["observed_at"]) <= _parse_time(now) <= _parse_time(response["valid_until"]):
        raise AuthorityError("LEASE_STATUS_EXPIRED", "lease response is outside its validity window")
    if response.get("lease_status_hash") != _lease_hash({key: value for key, value in response.items() if key not in {"lease_status_hash", "lease_status_signature"}}):
        raise AuthorityError("LEASE_STATUS_HASH_MISMATCH", "lease response hash mismatch")
    record = (keyring or authority_keyring()).get(response.get("authority_key_id"))
    if not record or record.get("status") != "active":
        raise AuthorityError("UNKNOWN_OR_REVOKED_AUTHORITY_KEY", "lease signing key is not trusted")
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    try:
        public = Ed25519PublicKey.from_public_bytes(_b64url_decode(record["public_key"]))
        public.verify(_b64url_decode(response["lease_status_signature"]), LEASE_SIGNATURE_DOMAIN + response["lease_status_hash"].encode("ascii"))
    except (InvalidSignature, ValueError, KeyError) as exc:
        raise AuthorityError("INVALID_LEASE_SIGNATURE", "lease response signature is invalid") from exc


def _validate_utxo(value: Any) -> tuple[str, int]:
    if not isinstance(value, dict) or set(value) != {"txid", "vout"}:
        raise AuthorityError("INVALID_UTXO", "utxo must contain txid and vout", 400)
    txid = value["txid"]
    if not isinstance(txid, str) or len(txid) != 64 or any(c not in "0123456789abcdef" for c in txid):
        raise AuthorityError("INVALID_UTXO", "utxo txid must be lowercase 64-character hex", 400)
    vout = _require_nonnegative_int(value["vout"], "utxo.vout")
    return txid, vout


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


@dataclass(frozen=True)
class AuthorityClock:
    current: datetime | None = None

    def now(self) -> datetime:
        return self.current or datetime.now(timezone.utc)

    def now_iso(self) -> str:
        return _iso(self.now())


class AuthorityStore:
    """SQLite-backed authority with explicit non-recreation semantics."""

    def __init__(self, path: str | Path, *, bootstrap: bool = False, clock: AuthorityClock | None = None, authority_id: str = AUTHORITY_ID):
        self.path = Path(path)
        self.clock = clock or AuthorityClock()
        self.authority_id = authority_id
        self._lock = RLock()
        if not self.path.exists():
            if not bootstrap:
                raise AuthorityError("AUTHORITY_STORAGE_MISSING", "initialized authority storage is missing", 503)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._new_storage()
        else:
            if self.path.stat().st_size == 0 and not bootstrap:
                raise AuthorityError("AUTHORITY_STORAGE_MISSING", "authority database is empty and bootstrap was not explicit", 503)
            self._open()
            self._validate_initialized()

    def _open(self) -> None:
        self.db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA foreign_keys=ON")
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")

    def _new_storage(self) -> None:
        self._open()
        self.db.executescript(
            """
            CREATE TABLE authority_state (
              id INTEGER PRIMARY KEY CHECK (id = 1),
              schema_version INTEGER NOT NULL,
              authority_id TEXT NOT NULL UNIQUE,
              epoch INTEGER NOT NULL,
              checkpoint_sequence INTEGER NOT NULL,
              previous_checkpoint_hash TEXT NOT NULL,
              checkpoint_hash TEXT NOT NULL,
              authority_key_id TEXT NOT NULL,
              status TEXT NOT NULL,
              created_at TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE authority_keys (
              key_id TEXT PRIMARY KEY,
              algorithm TEXT NOT NULL,
              environment TEXT NOT NULL,
              public_key TEXT NOT NULL,
              status TEXT NOT NULL,
              not_before TEXT NOT NULL,
              not_after TEXT NOT NULL,
              revoked_at TEXT,
              revoke_reason TEXT
            );
            CREATE TABLE authorizations (
              cashout_id TEXT PRIMARY KEY,
              authorization_ref TEXT NOT NULL,
              terms_hash TEXT NOT NULL,
              prepared_grant_hash TEXT NOT NULL,
              prepared_grant_json TEXT NOT NULL,
              prepared_tx_sha256 TEXT NOT NULL,
              local_binding_sha256 TEXT NOT NULL,
              utxo_txid TEXT NOT NULL,
              utxo_vout INTEGER NOT NULL,
              current_fence INTEGER NOT NULL,
              lease_id TEXT NOT NULL,
              engine_id TEXT NOT NULL,
              single_executor_id TEXT NOT NULL,
              grant_id TEXT NOT NULL,
              grant_expires_at TEXT NOT NULL,
              lease_expires_at TEXT NOT NULL,
              status TEXT NOT NULL,
              updated_at TEXT NOT NULL,
              reauthorization_ref TEXT
            );
            CREATE TABLE checkpoints (
              checkpoint_sequence INTEGER PRIMARY KEY,
              checkpoint_hash TEXT NOT NULL UNIQUE,
              previous_checkpoint_hash TEXT NOT NULL,
              state_json TEXT NOT NULL,
              request_id TEXT NOT NULL UNIQUE,
              response_json TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            CREATE TABLE requests (
              request_id TEXT PRIMARY KEY,
              operation TEXT NOT NULL,
              request_hash TEXT NOT NULL,
              response_json TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            CREATE TABLE auth_nonces (
              client_id TEXT NOT NULL,
              nonce TEXT NOT NULL,
              request_id TEXT NOT NULL,
              used_at TEXT NOT NULL,
              PRIMARY KEY (client_id, nonce)
            );
            """
        )
        now = self.clock.now_iso()
        bootstrap_hash = _hash(BOOTSTRAP_DOMAIN, {"authority_id": self.authority_id, "epoch": AUTHORITY_EPOCH, "schema_version": AUTHORITY_SCHEMA_VERSION})
        self.db.execute(
            "INSERT INTO authority_keys VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
            (AUTHORITY_KEY_ID, SIGNATURE_ALGORITHM, "regtest", public_key_b64(), "active", "2026-01-01T00:00:00Z", "2027-01-01T00:00:00Z"),
        )
        self.db.execute(
            "INSERT INTO authority_state VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (AUTHORITY_SCHEMA_VERSION, self.authority_id, AUTHORITY_EPOCH, 0, bootstrap_hash, bootstrap_hash, AUTHORITY_KEY_ID, "active", now, now),
        )

    def _validate_initialized(self) -> None:
        try:
            state = self.db.execute("SELECT * FROM authority_state WHERE id=1").fetchone()
        except sqlite3.DatabaseError as exc:
            raise AuthorityError("AUTHORITY_STORAGE_INVALID", "authority database schema cannot be read", 503) from exc
        if not state or state["schema_version"] != AUTHORITY_SCHEMA_VERSION or state["authority_id"] != self.authority_id:
            raise AuthorityError("AUTHORITY_STORAGE_INVALID", "authority storage is not initialized for this authority", 503)
        key = self.db.execute("SELECT 1 FROM authority_keys WHERE key_id=?", (state["authority_key_id"],)).fetchone()
        if not key:
            raise AuthorityError("AUTHORITY_STORAGE_INVALID", "authority signing key record is missing", 503)

    def close(self) -> None:
        self.db.close()

    def _state(self) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM authority_state WHERE id=1").fetchone()
        if row is None:
            raise AuthorityError("AUTHORITY_STORAGE_INVALID", "authority state is missing", 503)
        return row

    def _key(self, key_id: str | None = None) -> sqlite3.Row:
        selected = key_id or self._state()["authority_key_id"]
        row = self.db.execute("SELECT * FROM authority_keys WHERE key_id=?", (selected,)).fetchone()
        if row is None or row["status"] != "active" or row["environment"] != "regtest":
            raise AuthorityError("UNKNOWN_OR_REVOKED_AUTHORITY_KEY", "authority signing key is not active", 503)
        now = self.clock.now()
        if not (_parse_time(row["not_before"]) <= now <= _parse_time(row["not_after"])):
            raise AuthorityError("AUTHORITY_KEY_OUTSIDE_VALIDITY", "authority signing key is outside validity", 503)
        return row

    def _cached_request(self, request_id: str, operation: str, payload: Mapping[str, Any]) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM requests WHERE request_id=?", (request_id,)).fetchone()
        if row is None:
            return None
        request_hash = _hash(REQUEST_DOMAIN, payload)
        if row["operation"] != operation or row["request_hash"] != request_hash:
            raise AuthorityError("REQUEST_ID_CONFLICT", "request_id was previously used for another request")
        return json.loads(row["response_json"])

    def consume_auth_nonce(self, client_id: str, nonce: str, request_id: str) -> None:
        with self._lock:
            try:
                self.db.execute("INSERT INTO auth_nonces VALUES (?, ?, ?, ?)", (client_id, nonce, request_id, self.clock.now_iso()))
            except sqlite3.IntegrityError as exc:
                old = self.db.execute("SELECT request_id FROM auth_nonces WHERE client_id=? AND nonce=?", (client_id, nonce)).fetchone()
                if old and old["request_id"] == request_id and self.db.execute("SELECT 1 FROM requests WHERE request_id=?", (request_id,)).fetchone():
                    return
                raise AuthorityError("REQUEST_REPLAY", "authentication nonce was already consumed", 401) from exc

    def authority_contract(self) -> dict[str, Any]:
        state = self._state()
        return {
            "authority_profile": AUTHORITY_PROFILE,
            "authority_id": state["authority_id"],
            "epoch": state["epoch"],
            "schema_version": state["schema_version"],
            "checkpoint_sequence": state["checkpoint_sequence"],
            "previous_checkpoint_hash": state["previous_checkpoint_hash"],
            "checkpoint_hash": state["checkpoint_hash"],
            "authority_key_id": state["authority_key_id"],
            "storage_initialized": True,
            "production_authority": False,
            "fixture_only": True,
            "operator_override_allowed": False,
        }

    def trusted_keyring(self) -> dict[str, dict[str, Any]]:
        """Return the persisted public-key trust set for fixture verification."""

        rows = self.db.execute("SELECT * FROM authority_keys ORDER BY key_id").fetchall()
        return {
            row["key_id"]: {
                "key_id": row["key_id"],
                "algorithm": row["algorithm"],
                "public_key": row["public_key"],
                "environment": row["environment"],
                "not_before": row["not_before"],
                "not_after": row["not_after"],
                "status": row["status"],
            }
            for row in rows
        }

    def current_checkpoint(self, challenge: str) -> dict[str, Any]:
        if not isinstance(challenge, str) or not 16 <= len(challenge) <= 256:
            raise AuthorityError("INVALID_CHALLENGE", "challenge must be a fresh opaque value", 400)
        state = self._state()
        key = self._key()
        now = self.clock.now()
        response = {
            "response_profile": AUTHORITY_PROFILE,
            "signature_algorithm": SIGNATURE_ALGORITHM,
            "authority_id": state["authority_id"],
            "authority_key_id": key["key_id"],
            "epoch": state["epoch"],
            "checkpoint_sequence": state["checkpoint_sequence"],
            "previous_checkpoint_hash": state["previous_checkpoint_hash"],
            "checkpoint_hash": state["checkpoint_hash"],
            "checkpoint_state": None,
            "challenge": challenge,
            "issued_at": _iso(now),
            "valid_until": _iso(now + timedelta(seconds=120)),
        }
        latest = self.db.execute("SELECT state_json FROM checkpoints ORDER BY checkpoint_sequence DESC LIMIT 1").fetchone()
        if latest:
            response["checkpoint_state"] = json.loads(latest["state_json"])
        return _sign_response(response, key["key_id"])

    def _validate_common_binding(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        required = {"cashout_id", "authorization_ref", "terms_hash", "prepared_grant_hash", "prepared_tx_sha256", "local_binding_sha256", "utxo", "current_fence", "lease_id", "engine_id", "single_executor_id", "grant_id", "grant_expires_at", "lease_expires_at", "prepared_grant"}
        missing = sorted(required - set(payload))
        if missing:
            raise AuthorityError("INVALID_AUTHORIZATION", f"missing authorization fields: {missing}", 400)
        fields = {key: _require_id(payload[key], key) for key in ("cashout_id", "authorization_ref", "lease_id", "engine_id", "single_executor_id", "grant_id")}
        fields.update({key: _require_hash(payload[key], key) for key in ("terms_hash", "prepared_grant_hash", "prepared_tx_sha256", "local_binding_sha256")})
        fields["current_fence"] = _require_nonnegative_int(payload["current_fence"], "current_fence")
        if fields["current_fence"] < 1:
            raise AuthorityError("INVALID_FENCE", "current_fence must be at least one", 400)
        fields["utxo_txid"], fields["utxo_vout"] = _validate_utxo(payload["utxo"])
        fields["grant_expires_at"] = _parse_time(payload["grant_expires_at"])
        fields["lease_expires_at"] = _parse_time(payload["lease_expires_at"])
        if fields["grant_expires_at"] > fields["lease_expires_at"]:
            raise AuthorityError("INVALID_AUTHORIZATION", "grant cannot outlive lease", 400)
        now = self.clock.now()
        if fields["grant_expires_at"] <= now or fields["lease_expires_at"] <= now:
            raise AuthorityError("AUTHORIZATION_EXPIRED", "grant or lease is expired", 409)
        grant = payload["prepared_grant"]
        if not isinstance(grant, dict):
            raise AuthorityError("INVALID_AUTHORIZATION", "prepared_grant must be an object", 400)
        try:
            verify_prepared_execution_grant(
                grant,
                expected_network="regtest",
                expected_engine_id=fields["engine_id"],
                expected_fence_token=fields["current_fence"],
                expected_executor_id=fields["single_executor_id"],
                expected_terms_hash=fields["terms_hash"],
                expected_prepared_tx_sha256=fields["prepared_tx_sha256"],
                now=self.clock.now_iso(),
            )
        except Exception as exc:
            raise AuthorityError("INVALID_PREPARED_GRANT", "prepared grant is not valid for this binding", 409) from exc
        signed_grant_expires_at = _parse_time(grant["expires_at"])
        signed_lease_expires_at = _parse_time(grant["lease_expires_at"])
        if signed_grant_expires_at > signed_lease_expires_at:
            raise AuthorityError("INVALID_PREPARED_GRANT", "signed grant cannot outlive its signed lease", 409)
        if fields["grant_expires_at"] != signed_grant_expires_at:
            raise AuthorityError("AUTHORIZATION_EXPIRY_MISMATCH", "unsigned grant_expires_at does not match the signed grant", 409)
        if fields["lease_expires_at"] != signed_lease_expires_at:
            raise AuthorityError("AUTHORIZATION_EXPIRY_MISMATCH", "unsigned lease_expires_at does not match the signed grant", 409)
        for key in ("cashout_id", "authorization_ref", "lease_id", "grant_id", "engine_id", "single_executor_id", "prepared_grant_hash"):
            grant_key = "prepared_grant_hash" if key == "prepared_grant_hash" else key
            if grant.get(grant_key) != fields[key]:
                raise AuthorityError("AUTHORIZATION_BINDING_MISMATCH", f"prepared grant does not match {key}", 409)
        return {**fields, "prepared_grant_json": _json(grant)}

    def register_authorization(self, payload: Mapping[str, Any], request_id: str) -> dict[str, Any]:
        binding = self._validate_common_binding(payload)
        operation_payload = dict(payload)
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                cached = self._cached_request(request_id, "register_authorization", operation_payload)
                if cached is not None:
                    self.db.execute("COMMIT")
                    return cached
                row = self.db.execute("SELECT * FROM authorizations WHERE cashout_id=?", (binding["cashout_id"],)).fetchone()
                mode = payload.get("mode", "initial")
                if row is not None:
                    old = dict(row)
                    if old["status"] == "revoked":
                        raise AuthorityError("AUTHORIZATION_REVOKED", "revoked authorizations cannot be renewed")
                    if mode != "reauthorize":
                        raise AuthorityError("AUTHORIZATION_ALREADY_REGISTERED", "cashout authorization already exists")
                    if payload.get("prior_grant_id") != old["grant_id"]:
                        raise AuthorityError("REAUTHORIZATION_REFERENCE_REQUIRED", "reauthorization must name the prior grant")
                    immutable = ("cashout_id", "authorization_ref", "terms_hash", "prepared_tx_sha256", "local_binding_sha256", "utxo_txid", "utxo_vout", "engine_id", "single_executor_id")
                    if any(old[key] != binding[key] for key in immutable) or binding["current_fence"] <= old["current_fence"]:
                        raise AuthorityError("REAUTHORIZATION_BINDING_CONFLICT", "reauthorization must preserve the digest and advance the fence")
                    if not payload.get("reauthorization_ref"):
                        raise AuthorityError("REAUTHORIZATION_REFERENCE_REQUIRED", "reauthorization_ref is required")
                    status = "active"
                    self.db.execute(
                        "UPDATE authorizations SET prepared_grant_hash=?, prepared_grant_json=?, current_fence=?, lease_id=?, grant_id=?, grant_expires_at=?, lease_expires_at=?, status=?, updated_at=?, reauthorization_ref=? WHERE cashout_id=?",
                        (binding["prepared_grant_hash"], binding["prepared_grant_json"], binding["current_fence"], binding["lease_id"], binding["grant_id"], binding["grant_expires_at"].isoformat().replace("+00:00", "Z"), binding["lease_expires_at"].isoformat().replace("+00:00", "Z"), status, self.clock.now_iso(), payload["reauthorization_ref"], binding["cashout_id"]),
                    )
                else:
                    self.db.execute(
                        "INSERT INTO authorizations VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)",
                        (binding["cashout_id"], binding["authorization_ref"], binding["terms_hash"], binding["prepared_grant_hash"], binding["prepared_grant_json"], binding["prepared_tx_sha256"], binding["local_binding_sha256"], binding["utxo_txid"], binding["utxo_vout"], binding["current_fence"], binding["lease_id"], binding["engine_id"], binding["single_executor_id"], binding["grant_id"], _iso(binding["grant_expires_at"]), _iso(binding["lease_expires_at"]), "active", self.clock.now_iso()),
                    )
                response = {
                    "authority_profile": AUTHORITY_PROFILE,
                    "authority_id": self.authority_id,
                    "cashout_id": binding["cashout_id"],
                    "authorization_status": "active",
                    "prepared_tx_sha256": binding["prepared_tx_sha256"],
                    "current_fence": binding["current_fence"],
                    "lease_id": binding["lease_id"],
                    "grant_id": binding["grant_id"],
                }
                self.db.execute("INSERT INTO requests VALUES (?, ?, ?, ?, ?)", (request_id, "register_authorization", _hash(REQUEST_DOMAIN, operation_payload), _json(response), self.clock.now_iso()))
                self.db.execute("COMMIT")
                return response
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def _authorization_row(self, cashout_id: str) -> sqlite3.Row:
        row = self.db.execute("SELECT * FROM authorizations WHERE cashout_id=?", (cashout_id,)).fetchone()
        if row is None:
            raise AuthorityError("AUTHORIZATION_NOT_FOUND", "cashout authorization is not registered", 404)
        return row

    def lease_status(self, cashout_id: str, challenge: str) -> dict[str, Any]:
        row = self._authorization_row(cashout_id)
        key = self._key()
        now = self.clock.now()
        if row["status"] == "revoked":
            lease_status = "revoked"
        elif row["status"] != "active":
            lease_status = row["status"]
        elif _parse_time(row["grant_expires_at"]) <= now or _parse_time(row["lease_expires_at"]) <= now:
            lease_status = "expired"
        else:
            lease_status = "active"
        response = {
            "lease_status_profile": "durable-lease-status-v1",
            "signature_algorithm": SIGNATURE_ALGORITHM,
            "authority_id": self.authority_id,
            "authority_key_id": key["key_id"],
            "cashout_id": row["cashout_id"],
            "authorization_ref": row["authorization_ref"],
            "terms_hash": row["terms_hash"],
            "prepared_grant_hash": row["prepared_grant_hash"],
            "prepared_tx_sha256": row["prepared_tx_sha256"],
            "engine_id": row["engine_id"],
            "single_executor_id": row["single_executor_id"],
            "lease_id": row["lease_id"],
            "current_fence": row["current_fence"],
            "lease_status": lease_status,
            "lease_expires_at": row["lease_expires_at"],
            "grant_expires_at": row["grant_expires_at"],
            "challenge": challenge,
            "observed_at": _iso(now),
            "valid_until": _iso(now + timedelta(seconds=120)),
        }
        return _sign_lease_status(response, key["key_id"])

    def compare_and_swap_checkpoint(self, payload: Mapping[str, Any], request_id: str) -> dict[str, Any]:
        required = {"expected_epoch", "expected_sequence", "expected_checkpoint_hash", "checkpoint", "challenge"}
        missing = sorted(required - set(payload))
        if missing:
            raise AuthorityError("INVALID_CHECKPOINT_REQUEST", f"missing checkpoint fields: {missing}", 400)
        challenge = payload["challenge"]
        if not isinstance(challenge, str) or not 16 <= len(challenge) <= 256:
            raise AuthorityError("INVALID_CHALLENGE", "challenge must be a fresh opaque value", 400)
        checkpoint = payload["checkpoint"]
        if not isinstance(checkpoint, dict):
            raise AuthorityError("INVALID_CHECKPOINT_REQUEST", "checkpoint must be an object", 400)
        binding = self._validate_checkpoint_binding(checkpoint)
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                cached = self._cached_request(request_id, "checkpoint_cas", dict(payload))
                if cached is not None:
                    self.db.execute("COMMIT")
                    return cached
                state = self._state()
                if payload["expected_epoch"] != state["epoch"]:
                    raise AuthorityError("STALE_EPOCH", "checkpoint epoch is stale")
                if payload["expected_sequence"] != state["checkpoint_sequence"] or payload["expected_checkpoint_hash"] != state["checkpoint_hash"]:
                    raise AuthorityError("STALE_CHECKPOINT", "checkpoint compare-and-swap precondition failed")
                row = self._authorization_row(binding["cashout_id"])
                now = self.clock.now()
                if row["status"] != "active":
                    raise AuthorityError("AUTHORIZATION_REVOKED", "authorization is not active")
                if _parse_time(row["grant_expires_at"]) <= now or _parse_time(row["lease_expires_at"]) <= now:
                    raise AuthorityError("LEASE_EXPIRED", "lease or grant has expired")
                for key in ("authorization_ref", "terms_hash", "prepared_grant_hash", "prepared_tx_sha256", "local_binding_sha256", "utxo_txid", "utxo_vout", "current_fence", "lease_id", "engine_id", "single_executor_id", "grant_id"):
                    if row[key] != binding[key]:
                        code = "STALE_FENCE" if key == "current_fence" else "CHECKPOINT_BINDING_CONFLICT"
                        raise AuthorityError(code, f"checkpoint does not match durable authorization: {key}")
                next_sequence = state["checkpoint_sequence"] + 1
                checkpoint_state = {
                    key: value for key, value in binding.items() if key not in {"utxo_txid", "utxo_vout"}
                }
                checkpoint_state.update({
                    "utxo": {"txid": binding["utxo_txid"], "vout": binding["utxo_vout"]},
                    "checkpoint_sequence": next_sequence,
                    "epoch": state["epoch"],
                    "previous_checkpoint_hash": state["checkpoint_hash"],
                })
                new_checkpoint_hash = _hash(CHECKPOINT_DOMAIN, checkpoint_state)
                key = self._key()
                response = {
                    "response_profile": AUTHORITY_PROFILE,
                    "signature_algorithm": SIGNATURE_ALGORITHM,
                    "authority_id": state["authority_id"],
                    "authority_key_id": key["key_id"],
                    "epoch": state["epoch"],
                    "checkpoint_sequence": next_sequence,
                    "previous_checkpoint_hash": state["checkpoint_hash"],
                    "checkpoint_hash": new_checkpoint_hash,
                    "checkpoint_state": checkpoint_state,
                    "challenge": challenge,
                    "issued_at": _iso(now),
                    "valid_until": _iso(now + timedelta(seconds=120)),
                }
                response = _sign_response(response, key["key_id"])
                self.db.execute("UPDATE authority_state SET checkpoint_sequence=?, previous_checkpoint_hash=?, checkpoint_hash=?, updated_at=? WHERE id=1", (next_sequence, state["checkpoint_hash"], new_checkpoint_hash, self.clock.now_iso()))
                self.db.execute("INSERT INTO checkpoints VALUES (?, ?, ?, ?, ?, ?, ?)", (next_sequence, new_checkpoint_hash, state["checkpoint_hash"], _json(checkpoint_state), request_id, _json(response), self.clock.now_iso()))
                self.db.execute("INSERT INTO requests VALUES (?, ?, ?, ?, ?)", (request_id, "checkpoint_cas", _hash(REQUEST_DOMAIN, dict(payload)), _json(response), self.clock.now_iso()))
                self.db.execute("COMMIT")
                return response
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    @staticmethod
    def _validate_checkpoint_binding(checkpoint: Mapping[str, Any]) -> dict[str, Any]:
        required = {"cashout_id", "authorization_ref", "terms_hash", "prepared_grant_hash", "prepared_tx_sha256", "local_binding_sha256", "utxo", "current_fence", "lease_id", "engine_id", "single_executor_id", "grant_id"}
        missing = sorted(required - set(checkpoint))
        if missing:
            raise AuthorityError("INVALID_CHECKPOINT_REQUEST", f"missing checkpoint binding fields: {missing}", 400)
        result = {key: _require_id(checkpoint[key], key) for key in ("cashout_id", "authorization_ref", "lease_id", "engine_id", "single_executor_id", "grant_id")}
        result.update({key: _require_hash(checkpoint[key], key) for key in ("terms_hash", "prepared_grant_hash", "prepared_tx_sha256", "local_binding_sha256")})
        result["current_fence"] = _require_nonnegative_int(checkpoint["current_fence"], "current_fence")
        result["utxo_txid"], result["utxo_vout"] = _validate_utxo(checkpoint["utxo"])
        return result

    def advance_fixture_fence(self, cashout_id: str, new_fence: int, new_lease_id: str) -> None:
        """Test-only simulation of a trusted backend lease/fence transition."""

        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self._authorization_row(cashout_id)
                if new_fence <= row["current_fence"]:
                    raise AuthorityError("STALE_FENCE", "fixture fence must advance strictly")
                self.db.execute("UPDATE authorizations SET current_fence=?, lease_id=?, status='active', updated_at=? WHERE cashout_id=?", (new_fence, new_lease_id, self.clock.now_iso(), cashout_id))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def revoke_authorization(self, cashout_id: str, reason: str) -> None:
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                self._authorization_row(cashout_id)
                self.db.execute("UPDATE authorizations SET status='revoked', updated_at=? WHERE cashout_id=?", (self.clock.now_iso(), cashout_id))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def revoke_key(self, key_id: str, reason: str) -> None:
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                updated = self.db.execute("UPDATE authority_keys SET status='revoked', revoked_at=?, revoke_reason=? WHERE key_id=?", (self.clock.now_iso(), reason, key_id)).rowcount
                if not updated:
                    raise AuthorityError("UNKNOWN_AUTHORITY_KEY", "authority key does not exist", 404)
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def rotate_fixture_key(
        self,
        new_key_id: str,
        *,
        not_before: str = "2026-01-01T00:00:00Z",
        not_after: str = "2027-01-01T00:00:00Z",
    ) -> dict[str, Any]:
        """Rotate the fixture signer and advance the authority epoch.

        This is deliberately a direct test operation, not an HTTP endpoint.
        Production key ceremonies must be external, multi-party and audited.
        The previous key remains trusted until explicitly revoked so an
        overlap window can be tested.
        """

        _require_id(new_key_id, "new_key_id")
        start = _parse_time(not_before)
        end = _parse_time(not_after)
        if end <= start:
            raise AuthorityError("INVALID_KEY_VALIDITY", "new authority key validity is invalid", 400)
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                state = self._state()
                if self.db.execute("SELECT 1 FROM authority_keys WHERE key_id=?", (new_key_id,)).fetchone():
                    raise AuthorityError("AUTHORITY_KEY_EXISTS", "authority key id already exists", 409)
                self.db.execute(
                    "INSERT INTO authority_keys VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL)",
                    (new_key_id, SIGNATURE_ALGORITHM, "regtest", public_key_b64(new_key_id), "active", _iso(start), _iso(end)),
                )
                self.db.execute(
                    "UPDATE authority_state SET epoch=?, authority_key_id=?, updated_at=? WHERE id=1",
                    (state["epoch"] + 1, new_key_id, self.clock.now_iso()),
                )
                self.db.execute("COMMIT")
                return self.authority_contract()
            except Exception:
                self.db.execute("ROLLBACK")
                raise


def _read_json_body(handler: BaseHTTPRequestHandler) -> tuple[bytes, dict[str, Any]]:
    length = int(handler.headers.get("Content-Length", "0"))
    raw = handler.rfile.read(length) if length else b"{}"
    try:
        value = strict_json_loads(raw)
    except Exception as exc:
        raise AuthorityError("INVALID_JSON", "request body is not canonical JSON", 400) from exc
    if not isinstance(value, dict):
        raise AuthorityError("INVALID_JSON", "request body must be an object", 400)
    if canonical_json_v1(value) != raw:
        raise AuthorityError("NON_CANONICAL_JSON", "request body must use canonical-json/v1 bytes", 400)
    return raw, value


class AuthorityRequestHandler(BaseHTTPRequestHandler):
    server: "AuthorityHttpServer"

    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send(self, status: int, payload: Mapping[str, Any]) -> None:
        raw = canonical_json_v1(dict(payload))
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def _auth(self, raw: bytes, request_id: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        client_id = self.headers.get("X-Thronos-Client") or ""
        timestamp = self.headers.get("X-Thronos-Timestamp") or ""
        nonce = self.headers.get("X-Thronos-Nonce") or ""
        signature = self.headers.get("X-Thronos-Signature") or ""
        secret = AUTHORITY_CLIENTS.get(client_id)
        if secret is None:
            raise AuthorityError("AUTHENTICATION_FAILED", "unknown authority client", 401)
        try:
            request_time = datetime.fromtimestamp(int(timestamp), tz=timezone.utc)
        except (TypeError, ValueError) as exc:
            raise AuthorityError("AUTHENTICATION_FAILED", "invalid request timestamp", 401) from exc
        if abs((self.server.store.clock.now() - request_time).total_seconds()) > 300:
            raise AuthorityError("AUTHENTICATION_FAILED", "request timestamp outside allowed window", 401)
        expected = request_signature(method=self.command, path=parsed.path, query=parsed.query, body=raw, timestamp=timestamp, nonce=nonce, client_id=client_id, request_id=request_id, secret=secret)
        if not hmac.compare_digest(expected, signature):
            raise AuthorityError("AUTHENTICATION_FAILED", "request signature mismatch", 401)
        self.server.store.consume_auth_nonce(client_id, nonce, request_id)

    def _dispatch(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        if parsed.path == "/health" and self.command == "GET":
            self._send(200, {"status": "ok", **self.server.store.authority_contract()})
            return
        request_id = self.headers.get("X-Thronos-Request-Id") or ""
        if not request_id:
            raise AuthorityError("REQUEST_ID_REQUIRED", "X-Thronos-Request-Id is required", 400)
        raw = b"{}"
        body: dict[str, Any] = {}
        if self.command == "POST":
            raw, body = _read_json_body(self)
        self._auth(raw, request_id)
        if self.command == "GET" and parsed.path == "/v1/checkpoints/current":
            challenge = urllib.parse.parse_qs(parsed.query).get("challenge", [""])[0]
            self._send(200, self.server.store.current_checkpoint(challenge))
        elif self.command == "GET" and parsed.path.startswith("/v1/leases/status/"):
            cashout_id = urllib.parse.unquote(parsed.path.rsplit("/", 1)[-1])
            challenge = urllib.parse.parse_qs(parsed.query).get("challenge", [""])[0]
            self._send(200, self.server.store.lease_status(cashout_id, challenge))
        elif self.command == "POST" and parsed.path == "/v1/authorizations/register":
            self._send(200, self.server.store.register_authorization(body, request_id))
        elif self.command == "POST" and parsed.path == "/v1/checkpoints/cas":
            self._send(200, self.server.store.compare_and_swap_checkpoint(body, request_id))
        else:
            raise AuthorityError("NOT_FOUND", "authority endpoint not found", 404)

    def _run(self) -> None:
        try:
            self._dispatch()
        except AuthorityError as exc:
            self._send(exc.status, {"error": exc.code, "message": str(exc), "authority_profile": AUTHORITY_PROFILE})
        except Exception as exc:  # pragma: no cover - defensive HTTP boundary
            self._send(500, {"error": "AUTHORITY_INTERNAL_ERROR", "message": "authority request failed"})

    def do_GET(self) -> None:  # noqa: N802
        self._run()

    def do_POST(self) -> None:  # noqa: N802
        self._run()


class AuthorityHttpServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address: tuple[str, int], store: AuthorityStore):
        self.store = store
        super().__init__(address, AuthorityRequestHandler)


class AuthorityClient:
    """Small fixture client used by contract and subprocess tests."""

    def __init__(self, base_url: str, *, clock: AuthorityClock | None = None, client_id: str = AUTHORITY_CLIENT_ID, secret: bytes = AUTHORITY_CLIENT_SECRET):
        self.base_url = base_url.rstrip("/")
        self.clock = clock or AuthorityClock()
        self.client_id = client_id
        self.secret = secret

    def request(self, method: str, path: str, *, body: Mapping[str, Any] | None = None, query: Mapping[str, str] | None = None, request_id: str | None = None, nonce: str | None = None) -> dict[str, Any]:
        request_id = request_id or secrets.token_urlsafe(18)
        nonce = nonce or secrets.token_urlsafe(18)
        query_string = urllib.parse.urlencode(sorted((query or {}).items()))
        raw = canonical_json_v1(dict(body or {}))
        timestamp = str(int(self.clock.now().timestamp()))
        path_with_query = path + ("?" + query_string if query_string else "")
        signature = request_signature(method=method, path=path, query=query_string, body=raw, timestamp=timestamp, nonce=nonce, client_id=self.client_id, request_id=request_id, secret=self.secret)
        request = urllib.request.Request(self.base_url + path_with_query, data=raw if method == "POST" else None, method=method, headers={
            "Content-Type": "application/json",
            "X-Thronos-Client": self.client_id,
            "X-Thronos-Timestamp": timestamp,
            "X-Thronos-Nonce": nonce,
            "X-Thronos-Request-Id": request_id,
            "X-Thronos-Signature": signature,
        })
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            payload = json.loads(exc.read())
            raise AuthorityError(payload.get("error", "HTTP_ERROR"), payload.get("message", "authority request failed"), exc.code) from exc


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fixture-only durable Regtest checkpoint and lease authority")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8787)
    parser.add_argument("--bootstrap", action="store_true", help="explicitly initialize missing authority storage")
    parser.add_argument("--fixture-clock", help="UTC ISO time for deterministic fixture mode")
    args = parser.parse_args(argv)
    clock = AuthorityClock(_parse_time(args.fixture_clock) if args.fixture_clock else None)
    try:
        store = AuthorityStore(args.db, bootstrap=args.bootstrap, clock=clock)
    except AuthorityError as exc:
        print(f"AUTHORITY_START_FAILED {exc.code}: {exc}", file=sys.stderr)
        return 2
    server = AuthorityHttpServer((args.host, args.port), store)
    print("AUTHORITY_READY " + json.dumps({"host": args.host, "port": server.server_address[1], "authority_id": store.authority_id}, sort_keys=True), flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
