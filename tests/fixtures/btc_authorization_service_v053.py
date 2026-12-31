"""Fixture-only v0.5.3.0 Regtest authorization service.

This is an isolated loopback HTTP reference service.  It is intentionally
not part of the production server, payout engine, signer or settlement path.
The command-line entry point always uses the real UTC clock and accepts only
127.0.0.1.  It never opens Bitcoin RPC/ZMQ, signs a PSBT or broadcasts.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import secrets
import signal
import sqlite3
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Mapping

from tests.fixtures.btc_actual_clock_authorization_v1 import (
    ActualAuthorizationError,
    Clock,
    RealUtcClock,
    _iso,
    _parse_time,
    _require_hash,
    _require_id,
    _require_int,
    validate_reserve_evidence,
)
from tests.fixtures.btc_payout_engine_v04_crypto import (
    canonical_json_v1,
    fixture_keyring,
    make_execution_grant,
    verify_execution_grant,
)
from tests.fixtures.btc_payout_engine_v0511_dynamic import (
    make_prepared_execution_grant,
    validate_regtest_bech32_address,
    verify_prepared_execution_grant,
)
from tests.fixtures.btc_payout_engine_v04_crypto import fixture_private_key


SERVICE_PROFILE = "earn-btc-authorization-service-v0.5.3.0-regtest"
SERVICE_SCHEMA_VERSION = 2
AUTHORITY_ID = "earn-regtest-live-authorization-v0530"
SERVER_KEY_ID = "earn-backend-regtest-ed25519-2026-01"
CLIENT_KEY_ID = "regtest-client-v0530"
LOOPBACK_HOST = "127.0.0.1"
MAX_BODY_BYTES = 1_000_000
AUTH_WINDOW_SECONDS = 300

TERMS_DOMAIN = b"thronos/earn-btc-terms/v2\n"
BINDING_DOMAIN = b"thronos/earn-btc-authorization-binding/v2\n"
CHECKPOINT_DOMAIN = b"thronos/earn-btc-live-checkpoint/v1\n"
RESPONSE_HASH_DOMAIN = b"thronos/earn-btc-live-response/v1\n"
RESPONSE_SIGNATURE_DOMAIN = b"thronos/earn-btc-live-response-signature/v1\n"
REQUEST_AUTH_DOMAIN = b"thronos/earn-btc-live-http-auth/v1\n"
ZERO_HASH = "sha256:" + "0" * 64


class LiveAuthorizationError(RuntimeError):
    """Stable fail-closed error returned by the reference service."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


def _hash(domain: bytes, value: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(domain + canonical_json_v1(dict(value))).hexdigest()


def _b64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).decode("ascii").rstrip("=")


def _b64url_decode(value: str) -> bytes:
    if not isinstance(value, str) or not value or any(
        char not in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789_-"
        for char in value
    ):
        raise LiveAuthorizationError("INVALID_BASE64URL", "value must be unpadded base64url")
    if len(value) % 4 == 1:
        raise LiveAuthorizationError("INVALID_BASE64URL", "invalid base64url length")
    try:
        return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    except Exception as exc:
        raise LiveAuthorizationError("INVALID_BASE64URL", "invalid base64url") from exc


def _request_hash(payload: Mapping[str, Any]) -> str:
    return _hash(b"thronos/earn-btc-live-request/v1\n", payload)


