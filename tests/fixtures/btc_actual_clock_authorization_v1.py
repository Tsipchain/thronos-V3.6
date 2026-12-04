"""Fixture-only actual-clock Regtest authorization contract.

This module is a reference contract for the independent Linux signer.  The
default clock is the process' real UTC clock; it never falls back to one of
the historical clocks used by the v0.4/v0.5.1.1 deterministic fixtures.

The implementation is deliberately not a payout engine.  It has no Bitcoin
Core access, cannot sign a PSBT, cannot broadcast a transaction and cannot
enable settlement.  Its Ed25519 keys are deterministic test material only.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import RLock
from typing import Any, Mapping, Protocol

from .btc_payout_engine_v04_crypto import (
    canonical_json_v1,
    fixture_keyring,
    make_execution_grant,
    verify_execution_grant,
)
from .btc_payout_engine_v0511_dynamic import (
    validate_regtest_bech32_address,
)


ACTUAL_CLOCK_PROFILE = "earn-btc-actual-clock-authorization-v1-regtest"
ACTUAL_CLOCK_SCHEMA_VERSION = 1
ACTUAL_AUTHORITY_ID = "earn-regtest-actual-clock-authorization-v1"
ACTUAL_KEY_ID = "earn-backend-regtest-ed25519-2026-01"
ACTUAL_FIXTURE_ONLY = True

RESERVE_SNAPSHOT_DOMAIN = b"thronos/earn-btc-reserve-snapshot/v1\n"
RESERVE_EVIDENCE_DOMAIN = b"thronos/earn-btc-reserve-evidence/v1\n"
AUTHORIZATION_BINDING_DOMAIN = b"thronos/earn-btc-actual-binding/v1\n"
CHECKPOINT_DOMAIN = b"thronos/earn-btc-actual-checkpoint/v1\n"

ZERO_HASH = "sha256:" + "0" * 64


class ActualAuthorizationError(RuntimeError):
    """Stable fail-closed diagnostic for the actual-clock contract."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class Clock(Protocol):
    def now(self) -> datetime: ...


class RealUtcClock:
    """The only clock used by the actual-clock command-line service."""

    def now(self) -> datetime:
        return datetime.now(timezone.utc)

    def now_iso(self) -> str:
        return _iso(self.now())


@dataclass(frozen=True)
class DeterministicUtcClock:
    """Explicit test-only clock; never selected by the service CLI."""

    current: datetime

    @classmethod
    def at(cls, value: str | datetime) -> "DeterministicUtcClock":
        parsed = _parse_time(value) if isinstance(value, str) else value
        return cls(parsed.astimezone(timezone.utc))

    def now(self) -> datetime:
        return self.current

    def now_iso(self) -> str:
        return _iso(self.current)

    def advance(self, seconds: int) -> "DeterministicUtcClock":
        if seconds < 0:
            raise ValueError("test clock cannot move backwards")
        return DeterministicUtcClock(self.current + timedelta(seconds=seconds))


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_time(value: Any) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise ActualAuthorizationError("INVALID_TIMESTAMP", "timestamp must be ISO-8601") from exc
    if parsed.tzinfo is None:
        raise ActualAuthorizationError("INVALID_TIMESTAMP", "timestamp must include a timezone")
    return parsed.astimezone(timezone.utc)


def _hash(domain: bytes, value: Mapping[str, Any]) -> str:
    return "sha256:" + hashlib.sha256(domain + canonical_json_v1(dict(value))).hexdigest()


def _require_hash(value: Any, field: str) -> str:
    if not isinstance(value, str) or len(value) != 71 or not value.startswith("sha256:"):
        raise ActualAuthorizationError("INVALID_HASH", f"{field} must be sha256:<64 lowercase hex>")
    if any(char not in "0123456789abcdef" for char in value[7:]):
        raise ActualAuthorizationError("INVALID_HASH", f"{field} must be sha256:<64 lowercase hex>")
    return value


def _require_id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 160:
        raise ActualAuthorizationError("INVALID_ID", f"{field} is invalid")
    return value


def _require_int(value: Any, field: str, *, minimum: int = 0) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise ActualAuthorizationError("INVALID_INTEGER", f"{field} must be an integer >= {minimum}")
    return value


