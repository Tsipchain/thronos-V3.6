"""Durable queue for signed Thronos Survival M0 envelopes.

This is the storage/retry boundary between a local wallet or offline node and
the future transport adapters.  It deliberately does not mutate a wallet
ledger, submit a Thronos transaction, create a Bitcoin PSBT, sign Bitcoin, or
broadcast anything.  A relay acknowledgement is only a delivery fact.

The queue is transport-neutral.  Bluetooth and Wi-Fi may carry the canonical
JSON directly; LoRa is allowed as a labelled transport, but callers must keep
the payload within their radio's configured size or implement a separately
reviewed fragmentation protocol.  This module never silently fragments or
reassembles financial messages.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import sqlite3
import time
from typing import Any, Mapping

from survival_protocol_v1 import (
    Envelope,
    EnvelopeError,
    Lifecycle,
    verify_checkpoint,
)


TRANSPORTS = frozenset({"local", "bluetooth", "wifi", "lora"})
_RECEIVABLE_STATES = frozenset(
    {
        Lifecycle.LOCALLY_SIGNED,
        Lifecycle.DELIVERED_TO_PEER,
        Lifecycle.MESH_ACKNOWLEDGED,
    }
)
_TERMINAL_STATES = frozenset(
    {
        Lifecycle.NETWORK_SUBMITTED,
        Lifecycle.CHAIN_CONFIRMED,
        Lifecycle.REJECTED,
        Lifecycle.EXPIRED,
        Lifecycle.CONFLICTED,
    }
)
_SECRET_KEY_MARKERS = (
    "private_key",
    "privkey",
    "mnemonic",
    "seed",
    "password",
    "passphrase",
    "secret",
)


class QueueError(RuntimeError):
    """Raised when a queue operation cannot be accepted safely."""


@dataclass(frozen=True)
class QueueItem:
    envelope: Envelope
    transport: str
    created_at: int
    updated_at: int
    delivery_attempts: int
    next_attempt_at: int
    lease_until: int | None
    last_error: str | None
    evidence: dict[str, Any] | None

    @property
    def message_id(self) -> str:
        return self.envelope.message_id

    @property
    def state(self) -> Lifecycle:
        return self.envelope.lifecycle


def _canonical_json(value: Any) -> str:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise QueueError("invalid_queue_json") from exc


def _contains_secret_key(value: Any) -> bool:
    if isinstance(value, Mapping):
        for key, child in value.items():
            key_text = str(key).strip().lower()
            if any(marker in key_text for marker in _SECRET_KEY_MARKERS):
                return True
            if _contains_secret_key(child):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_contains_secret_key(child) for child in value)
    return False


def _safe_evidence(evidence: Mapping[str, Any] | None) -> str | None:
    if evidence is None:
        return None
    if not isinstance(evidence, Mapping) or _contains_secret_key(evidence):
        raise QueueError("secret_material_not_allowed")
    return _canonical_json(dict(evidence))


class OfflineEnvelopeQueue:
    """SQLite-backed idempotent queue for signed offline envelopes."""

    def __init__(self, db_path: str, *, now_fn=time.time) -> None:
        self.db_path = str(db_path)
        self.now_fn = now_fn
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        con = sqlite3.connect(self.db_path, timeout=30, isolation_level=None)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys=ON")
        con.execute("PRAGMA journal_mode=WAL")
        con.execute("PRAGMA busy_timeout=30000")
        return con

    def _init_db(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.executescript(
                """
                CREATE TABLE IF NOT EXISTS survival_envelope_queue (
                    message_id TEXT PRIMARY KEY,
                    sender TEXT NOT NULL,
                    nonce INTEGER NOT NULL,
                    envelope_json TEXT NOT NULL,
                    lifecycle TEXT NOT NULL,
                    transport TEXT NOT NULL,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL,
                    delivery_attempts INTEGER NOT NULL DEFAULT 0,
                    next_attempt_at INTEGER NOT NULL,
                    lease_until INTEGER,
                    last_error TEXT,
                    evidence_json TEXT,
                    UNIQUE(sender, nonce),
                    CHECK(lifecycle IN (
                        'locally_signed', 'delivered_to_peer', 'mesh_acknowledged',
                        'network_submitted', 'chain_confirmed', 'rejected',
                        'expired', 'conflicted'
                    )),
                    CHECK(transport IN ('local', 'bluetooth', 'wifi', 'lora'))
                );
                CREATE INDEX IF NOT EXISTS idx_survival_queue_due
                    ON survival_envelope_queue(next_attempt_at, lease_until, created_at);
                """
            )

    @staticmethod
    def _row_to_item(row: sqlite3.Row) -> QueueItem:
        try:
            envelope = Envelope.from_json(str(row["envelope_json"]))
            evidence = (
                json.loads(str(row["evidence_json"]))
                if row["evidence_json"]
                else None
            )
        except (EnvelopeError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise QueueError("invalid_persisted_queue_item") from exc
        if not isinstance(evidence, (dict, type(None))):
            raise QueueError("invalid_persisted_queue_evidence")
        try:
            lifecycle = Lifecycle(str(row["lifecycle"]))
        except ValueError as exc:
            raise QueueError("invalid_persisted_queue_state") from exc
        if envelope.lifecycle is not lifecycle:
            raise QueueError("persisted_queue_state_mismatch")
        return QueueItem(
            envelope=envelope,
            transport=str(row["transport"]),
            created_at=int(row["created_at"]),
            updated_at=int(row["updated_at"]),
            delivery_attempts=int(row["delivery_attempts"]),
            next_attempt_at=int(row["next_attempt_at"]),
            lease_until=(
                int(row["lease_until"]) if row["lease_until"] is not None else None
            ),
            last_error=(str(row["last_error"]) if row["last_error"] else None),
            evidence=evidence,
        )

    def get(self, message_id: str) -> QueueItem | None:
        with self._connect() as con:
            row = con.execute(
                "SELECT * FROM survival_envelope_queue WHERE message_id=?",
                (str(message_id),),
            ).fetchone()
        return self._row_to_item(row) if row else None

    def enqueue(
        self,
        envelope: Envelope,
        *,
        transport: str = "local",
        trusted_checkpoints: Mapping[int, str] | None = None,
        now: int | None = None,
        max_payload_bytes: int | None = None,
    ) -> QueueItem:
        """Validate and durably enqueue an envelope idempotently.

        Existing identical message IDs are returned without incrementing a
        retry counter.  A reused sender nonce with different content is a
        hard conflict, including after process restart.
        """
        if not isinstance(transport, str) or transport not in TRANSPORTS:
            raise QueueError("unsupported_transport")
        if not isinstance(envelope, Envelope):
            raise QueueError("invalid_envelope")
        if envelope.lifecycle not in _RECEIVABLE_STATES:
            raise QueueError("envelope_not_receivable")
        current = int(self.now_fn()) if now is None else int(now)
        try:
            envelope.verify_signature(now=current)
            if trusted_checkpoints is not None:
                verify_checkpoint(envelope, trusted_checkpoints)
        except EnvelopeError as exc:
            raise QueueError(str(exc)) from exc

        payload = envelope.to_json()
        payload_bytes = len(payload.encode("utf-8"))
        if max_payload_bytes is not None:
            if isinstance(max_payload_bytes, bool) or max_payload_bytes < 1:
                raise QueueError("invalid_payload_limit")
            if payload_bytes > max_payload_bytes:
                raise QueueError("transport_payload_too_large")

        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            existing = con.execute(
                "SELECT * FROM survival_envelope_queue WHERE message_id=?",
                (envelope.message_id,),
            ).fetchone()
            if existing:
                if str(existing["envelope_json"]) != payload:
                    con.rollback()
                    raise QueueError("message_id_conflict")
                item = self._row_to_item(existing)
                con.commit()
                return item

            nonce_row = con.execute(
                "SELECT message_id FROM survival_envelope_queue WHERE sender=? AND nonce=?",
                (envelope.sender, envelope.nonce),
            ).fetchone()
            if nonce_row:
                con.rollback()
                raise QueueError("sender_nonce_conflict")

            con.execute(
                """INSERT INTO survival_envelope_queue
                   (message_id, sender, nonce, envelope_json, lifecycle, transport,
                    created_at, updated_at, delivery_attempts,
                    next_attempt_at, lease_until, last_error, evidence_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, ?, NULL, NULL, NULL)""",
                (
                    envelope.message_id,
                    envelope.sender,
                    envelope.nonce,
                    payload,
                    envelope.lifecycle.value,
                    transport,
                    current,
                    current,
                    current,
                ),
            )
            row = con.execute(
                "SELECT * FROM survival_envelope_queue WHERE message_id=?",
                (envelope.message_id,),
            ).fetchone()
            con.commit()

        if row is None:
            raise QueueError("queue_write_failed")
        return self._row_to_item(row)

    def enqueue_json(self, raw: str | bytes, **kwargs: Any) -> QueueItem:
        try:
            envelope = Envelope.from_json(raw)
        except EnvelopeError as exc:
            raise QueueError(str(exc)) from exc
        return self.enqueue(envelope, **kwargs)

    def claim_next(
        self,
        *,
        now: int | None = None,
        lease_seconds: int = 60,
        transport: str | None = None,
    ) -> QueueItem | None:
        """Atomically lease the oldest non-terminal envelope for delivery."""
        if (
            isinstance(lease_seconds, bool)
            or not isinstance(lease_seconds, int)
            or lease_seconds < 1
        ):
            raise QueueError("invalid_lease_seconds")
        if transport is not None and (
            not isinstance(transport, str) or transport not in TRANSPORTS
        ):
            raise QueueError("unsupported_transport")
        current = int(self.now_fn()) if now is None else int(now)
        placeholders = ",".join("?" for _ in _RECEIVABLE_STATES)
        states = [state.value for state in _RECEIVABLE_STATES]
        transport_clause = " AND transport=?" if transport else ""
        params: list[Any] = [*states, current, current]
        if transport:
            params.append(transport)
        lease_until = current + int(lease_seconds)

        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                f"""SELECT * FROM survival_envelope_queue
                    WHERE lifecycle IN ({placeholders})
                      AND next_attempt_at <= ?
                      AND (lease_until IS NULL OR lease_until <= ?)
                      {transport_clause}
                    ORDER BY created_at, message_id LIMIT 1""",
                params,
            ).fetchone()
            if row is None:
                con.commit()
                return None
            con.execute(
                """UPDATE survival_envelope_queue
                   SET delivery_attempts=delivery_attempts+1,
                       lease_until=?, updated_at=?
                   WHERE message_id=?""",
                (lease_until, current, str(row["message_id"])),
            )
            updated = con.execute(
                "SELECT * FROM survival_envelope_queue WHERE message_id=?",
                (str(row["message_id"]),),
            ).fetchone()
            con.commit()
        return self._row_to_item(updated) if updated else None

    def release(
        self,
        message_id: str,
        *,
        now: int | None = None,
        error: str | None = None,
        retry_after: int = 0,
    ) -> QueueItem:
        """Release a delivery lease without changing financial state."""
        if (
            isinstance(retry_after, bool)
            or not isinstance(retry_after, int)
            or retry_after < 0
        ):
            raise QueueError("invalid_retry_after")
        current = int(self.now_fn()) if now is None else int(now)
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT * FROM survival_envelope_queue WHERE message_id=?",
                (str(message_id),),
            ).fetchone()
            if row is None:
                con.rollback()
                raise QueueError("queue_item_not_found")
            con.execute(
                """UPDATE survival_envelope_queue
                   SET lease_until=NULL, next_attempt_at=?, updated_at=?, last_error=?
                   WHERE message_id=?""",
                (current + retry_after, current, str(error)[:500] if error else None, str(message_id)),
            )
            updated = con.execute(
                "SELECT * FROM survival_envelope_queue WHERE message_id=?",
                (str(message_id),),
            ).fetchone()
            con.commit()
        if updated is None:
            raise QueueError("queue_write_failed")
        return self._row_to_item(updated)

    def transition(
        self,
        message_id: str,
        new_state: Lifecycle,
        *,
        now: int | None = None,
        evidence: Mapping[str, Any] | None = None,
    ) -> QueueItem:
        """Advance only through the M0 lifecycle with explicit evidence.

        Network submission and chain confirmation require a caller-supplied
        reference.  This queue does not validate that reference; the
        authoritative adapter/observer must do so before calling this method.
        """
        try:
            target = Lifecycle(new_state)
        except (TypeError, ValueError) as exc:
            raise QueueError("invalid_lifecycle") from exc
        current = int(self.now_fn()) if now is None else int(now)
        evidence_json = _safe_evidence(evidence)
        if target in {Lifecycle.NETWORK_SUBMITTED, Lifecycle.CHAIN_CONFIRMED}:
            if not isinstance(evidence, Mapping) or not evidence.get("reference"):
                raise QueueError("settlement_evidence_required")
            if not evidence.get("source"):
                raise QueueError("settlement_evidence_source_required")

        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute(
                "SELECT * FROM survival_envelope_queue WHERE message_id=?",
                (str(message_id),),
            ).fetchone()
            if row is None:
                con.rollback()
                raise QueueError("queue_item_not_found")
            current_state = Lifecycle(str(row["lifecycle"]))
            if target is current_state:
                if evidence_json is not None and str(row["evidence_json"] or "") not in {
                    "",
                    evidence_json,
                }:
                    con.rollback()
                    raise QueueError("lifecycle_evidence_conflict")
                con.commit()
                return self._row_to_item(row)
            try:
                envelope = Envelope.from_json(str(row["envelope_json"]))
                updated_envelope = envelope.transition(target)
            except EnvelopeError as exc:
                con.rollback()
                raise QueueError(str(exc)) from exc
            con.execute(
                """UPDATE survival_envelope_queue
                   SET envelope_json=?, lifecycle=?, updated_at=?, lease_until=NULL,
                       last_error=NULL, evidence_json=?
                   WHERE message_id=?""",
                (
                    updated_envelope.to_json(),
                    target.value,
                    current,
                    evidence_json,
                    str(message_id),
                ),
            )
            updated = con.execute(
                "SELECT * FROM survival_envelope_queue WHERE message_id=?",
                (str(message_id),),
            ).fetchone()
            con.commit()
        if updated is None:
            raise QueueError("queue_write_failed")
        return self._row_to_item(updated)

    def expire(self, *, now: int | None = None) -> int:
        """Mark expired pre-submission envelopes as expired, idempotently."""
        current = int(self.now_fn()) if now is None else int(now)
        states = tuple(state.value for state in _RECEIVABLE_STATES)
        placeholders = ",".join("?" for _ in states)
        with self._connect() as con:
            con.execute("BEGIN IMMEDIATE")
            rows = con.execute(
                f"""SELECT message_id, envelope_json FROM survival_envelope_queue
                    WHERE lifecycle IN ({placeholders})
                      AND json_extract(envelope_json, '$.expires_at') <= ?""",
                (*states, current),
            ).fetchall()
            changed = 0
            for row in rows:
                envelope = Envelope.from_json(str(row["envelope_json"]))
                expired = envelope.transition(Lifecycle.EXPIRED)
                con.execute(
                    """UPDATE survival_envelope_queue
                       SET envelope_json=?, lifecycle=?, updated_at=?, lease_until=NULL,
                           last_error=? WHERE message_id=?""",
                    (
                        expired.to_json(),
                        Lifecycle.EXPIRED.value,
                        current,
                        "envelope_expired",
                        str(row["message_id"]),
                    ),
                )
                changed += 1
            con.commit()
        return changed

    def counts(self) -> dict[str, int]:
        with self._connect() as con:
            rows = con.execute(
                "SELECT lifecycle AS state, COUNT(*) AS n "
                "FROM survival_envelope_queue GROUP BY state"
            ).fetchall()
        return {str(row["state"]): int(row["n"]) for row in rows}