def _validate_utxo(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != {"txid", "vout"}:
        raise LiveAuthorizationError("INVALID_UTXO", "utxo must contain exactly txid and vout")
    txid = value.get("txid")
    if (
        not isinstance(txid, str)
        or len(txid) != 64
        or txid.lower() != txid
        or any(char not in "0123456789abcdef" for char in txid)
    ):
        raise LiveAuthorizationError("INVALID_UTXO", "utxo.txid must be lowercase 64-character hex")
    _require_int(value.get("vout"), "utxo.vout")
    return {"txid": txid, "vout": value["vout"]}


def _strict_expiry(now: datetime, issued_at: str, expires_at: str, lease_expires_at: str) -> None:
    issued = _parse_time(issued_at)
    expires = _parse_time(expires_at)
    lease_expires = _parse_time(lease_expires_at)
    if issued > now:
        raise LiveAuthorizationError("GRANT_NOT_YET_VALID", "grant is issued in the future", 409)
    if expires <= now or lease_expires <= now:
        raise LiveAuthorizationError("AUTHORIZATION_EXPIRED", "grant or lease is expired", 409)
    if expires > lease_expires:
        raise LiveAuthorizationError("INVALID_EXPIRY_ORDER", "grant cannot outlive its lease")


def terms_hash_v2(
    *,
    cashout_id: str,
    authorization_ref: str,
    destination_address: str,
    amount_sat: int,
    network: str,
    prepared_tx_sha256: str,
    utxo: Mapping[str, Any],
    evidence: Mapping[str, Any],
) -> str:
    """Terms hash v2 explicitly includes the prepared transaction UTXO."""

    return _hash(
        TERMS_DOMAIN,
        {
            "terms_version": SERVICE_SCHEMA_VERSION,
            "cashout_id": cashout_id,
            "authorization_ref": authorization_ref,
            "destination_address": destination_address,
            "amount_sat": amount_sat,
            "network": network,
            "prepared_tx_sha256": prepared_tx_sha256,
            "utxo": dict(utxo),
            "max_fee_buffer_sat": evidence["max_fee_buffer_sat"],
            "required_sat": evidence["required_sat"],
            "tip_height": evidence["tip_height"],
            "tip_hash": evidence["tip_hash"],
            "reserve_evidence_hash": evidence["evidence_hash"],
            "reserve_snapshot_hash": evidence["reserve_snapshot_hash"],
        },
    )


def binding_hash_v2(binding: Mapping[str, Any]) -> str:
    fields = {
        key: binding[key]
        for key in (
            "binding_version",
            "cashout_id",
            "authorization_ref",
            "destination_address",
            "amount_sat",
            "terms_hash",
            "network",
            "prepared_tx_sha256",
            "utxo",
            "engine_id",
            "single_executor_id",
            "lease_id",
            "current_fence",
            "grant_expires_at",
            "lease_expires_at",
            "initial_grant_hash",
            "prepared_grant_hash",
            "reserve_evidence_hash",
            "reserve_snapshot_hash",
        )
    }
    return _hash(BINDING_DOMAIN, fields)


def build_v053_bundle(
    *,
    now: datetime,
    evidence: Mapping[str, Any],
    destination_address: str,
    amount_sat: int,
    prepared_tx_sha256: str,
    utxo: Mapping[str, Any],
    cashout_id: str,
    authorization_ref: str,
    engine_id: str,
    single_executor_id: str,
    current_fence: int,
    lease_id: str,
    lease_seconds: int = 180,
    grant_seconds: int = 120,
    initial_grant_id: str | None = None,
    prepared_grant_id: str | None = None,
) -> dict[str, Any]:
    """Create an immutable v2 bundle using the real-clock-compatible profile."""

    current = now.astimezone(timezone.utc)
    _require_id(cashout_id, "cashout_id")
    _require_id(authorization_ref, "authorization_ref")
    _require_id(engine_id, "engine_id")
    _require_id(single_executor_id, "single_executor_id")
    _require_id(lease_id, "lease_id")
    _require_hash(prepared_tx_sha256, "prepared_tx_sha256")
    normalized_utxo = _validate_utxo(dict(utxo))
    try:
        validate_regtest_bech32_address(destination_address)
    except Exception as exc:
        raise LiveAuthorizationError("INVALID_DESTINATION", "destination is not valid Regtest Bech32") from exc
    if not isinstance(amount_sat, int) or isinstance(amount_sat, bool) or amount_sat <= 0:
        raise LiveAuthorizationError("INVALID_PAYOUT_AMOUNT", "amount_sat must be positive")
    if not isinstance(current_fence, int) or isinstance(current_fence, bool) or current_fence < 1:
        raise LiveAuthorizationError("INVALID_FENCE", "current_fence must be a positive integer")
    if lease_seconds <= grant_seconds or grant_seconds <= 0:
        raise LiveAuthorizationError("INVALID_EXPIRY_ORDER", "lease must outlive a positive grant")
    normalized_evidence = validate_reserve_evidence(dict(evidence), now=current, amount_sat=amount_sat)
    grant_expires = _iso(current + timedelta(seconds=grant_seconds))
    lease_expires = _iso(current + timedelta(seconds=lease_seconds))
    if _parse_time(grant_expires) > _parse_time(normalized_evidence["valid_until"]):
        raise LiveAuthorizationError("GRANT_OUTLIVES_EVIDENCE", "grant cannot outlive reserve evidence")
    term_hash = terms_hash_v2(
        cashout_id=cashout_id,
        authorization_ref=authorization_ref,
        destination_address=destination_address,
        amount_sat=amount_sat,
        network="regtest",
        prepared_tx_sha256=prepared_tx_sha256,
        utxo=normalized_utxo,
        evidence=normalized_evidence,
    )
    common = {
        "cashout_id": cashout_id,
        "authorization_ref": authorization_ref,
        "terms_hash": term_hash,
        "network": "regtest",
        "fence_token": current_fence,
        "engine_id": engine_id,
        "single_executor_id": single_executor_id,
        "lease_id": lease_id,
        "issued_at": _iso(current),
        "expires_at": grant_expires,
        "lease_expires_at": lease_expires,
        "server_key_id": SERVER_KEY_ID,
    }
    initial = make_execution_grant(
        {
            "grant_id": initial_grant_id or "initial-grant-" + secrets.token_hex(16),
            **common,
        }
    )
    prepared = make_prepared_execution_grant(
        {
            "grant_id": prepared_grant_id or "prepared-grant-" + secrets.token_hex(16),
            **common,
            "prepared_tx_sha256": prepared_tx_sha256,
        }
    )
    binding = {
        "binding_version": SERVICE_SCHEMA_VERSION,
        "cashout_id": cashout_id,
        "authorization_ref": authorization_ref,
        "destination_address": destination_address,
        "amount_sat": amount_sat,
        "terms_hash": term_hash,
        "network": "regtest",
        "prepared_tx_sha256": prepared_tx_sha256,
        "utxo": normalized_utxo,
        "engine_id": engine_id,
        "single_executor_id": single_executor_id,
        "lease_id": lease_id,
        "current_fence": current_fence,
        "grant_expires_at": grant_expires,
        "lease_expires_at": lease_expires,
        "initial_grant_hash": initial["grant_hash"],
        "prepared_grant_hash": prepared["prepared_grant_hash"],
        "reserve_evidence_hash": normalized_evidence["evidence_hash"],
        "reserve_snapshot_hash": normalized_evidence["reserve_snapshot_hash"],
    }
    binding["binding_hash"] = binding_hash_v2(binding)
    return {
        "profile": SERVICE_PROFILE,
        "schema_version": SERVICE_SCHEMA_VERSION,
        "authorization_binding_version": SERVICE_SCHEMA_VERSION,
        "fixture_only": True,
        "production_authority": False,
        "network": "regtest",
        "reserve_evidence": normalized_evidence,
        "initial_grant": initial,
        "prepared_grant": prepared,
        "binding": binding,
    }


def verify_v053_bundle(bundle: Mapping[str, Any], *, now: datetime) -> None:
    if bundle.get("profile") != SERVICE_PROFILE or bundle.get("schema_version") != SERVICE_SCHEMA_VERSION:
        raise LiveAuthorizationError("UNSUPPORTED_CONTRACT_VERSION", "bundle is not v0.5.3.0")
    if bundle.get("network") != "regtest" or bundle.get("fixture_only") is not True:
        raise LiveAuthorizationError("WRONG_NETWORK", "v0.5.3.0 is fixture-only Regtest")
    binding = dict(bundle.get("binding") or {})
    if binding.get("binding_version") != SERVICE_SCHEMA_VERSION:
        raise LiveAuthorizationError("UNSUPPORTED_BINDING_VERSION", "UTXO-inclusive binding version is required")
    normalized_utxo = _validate_utxo(binding.get("utxo"))
    evidence = validate_reserve_evidence(
        dict(bundle.get("reserve_evidence") or {}),
        now=now,
        amount_sat=binding.get("amount_sat"),
    )
    if (
        binding.get("reserve_evidence_hash") != evidence["evidence_hash"]
        or binding.get("reserve_snapshot_hash") != evidence["reserve_snapshot_hash"]
    ):
        raise LiveAuthorizationError("RESERVE_BINDING_MISMATCH", "reserve evidence is not bound to the authorization")
    expected_terms = terms_hash_v2(
        cashout_id=binding["cashout_id"],
        authorization_ref=binding["authorization_ref"],
        destination_address=binding["destination_address"],
        amount_sat=binding["amount_sat"],
        network=binding["network"],
        prepared_tx_sha256=binding["prepared_tx_sha256"],
        utxo=normalized_utxo,
        evidence=evidence,
    )
    if expected_terms != binding["terms_hash"]:
        raise LiveAuthorizationError("TERMS_HASH_MISMATCH", "v2 terms hash does not include the supplied UTXO")
    initial = dict(bundle.get("initial_grant") or {})
    prepared = dict(bundle.get("prepared_grant") or {})
    for grant in (initial, prepared):
        _strict_expiry(now, grant["issued_at"], grant["expires_at"], grant["lease_expires_at"])
        for key in ("cashout_id", "authorization_ref", "engine_id", "single_executor_id", "lease_id", "network", "fence_token", "terms_hash"):
            if grant.get(key) != binding.get({
                "engine_id": "engine_id",
                "single_executor_id": "single_executor_id",
                "fence_token": "current_fence",
            }.get(key, key)):
                raise LiveAuthorizationError("GRANT_BINDING_MISMATCH", f"grant does not match {key}")
        if grant.get("expires_at") != binding["grant_expires_at"] or grant.get("lease_expires_at") != binding["lease_expires_at"]:
            raise LiveAuthorizationError("UNSIGNED_EXPIRY_MISMATCH", "outer expiry is not signed")
    try:
        verify_execution_grant(
            initial,
            keyring=fixture_keyring(),
            expected_network="regtest",
            expected_engine_id=binding["engine_id"],
            current_fence_token=binding["current_fence"],
            expected_executor_id=binding["single_executor_id"],
            now=_iso(now),
        )
        verify_prepared_execution_grant(
            prepared,
            expected_network="regtest",
            expected_engine_id=binding["engine_id"],
            expected_fence_token=binding["current_fence"],
            expected_executor_id=binding["single_executor_id"],
            expected_terms_hash=binding["terms_hash"],
            expected_prepared_tx_sha256=binding["prepared_tx_sha256"],
            now=_iso(now),
            keyring=fixture_keyring(),
        )
    except Exception as exc:
        raise LiveAuthorizationError("INVALID_SIGNED_GRANT", "grant signature or binding is invalid") from exc
    if prepared.get("prepared_tx_sha256") != binding["prepared_tx_sha256"]:
        raise LiveAuthorizationError("PREPARED_TX_DIGEST_MISMATCH", "prepared transaction digest is not immutable")
    if binding_hash_v2(binding) != binding.get("binding_hash"):
        raise LiveAuthorizationError("BINDING_HASH_MISMATCH", "v2 binding hash mismatch")


def response_hash_v1(fields: Mapping[str, Any]) -> str:
    return _hash(RESPONSE_HASH_DOMAIN, fields)


def sign_response(fields: Mapping[str, Any]) -> dict[str, Any]:
    signed_fields = dict(fields)
    signed_fields.setdefault("server_key_id", SERVER_KEY_ID)
    signed_fields.setdefault("signature_algorithm", "Ed25519")
    signed_fields["response_hash"] = response_hash_v1(signed_fields)
    signed_fields["response_signature"] = _b64url_encode(
        fixture_private_key().sign(RESPONSE_SIGNATURE_DOMAIN + signed_fields["response_hash"].encode("ascii"))
    )
    return signed_fields


def verify_signed_response(
    response: Mapping[str, Any],
    *,
    expected_type: str,
    expected_challenge: str,
    now: datetime,
) -> None:
    fields = {
        key: value
        for key, value in response.items()
        if key not in {"response_hash", "response_signature"}
    }
    if fields.get("response_type") != expected_type or fields.get("challenge") != expected_challenge:
        raise LiveAuthorizationError("RESPONSE_BINDING_MISMATCH", "signed response is not bound to this request")
    if fields.get("server_key_id") != SERVER_KEY_ID:
        raise LiveAuthorizationError("UNKNOWN_SERVER_KEY", "response key is not trusted")
    if response_hash_v1(fields) != response.get("response_hash"):
        raise LiveAuthorizationError("RESPONSE_HASH_MISMATCH", "signed response hash mismatch")
    try:
        signature = _b64url_decode(response["response_signature"])
        key = fixture_keyring()[SERVER_KEY_ID]
        raw = _b64url_decode(key["public_key"])
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        Ed25519PublicKey.from_public_bytes(raw).verify(
            signature,
            RESPONSE_SIGNATURE_DOMAIN + response["response_hash"].encode("ascii"),
        )
    except Exception as exc:
        raise LiveAuthorizationError("INVALID_RESPONSE_SIGNATURE", "signed response signature is invalid") from exc
    if "expires_at" in response and _parse_time(response["expires_at"]) <= now:
        raise LiveAuthorizationError("RESPONSE_EXPIRED", "signed response has expired")


def _canonical_query(path: str) -> tuple[str, str]:
    parsed = urllib.parse.urlsplit(path)
    values = urllib.parse.parse_qsl(parsed.query, keep_blank_values=True)
    canonical = urllib.parse.urlencode(sorted(values), doseq=True, safe="-._~")
    return parsed.path, canonical


def auth_signature(
    secret: bytes,
    *,
    method: str,
    path: str,
    query: str,
    body: bytes,
    timestamp: str,
    nonce: str,
    key_id: str,
    challenge: str = "",
) -> str:
    message = (
        REQUEST_AUTH_DOMAIN
        + method.upper().encode("ascii")
        + b"\n"
        + path.encode("utf-8")
        + b"\n"
        + query.encode("ascii")
        + b"\n"
        + hashlib.sha256(body).hexdigest().encode("ascii")
        + b"\n"
        + timestamp.encode("ascii")
        + b"\n"
        + nonce.encode("ascii")
        + b"\n"
        + key_id.encode("utf-8")
        + b"\n"
        + challenge.encode("utf-8")
    )
    return _b64url_encode(hmac.new(secret, message, hashlib.sha256).digest())


class LiveAuthorizationStore:
    """Durable v0.5.3 journal with a sidecar monotonic rollback anchor."""

    def __init__(self, path: str | Path, *, bootstrap: bool = False, clock: Clock | None = None):
        self.path = Path(path)
        self.anchor_path = self.path.with_suffix(self.path.suffix + ".anchor.json")
        self.clock = clock or RealUtcClock()
        self.lock = threading.RLock()
        if not self.path.exists():
            if not bootstrap:
                raise LiveAuthorizationError("AUTHORITY_STORAGE_MISSING", "service database is missing", 503)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._create()
            self._write_anchor(self._state())
        else:
            if not self.anchor_path.exists():
                raise LiveAuthorizationError("AUTHORITY_ANCHOR_MISSING", "initialized database has no rollback anchor", 503)
            self._open()
            self._validate()

    def _open(self) -> None:
        self.db = sqlite3.connect(str(self.path), timeout=30, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("PRAGMA foreign_keys=ON")

    def _create(self) -> None:
        self._open()
        checkpoint = _hash(
            CHECKPOINT_DOMAIN,
            {"authority_id": AUTHORITY_ID, "epoch": 1, "sequence": 0, "previous_checkpoint_hash": ZERO_HASH},
        )
        self.db.executescript(
            """
            CREATE TABLE authority_state (
              id INTEGER PRIMARY KEY CHECK(id=1),
              schema_version INTEGER NOT NULL,
              authority_id TEXT NOT NULL UNIQUE,
              epoch INTEGER NOT NULL,
              checkpoint_sequence INTEGER NOT NULL,
              checkpoint_hash TEXT NOT NULL,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE authorizations (
              cashout_id TEXT PRIMARY KEY,
              bundle_json TEXT NOT NULL,
              binding_hash TEXT NOT NULL UNIQUE,
              current_fence INTEGER NOT NULL,
              status TEXT NOT NULL,
              revoked_reason TEXT,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE requests (
              request_id TEXT PRIMARY KEY,
              operation TEXT NOT NULL,
              request_hash TEXT NOT NULL,
              response_json TEXT NOT NULL,
              created_at TEXT NOT NULL
            );
            CREATE TABLE auth_nonces (
              nonce TEXT PRIMARY KEY,
              key_id TEXT NOT NULL,
              received_at TEXT NOT NULL
            );
            CREATE TABLE challenges (
              challenge TEXT PRIMARY KEY,
              response_type TEXT NOT NULL,
              received_at TEXT NOT NULL
            );
            CREATE TABLE checkpoints (
              checkpoint_sequence INTEGER PRIMARY KEY,
              checkpoint_hash TEXT NOT NULL UNIQUE,
              binding_hash TEXT NOT NULL,
              state_json TEXT NOT NULL,
              request_id TEXT NOT NULL UNIQUE,
              created_at TEXT NOT NULL
            );
            """
        )
        self.db.execute(
            "INSERT INTO authority_state VALUES(1,?,?,?,?,?,?)",
            (SERVICE_SCHEMA_VERSION, AUTHORITY_ID, 1, 0, checkpoint, self.clock.now().isoformat()),
        )

    def _state(self) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM authority_state WHERE id=1").fetchone()
        if row is None:
            raise LiveAuthorizationError("AUTHORITY_STORAGE_INVALID", "authority state is missing", 503)
        return dict(row)

    def _read_anchor(self) -> dict[str, Any]:
        try:
            return json.loads(self.anchor_path.read_text(encoding="utf-8"))
        except Exception as exc:
            raise LiveAuthorizationError("AUTHORITY_ANCHOR_INVALID", "rollback anchor cannot be read", 503) from exc

    def _write_anchor(self, state: Mapping[str, Any]) -> None:
        self.anchor_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "authority_id": state["authority_id"],
            "epoch": state["epoch"],
            "checkpoint_sequence": state["checkpoint_sequence"],
            "checkpoint_hash": state["checkpoint_hash"],
        }
        fd, temp_name = tempfile.mkstemp(prefix=self.anchor_path.name + ".", dir=str(self.anchor_path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(json.dumps(payload, sort_keys=True, separators=(",", ":")))
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temp_name, self.anchor_path)
        finally:
            if os.path.exists(temp_name):
                os.unlink(temp_name)

    def _validate(self) -> None:
        try:
            state = self._state()
            if state["schema_version"] != SERVICE_SCHEMA_VERSION or state["authority_id"] != AUTHORITY_ID:
                raise LiveAuthorizationError("AUTHORITY_STORAGE_INVALID", "authority identity or schema is invalid", 503)
            anchor = self._read_anchor()
        except sqlite3.DatabaseError as exc:
            raise LiveAuthorizationError("AUTHORITY_STORAGE_INVALID", "service database cannot be read", 503) from exc
        if anchor["authority_id"] != state["authority_id"] or anchor["epoch"] != state["epoch"]:
            raise LiveAuthorizationError("AUTHORITY_ROLLBACK_DETECTED", "authority epoch differs from rollback anchor", 503)
        if anchor["checkpoint_sequence"] > state["checkpoint_sequence"]:
            raise LiveAuthorizationError("AUTHORITY_ROLLBACK_DETECTED", "database sequence is older than rollback anchor", 503)
        if anchor["checkpoint_sequence"] == state["checkpoint_sequence"] and anchor["checkpoint_hash"] != state["checkpoint_hash"]:
            raise LiveAuthorizationError("AUTHORITY_ROLLBACK_DETECTED", "database checkpoint conflicts with rollback anchor", 503)
        if anchor["checkpoint_sequence"] < state["checkpoint_sequence"]:
            self._write_anchor(state)

    def close(self) -> None:
        self.db.close()

    def contract(self) -> dict[str, Any]:
        state = self._state()
        return {
            "profile": SERVICE_PROFILE,
            "schema_version": SERVICE_SCHEMA_VERSION,
            "authorization_binding_version": SERVICE_SCHEMA_VERSION,
            "authority_id": AUTHORITY_ID,
            "epoch": state["epoch"],
            "checkpoint_sequence": state["checkpoint_sequence"],
            "checkpoint_hash": state["checkpoint_hash"],
            "network": "regtest",
            "fixture_only": True,
            "production_authority": False,
            "clock": "real-utc-by-default",
            "loopback_only": True,
            "bitcoin_rpc_forwarding": False,
            "bitcoin_signing": False,
            "bitcoin_broadcast": False,
        }

    def consume_auth_nonce(self, key_id: str, nonce: str) -> None:
        with self.lock:
            try:
                self.db.execute(
                    "INSERT INTO auth_nonces VALUES(?,?,?)",
                    (nonce, key_id, self.clock.now().isoformat()),
                )
            except sqlite3.IntegrityError as exc:
                raise LiveAuthorizationError("AUTH_NONCE_REPLAY", "authentication nonce was already used", 401) from exc

    def consume_challenge(self, challenge: str, response_type: str) -> None:
        if not isinstance(challenge, str) or not 32 <= len(challenge) <= 256:
            raise LiveAuthorizationError("INVALID_CHALLENGE", "challenge must be 32-256 characters", 400)
        with self.lock:
            try:
                self.db.execute(
                    "INSERT INTO challenges VALUES(?,?,?)",
                    (challenge, response_type, self.clock.now().isoformat()),
                )
            except sqlite3.IntegrityError as exc:
                raise LiveAuthorizationError("CHALLENGE_REPLAY", "challenge was already used", 409) from exc

    def _cached(self, request_id: str, operation: str, payload: Mapping[str, Any]) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM requests WHERE request_id=?", (request_id,)).fetchone()
        if row is None:
            return None
        if row["operation"] != operation or row["request_hash"] != _request_hash(payload):
            raise LiveAuthorizationError("REQUEST_ID_CONFLICT", "request id was reused for a different payload", 409)
        return json.loads(row["response_json"])

    def _save_request(self, request_id: str, operation: str, payload: Mapping[str, Any], response: Mapping[str, Any]) -> None:
        self.db.execute(
            "INSERT INTO requests VALUES(?,?,?,?,?)",
            (
                request_id,
                operation,
                _request_hash(payload),
                canonical_json_v1(dict(response)).decode("utf-8"),
                self.clock.now().isoformat(),
            ),
        )

    def issue(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        request_id = _require_id(payload.get("request_id"), "request_id")
        immutable = dict(payload)
        immutable.pop("request_id", None)
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                cached = self._cached(request_id, "issue", payload)
                if cached is not None:
                    self.db.execute("COMMIT")
                    return cached
                now = self.clock.now()
                evidence = dict(payload["reserve_evidence"])
                bundle = build_v053_bundle(
                    now=now,
                    evidence=evidence,
                    destination_address=payload["destination_address"],
                    amount_sat=payload["amount_sat"],
                    prepared_tx_sha256=payload["prepared_tx_sha256"],
                    utxo=payload["utxo"],
                    cashout_id=payload["cashout_id"],
                    authorization_ref=payload["authorization_ref"],
                    engine_id=payload["engine_id"],
                    single_executor_id=payload["single_executor_id"],
                    current_fence=payload.get("fence_token", 1),
                    lease_id=payload["lease_id"],
                    lease_seconds=payload.get("lease_seconds", 180),
                    grant_seconds=payload.get("grant_seconds", 120),
                )
                existing = self.db.execute(
                    "SELECT * FROM authorizations WHERE cashout_id=?",
                    (bundle["binding"]["cashout_id"],),
                ).fetchone()
                if existing is not None:
                    old_bundle = json.loads(existing["bundle_json"])
                    old_binding = old_bundle["binding"]
                    compare_fields = (
                        "authorization_ref", "destination_address", "amount_sat", "terms_hash",
                        "network", "prepared_tx_sha256", "utxo", "engine_id",
                        "single_executor_id", "lease_id", "current_fence",
                        "grant_expires_at", "lease_expires_at", "reserve_evidence_hash",
                        "reserve_snapshot_hash",
                    )
                    if any(old_binding[field] != bundle["binding"][field] for field in compare_fields):
                        raise LiveAuthorizationError("IMMUTABLE_BINDING_CONFLICT", "cashout is already bound to different terms, digest or UTXO", 409)
                    response = dict(old_bundle)
                    response["status"] = "issued"
                    response["replayed"] = True
                else:
                    response = dict(bundle)
                    response["status"] = "issued"
                    response["replayed"] = False
                    self.db.execute(
                        "INSERT INTO authorizations VALUES(?,?,?,?,?,?,?)",
                        (
                            bundle["binding"]["cashout_id"],
                            canonical_json_v1(bundle).decode("utf-8"),
                            bundle["binding"]["binding_hash"],
                            bundle["binding"]["current_fence"],
                            "active",
                            None,
                            self.clock.now().isoformat(),
                        ),
                    )
                self._save_request(request_id, "issue", payload, response)
                self.db.execute("COMMIT")
                return response
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def get_bundle(self, cashout_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM authorizations WHERE cashout_id=?", (cashout_id,)).fetchone()
        if row is None:
            raise LiveAuthorizationError("AUTHORIZATION_NOT_FOUND", "cashout authorization was not found", 404)
        bundle = json.loads(row["bundle_json"])
        bundle["status"] = self.status(cashout_id)["status"]
        return bundle

    def status(self, cashout_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM authorizations WHERE cashout_id=?", (cashout_id,)).fetchone()
        if row is None:
            raise LiveAuthorizationError("AUTHORIZATION_NOT_FOUND", "cashout authorization was not found", 404)
        binding = json.loads(row["bundle_json"])["binding"]
        current = "revoked" if row["status"] == "revoked" else "active"
        if current == "active" and (
            self.clock.now() >= _parse_time(binding["grant_expires_at"])
            or self.clock.now() >= _parse_time(binding["lease_expires_at"])
        ):
            current = "expired"
        return {
            "cashout_id": cashout_id,
            "status": current,
            "binding_hash": binding["binding_hash"],
            "lease_id": binding["lease_id"],
            "fence_token": binding["current_fence"],
            "grant_expires_at": binding["grant_expires_at"],
            "lease_expires_at": binding["lease_expires_at"],
            "prepared_tx_sha256": binding["prepared_tx_sha256"],
            "utxo": binding["utxo"],
            "observed_at": _iso(self.clock.now()),
            "fixture_only": True,
        }

    def revoke(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        request_id = _require_id(payload.get("request_id"), "request_id")
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                cached = self._cached(request_id, "revoke", payload)
                if cached is not None:
                    self.db.execute("COMMIT")
                    return cached
                cashout_id = _require_id(payload.get("cashout_id"), "cashout_id")
                reason = _require_id(payload.get("reason"), "reason")
                row = self.db.execute("SELECT * FROM authorizations WHERE cashout_id=?", (cashout_id,)).fetchone()
                if row is None:
                    raise LiveAuthorizationError("AUTHORIZATION_NOT_FOUND", "cashout authorization was not found", 404)
                self.db.execute(
                    "UPDATE authorizations SET status='revoked', revoked_reason=?, updated_at=? WHERE cashout_id=?",
                    (reason, self.clock.now().isoformat(), cashout_id),
                )
                response = {"status": "revoked", "cashout_id": cashout_id, "reason": reason, "replayed": False}
                self._save_request(request_id, "revoke", payload, response)
                self.db.execute("COMMIT")
                return response
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def checkpoint_cas(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        request_id = _require_id(payload.get("request_id"), "request_id")
        with self.lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                cached = self._cached(request_id, "checkpoint_cas", payload)
                if cached is not None:
                    self.db.execute("COMMIT")
                    return cached
                state = self._state()
                expected_sequence = _require_int(payload.get("expected_sequence"), "expected_sequence")
                expected_hash = _require_hash(payload.get("expected_checkpoint_hash"), "expected_checkpoint_hash")
                if expected_sequence != state["checkpoint_sequence"] or expected_hash != state["checkpoint_hash"]:
                    raise LiveAuthorizationError("STALE_CHECKPOINT", "checkpoint CAS precondition failed", 409)
                cashout_id = _require_id(payload.get("cashout_id"), "cashout_id")
                binding_hash = _require_hash(payload.get("binding_hash"), "binding_hash")
                row = self.db.execute(
                    "SELECT * FROM authorizations WHERE cashout_id=? AND binding_hash=?",
                    (cashout_id, binding_hash),
                ).fetchone()
                if row is None:
                    raise LiveAuthorizationError("BINDING_NOT_REGISTERED", "binding is not registered", 409)
                if row["status"] != "active":
                    raise LiveAuthorizationError("AUTHORIZATION_NOT_ACTIVE", "authorization is not active", 409)
                bundle = json.loads(row["bundle_json"])
                binding = bundle["binding"]
                if payload.get("fence_token") != binding["current_fence"]:
                    raise LiveAuthorizationError("STALE_FENCE", "checkpoint fence is stale", 409)
                try:
                    verify_v053_bundle(bundle, now=self.clock.now())
                except LiveAuthorizationError:
                    raise
                next_sequence = state["checkpoint_sequence"] + 1
                checkpoint = {
                    "authority_id": AUTHORITY_ID,
                    "epoch": state["epoch"],
                    "sequence": next_sequence,
                    "previous_checkpoint_hash": state["checkpoint_hash"],
                    "binding_hash": binding_hash,
                    "cashout_id": cashout_id,
                    "prepared_tx_sha256": binding["prepared_tx_sha256"],
                    "utxo": binding["utxo"],
                    "current_fence": binding["current_fence"],
                    "lease_id": binding["lease_id"],
                    "single_executor_id": binding["single_executor_id"],
                }
                new_hash = _hash(CHECKPOINT_DOMAIN, checkpoint)
                response = {
                    "response_type": "checkpoint",
                    "authority_id": AUTHORITY_ID,
                    "epoch": state["epoch"],
                    "sequence": next_sequence,
                    "previous_checkpoint_hash": state["checkpoint_hash"],
                    "checkpoint_hash": new_hash,
                    "binding_hash": binding_hash,
                    "cashout_id": cashout_id,
                    "prepared_tx_sha256": binding["prepared_tx_sha256"],
                    "utxo": binding["utxo"],
                    "current_fence": binding["current_fence"],
                    "lease_id": binding["lease_id"],
                    "fixture_only": True,
                }
                self.db.execute(
                    "UPDATE authority_state SET checkpoint_sequence=?, checkpoint_hash=?, updated_at=? WHERE id=1",
                    (next_sequence, new_hash, self.clock.now().isoformat()),
                )
                self.db.execute(
                    "INSERT INTO checkpoints VALUES(?,?,?,?,?,?)",
                    (
                        next_sequence,
                        new_hash,
                        binding_hash,
                        canonical_json_v1(checkpoint).decode("utf-8"),
                        request_id,
                        self.clock.now().isoformat(),
                    ),
                )
                self._save_request(request_id, "checkpoint_cas", payload, response)
                self.db.execute("COMMIT")
                self._write_anchor(self._state())
                return response
            except Exception:
                self.db.execute("ROLLBACK")
                raise


class LiveAuthorizationHTTPService:
    """Threaded loopback-only HTTP server around LiveAuthorizationStore."""

    def __init__(
        self,
        store: LiveAuthorizationStore,
        *,
        api_keys: Mapping[str, bytes],
        host: str = LOOPBACK_HOST,
        port: int = 0,
    ):
        if host != LOOPBACK_HOST:
            raise LiveAuthorizationError("LOOPBACK_ONLY", "v0.5.3.0 only binds to 127.0.0.1", 400)
        self.store = store
        self.api_keys = dict(api_keys)
        state = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "ThronosEarnAuthorization/0.5.3.0"

            def log_message(self, *_args: Any) -> None:
                return

            def _json(self, status: int, value: Mapping[str, Any]) -> None:
                raw = canonical_json_v1(dict(value))
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def _body(self) -> bytes:
                length_text = self.headers.get("Content-Length", "0")
                try:
                    length = int(length_text)
                except ValueError as exc:
                    raise LiveAuthorizationError("INVALID_CONTENT_LENGTH", "invalid Content-Length") from exc
                if length < 0 or length > MAX_BODY_BYTES:
                    raise LiveAuthorizationError("BODY_TOO_LARGE", "request body exceeds fixture limit", 413)
                return self.rfile.read(length) if length else b""

            def _parse_body(self, body: bytes) -> dict[str, Any]:
                if not body:
                    return {}
                try:
                    parsed = json.loads(body, object_pairs_hook=dict)
                except Exception as exc:
                    raise LiveAuthorizationError("INVALID_JSON", "request body is not valid JSON") from exc
                if not isinstance(parsed, dict):
                    raise LiveAuthorizationError("INVALID_JSON", "request body must be an object")
                if canonical_json_v1(parsed) != body:
                    raise LiveAuthorizationError("NON_CANONICAL_JSON", "request body must use canonical-json/v1")
                return parsed

            def _authenticate(self, body: bytes) -> None:
                if self.client_address[0] != LOOPBACK_HOST:
                    raise LiveAuthorizationError("LOOPBACK_ONLY", "remote clients are rejected", 403)
                key_id = self.headers.get("X-Thronos-Auth-Key-Id")
                timestamp = self.headers.get("X-Thronos-Timestamp")
                nonce = self.headers.get("X-Thronos-Nonce")
                signature = self.headers.get("X-Thronos-Signature")
                if not key_id or not timestamp or not nonce or not signature:
                    raise LiveAuthorizationError("AUTHENTICATION_REQUIRED", "authentication headers are incomplete", 401)
                try:
                    timestamp_int = int(timestamp)
                except ValueError as exc:
                    raise LiveAuthorizationError("INVALID_TIMESTAMP", "timestamp must be Unix seconds", 401) from exc
                if abs(int(state.store.clock.now().timestamp()) - timestamp_int) > AUTH_WINDOW_SECONDS:
                    raise LiveAuthorizationError("AUTH_TIMESTAMP_OUT_OF_WINDOW", "authentication timestamp is stale", 401)
                secret = state.api_keys.get(key_id)
                if secret is None:
                    raise LiveAuthorizationError("UNKNOWN_AUTH_KEY", "authentication key is unknown", 401)
                path, query = _canonical_query(self.path)
                challenge = self.headers.get("X-Thronos-Challenge", "")
                expected = auth_signature(
                    secret,
                    method=self.command,
                    path=path,
                    query=query,
                    body=body,
                    timestamp=timestamp,
                    nonce=nonce,
                    key_id=key_id,
                    challenge=challenge,
                )
                if not hmac.compare_digest(signature, expected):
                    raise LiveAuthorizationError("INVALID_AUTH_SIGNATURE", "authentication signature is invalid", 401)
                state.store.consume_auth_nonce(key_id, nonce)

            def _challenge(self, response_type: str) -> str:
                challenge = self.headers.get("X-Thronos-Challenge")
                if not challenge:
                    raise LiveAuthorizationError("CHALLENGE_REQUIRED", "fresh challenge is required", 400)
                state.store.consume_challenge(challenge, response_type)
                return challenge

            def _finish(self, fn: Any, *, authenticate: bool = True) -> None:
                try:
                    body = self._body() if self.command in {"POST", "PUT", "PATCH"} else b""
                    if authenticate:
                        self._authenticate(body)
                    self._json(200, fn(body))
                except LiveAuthorizationError as exc:
                    self._json(exc.status, {"service": SERVICE_PROFILE, "error": {"code": exc.code, "message": str(exc)}})
                except Exception as exc:  # pragma: no cover - defensive HTTP boundary
                    self._json(500, {"service": SERVICE_PROFILE, "error": {"code": "SERVICE_ERROR", "message": str(exc)}})

            def do_GET(self) -> None:  # noqa: N802
                path = urllib.parse.urlsplit(self.path).path
                if path == "/health":
                    self._finish(
                        lambda _body: {
                            "service": SERVICE_PROFILE,
                            "status": "ok",
                            "network": "regtest",
                            "loopback_only": True,
                            "bitcoin_rpc_forwarding": False,
                            "bitcoin_signing": False,
                            "bitcoin_broadcast": False,
                            "financial_execution": False,
                        },
                        authenticate=False,
                    )
                    return
                if path == "/v0.5.3/regtest/contract":
                    self._finish(lambda _body: state.store.contract())
                    return
                if path == "/v0.5.3/regtest/checkpoint":
                    self._finish(
                        lambda _body: sign_response(
                            {
                                **state.store.contract(),
                                "response_type": "checkpoint",
                                "challenge": self._challenge("checkpoint"),
                                "issued_at": _iso(state.store.clock.now()),
                                "expires_at": _iso(state.store.clock.now() + timedelta(seconds=30)),
                            }
                        )
                    )
                    return
                prefix = "/v0.5.3/regtest/authorizations/"
                if path.startswith(prefix):
                    tail = path[len(prefix):]
                    if tail.endswith("/lease"):
                        cashout_id = urllib.parse.unquote(tail[:-len("/lease")])
                        self._finish(
                            lambda _body: sign_response(
                                {
                                    **state.store.status(cashout_id),
                                    "response_type": "lease",
                                    "challenge": self._challenge("lease"),
                                    "issued_at": _iso(state.store.clock.now()),
                                    "expires_at": _iso(state.store.clock.now() + timedelta(seconds=30)),
                                }
                            )
                        )
                        return
                    cashout_id = urllib.parse.unquote(tail)
                    self._finish(lambda _body: state.store.get_bundle(cashout_id))
                    return
                self._finish(lambda _body: (_ for _ in ()).throw(LiveAuthorizationError("NOT_FOUND", "endpoint not found", 404)))

            def do_POST(self) -> None:  # noqa: N802
                path = urllib.parse.urlsplit(self.path).path
                if path == "/v0.5.3/regtest/authorizations":
                    self._finish(lambda body: state.store.issue(self._parse_body(body)))
                    return
                if path == "/v0.5.3/regtest/checkpoint/cas":
                    def checkpoint_cas_response(body: bytes) -> dict[str, Any]:
                        # Consume the challenge before the state-changing CAS.  A
                        # replayed/missing challenge must never leave a durable
                        # checkpoint that has no authenticated response context.
                        challenge = self._challenge("checkpoint")
                        return sign_response(
                            {
                                **state.store.checkpoint_cas(self._parse_body(body)),
                                "response_type": "checkpoint",
                                "challenge": challenge,
                                "issued_at": _iso(state.store.clock.now()),
                                "expires_at": _iso(state.store.clock.now() + timedelta(seconds=30)),
                            }
                        )

                    self._finish(checkpoint_cas_response)
                    return
                prefix = "/v0.5.3/regtest/authorizations/"
                if path.startswith(prefix) and path.endswith("/revoke"):
                    self._finish(lambda body: state.store.revoke(self._parse_body(body)))
                    return
                self._finish(lambda _body: (_ for _ in ()).throw(LiveAuthorizationError("NOT_FOUND", "endpoint not found", 404)))

        self.httpd = ThreadingHTTPServer((host, port), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, name="earn-auth-v0530", daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.httpd.server_address
        return f"http://{host}:{port}"

    def start(self) -> None:
        self.thread.start()

    def close(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)


class LiveAuthorizationHttpError(RuntimeError):
    def __init__(self, status: int, payload: Mapping[str, Any]):
        super().__init__(f"HTTP {status}: {payload}")
        self.status = status
        self.payload = dict(payload)


class LiveAuthorizationClient:
    """Small cross-language-compatible HMAC client for the loopback fixture."""

    def __init__(self, base_url: str, *, key_id: str = CLIENT_KEY_ID, secret: bytes, clock: Clock | None = None):
        self.base_url = base_url.rstrip("/")
        self.key_id = key_id
        self.secret = secret
        self.clock = clock or RealUtcClock()

    def request(
        self,
        method: str,
        path: str,
        *,
        body: Mapping[str, Any] | None = None,
        challenge: str | None = None,
    ) -> dict[str, Any]:
        body_bytes = canonical_json_v1(dict(body)) if body is not None else b""
        url = self.base_url + path
        timestamp = str(int(self.clock.now().timestamp()))
        nonce = secrets.token_urlsafe(24)
        parsed_path, query = _canonical_query(path)
        headers = {
            "Accept": "application/json",
            "X-Thronos-Auth-Key-Id": self.key_id,
            "X-Thronos-Timestamp": timestamp,
            "X-Thronos-Nonce": nonce,
            "X-Thronos-Signature": auth_signature(
                self.secret,
                method=method,
                path=parsed_path,
                query=query,
                body=body_bytes,
                timestamp=timestamp,
                nonce=nonce,
                key_id=self.key_id,
                challenge=challenge or "",
            ),
        }
        if challenge is not None:
            headers["X-Thronos-Challenge"] = challenge
        if body is not None:
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(
            url,
            data=body_bytes if method.upper() != "GET" else None,
            headers=headers,
            method=method.upper(),
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return json.loads(response.read())
        except urllib.error.HTTPError as exc:
            payload = json.loads(exc.read())
            raise LiveAuthorizationHttpError(exc.code, payload) from exc

    def issue(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self.request("POST", "/v0.5.3/regtest/authorizations", body=payload)

    def get(self, cashout_id: str) -> dict[str, Any]:
        return self.request("GET", "/v0.5.3/regtest/authorizations/" + urllib.parse.quote(cashout_id, safe=""))

    def lease(self, cashout_id: str) -> dict[str, Any]:
        return self.request(
            "GET",
            "/v0.5.3/regtest/authorizations/" + urllib.parse.quote(cashout_id, safe="") + "/lease",
            challenge=secrets.token_urlsafe(32),
        )

    def checkpoint(self) -> dict[str, Any]:
        return self.request("GET", "/v0.5.3/regtest/checkpoint", challenge=secrets.token_urlsafe(32))

    def checkpoint_cas(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        return self.request(
            "POST",
            "/v0.5.3/regtest/checkpoint/cas",
            body=payload,
            challenge=secrets.token_urlsafe(32),
        )

    def revoke(self, cashout_id: str, request_id: str, reason: str) -> dict[str, Any]:
        return self.request(
            "POST",
            "/v0.5.3/regtest/authorizations/" + urllib.parse.quote(cashout_id, safe="") + "/revoke",
            body={"request_id": request_id, "cashout_id": cashout_id, "reason": reason},
        )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Fixture-only v0.5.3.0 Regtest authorization service")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--bootstrap", action="store_true")
    parser.add_argument("--host", default=LOOPBACK_HOST)
    parser.add_argument("--port", type=int, default=8793)
    parser.add_argument("--auth-key-id", default=os.environ.get("THRONOS_EARN_REGTEST_AUTH_KEY_ID", CLIENT_KEY_ID))
    parser.add_argument("--auth-secret-b64", default=os.environ.get("THRONOS_EARN_REGTEST_AUTH_SECRET_B64"))
    args = parser.parse_args(argv)
    if args.host != LOOPBACK_HOST:
        print("START_FAILED LOOPBACK_ONLY: v0.5.3.0 must bind to 127.0.0.1", flush=True)
        return 2
    if not args.auth_secret_b64:
        print("START_FAILED AUTH_SECRET_REQUIRED: set THRONOS_EARN_REGTEST_AUTH_SECRET_B64", flush=True)
        return 2
    try:
        secret = base64.b64decode(args.auth_secret_b64, validate=True)
        if len(secret) < 32:
            raise ValueError("secret must be at least 32 bytes")
        store = LiveAuthorizationStore(args.db, bootstrap=args.bootstrap, clock=RealUtcClock())
        service = LiveAuthorizationHTTPService(store, api_keys={args.auth_key_id: secret}, host=LOOPBACK_HOST, port=args.port)
    except (ValueError, LiveAuthorizationError) as exc:
        print(f"START_FAILED {getattr(exc, 'code', 'INVALID_CONFIGURATION')}: {exc}", flush=True)
        return 2
    service.start()
    print(json.dumps({"service": SERVICE_PROFILE, "base_url": service.base_url, **store.contract()}, sort_keys=True), flush=True)
    stop = threading.Event()

    def _stop(_signum: int, _frame: Any) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, _stop)
    signal.signal(signal.SIGINT, _stop)
    try:
        while not stop.wait(0.5):
            pass
    finally:
        service.close()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