def _hash_fields(domain: bytes, fields: Mapping[str, Any]) -> str:
    return _hash(domain, fields)


def _strictly_valid(now: datetime, issued_at: str, expires_at: str, lease_expires_at: str) -> None:
    issued = _parse_time(issued_at)
    expires = _parse_time(expires_at)
    lease_expires = _parse_time(lease_expires_at)
    if issued > now:
        raise ActualAuthorizationError("GRANT_NOT_YET_VALID", "grant issued_at is in the future")
    if expires <= now or lease_expires <= now:
        raise ActualAuthorizationError("AUTHORIZATION_EXPIRED", "grant or lease is expired")
    if expires > lease_expires:
        raise ActualAuthorizationError("INVALID_EXPIRY_ORDER", "grant cannot outlive its lease")


def reserve_snapshot_hash(evidence: Mapping[str, Any]) -> str:
    fields = {
        key: evidence[key]
        for key in (
            "network", "tip_height", "tip_hash", "confirmed_reserve_sat",
            "payout_sat", "max_fee_buffer_sat", "required_sat", "observed_at", "valid_until",
        )
    }
    return _hash_fields(RESERVE_SNAPSHOT_DOMAIN, fields)


def reserve_evidence_hash(evidence: Mapping[str, Any]) -> str:
    fields = {
        **{key: evidence[key] for key in (
            "network", "tip_height", "tip_hash", "confirmed_reserve_sat",
            "payout_sat", "max_fee_buffer_sat", "required_sat", "observed_at", "valid_until",
        )},
        "reserve_snapshot_hash": evidence["reserve_snapshot_hash"],
        "source": evidence.get("source", "regtest-reference-input"),
    }
    return _hash_fields(RESERVE_EVIDENCE_DOMAIN, fields)


def validate_reserve_evidence(evidence: Mapping[str, Any], *, now: datetime, amount_sat: int) -> dict[str, Any]:
    required = {
        "network", "tip_height", "tip_hash", "confirmed_reserve_sat", "payout_sat",
        "max_fee_buffer_sat", "required_sat", "observed_at", "valid_until",
        "reserve_snapshot_hash", "evidence_hash", "fixture_only", "independent_verification",
    }
    missing = sorted(required - set(evidence))
    if missing:
        raise ActualAuthorizationError("RESERVE_EVIDENCE_INCOMPLETE", f"missing reserve evidence fields: {missing}")
    if evidence["network"] != "regtest":
        raise ActualAuthorizationError("WRONG_NETWORK", "actual-clock contract is Regtest-only")
    if evidence["fixture_only"] is not True or evidence["independent_verification"] is not False:
        raise ActualAuthorizationError("EVIDENCE_NOT_FIXTURE_SCOPED", "reference evidence must remain fixture-only")
    _require_int(evidence["tip_height"], "tip_height")
    if not isinstance(evidence["tip_hash"], str) or len(evidence["tip_hash"]) != 64 or any(c not in "0123456789abcdef" for c in evidence["tip_hash"]):
        raise ActualAuthorizationError("INVALID_EVIDENCE", "tip_hash must be lowercase 64-character hex")
    confirmed = _require_int(evidence["confirmed_reserve_sat"], "confirmed_reserve_sat")
    payout = _require_int(evidence["payout_sat"], "payout_sat", minimum=1)
    fee_buffer = _require_int(evidence["max_fee_buffer_sat"], "max_fee_buffer_sat")
    required_sat = _require_int(evidence["required_sat"], "required_sat", minimum=1)
    if payout != amount_sat or required_sat != payout + fee_buffer:
        raise ActualAuthorizationError("RESERVE_FEE_COVERAGE_MISMATCH", "required reserve must equal payout plus fee buffer")
    if confirmed < required_sat:
        raise ActualAuthorizationError("RESERVE_NOT_COVERED", "confirmed reserve does not cover payout plus fee buffer")
    observed = _parse_time(evidence["observed_at"])
    valid_until = _parse_time(evidence["valid_until"])
    if observed > now:
        raise ActualAuthorizationError("EVIDENCE_FROM_FUTURE", "reserve evidence is from the future")
    if valid_until <= now:
        raise ActualAuthorizationError("RESERVE_EVIDENCE_EXPIRED", "reserve evidence is expired")
    snapshot = _require_hash(evidence["reserve_snapshot_hash"], "reserve_snapshot_hash")
    claimed_evidence = _require_hash(evidence["evidence_hash"], "evidence_hash")
    normalized = dict(evidence)
    normalized["reserve_snapshot_hash"] = snapshot
    normalized["evidence_hash"] = claimed_evidence
    if snapshot != reserve_snapshot_hash(normalized):
        raise ActualAuthorizationError("RESERVE_SNAPSHOT_HASH_MISMATCH", "reserve snapshot hash does not match canonical evidence")
    if claimed_evidence != reserve_evidence_hash(normalized):
        raise ActualAuthorizationError("RESERVE_EVIDENCE_HASH_MISMATCH", "reserve evidence hash does not match canonical evidence")
    return normalized


def _grant_binding_fields(grant: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: grant[key]
        for key in (
            "grant_id", "cashout_id", "authorization_ref", "terms_hash", "network",
            "fence_token", "engine_id", "single_executor_id", "lease_id",
            "issued_at", "expires_at", "lease_expires_at",
        )
    }


def authorization_binding_hash(binding: Mapping[str, Any]) -> str:
    fields = {
        key: binding[key]
        for key in (
            "cashout_id", "authorization_ref", "terms_hash", "prepared_tx_sha256",
            "engine_id", "single_executor_id", "lease_id", "current_fence",
            "grant_expires_at", "lease_expires_at", "initial_grant_hash",
            "prepared_grant_hash", "reserve_evidence_hash", "reserve_snapshot_hash",
        )
    }
    return _hash_fields(AUTHORIZATION_BINDING_DOMAIN, fields)


def build_reserve_evidence(
    *,
    now: datetime,
    amount_sat: int,
    confirmed_reserve_sat: int,
    max_fee_buffer_sat: int,
    tip_height: int,
    tip_hash: str,
    valid_for_seconds: int = 600,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "network": "regtest",
        "tip_height": tip_height,
        "tip_hash": tip_hash,
        "confirmed_reserve_sat": confirmed_reserve_sat,
        "payout_sat": amount_sat,
        "max_fee_buffer_sat": max_fee_buffer_sat,
        "required_sat": amount_sat + max_fee_buffer_sat,
        "observed_at": _iso(now),
        "valid_until": _iso(now + timedelta(seconds=valid_for_seconds)),
        "source": "regtest-reference-input",
        "fixture_only": True,
        "independent_verification": False,
    }
    payload["reserve_snapshot_hash"] = reserve_snapshot_hash(payload)
    payload["evidence_hash"] = reserve_evidence_hash(payload)
    return payload


def build_authorization_bundle(
    *,
    now: datetime,
    evidence: Mapping[str, Any],
    destination_address: str,
    amount_sat: int,
    prepared_tx_sha256: str,
    utxo: Mapping[str, Any],
    cashout_id: str = "cashout-actual-clock-regtest-0001",
    authorization_ref: str = "auth-actual-clock-regtest-0001",
    engine_id: str = "payout-engine-regtest-actual-clock-01",
    single_executor_id: str = "executor-regtest-actual-clock-01",
    current_fence: int = 1,
    lease_id: str = "lease-actual-clock-regtest-0001",
    lease_seconds: int = 180,
    grant_seconds: int = 120,
    initial_grant_id: str | None = None,
    prepared_grant_id: str | None = None,
) -> dict[str, Any]:
    """Build signed grants for a current-UTC reference request.

    Passing ``now`` is intended for deterministic tests and vectors.  The
    actual service calls this with ``RealUtcClock.now()``; its CLI has no
    historical-clock option.
    """

    current = now.astimezone(timezone.utc)
    _require_id(cashout_id, "cashout_id")
    _require_id(authorization_ref, "authorization_ref")
    _require_id(engine_id, "engine_id")
    _require_id(single_executor_id, "single_executor_id")
    _require_id(lease_id, "lease_id")
    _require_hash(prepared_tx_sha256, "prepared_tx_sha256")
    if set(utxo) != {"txid", "vout"} or not isinstance(utxo["txid"], str) or len(utxo["txid"]) != 64 or any(c not in "0123456789abcdef" for c in utxo["txid"]):
        raise ActualAuthorizationError("INVALID_UTXO", "utxo must contain a lowercase 64-character txid and vout")
    _require_int(utxo["vout"], "utxo.vout")
    evidence = validate_reserve_evidence(evidence, now=current, amount_sat=amount_sat)
    validate_regtest_bech32_address(destination_address)
    lease_expires = _iso(current + timedelta(seconds=lease_seconds))
    grant_expires = _iso(current + timedelta(seconds=grant_seconds))
    if grant_seconds <= 0 or lease_seconds <= grant_seconds:
        raise ActualAuthorizationError("INVALID_EXPIRY_ORDER", "lease must outlive the grant")
    if _parse_time(grant_expires) > _parse_time(evidence["valid_until"]):
        raise ActualAuthorizationError("GRANT_OUTLIVES_EVIDENCE", "grant cannot outlive reserve evidence")
    initial_id = initial_grant_id or "initial-grant-" + secrets.token_hex(16)
    prepared_id = prepared_grant_id or "prepared-grant-" + secrets.token_hex(16)
    common = {
        "cashout_id": cashout_id,
        "authorization_ref": authorization_ref,
        "terms_hash": _hash_fields(
            AUTHORIZATION_BINDING_DOMAIN,
            {
                "cashout_id": cashout_id,
                "authorization_ref": authorization_ref,
                "destination_address": destination_address,
                "amount_sat": amount_sat,
                "network": "regtest",
                "reserve_evidence_hash": evidence["evidence_hash"],
                "reserve_snapshot_hash": evidence["reserve_snapshot_hash"],
            },
        ),
        "network": "regtest",
        "fence_token": current_fence,
        "engine_id": engine_id,
        "single_executor_id": single_executor_id,
        "lease_id": lease_id,
        "issued_at": _iso(current),
        "lease_expires_at": lease_expires,
        "expires_at": grant_expires,
        "server_key_id": ACTUAL_KEY_ID,
    }
    initial = make_execution_grant({"grant_id": initial_id, **common})
    # The prepared grant uses the established prepared-grant profile and
    # signature domain; it is deliberately not a new cryptographic profile.
    from .btc_payout_engine_v0511_dynamic import make_prepared_execution_grant

    prepared = make_prepared_execution_grant({"grant_id": prepared_id, **common, "prepared_tx_sha256": prepared_tx_sha256})
    binding = {
        "cashout_id": cashout_id,
        "authorization_ref": authorization_ref,
        "destination_address": destination_address,
        "amount_sat": amount_sat,
        "terms_hash": common["terms_hash"],
        "prepared_tx_sha256": prepared_tx_sha256,
        "utxo": dict(utxo),
        "engine_id": engine_id,
        "single_executor_id": single_executor_id,
        "current_fence": current_fence,
        "lease_id": lease_id,
        "grant_expires_at": grant_expires,
        "lease_expires_at": lease_expires,
        "initial_grant_hash": initial["grant_hash"],
        "prepared_grant_hash": prepared["prepared_grant_hash"],
        "reserve_evidence_hash": evidence["evidence_hash"],
        "reserve_snapshot_hash": evidence["reserve_snapshot_hash"],
    }
    binding["binding_hash"] = authorization_binding_hash(binding)
    return {
        "profile": ACTUAL_CLOCK_PROFILE,
        "fixture_only": True,
        "network": "regtest",
        "reserve_evidence": evidence,
        "initial_grant": initial,
        "prepared_grant": prepared,
        "binding": binding,
    }


def _verify_strict_grant(grant: Mapping[str, Any], *, now: datetime, expected_engine_id: str, expected_executor_id: str, expected_fence: int, expected_terms_hash: str, prepared: bool = False, prepared_tx_sha256: str | None = None) -> None:
    _strictly_valid(now, grant["issued_at"], grant["expires_at"], grant["lease_expires_at"])
    if grant.get("network") != "regtest":
        raise ActualAuthorizationError("WRONG_NETWORK", "grant is not Regtest-bound")
    if grant.get("engine_id") != expected_engine_id or grant.get("single_executor_id") != expected_executor_id:
        raise ActualAuthorizationError("GRANT_EXECUTOR_MISMATCH", "grant engine or executor binding is invalid")
    if grant.get("fence_token") != expected_fence:
        raise ActualAuthorizationError("STALE_FENCE", "grant fence is stale")
    if grant.get("terms_hash") != expected_terms_hash:
        raise ActualAuthorizationError("TERMS_CHANGED", "grant terms are not current")
    try:
        if prepared:
            from .btc_payout_engine_v0511_dynamic import verify_prepared_execution_grant

            verify_prepared_execution_grant(
                grant,
                expected_network="regtest",
                expected_engine_id=expected_engine_id,
                expected_fence_token=expected_fence,
                expected_executor_id=expected_executor_id,
                expected_terms_hash=expected_terms_hash,
                expected_prepared_tx_sha256=prepared_tx_sha256 or "",
                now=_iso(now),
                keyring=fixture_keyring(),
            )
        else:
            verify_execution_grant(
                grant,
                keyring=fixture_keyring(),
                expected_network="regtest",
                expected_engine_id=expected_engine_id,
                current_fence_token=expected_fence,
                expected_executor_id=expected_executor_id,
                now=_iso(now),
            )
    except Exception as exc:
        raise ActualAuthorizationError("INVALID_GRANT", "signed grant verification failed") from exc


def verify_authorization_bundle(bundle: Mapping[str, Any], *, now: datetime) -> None:
    binding = bundle["binding"]
    evidence = validate_reserve_evidence(bundle["reserve_evidence"], now=now, amount_sat=binding["amount_sat"])
    if evidence["evidence_hash"] != binding["reserve_evidence_hash"] or evidence["reserve_snapshot_hash"] != binding["reserve_snapshot_hash"]:
        raise ActualAuthorizationError("RESERVE_BINDING_MISMATCH", "grant is not bound to the supplied reserve evidence")
    initial = bundle["initial_grant"]
    prepared = bundle["prepared_grant"]
    if prepared.get("prepared_tx_sha256") != binding["prepared_tx_sha256"]:
        raise ActualAuthorizationError("PREPARED_TX_DIGEST_MISMATCH", "prepared grant digest mismatch")
    _verify_strict_grant(initial, now=now, expected_engine_id=binding["engine_id"], expected_executor_id=binding["single_executor_id"], expected_fence=binding["current_fence"], expected_terms_hash=binding["terms_hash"])
    _verify_strict_grant(prepared, now=now, expected_engine_id=binding["engine_id"], expected_executor_id=binding["single_executor_id"], expected_fence=binding["current_fence"], expected_terms_hash=binding["terms_hash"], prepared=True, prepared_tx_sha256=binding["prepared_tx_sha256"])
    for grant in (initial, prepared):
        for key in ("cashout_id", "authorization_ref", "lease_id"):
            if grant[key] != binding[key]:
                raise ActualAuthorizationError("GRANT_BINDING_MISMATCH", f"grant does not match {key}")
        if grant["expires_at"] != binding["grant_expires_at"] or grant["lease_expires_at"] != binding["lease_expires_at"]:
            raise ActualAuthorizationError("UNSIGNED_EXPIRY_MISMATCH", "outer expiry is not bound to the signed grant")
    if authorization_binding_hash(binding) != binding["binding_hash"]:
        raise ActualAuthorizationError("BINDING_HASH_MISMATCH", "authorization binding hash mismatch")


class ActualClockAuthorizationStore:
    """Durable fixture journal for actual-clock authorization.

    It is intentionally not an independent production checkpoint authority.
    SQLite persistence protects replay and concurrent writes in this fixture;
    production rollback protection still requires separately secured storage,
    signing-key custody and an independent authority.
    """

    def __init__(self, path: str | Path, *, bootstrap: bool = False, clock: Clock | None = None):
        self.path = Path(path)
        self.clock = clock or RealUtcClock()
        self._lock = RLock()
        if not self.path.exists():
            if not bootstrap:
                raise ActualAuthorizationError("AUTHORITY_STORAGE_MISSING", "actual-clock authority storage is missing")
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._create()
        else:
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
        now = self.clock.now_iso()
        bootstrap_hash = _hash_fields(CHECKPOINT_DOMAIN, {"authority_id": ACTUAL_AUTHORITY_ID, "epoch": 1, "sequence": 0, "previous_hash": ZERO_HASH})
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
              binding_json TEXT NOT NULL,
              binding_hash TEXT NOT NULL UNIQUE,
              reserve_evidence_json TEXT NOT NULL,
              initial_grant_json TEXT NOT NULL,
              prepared_grant_json TEXT NOT NULL,
              current_fence INTEGER NOT NULL,
              status TEXT NOT NULL,
              revoked_reason TEXT,
              updated_at TEXT NOT NULL
            );
            CREATE TABLE grants (
              grant_id TEXT PRIMARY KEY,
              cashout_id TEXT NOT NULL,
              grant_hash TEXT NOT NULL,
              grant_kind TEXT NOT NULL,
              fence_token INTEGER NOT NULL,
              status TEXT NOT NULL,
              FOREIGN KEY(cashout_id) REFERENCES authorizations(cashout_id)
            );
            CREATE TABLE requests (
              request_id TEXT PRIMARY KEY,
              operation TEXT NOT NULL,
              request_hash TEXT NOT NULL,
              response_json TEXT NOT NULL,
              created_at TEXT NOT NULL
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
        self.db.execute("INSERT INTO authority_state VALUES(1,?,?,?,?,?,?)", (ACTUAL_CLOCK_SCHEMA_VERSION, ACTUAL_AUTHORITY_ID, 1, 0, bootstrap_hash, now))

    def _validate(self) -> None:
        try:
            row = self.db.execute("SELECT * FROM authority_state WHERE id=1").fetchone()
        except sqlite3.DatabaseError as exc:
            raise ActualAuthorizationError("AUTHORITY_STORAGE_INVALID", "actual-clock authority schema cannot be read") from exc
        if not row or row["schema_version"] != ACTUAL_CLOCK_SCHEMA_VERSION or row["authority_id"] != ACTUAL_AUTHORITY_ID:
            raise ActualAuthorizationError("AUTHORITY_STORAGE_INVALID", "actual-clock authority identity or schema is invalid")

    def close(self) -> None:
        self.db.close()

    def contract(self) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM authority_state WHERE id=1").fetchone()
        return {
            "profile": ACTUAL_CLOCK_PROFILE,
            "authority_id": row["authority_id"],
            "epoch": row["epoch"],
            "checkpoint_sequence": row["checkpoint_sequence"],
            "checkpoint_hash": row["checkpoint_hash"],
            "fixture_only": True,
            "production_authority": False,
            "clock": "real-utc-by-default",
            "operator_override_allowed": False,
        }

    def _cached(self, request_id: str, operation: str, payload: Mapping[str, Any]) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM requests WHERE request_id=?", (request_id,)).fetchone()
        if row is None:
            return None
        expected = _hash_fields(b"thronos/earn-btc-request/v1\n", payload)
        if row["operation"] != operation or row["request_hash"] != expected:
            raise ActualAuthorizationError("REQUEST_ID_CONFLICT", "request id was used for a different payload")
        return json.loads(row["response_json"])

    @staticmethod
    def _request_hash(payload: Mapping[str, Any]) -> str:
        return _hash_fields(b"thronos/earn-btc-request/v1\n", payload)

    def register(self, bundle: Mapping[str, Any], request_id: str) -> dict[str, Any]:
        verify_authorization_bundle(bundle, now=self.clock.now())
        binding = dict(bundle["binding"])
        operation_payload = json.loads(canonical_json_v1(dict(bundle)).decode("utf-8"))
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                cached = self._cached(request_id, "register", operation_payload)
                if cached is not None:
                    self.db.execute("COMMIT")
                    return cached
                existing = self.db.execute("SELECT * FROM authorizations WHERE cashout_id=?", (binding["cashout_id"],)).fetchone()
                if existing is not None:
                    old = json.loads(existing["binding_json"])
                    if existing["status"] == "revoked":
                        raise ActualAuthorizationError("AUTHORIZATION_REVOKED", "authorization is revoked")
                    if old != binding:
                        raise ActualAuthorizationError("IMMUTABLE_BINDING_CONFLICT", "cashout is already bound to another authorization")
                    response = json.loads(existing["prepared_grant_json"])
                    response = {"status": "registered", "cashout_id": binding["cashout_id"], "binding_hash": binding["binding_hash"], "prepared_grant": response, "replayed": True}
                else:
                    self.db.execute("INSERT INTO authorizations VALUES(?,?,?,?,?,?,?,?,?,?)", (binding["cashout_id"], canonical_json_v1(binding).decode(), binding["binding_hash"], canonical_json_v1(dict(bundle["reserve_evidence"])).decode(), canonical_json_v1(dict(bundle["initial_grant"])).decode(), canonical_json_v1(dict(bundle["prepared_grant"])).decode(), binding["current_fence"], "active", None, self.clock.now_iso()))
                    self.db.execute("INSERT INTO grants VALUES(?,?,?,?,?,?)", (bundle["initial_grant"]["grant_id"], binding["cashout_id"], bundle["initial_grant"]["grant_hash"], "initial", binding["current_fence"], "active"))
                    self.db.execute("INSERT INTO grants VALUES(?,?,?,?,?,?)", (bundle["prepared_grant"]["grant_id"], binding["cashout_id"], bundle["prepared_grant"]["prepared_grant_hash"], "prepared", binding["current_fence"], "active"))
                    response = {"status": "registered", "cashout_id": binding["cashout_id"], "binding_hash": binding["binding_hash"], "initial_grant_id": bundle["initial_grant"]["grant_id"], "prepared_grant_id": bundle["prepared_grant"]["grant_id"], "replayed": False}
                self.db.execute("INSERT INTO requests VALUES(?,?,?,?,?)", (request_id, "register", self._request_hash(operation_payload), canonical_json_v1(response).decode(), self.clock.now_iso()))
                self.db.execute("COMMIT")
                return response
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def revoke(self, cashout_id: str, reason: str) -> None:
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                row = self.db.execute("SELECT 1 FROM authorizations WHERE cashout_id=?", (cashout_id,)).fetchone()
                if not row:
                    raise ActualAuthorizationError("AUTHORIZATION_NOT_FOUND", "authorization is not registered")
                self.db.execute("UPDATE authorizations SET status='revoked', revoked_reason=?, updated_at=? WHERE cashout_id=?", (reason, self.clock.now_iso(), cashout_id))
                self.db.execute("UPDATE grants SET status='revoked' WHERE cashout_id=?", (cashout_id,))
                self.db.execute("COMMIT")
            except Exception:
                self.db.execute("ROLLBACK")
                raise

    def status(self, cashout_id: str) -> dict[str, Any]:
        row = self.db.execute("SELECT * FROM authorizations WHERE cashout_id=?", (cashout_id,)).fetchone()
        if row is None:
            raise ActualAuthorizationError("AUTHORIZATION_NOT_FOUND", "authorization is not registered")
        binding = json.loads(row["binding_json"])
        if row["status"] == "revoked":
            current = "revoked"
        elif self.clock.now() >= _parse_time(binding["grant_expires_at"]) or self.clock.now() >= _parse_time(binding["lease_expires_at"]):
            current = "expired"
        else:
            current = "active"
        return {"cashout_id": cashout_id, "status": current, "fence_token": binding["current_fence"], "lease_id": binding["lease_id"], "binding_hash": binding["binding_hash"], "observed_at": self.clock.now_iso(), "fixture_only": True}

    def checkpoint_cas(self, binding_hash: str, *, expected_sequence: int, expected_checkpoint_hash: str, request_id: str) -> dict[str, Any]:
        _require_hash(binding_hash, "binding_hash")
        with self._lock:
            self.db.execute("BEGIN IMMEDIATE")
            try:
                payload = {"binding_hash": binding_hash, "expected_sequence": expected_sequence, "expected_checkpoint_hash": expected_checkpoint_hash}
                cached = self._cached(request_id, "checkpoint_cas", payload)
                if cached is not None:
                    self.db.execute("COMMIT")
                    return cached
                state = self.db.execute("SELECT * FROM authority_state WHERE id=1").fetchone()
                if expected_sequence != state["checkpoint_sequence"] or expected_checkpoint_hash != state["checkpoint_hash"]:
                    raise ActualAuthorizationError("STALE_CHECKPOINT", "checkpoint compare-and-swap precondition failed")
                auth = self.db.execute("SELECT * FROM authorizations WHERE binding_hash=?", (binding_hash,)).fetchone()
                if auth is None:
                    raise ActualAuthorizationError("BINDING_NOT_REGISTERED", "binding is not registered")
                if auth["status"] != "active":
                    raise ActualAuthorizationError("AUTHORIZATION_NOT_ACTIVE", "authorization is not active")
                binding = json.loads(auth["binding_json"])
                if self.clock.now() >= _parse_time(binding["grant_expires_at"]) or self.clock.now() >= _parse_time(binding["lease_expires_at"]):
                    raise ActualAuthorizationError("AUTHORIZATION_EXPIRED", "authorization grant or lease is expired")
                next_sequence = state["checkpoint_sequence"] + 1
                checkpoint = {"authority_id": ACTUAL_AUTHORITY_ID, "epoch": state["epoch"], "sequence": next_sequence, "previous_checkpoint_hash": state["checkpoint_hash"], "binding_hash": binding_hash, "prepared_tx_sha256": binding["prepared_tx_sha256"], "current_fence": binding["current_fence"], "single_executor_id": binding["single_executor_id"]}
                new_hash = _hash_fields(CHECKPOINT_DOMAIN, checkpoint)
                response = {"profile": ACTUAL_CLOCK_PROFILE, "authority_id": ACTUAL_AUTHORITY_ID, "epoch": state["epoch"], "sequence": next_sequence, "checkpoint_hash": new_hash, "binding_hash": binding_hash, "fixture_only": True}
                updated = self.db.execute(
                    """UPDATE authority_state
                       SET checkpoint_sequence=?, checkpoint_hash=?, updated_at=?
                       WHERE id=1 AND checkpoint_sequence=? AND checkpoint_hash=?""",
                    (next_sequence, new_hash, self.clock.now_iso(), expected_sequence, expected_checkpoint_hash),
                )
                if updated.rowcount != 1:
                    raise ActualAuthorizationError("STALE_CHECKPOINT", "checkpoint compare-and-swap lost its atomic update")
                self.db.execute("INSERT INTO checkpoints VALUES(?,?,?,?,?,?)", (next_sequence, new_hash, binding_hash, canonical_json_v1(checkpoint).decode(), request_id, self.clock.now_iso()))
                self.db.execute("INSERT INTO requests VALUES(?,?,?,?,?)", (request_id, "checkpoint_cas", self._request_hash(payload), canonical_json_v1(response).decode(), self.clock.now_iso()))
                self.db.execute("COMMIT")
                return response
            except Exception:
                self.db.execute("ROLLBACK")
                raise


def canonical_vector_bytes(value: Mapping[str, Any]) -> str:
    """Return canonical-json/v1 bytes as lowercase hex for other languages."""

    return canonical_json_v1(dict(value)).hex()


def verify_linux_signer_bundle(bundle: Mapping[str, Any], *, now: datetime) -> None:
    """Verification entry point intended for a separate Linux signer process."""

    verify_authorization_bundle(bundle, now=now)


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Fixture-only actual-clock Regtest authorization journal")
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--bootstrap", action="store_true", help="explicitly initialize missing storage")
    args = parser.parse_args(argv)
    try:
        store = ActualClockAuthorizationStore(args.db, bootstrap=args.bootstrap, clock=RealUtcClock())
    except ActualAuthorizationError as exc:
        print(f"ACTUAL_AUTHORITY_START_FAILED {exc.code}: {exc}")
        return 2
    print(json.dumps(store.contract(), sort_keys=True), flush=True)
    store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
